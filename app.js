import * as maplibre from "./vendor/maplibre-gl-6.23.1/maplibre-gl.mjs";
import { $, RAMP, bands, el } from "./common.js";
import { setupHours } from "./hours.js";
import { createScorecardPanel } from "./scorecard.js";
import { request } from "./source.js";
import { setupSpread } from "./spread.js";
import { createWuiPanel } from "./wui.js";

const BASEMAP = "https://tiles.openfreemap.org/styles/positron"; // no key; roads and place names only
const MAINLAND = [[-118.95, 33.68], [-117.64, 34.84]];
const TWO_WAY = ["#1c5cab", "#86b6ef", "#efefef", "#f0a59f", "#b3302f"];
const NONE = "#ffffff"; // looked at, nothing seen: plain white, unlike the hatch for no data

// Class limits are fixed per layer, never fitted to the day, so the same colour means the same number on every date.
// `low` marks layers where the small numbers matter most: the ramp and the ranking are turned round.
const SCALES = {
  tmax_c: { breaks: [5, 10, 15, 20, 25] },
  rh_min: { breaks: [5, 10, 15, 25, 40], low: true },
  wind_max_ms: { breaks: [5, 9, 13, 17, 21] },
  gust_max_ms: { breaks: [10, 15, 20, 25, 30] },
  vpd_max_kpa: { breaks: [0.5, 1, 1.5, 2, 2.5] },
  n_detections: { breaks: [2, 5, 10, 20], colors: RAMP.slice(1) },
  max_frp: { breaks: [5, 25, 100, 300], colors: RAMP.slice(1) },
  canopy_cover_mean: { breaks: [1, 5, 10, 20, 30] },
  elev_mean_m: { breaks: [100, 300, 600, 1000, 1500] },
  slope_mean_deg: { breaks: [2, 5, 10, 20, 30] },
  northness: { breaks: [-0.6, -0.2, 0.2, 0.6], colors: TWO_WAY, rank: false },
  eastness: { breaks: [-0.6, -0.2, 0.2, 0.6], colors: TWO_WAY, rank: false },
  fuel_model_mode: { rank: false },
};
const HOUR_SCALES = { // the index has no official classes, so its limits are plain equal steps and carry no danger words
  ffwi: { breaks: [20, 40, 60, 80], colors: RAMP.slice(1) }, gust_ms: SCALES.gust_max_ms, wind_ms: SCALES.wind_max_ms,
  rh: SCALES.rh_min, temp_c: SCALES.tmax_c };
// Scott and Burgan (2005) fuel models, grouped by what carries the fire.
const FUELS = [
  { label: "Grass", color: "#eda100", from: 101, to: 109, code: "GR" },
  { label: "Grass and shrub", color: "#4a3aa7", from: 121, to: 124, code: "GS" },
  { label: "Shrub", color: "#e34948", from: 141, to: 149, code: "SH" },
  { label: "Timber with grass or shrub", color: "#1baf7a", from: 161, to: 165, code: "TU" },
  { label: "Timber litter", color: "#1baf7a", from: 181, to: 189, code: "TL" },
  { label: "Fallen branches", color: "#1baf7a", from: 201, to: 204, code: "SB" },
];
const UNBURNABLE = { 91: "Urban", 92: "Snow or ice", 93: "Farmland", 98: "Water", 99: "Bare ground" };
const UNITS = { degC: "°C", count: "", deg: "°", "-1..1": "", "FBFM40 code": "" };
const GROUPS = { weather: "Weather forecast", detections: "Fire seen by satellites", static: "Land" };

const start = new URLSearchParams(location.hash.slice(1));
const state = { layer: start.get("layer"), date: start.get("date"), cell: Number(start.get("cell")) || null,
  mode: ["data", "spread"].includes(start.get("mode")) ? start.get("mode") : start.has("layer") ? "data" : "hours", hour: start.get("hour"), show: start.get("show") };
let catalog, map, shown = null, turn = 0;
const cache = new Map();

