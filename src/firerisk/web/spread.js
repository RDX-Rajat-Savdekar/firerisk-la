// The "Fire spread" side of the page: tests on past fires, and a fire started by a click.
import { $, RAMP, el } from "./common.js";
import { IS_PUBLIC, request } from "./source.js";

const COLORS = RAMP.slice(1);
const CHANCES = [0.1, 0.3, 0.5, 0.7, 0.9];
const LAYERS = ["spread-half", "spread-reached", "spread-chance", "spread-start", "spread-seen", "spread-spot"];
const EMPTY = { type: "FeatureCollection", features: [] };
const LA = { timeZone: "America/Los_Angeles" };

const time = (iso) => new Date(iso).toLocaleString("en-US", { ...LA, month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const percent = (x) => `${Math.round(100 * x)}%`;
const acres = (ha) => `${Number((ha * 2.471).toPrecision(2)).toLocaleString("en-US")} acres`;
const title = (window) => window[0].toUpperCase() + window.slice(1).replace(/-\d+$/, "");

async function ask(path, options) {
  const answer = await request(path, options);
  const body = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(typeof body.detail === "string" ? body.detail : `The server answered ${answer.status}`);
  return body;
}

export function setupSpread(map, fail) {
  let on = false, spot = null, info = null, simulated = null, turn = 0;

  const under = map.getStyle().layers.find((l) => l.type === "symbol")?.id;
  for (const id of ["spread", "spot"]) map.addSource(id, { type: "geojson", data: EMPTY });
  const kind = (k) => ["==", ["get", "kind"], k];
  map.addLayer({ id: "spread-half", type: "fill", source: "spread", filter: kind("half"),
    paint: { "fill-color": "#8d8a80", "fill-opacity": 0.55 } }, under);
  map.addLayer({ id: "spread-reached", type: "fill", source: "spread", filter: kind("reached"), paint: { "fill-antialias": false } }, under);
  map.addLayer({ id: "spread-chance", type: "fill", source: "spread", filter: kind("chance"),
    layout: { "fill-sort-key": ["get", "chance"] }, // each class covers the wider one below it
    paint: { "fill-color": ["step", ["get", "chance"], COLORS[0], ...CHANCES.slice(1).flatMap((c, i) => [c - 0.01, COLORS[i + 1]])], "fill-antialias": false } }, under);
  map.addLayer({ id: "spread-start", type: "fill", source: "spread", filter: kind("start"),
    paint: { "fill-color": "#55524e", "fill-opacity": 0.85 } }, under);
  map.addLayer({ id: "spread-seen", type: "line", source: "spread", filter: kind("seen"),
    paint: { "line-color": "#1a5fb4", "line-width": 2.5 } }, under);
  map.addLayer({ id: "spread-spot", type: "circle", source: "spot",
    paint: { "circle-radius": 6, "circle-color": "#fff", "circle-stroke-color": "#111", "circle-stroke-width": 3 } });

  function legend() {
    const row = (key, label) => el("tr", {}, el("td", {}, key, label), el("td"));
    const swatch = (color) => { const k = el("span", { className: "key" }); k.style.background = color; return k; };
    $("legend").replaceChildren(el("table", {}, el("caption", { textContent: "Chance it burns, from the model" }),
      ...CHANCES.map((c, i) => row(swatch(COLORS[i]), i === 4 ? "90% or more" : `${percent(c)} to ${percent(CHANCES[i + 1])}`)),
      row(swatch("#6f6c68"), "burning at the start"), row(el("span", { className: "key seen" }), "seen burned by the end")));
  }

  // Early hours are dark, late hours light: the colour says when, so one still picture tells the whole story.
  const hourColor = (hour) => {
    const at = (1 - (hour - 1) / Math.max(1, simulated.hours - 1)) * (COLORS.length - 1), i = Math.min(COLORS.length - 2, Math.floor(at));
    const mix = (k) => Math.round(parseInt(COLORS[i].slice(k, k + 2), 16) * (1 - at + i) + parseInt(COLORS[i + 1].slice(k, k + 2), 16) * (at - i));
    return `rgb(${mix(1)}, ${mix(3)}, ${mix(5)})`;
  };

  function hourLegend() {
    const hours = Array.from({ length: simulated.hours }, (_, i) => i + 1);
    map.setPaintProperty("spread-reached", "fill-color", ["match", ["get", "hour"], ...hours.flatMap((h) => [h, hourColor(h)]), "#000"]);
    const swatch = (color) => { const k = el("span", { className: "key" }); k.style.background = color; return k; };
    const step = Math.ceil(simulated.hours / 6), row = (key, label) => el("tr", {}, el("td", {}, key, label), el("td"));
    const at = (h) => new Date(Date.parse(simulated.start) + h * 36e5).toLocaleTimeString("en-US", { ...LA, hour: "numeric", minute: "2-digit" });
    $("legend").replaceChildren(el("table", {}, el("caption", { textContent: "Nearly all runs agree, reached by" }),
      ...hours.filter((h) => h % step === 0).map((h) => row(swatch(hourColor(h)), at(h))),
      row(swatch("#bab8b2"), "at least half agree")));
  }

  function press(window) {
    for (const b of document.querySelectorAll("#tests button")) b.setAttribute("aria-pressed", b.dataset.window === window);
  }

  async function showTest(test) {
    const mine = ++turn;
    try {
      const shapes = await ask(`spread/tests/${test.window}`);
      if (mine !== turn || !on) return;
      $("message").hidden = true;
      $("result").hidden = true;
      place(null);
      map.getSource("spread").setData(shapes);
      press(test.window);
      legend();
      $("test-note").hidden = false;
      $("test-note").textContent = `${title(test.window)}, ${time(test.start_utc)} to ${time(test.end_utc)}. Satellites saw `
        + `${acres(test.seen_new_ha)} of new ground. The model burned ${acres(test.model_new_ha)}: it found `
        + `${percent(test.model_found)} of what was seen, and ${percent(test.model_right ?? 0)} of what it burned was right.`;
      const all = shapes.features.flatMap((f) => f.geometry.coordinates.flat(f.geometry.type === "Polygon" ? 1 : 2));
      const [x, y] = [0, 1].map((i) => all.map((p) => p[i]).sort((a, b) => a - b));
      map.fitBounds([[x[0], y[0]], [x.at(-1), y.at(-1)]], { padding: 50, duration: 600 });
    } catch (error) { if (mine === turn) fail(error); }
  }

  function place(at) {
    spot = at;
    $("run").disabled = !at;
    $("spot").textContent = at ? `Starts at ${at.lat.toFixed(4)}, ${at.lng.toFixed(4)}.` : "Click the map where it starts.";
    map.getSource("spot").setData(at ? { type: "Point", coordinates: [at.lng, at.lat] } : EMPTY);
  }

  function showHour() {
    const hour = Number($("hour").value);
    map.getSource("spread").setData({ ...EMPTY, features: simulated.features.filter(({ properties: p }) =>
      (p.kind === "half" ? p.hour === hour : p.hour <= hour)) });
    const at = new Date(Date.parse(simulated.start) + hour * 36e5).toISOString();
    $("hour-label").textContent = `After ${hour} ${hour === 1 ? "hour" : "hours"} (${time(at)}): ${acres(simulated.area_ha.nearly_all[hour - 1])} where nearly all runs agree, ${acres(simulated.area_ha.half[hour - 1])} where at least half do`;
  }

  async function simulate() {
    const mine = ++turn, button = $("run"), words = button.textContent;
    button.disabled = true;
    button.textContent = "Simulating";
    try {
      const body = await ask("spread", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lon: spot.lng, lat: spot.lat, start: $("fire-start").value, hours: Number($("fire-hours").value) }) });
      if (mine !== turn || !on) return;
      simulated = body;
      $("message").hidden = true;
      press(null);
      $("test-note").hidden = true;
      hourLegend();
      $("hour").max = body.hours;
      $("hour").value = body.hours;
      $("result").hidden = false;
      limits(body.warnings);
      showHour();
    } catch (error) {
      if (mine === turn) { $("message").replaceChildren(`${error.message}.`); $("message").hidden = false; }
    } finally {
      button.textContent = words;
      button.disabled = !spot;
    }
  }

  const limits = (lines) => $("spread-limits").replaceChildren(...lines.map((l) => el("li", { textContent: l })));

  async function load() {
    info = await ask("spread/tests");
    limits(info.limits);
    $("tests").tBodies[0].replaceChildren(...info.tests.map((t) => {
      const pick = el("button", { type: "button", textContent: `${title(t.window)}, ${time(t.start_utc)}, ${Math.round(t.hours)} h` });
      pick.dataset.window = t.window;
      pick.addEventListener("click", () => showTest(t));
      return el("tr", {}, el("td", {}, pick), el("td", { textContent: percent(t.model_overlap) }), el("td", { textContent: percent(t.ring_overlap) }));
    }));
    const days = new Map();
    for (let t = Date.parse(info.first_start); t < Date.parse(info.last_hour); t += 36e5) {
      const at = new Date(t), day = at.toLocaleDateString("en-US", { ...LA, weekday: "short", month: "short", day: "numeric" });
      if (!days.has(day)) days.set(day, el("optgroup", { label: day }));
      days.get(day).append(el("option", { value: at.toISOString(), textContent: time(at.toISOString()) }));
    }
    $("fire-start").replaceChildren(...days.values());
    $("fire-start").selectedIndex = 11; // 11 AM on the first day, near the real Palisades start
  }

  map.on("click", (e) => { if (on && !IS_PUBLIC) place(e.lngLat); });
  $("simulator").hidden = IS_PUBLIC; // it needs the Python model
  $("run").addEventListener("click", simulate);
  $("hour").addEventListener("input", showHour);

  return {
    async show(now) {
      on = now;
      turn++;
      for (const id of LAYERS) map.setLayoutProperty(id, "visibility", now ? "visible" : "none");
      if (!now) return;
      $("tip").hidden = true;
      simulated && !$("result").hidden ? hourLegend() : legend();
      try {
        if (!info) { await load(); if (on) await showTest(info.tests[0]); }
      } catch (error) { fail(error); }
    },
  };
}
