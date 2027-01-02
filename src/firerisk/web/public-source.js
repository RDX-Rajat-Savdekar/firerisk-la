// The public copy answers the page's questions from files, in the same shape as the API.
export const IS_PUBLIC = true;

const files = new Map();
function file(name) {
  if (!files.has(name)) {
    const wait = fetch(`data/${name}.json`).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status} for ${name}`);
      return r.json();
    });
    wait.catch(() => files.delete(name));
    files.set(name, wait);
    if (files.size > 60) files.delete(files.keys().next().value);
  }
  return files.get(name);
}

async function day(group, date) {
  const known = (await file("layers")).days[group];
  if (known && !known.includes(date)) {
    return { provenance: { source: "", status: "missing", reason: `no data for ${date}` }, warnings: [], values: {} };
  }
  return file(group === "static" ? "static" : `${group}/${date}`);
}

// The same words for a missing number as described() in api.py.
function described(name, value, status) {
  if (status === "ok" && value !== null && value !== undefined) return { value, status: "ok" };
  return { value: null, status: status === "ok" && name === "max_frp" ? "not_applicable" : "missing" };
}
const valueAt = (from, name, i) => {
  const stored = from.values[name];
  if (!stored) return null;
  if (Array.isArray(stored)) return stored[i];
  return stored[i] ?? (name === "n_detections" ? 0 : null); // detections are stored only where there were any
};

async function cells(layer, date) {
  const [{ layers }, grid] = await Promise.all([file("layers"), file("grid")]);
  const info = layers.find((l) => l.name === layer);
  const from = await day(info.group, date);
  return { type: "FeatureCollection", layer, date, unit: info.unit, meaning: info.meaning,
    provenance: from.provenance, warnings: from.warnings,
    features: grid.ids.map((id, i) => ({ type: "Feature", id, geometry: { type: "Polygon", coordinates: [grid.rings[i]] },
      properties: { cell_id: id, ...described(layer, valueAt(from, layer, i), from.provenance.status) } })) };
}

async function cell(id, date) {
  const [{ layers }, grid] = await Promise.all([file("layers"), file("grid")]);
  const i = grid.ids.indexOf(id), out = { cell_id: id, date, centre: grid.centres[i] };
  for (const group of ["weather", "detections", "static"]) {
    const from = await day(group, date);
    out[group] = { provenance: from.provenance, warnings: from.warnings, values: Object.fromEntries(
      layers.filter((l) => l.group === group).map((l) => [l.name, { ...described(l.name, valueAt(from, l.name, i), from.provenance.status), unit: l.unit, meaning: l.meaning }])) };
  }
  return out;
}

async function hoursOf(id) {
  const names = (await file("hourly_variables")).map((v) => v.name);
  const [wind, ...all] = await Promise.all([file("hourly_wind_from"), ...names.map((n) => file(`hourly_${n}`))]);
  const p = all[0].point[all[0].cells.indexOf(id)];
  return { cell_id: id, times_utc: all[0].times_utc, issued_utc: all[0].issued_utc, wind_from_deg: wind[p],
    ...Object.fromEntries(names.map((n, i) => [n, all[i].values.map((hour) => hour[p])])) };
}

async function prediction(date, target) {
  const [grid, found] = await Promise.all([file("grid"), file(`predictions/${target}-${date}`)]);
  return { ...found, values: Object.fromEntries(grid.ids.map((id, i) => [id, found.values[i]]).filter(([, v]) => v !== null)) };
}

function answer(path) {
  const url = new URL(path.replace(/^\//, ""), "http://x/"), parts = url.pathname.slice(1).split("/"), q = url.searchParams;
  if (parts[0] === "cells") return parts[1] ? cell(Number(parts[1]), q.get("date")) : cells(q.get("layer"), q.get("date"));
  if (parts[0] === "hourly" && parts[1] === "cells") return hoursOf(Number(parts[2]));
  if (parts[0] === "hourly" && q.has("variable")) return file(`hourly_${q.get("variable")}`);
  if (url.pathname === "/predictions/map") return prediction(q.get("date"), q.get("target"));
  return file(parts.join("_"));
}

export async function request(path) {
  const found = await answer(path);
  return { ok: true, status: 200, json: async () => structuredClone(found) };
}