async function get(path) {
  if (!cache.has(path)) {
    const wait = request(path).then((r) => {
      if (!r.ok) throw new Error(`The server answered ${r.status} for ${path}`);
      return r.json();
    });
    wait.catch(() => cache.delete(path)); // a failed request may be tried again
    cache.set(path, wait);
    if (cache.size > 40) cache.delete(cache.keys().next().value);
  }
  return cache.get(path);
}

// ---------------------------------------------------------------- words and colours

const layerInfo = (name) => catalog.layers.find((l) => l.name === name);
const fuelOf = (code) => FUELS.find((f) => code >= f.from && code <= f.to);
const longDay = (day) => new Date(`${day}T12:00Z`).toLocaleDateString("en-US",
  { timeZone: "UTC", weekday: "short", month: "short", day: "numeric", year: "numeric" });
const addDays = (day, n) => new Date(Date.parse(`${day}T12:00Z`) + n * 864e5).toISOString().slice(0, 10);

function words(name, { value, status }) {
  if (status === "missing") return "no data";
  if (status === "not_applicable") return "no fire seen";
  if (name === "n_detections" && value === 0) return "none seen";
  if (name === "fuel_model_mode") {
    const fuel = fuelOf(value);
    return fuel ? `${fuel.label} (${fuel.code}${value % 20 || 20})` : UNBURNABLE[value] ?? `code ${value}`;
  }
  const unit = UNITS[layerInfo(name).unit] ?? ` ${layerInfo(name).unit}`;
  const digits = { elev_mean_m: 0, n_detections: 0, vpd_max_kpa: 2, northness: 2, eastness: 2 }[name] ?? 1;
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }) + unit;
}

/** The legend rows of a layer; `has` says which values belong to a row. */
function classes(name) {
  if (name === "fuel_model_mode") {
    return [
      ...["Grass", "Grass and shrub", "Shrub"].map((label) => FUELS.find((f) => f.label === label))
        .map((f) => ({ label: f.label, color: f.color, has: (v) => fuelOf(v) === f })),
      { label: "Timber", color: "#1baf7a", has: (v) => v >= 161 && v <= 204 },
      { label: "Urban", color: "#8d8d8a", has: (v) => v === 91 },
      { label: "Water, farm, bare", color: "#d9d9d5", has: (v) => v > 91 && v < 101 },
    ];
  }
  const rows = bands(SCALES[name], UNITS[layerInfo(name).unit] ?? ` ${layerInfo(name).unit}`);
  if (name !== "n_detections") return rows;
  return rows.map((r) => ({ ...r, label: r.from === -Infinity ? "1" : r.to === Infinity ? `${r.from} or more` : `${r.from} to ${r.to - 1}` }));
}

// ---------------------------------------------------------------- panel

function buildLayerList() {
  for (const [group, title] of Object.entries(GROUPS)) {
    const set = el("fieldset", {}, el("legend", { textContent: title }), el("p", { className: "source", id: `source-${group}` }));
    for (const info of catalog.layers.filter((l) => l.group === group)) {
      const radio = el("input", { type: "radio", name: "layer", value: info.name, checked: info.name === state.layer });
      set.append(el("label", { className: "row", title: info.meaning }, radio, info.label,
        el("output", { id: `value-${info.name}` })));
    }
    $("layers").append(set);
  }
  $("layers").addEventListener("change", (e) => go({ layer: e.target.value }));
}

