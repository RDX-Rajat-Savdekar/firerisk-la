// The "Hour by hour" side of the page: one colour per 3 km forecast point and hour, a play bar, and two charts.
import { $, RAMP, bands, el, svg } from "./common.js";

const LA = { timeZone: "America/Los_Angeles" };
const UNITS = { index: "", degC: "°C", "%": "%" };
const SECTORS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const SPEEDS = [{ to: 5, label: "under 5" }, { to: 10, label: "5 to 10" }, { to: 15, label: "10 to 15" }, { to: Infinity, label: "15 m/s or more" }]
  .map((s, i) => ({ ...s, color: RAMP[i + 1] }));
const STEP_MS = 220;

const clock = (iso) => new Date(iso).toLocaleString("en-US", { ...LA, weekday: "short", month: "short", day: "numeric", hour: "numeric" });
export const localDay = (iso) => new Date(iso).toLocaleDateString("en-CA", LA);

/** `scales` gives the class limits; `onFires(day)` draws the fires of a Los Angeles day; `onHour` keeps the address up to date. */
export function setupHours(map, { get, scales, start, onFires, onHour }) {
  let on = false, variables = null, body = null, hour = 0, timer = null, cell = null, series = null, turn = 0;

  const under = "fires"; // the outlines of real fires stay on top of the colours
  map.addSource("hours", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  map.addLayer({ id: "hours", type: "fill", source: "hours", paint: { "fill-opacity": 0.8, "fill-antialias": false } }, under);
  map.addLayer({ id: "hours-missing", type: "fill", source: "hours", filter: false,
    paint: { "fill-pattern": "hatch", "fill-opacity": 0.7 } }, under);

  const unit = () => UNITS[body.unit] ?? ` ${body.unit}`;
  const words = (v) => (v === null ? "no data" : `${v.toLocaleString("en-US", { maximumFractionDigits: body.name === "ffwi" ? 0 : 1 })}${unit()}`);
  const classes = () => bands(scales[body.name], unit());

  // ---------------------------------------------------------------- map

  function paint() {
    const rows = classes(), values = body.values[hour];
    const colors = values.map((v) => (v === null ? "rgba(0,0,0,0)" : rows.find((r) => r.has(v)).color));
    map.setPaintProperty("hours", "fill-color", ["to-color", ["at", ["get", "point"], ["literal", colors]]]);
    map.setFilter("hours-missing", ["in", ["get", "point"], ["literal", values.flatMap((v, i) => (v === null ? [i] : []))]]);
    const counts = rows.map((r) => 0);
    let missing = 0;
    for (const p of body.point) values[p] === null ? missing++ : counts[rows.findIndex((r) => r.has(values[p]))]++;
    const line = (key, label, n) => el("tr", {}, el("td", {}, key, label), el("td", { textContent: n.toLocaleString("en-US") }));
    const swatch = (color) => { const k = el("span", { className: "key" }); k.style.background = `color-mix(in srgb, ${color} 80%, #f2f3f0)`; return k; };
    $("legend").replaceChildren(el("table", {}, el("caption", { textContent: body.label }),
      el("tr", { className: "head" }, el("td"), el("th", { textContent: "squares", scope: "col" })),
      ...rows.map((r, i) => line(swatch(r.color), r.label, counts[i])),
      ...(missing ? [line(el("span", { className: "key missing" }), "no data", missing)] : []),
      ...($("hour-outline").checked ? [line(el("span", { className: "key fire" }), "fire seen that day", document.body.dataset.fires ?? 0)] : [])));
  }

  function showHour(next) {
    hour = next;
    const iso = body.times_utc[hour], issued = body.issued_utc[hour];
    $("time").value = hour;
    $("time").setAttribute("aria-valuetext", clock(iso));
    $("time-label").textContent = clock(iso);
    $("time-source").textContent = issued ? `forecast made ${clock(issued)}` : "no forecast for this hour";
    paint();
    marker();
    readCell();
    onHour(iso, body.name);
    onFires($("hour-outline").checked ? localDay(iso) : null).then(() => { if (on && body) paint(); });
  }

  // ---------------------------------------------------------------- play bar

  function stop() {
    clearInterval(timer);
    timer = null;
    $("play").textContent = "Play";
  }

  function play() {
    if (timer) return stop();
    if (hour === body.times_utc.length - 1) showHour(0);
    $("play").textContent = "Pause";
    timer = setInterval(() => (hour < body.times_utc.length - 1 ? showHour(hour + 1) : stop()), STEP_MS);
  }

  // ---------------------------------------------------------------- charts for one square

  const W = 306, H = 132, LEFT = 30, RIGHT = 6, TOP = 8, BOTTOM = 20;
  const x = (i) => LEFT + (i / (body.times_utc.length - 1)) * (W - LEFT - RIGHT);
  let y = () => 0;

  function marker() {
    const line = document.getElementById("trend-now");
    if (!line || !series) return;
    line.setAttribute("x1", x(hour));
    line.setAttribute("x2", x(hour));
  }

  function trend() {
    const values = series[body.name], known = values.filter((v) => v !== null);
    if (!known.length) return $("trend").replaceChildren(el("p", { textContent: "No forecast for this square." }));
    const nice = [1, 2, 5, 10, 20, 25, 50].find((s) => Math.max(...known) / s <= 4) ?? 100;
    const low = Math.min(0, Math.floor(Math.min(...known) / nice) * nice), top = Math.max(low + nice, Math.ceil(Math.max(...known) / nice) * nice);
    y = (v) => H - BOTTOM - ((v - low) / (top - low)) * (H - TOP - BOTTOM);
    const chart = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${body.label} hour by hour, from ${words(Math.min(...known))} to ${words(Math.max(...known))}` });
    for (let v = low; v <= top; v += nice) {
      chart.append(svg("line", { x1: LEFT, x2: W - RIGHT, y1: y(v), y2: y(v), class: "grid" }),
        svg("text", { x: LEFT - 5, y: y(v) + 4, "text-anchor": "end" }, String(v)));
    }
    body.times_utc.forEach((iso, i) => {
      if (i && localDay(iso) === localDay(body.times_utc[i - 1])) return;
      if (i) chart.append(svg("line", { x1: x(i), x2: x(i), y1: TOP, y2: H - BOTTOM, class: "grid" }));
      chart.append(svg("text", { x: x(i) + 2, y: H - 5 }, new Date(iso).toLocaleDateString("en-US", { ...LA, month: "short", day: "numeric" })));
    });
    let path = "";
    values.forEach((v, i) => { if (v !== null) path += `${path && values[i - 1] !== null ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`; }); // a gap stays a gap
    chart.append(svg("path", { d: path, class: "trend" }), svg("line", { id: "trend-now", y1: TOP, y2: H - BOTTOM, class: "now" }));
    const at = (e) => {
      const box = chart.getBoundingClientRect(), px = ((e.clientX - box.left) / box.width) * W;
      return Math.max(0, Math.min(values.length - 1, Math.round(((px - LEFT) / (W - LEFT - RIGHT)) * (values.length - 1))));
    };
    chart.addEventListener("mousemove", (e) => {
      const i = at(e), tip = $("tip");
      tip.hidden = false;
      tip.textContent = `${clock(body.times_utc[i])}: ${words(values[i])}`;
      tip.style.left = `${Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 4)}px`;
      tip.style.top = `${e.clientY - 34}px`;
    });
    chart.addEventListener("mouseleave", () => { $("tip").hidden = true; });
    chart.addEventListener("click", (e) => { stop(); showHour(at(e)); });
    $("trend").replaceChildren(chart);
    marker();
  }

  function rose() {
    const counts = SECTORS.map(() => SPEEDS.map(() => 0));
    let total = 0;
    series.wind_from_deg.forEach((from, i) => {
      const speed = series.wind_ms[i];
      if (from === null || speed === null) return;
      counts[Math.round(from / 45) % 8][SPEEDS.findIndex((s) => speed < s.to)]++;
      total++;
    });
    if (!total) return $("rose").replaceChildren();
    const hours = counts.map((c) => c.reduce((a, b) => a + b)), most = Math.max(...hours), R = 52, size = 150, mid = size / 2;
    const point = (deg, r) => `${(mid + r * Math.sin((deg * Math.PI) / 180)).toFixed(1)} ${(mid - r * Math.cos((deg * Math.PI) / 180)).toFixed(1)}`;
    const wedge = (deg, a, b) => `M${point(deg - 18, a)}L${point(deg - 18, b)}A${b} ${b} 0 0 1 ${point(deg + 18, b)}L${point(deg + 18, a)}A${a} ${a} 0 0 0 ${point(deg - 18, a)}Z`;
    const main = hours.indexOf(most);
    const chart = svg("svg", { viewBox: `0 0 ${size} ${size}`, role: "img", "aria-label": `Wind mostly from ${SECTORS[main]}, ${most} of ${total} hours` });
    chart.append(svg("circle", { cx: mid, cy: mid, r: R, class: "ring" }), svg("circle", { cx: mid, cy: mid, r: R / 2, class: "ring" }));
    counts.forEach((bySpeed, s) => {
      let r = 0;
      bySpeed.forEach((n, k) => {
        if (n) chart.append(svg("path", { d: wedge(s * 45, r, r + (n / most) * R), fill: SPEEDS[k].color, class: "wedge" }, svg("title", {}, `From ${SECTORS[s]}, ${SPEEDS[k].label}: ${n} hours`)));
        r += (n / most) * R;
      });
      const [tx, ty] = point(s * 45, R + 12).split(" ");
      chart.append(svg("text", { x: tx, y: Number(ty) + 4, "text-anchor": "middle" }, SECTORS[s]));
    });
    const key = SPEEDS.map((s) => { const k = el("span", { className: "key" }); k.style.background = s.color; return el("li", {}, k, s.label); });
    $("rose").replaceChildren(chart, el("div", {}, el("p", { textContent: `Mostly from ${SECTORS[main]}: ${most} of ${total} hours.` }), el("ul", {}, ...key)));
  }

  function readCell() {
    $("hour-place").textContent = !cell ? "Click a square on the map to see its hours."
      : series ? `${words(series[body.name][hour])} at ${cell.lat.toFixed(3)}, ${cell.lon.toFixed(3)}` : "Loading this square.";
    $("hour-clear").hidden = !cell;
    $("charts").hidden = !series;
  }

  async function pick(next) {
    const mine = ++turn;
    cell = next;
    series = null;
    const feature = next && map.getSource("hours") && features?.get(next.id);
    map.getSource("picked").setData({ type: "FeatureCollection", features: feature ? [feature] : [] });
    if (!body) return;
    readCell();
    if (!next) return;
    const answer = await get(`hourly/cells/${next.id}`);
    if (mine !== turn || !on) return;
    series = answer;
    readCell();
    $("trend-title").textContent = `${body.label}, hour by hour`;
    trend();
    rose();
  }

  // ---------------------------------------------------------------- loading

  let features = null;
  async function load(name) {
    const next = await get(`hourly?variable=${name}`);
    if (!features) {
      const grid = await get(`cells?layer=elev_mean_m&date=${localDay(next.times_utc[0])}`); // only for the outlines of the squares
      const point = new Map(next.cells.map((id, i) => [id, next.point[i]]));
      features = new Map(grid.features.map((f) => [f.id, { type: "Feature", id: f.id, geometry: f.geometry, properties: { cell_id: f.id, point: point.get(f.id) } }]));
      map.getSource("hours").setData({ type: "FeatureCollection", features: [...features.values()] });
    }
    if (!body) {
      $("time").max = next.times_utc.length - 1;
      const asked = next.times_utc.findIndex((t) => Date.parse(t) === Date.parse(start.hour ?? ""));
      hour = asked < 0 ? 0 : asked;
    }
    body = next;
    $("hour-variable").value = name;
    $("hour-meaning").textContent = `${next.meaning[0].toUpperCase()}${next.meaning.slice(1)}. ${next.source}.`;
    showHour(hour);
  }

  $("play").addEventListener("click", play);
  $("time").addEventListener("input", (e) => { stop(); showHour(Number(e.target.value)); });
  $("hour-outline").addEventListener("change", () => showHour(hour));
  $("hour-variable").addEventListener("change", async (e) => { await load(e.target.value); if (cell) await pick(cell); });

  return {
    pick,
    hover: (feature) => words(body.values[hour][feature.properties.point]),
    async show(now, chosen) {
      on = now;
      stop();
      $("timebar").hidden = !now;
      for (const id of ["hours", "hours-missing"]) map.setLayoutProperty(id, "visibility", now ? "visible" : "none");
      if (!now) return;
      if (!variables) {
        variables = await get("hourly/variables");
        $("hour-variable").replaceChildren(...variables.map((v) => el("option", { value: v.name, textContent: v.label })));
      }
      const first = variables.some((v) => v.name === start.variable) ? start.variable : "ffwi";
      await load(body?.name ?? first);
      await pick(chosen);
    },
  };
}