function sourceLine(group, from) {
  if (from.status === "missing") return "No data for this date";
  if (group === "weather") {
    const issued = new Date(from.issued_utc).toLocaleString("en-US",
      { timeZone: "America/Los_Angeles", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    return `HRRR, issued ${issued} Los Angeles time`;
  }
  if (group === "detections") {
    const final = from.satellites.every((s) => s.stream === "SP");
    return `VIIRS, ${from.satellites.length} satellites, ${final ? "final data (SP)" : "fast data (NRT), can include factories"}`;
  }
  return "LANDFIRE. Fuel and trees 2024, terrain 2020";
}

function showCell(detail) {
  $("clear").hidden = !detail;
  $("place").textContent = detail ? `Square at ${detail.centre.lat.toFixed(3)}, ${detail.centre.lon.toFixed(3)}`
    : "Click a square on the map to read it.";
  for (const { name, group } of catalog.layers) {
    const cell = detail?.[group].values[name], out = $(`value-${name}`);
    out.textContent = cell ? words(name, cell) : "";
    out.className = cell && cell.status !== "ok" ? "none" : "";
  }
}

function showLegend(body, rows, counts) {
  const info = layerInfo(state.layer), line = (key, label, n) =>
    el("tr", {}, el("td", {}, key, label), el("td", { textContent: n.toLocaleString("en-US") }));
  const table = el("table", {}, el("caption", { textContent: info.label }),
    el("tr", { className: "head" }, el("td"), el("th", { textContent: "squares", scope: "col" })));
  const swatch = (color) => { const k = el("span", { className: "key" }); k.style.background = `color-mix(in srgb, ${color} 80%, #f2f3f0)`; return k; };
  if (!counts.missing || counts.missing < body.features.length) {
    if (info.group === "detections") table.append(line(swatch(NONE), "none seen", counts.none));
    rows.forEach((row, i) => table.append(line(swatch(row.color), row.label, counts.rows[i])));
  }
  if (counts.missing) table.append(line(el("span", { className: "key missing" }), "no data", counts.missing));
  if (counts.fires) table.append(line(el("span", { className: "key fire" }), "fire seen", counts.fires));
  $("legend").replaceChildren(table);
}

function showTop(body) {
  const { rank = true, low } = SCALES[state.layer];
  const said = new Set(); // one line per value: neighbours often share a 3 km forecast point
  const best = !rank ? [] : body.features.filter((f) => f.properties.value !== null && !f.properties.none)
    .sort((a, b) => (low ? 1 : -1) * (a.properties.value - b.properties.value))
    .filter((f) => { const w = words(state.layer, f.properties); return !said.has(w) && said.add(w); }).slice(0, 5);
  $("top").hidden = !best.length;
  $("top-title").textContent = `${low ? "Lowest" : "Highest"} in the county`;
  $("top-list").replaceChildren(...best.map((f) => {
    const [lon, lat] = middle(f);
    const button = el("button", { type: "button" }, el("span", { textContent: `${lat.toFixed(3)}, ${lon.toFixed(3)}` }),
      el("span", { textContent: words(state.layer, f.properties) }));
    button.addEventListener("click", () => {
      go({ cell: f.id });
      map.flyTo({ center: [lon, lat], zoom: Math.max(map.getZoom(), 10.5) });
    });
    return el("li", {}, button);
  }));
}

function showMessage(body) {
  const box = $("message");
  box.hidden = body.provenance.status === "ok";
  if (box.hidden) return;
  const group = layerInfo(state.layer).group, days = catalog.days[group] ?? [];
  const away = (day) => Math.abs(Date.parse(day) - Date.parse(state.date));
  const nearest = days.length ? days.reduce((a, b) => (away(b) < away(a) ? b : a)) : null;
  box.replaceChildren(`No ${group === "weather" ? "weather forecast" : "complete satellite data"} for ${longDay(state.date)}.`);
  if (nearest) {
    const jump = el("button", { type: "button", textContent: `Go to ${longDay(nearest)}` });
    jump.addEventListener("click", () => go({ date: nearest }));
    box.append(jump);
  }
}

// ---------------------------------------------------------------- map

const middle = (f) => {
  const ring = f.geometry.coordinates[0];
  return [0, 1].map((i) => (Math.min(...ring.map((p) => p[i])) + Math.max(...ring.map((p) => p[i]))) / 2);
};
const collection = (features) => ({ type: "FeatureCollection", features });

async function buildMap() {
  // Without the internet the squares must still work, so a missing basemap becomes a plain background.
  const blank = { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#eceff0" } }] };
  const style = await fetch(BASEMAP, { signal: AbortSignal.timeout(6000) }).then((r) => (r.ok ? r.json() : blank)).catch(() => blank);
  map = new maplibre.Map({ container: "map", style, bounds: MAINLAND, fitBoundsOptions: { padding: 12 },
    maxBounds: [[-121.5, 31.6], [-115.2, 36.2]], attributionControl: { compact: innerWidth <= 720 }, dragRotate: false, pitchWithRotate: false });
  map.touchZoomRotate.disableRotation();
  map.addControl(new maplibre.NavigationControl({ showCompass: false }), "top-right");
  map.addControl(new maplibre.ScaleControl({ unit: "imperial" }), "bottom-right");
  await new Promise((done) => map.once("style.load", done));

  const size = 8, pixels = new Uint8Array(size * size * 4);
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const dark = (x + y) % size < 2;
    pixels.set(dark ? [120, 120, 120, 255] : [255, 255, 255, 170], (y * size + x) * 4);
  }
  map.addImage("hatch", { width: size, height: size, data: pixels });

  const under = map.getStyle().layers.find((l) => l.type === "symbol")?.id; // squares go below place names
  for (const id of ["cells", "fires", "picked"]) map.addSource(id, { type: "geojson", data: collection([]) });
  map.addLayer({ id: "cells", type: "fill", source: "cells", filter: ["!=", ["get", "status"], "missing"],
    paint: { "fill-color": ["get", "color"], "fill-opacity": ["case", ["get", "none"], 0.45, 0.8], "fill-antialias": false } }, under);
  map.addLayer({ id: "missing", type: "fill", source: "cells", filter: ["==", ["get", "status"], "missing"],
    paint: { "fill-pattern": "hatch", "fill-opacity": 0.7 } }, under);
  map.addLayer({ id: "fires", type: "line", source: "fires", paint: { "line-color": "#111", "line-width":
    ["interpolate", ["linear"], ["zoom"], 7, 0.2, 8.5, 1, 12, 2.5] } }, under);
  map.addLayer({ id: "picked-halo", type: "line", source: "picked", paint: { "line-color": "#fff", "line-width": 7 } });
  map.addLayer({ id: "picked", type: "line", source: "picked", paint: { "line-color": "#1a5fb4", "line-width": 3.5 } });

}

function listen() {
  const over = (e) => map.queryRenderedFeatures(e.point, { layers: state.mode === "hours" ? ["hours"] : ["cells", "missing"] })[0];
  map.on("click", (e) => {
    const f = state.mode !== "spread" && over(e);
    if (f) choose(f.properties.cell_id);
  });
  map.on("mousemove", (e) => {
    const f = state.mode !== "spread" && over(e), tip = $("tip");
    map.getCanvas().style.cursor = f ? "pointer" : state.mode === "spread" ? "crosshair" : "";
    tip.hidden = !f;
    if (!f) return;
    // map tiles drop nulls, so the status decides the words
    tip.textContent = state.mode === "hours" ? hours.hover(f) : words(state.layer, f.properties);
    const { clientX: x, clientY: y } = e.originalEvent;
    tip.style.left = `${Math.min(x + 14, innerWidth - tip.offsetWidth - 4)}px`;
    tip.style.top = `${Math.min(y + 14, innerHeight - tip.offsetHeight - 4)}px`;
  });
  map.on("mouseout", () => { $("tip").hidden = true; });
}

function draw(body, fires) {
  const rows = classes(state.layer), counts = { rows: rows.map(() => 0), missing: 0, none: 0, fires: 0 };
  for (const { properties: p } of body.features) {
    p.none = p.status === "not_applicable" || (state.layer === "n_detections" && p.value === 0);
    p.color = NONE;
    if (p.status === "missing") counts.missing++;
    else if (p.none) counts.none++;
    else {
      const i = rows.findIndex((row) => row.has(p.value));
      p.color = rows[i].color;
      counts.rows[i]++;
    }
  }
  const burning = $("outline").checked ? fires.features.filter((f) => f.properties.value > 0) : [];
  counts.fires = burning.length;
  map.getSource("cells").setData(body);
  map.getSource("fires").setData(collection(burning));
  map.getSource("picked").setData(collection(body.features.filter((f) => f.id === state.cell)));
  showLegend(body, rows, counts);
}

// ---------------------------------------------------------------- one way to change anything

function remember() {
  const { mode, layer, date, cell, hour, show } = state;
  history.replaceState(null, "", `#${new URLSearchParams({ mode, ...(mode === "hours" ? { ...(hour && { hour }), ...(show && { show }) } : { date, layer }), ...(cell && { cell }) })}`);
}

async function go(change = {}) {
  Object.assign(state, change);
  const mine = ++turn, { layer, date, cell } = state;
  remember();
  if (state.mode !== "data") return;
  $("date").value = date;
  $("prev").disabled = date <= $("date").min;
  $("next").disabled = date >= $("date").max;
  try {
    const [body, fires, detail] = await Promise.all([
      get(`cells?layer=${layer}&date=${date}`), get(`cells?layer=n_detections&date=${date}`),
      cell && get(`cells/${cell}?date=${date}`)]);
    if (mine !== turn) return; // a newer click has overtaken this answer
    if (shown !== `${layer} ${date}`) $("tip").hidden = true;
    shown = `${layer} ${date}`;
    draw(body, fires);
    showCell(detail);
    showTop(body);
    showMessage(body);
    $("notes").hidden = !body.warnings.length;
    $("notes-list").replaceChildren(...body.warnings.map((w) => el("li", { textContent: w })));
    for (const group of Object.keys(GROUPS)) {
      const known = detail?.[group].provenance ?? (group === "detections" ? fires.provenance
        : group === layerInfo(layer).group ? body.provenance : null);
      const from = known ?? (await get(`cells?layer=${catalog.layers.find((l) => l.group === group).name}&date=${date}`)).provenance;
      if (mine !== turn) return;
      $(`source-${group}`).textContent = sourceLine(group, from);
    }
  } catch (error) {
    if (mine === turn) fail(error);
  }
}

/** Draw the squares where fire was seen on a Los Angeles day; none for null. */
let firesShown;
async function showFires(day) {
  if (firesShown === day) return;
  firesShown = day;
  const body = day ? await get(`cells?layer=n_detections&date=${day}`) : collection([]);
  if (firesShown !== day || state.mode !== "hours") return;
  const burning = body.features.filter((f) => f.properties.value > 0);
  document.body.dataset.fires = body.provenance?.status === "missing" ? "no data" : burning.length;
  map.getSource("fires").setData(collection(burning));
}

function choose(id) {
  if (state.mode === "data") return go({ cell: id });
  state.cell = id;
  remember();
  return hours.pick(id && place(id)).catch(fail);
}
const place = (id) => { const [lon, lat] = centres.get(id); return { id, lon, lat }; };

let spread, hours, centres, scorecardPanel, wuiPanel;
const ALL_MODES = ["hours", "data", "spread", "scorecard", "wui"];

async function paintCustomOverlay(valuesByCell, colorFn, observedSet = new Set(), legendStops = null, caption = "") {
  const base = await get(`cells?layer=elev_mean_m&date=${state.date}`);
  const features = base.features.map((f) => {
    const val = valuesByCell[String(f.id)];
    const color = colorFn(val);
    return { ...f, properties: { cell_id: f.id, color, has: val != null, fire: observedSet.has(f.id) } };
  });
  map.getSource("cells").setData(collection(features));
  map.setPaintProperty("cells", "fill-color", ["get", "color"]);
  map.setPaintProperty("cells", "fill-opacity", 0.78);
  map.setLayoutProperty("cells", "visibility", "visible");
  map.setLayoutProperty("missing", "visibility", "none");
  map.setLayoutProperty("fires", "visibility", observedSet.size ? "visible" : "none");
  if (observedSet.size) {
    map.getSource("fires").setData(collection(features.filter((f) => f.properties.fire)));
  }
  if (legendStops) {
    const table = el("table", {}, el("caption", { textContent: caption }));
    legendStops.forEach(([, col, lbl]) => {
      const k = el("span", { className: "key" }); k.style.background = col;
      table.append(el("tr", {}, el("td", {}, k, lbl)));
    });
    $("legend").replaceChildren(table);
  }
}

async function setMode(mode) {
  if (state.mode === "spread" && mode !== "spread") map.fitBounds(MAINLAND, { padding: 12, duration: 0 }); // the simulator zooms in
  state.mode = mode;
  $("message").hidden = true;
  for (const m of ALL_MODES) {
    $(`mode-${m}`).setAttribute("aria-pressed", m === mode);
    $(`${m}-panel`).hidden = m !== mode;
  }
  for (const [id, modes] of Object.entries({ cells: ["data", "scorecard", "wui"], missing: ["data"], fires: ["hours", "data", "scorecard"], picked: ["hours", "data"], "picked-halo": ["hours", "data"] }))
    map.setLayoutProperty(id, "visibility", modes.includes(mode) ? "visible" : "none");
  firesShown = undefined;
  spread.show(mode === "spread");
  if (mode === "hours") centres ??= new Map((await get(`cells?layer=elev_mean_m&date=${state.date}`)).features.map((f) => [f.id, middle(f)]));
  if (state.mode !== mode) return; // another button was pressed meanwhile
  if (!centres?.has(state.cell) && mode === "hours") state.cell = null;
  await hours.show(mode === "hours", mode === "hours" && state.cell ? place(state.cell) : null).catch(fail);
  if (mode === "scorecard") {
    $("legend").replaceChildren();
    await scorecardPanel.show().catch(fail);
    return;
  }
  if (mode === "wui") {
    $("legend").replaceChildren();
    await wuiPanel.show().catch(fail);
    return;
  }
  if (state.mode === mode) await go();
}

function fail(error) {
  const retry = el("button", { type: "button", textContent: "Try again" });
  retry.addEventListener("click", () => (spread ? setMode(state.mode) : location.reload()));
  $("message").replaceChildren(`Could not load. ${error.message}.`, retry);
  $("message").hidden = false;
}

async function main() {
  $("message").textContent = "Loading the map.";
  $("message").hidden = false;
  catalog = await get("layers");
  const weather = catalog.days.weather, all = [...weather, ...catalog.days.detections].sort();
  if (!layerInfo(state.layer)) state.layer = "gust_max_ms";
  if (!/^\d{4}-\d\d-\d\d$/.test(state.date ?? "")) state.date = weather.at(-1) ?? all.at(-1);
  Object.assign($("date"), { min: all[0], max: all.at(-1) });
  if (state.date < all[0] || state.date > all.at(-1)) state.date = all.at(-1);
  $("date").value = state.date;
  buildLayerList();
  // Ask for the data now, so it is ready when the map is; go() reports any error.
  for (const name of state.mode === "hours" ? ["elev_mean_m"] : [state.layer, "n_detections"]) get(`cells?layer=${name}&date=${state.date}`).catch(() => {});
  await buildMap();
  $("prev").addEventListener("click", () => go({ date: addDays(state.date, -1) }));
  $("next").addEventListener("click", () => go({ date: addDays(state.date, 1) }));
  $("date").addEventListener("change", (e) => {
    const { value, validity } = e.target;
    if (value && validity.valid) go({ date: value }); else e.target.value = state.date;
  });
  $("outline").addEventListener("change", () => go());
  $("clear").addEventListener("click", () => go({ cell: null }));
  $("hour-clear").addEventListener("click", () => choose(null));
  spread = setupSpread(map, fail);
  hours = setupHours(map, { get, scales: HOUR_SCALES, start: { hour: state.hour, variable: state.show }, onFires: showFires,
    onHour: (hour, show) => { Object.assign(state, { hour, show }); remember(); } });
  scorecardPanel = createScorecardPanel({
    onPaintOverlay: (data, colorFn, stops) => paintCustomOverlay(data.values, colorFn, new Set(data.observed_cells || []), stops, `OOF Prob (${data.date})`),
  });
  wuiPanel = createWuiPanel({
    onPaintWui: (data, palette) => {
      const stops = Object.entries(palette).filter(([k]) => k !== "missing").map(([k, col]) => [k, col, k.replace("_", " ")]);
      paintCustomOverlay(data.values, (v) => palette[v] || palette.missing, new Set(), stops, "WUI Class (30 m)");
    },
  });
  listen();
  for (const m of ALL_MODES) $(`mode-${m}`).addEventListener("click", () => setMode(m));
  await setMode(state.mode);
}

main().catch(fail);
