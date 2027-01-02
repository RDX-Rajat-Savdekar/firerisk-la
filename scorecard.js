// Model & Scorecard panel: leaderboard, reliability diagram, PR curve, feature importances & OOF map overlay.
import { el, get } from "./common.js";

const MODEL_LABELS = {
  climatology: "Climatology",
  persistence: "Persistence (D-2)",
  fosberg_fwi: "Fosberg, refitted",
  logreg: "Logistic Reg",
  hist_gbm: "HistGBM",
  lightgbm: "LightGBM",
  ensemble_cal: "Blend",
};

const PROB_STOPS = [
  [0.0, "#f7f5f0", "<0.1%"],
  [0.001, "#f2dfb5", "0.1–0.5%"],
  [0.005, "#eab66c", "0.5–2%"],
  [0.02, "#d8773c", "2–5%"],
  [0.05, "#a44020", "5–15%"],
  [0.15, "#5c1a0e", "≥15%"],
];

function probColor(p) {
  if (p == null || Number.isNaN(p)) return "#d8d8d4";
  for (let i = PROB_STOPS.length - 1; i >= 0; i--) {
    if (p >= PROB_STOPS[i][0]) return PROB_STOPS[i][1];
  }
  return PROB_STOPS[0][1];
}

function svgEl(tag, attrs = {}, ...kids) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
  n.append(...kids);
  return n;
}

function renderReliabilitySvg(bins, title) {
  const W = 290, H = 170, pad = { l: 34, r: 10, t: 12, b: 26 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const maxVal = 1.1 * Math.max(
    ...bins.map((b) => Math.max(b.mean_pred ?? 0, b.obs_rate ?? 0))
  );
  const sx = (v) => pad.l + (v / maxVal) * iw;
  const sy = (v) => pad.t + ih - (v / maxVal) * ih;
  const s = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": title });
  s.append(svgEl("line", { x1: sx(0), y1: sy(0), x2: sx(maxVal), y2: sy(maxVal), stroke: "#767676", "stroke-dasharray": "4 3" }));
  for (let t = 0; t <= 4; t++) {
    const v = (maxVal * t) / 4;
    s.append(svgEl("line", { x1: pad.l, y1: sy(v), x2: W - pad.r, y2: sy(v), stroke: "#2b2b2b" }));
    s.append(svgEl("text", { x: pad.l - 4, y: sy(v) + 3, "text-anchor": "end", "font-size": 9, fill: "#a3a3a3" }, `${(v * 100).toFixed(2)}%`));
    s.append(svgEl("text", { x: sx(v), y: H - 8, "text-anchor": "middle", "font-size": 9, fill: "#a3a3a3" }, `${(v * 100).toFixed(2)}%`));
  }
  const pts = bins.filter((b) => b.n > 0 && b.mean_pred != null && b.obs_rate != null);
  if (pts.length > 1) {
    const d = pts.map((b, i) => `${i ? "L" : "M"}${sx(b.mean_pred).toFixed(1)},${sy(b.obs_rate).toFixed(1)}`).join(" ");
    s.append(svgEl("path", { d, fill: "none", stroke: "#e09a6e", "stroke-width": 2 }));
  }
  pts.forEach((b) => {
    s.append(svgEl("circle", { cx: sx(b.mean_pred), cy: sy(b.obs_rate), r: 3.5, fill: "#e09a6e" }));
  });
  return s;
}

function renderSpreadReliabilitySvg(bins) {
  const W = 290, H = 170, pad = { l: 34, r: 10, t: 12, b: 26 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const sx = (v) => pad.l + v * iw;
  const sy = (v) => pad.t + ih - v * ih;
  const s = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Spread ensemble reliability" });
  s.append(svgEl("line", { x1: sx(0), y1: sy(0), x2: sx(1), y2: sy(1), stroke: "#767676", "stroke-dasharray": "4 3" }));
  [0, 0.25, 0.5, 0.75, 1].forEach((v) => {
    s.append(svgEl("line", { x1: pad.l, y1: sy(v), x2: W - pad.r, y2: sy(v), stroke: "#2b2b2b" }));
    s.append(svgEl("text", { x: pad.l - 4, y: sy(v) + 3, "text-anchor": "end", "font-size": 9, fill: "#a3a3a3" }, `${Math.round(v * 100)}%`));
    s.append(svgEl("text", { x: sx(v), y: H - 8, "text-anchor": "middle", "font-size": 9, fill: "#a3a3a3" }, `${Math.round(v * 100)}%`));
  });
  const pts = bins.filter((b) => b.n > 0 && b.mean_pred != null && b.obs_rate != null);
  if (pts.length > 1) {
    const d = pts.map((b, i) => `${i ? "L" : "M"}${sx(b.mean_pred).toFixed(1)},${sy(b.obs_rate).toFixed(1)}`).join(" ");
    s.append(svgEl("path", { d, fill: "none", stroke: "#d6d6d6", "stroke-width": 2 }));
  }
  pts.forEach((b) => {
    s.append(svgEl("circle", { cx: sx(b.mean_pred), cy: sy(b.obs_rate), r: 3.5, fill: "#e09a6e" }));
  });
  return s;
}

function renderFeatureBars(features) {
  const wrap = el("div", { className: "feat-bars" });
  if (!features?.length) return wrap;
  const max = Math.max(...features.map((f) => f.importance));
  features.slice(0, 10).forEach((f) => {
    const pct = max > 0 ? (f.importance / max) * 100 : 0;
    const bar = el("span", { className: "feat-bar" });
    bar.style.width = `${pct.toFixed(1)}%`;
    wrap.append(
      el("div", { className: "feat-row" },
        el("span", { className: "feat-name", textContent: f.feature }),
        el("span", { className: "feat-track" }, bar),
        el("span", { className: "feat-val", textContent: `${(f.importance * 100).toFixed(1)}%` })
      )
    );
  });
  return wrap;
}

export function createScorecardPanel({ onPaintOverlay }) {
  let scorecard = null;
  let spreadDiag = null;
  let predMeta = null;
  let ranking = null;

  async function ensureLoaded() {
    if (!scorecard) {
      try { scorecard = await get("/scorecard"); } catch { scorecard = null; }
    }
    if (!spreadDiag) {
      try { spreadDiag = await get("/scorecard/spread"); } catch { spreadDiag = null; }
    }
    if (!ranking) {
      try { ranking = await get("/scorecard/ranking"); } catch { ranking = null; }
    }
    if (!predMeta) {
      try { predMeta = await get("/predictions/models"); } catch { predMeta = null; }
    }
  }

  function render() {
    const host = document.getElementById("scorecard-content");
    if (!host) return;
    host.replaceChildren();

    if (spreadDiag) {
      const topBin = spreadDiag.reliability.aoi_5km.at(-1);
      host.append(
        el("h2", { textContent: `Physics spread reliability (${spreadDiag.n_windows} windows, ${spreadDiag.n_fires} fires)` }),
        el("p", { className: "source", textContent: `Ground within 5 km of the starting fire; ${(spreadDiag.summary.aoi_5km_base_rate * 100).toFixed(1)}% of it burned.` }),
        renderSpreadReliabilitySvg(spreadDiag.reliability.aoi_5km),
        el("p", { className: "source", textContent: `Where ${(topBin.mean_pred * 100).toFixed(1)}% of runs burned the ground, satellites saw fire on ${(topBin.obs_rate * 100).toFixed(0)}% of it. The share of runs is not a chance.` })
      );
    }

    if (!scorecard) {
      host.append(el("p", { className: "note-box", textContent: "ML scorecard is building or not trained yet. Run `python -m firerisk.train` after HRRR ingestion completes." }));
      return;
    }

    const targetSel = el("select", { id: "sc-target" },
      el("option", { value: "y_new_ignition", textContent: "Newly burning squares" }),
      el("option", { value: "y_active_fire", textContent: "Any active fire (SP)" })
    );
    const splitSel = el("select", { id: "sc-split" },
      el("option", { value: "temporal_cv", textContent: "Four blocks of dates" }),
      el("option", { value: "event_cv", textContent: "Leave one period out" })
    );
    const ablSel = el("select", { id: "sc-abl" },
      el("option", { value: "full", textContent: "Full (weather + fuel + WUI + D-2)" }),
      el("option", { value: "weather_fuel_wui", textContent: "Weather + Fuel + WUI only" })
    );

    const bodyHost = el("div", { id: "sc-body" });
    host.prepend(
      el("div", { className: "fields" },
        el("label", {}, "Target", targetSel),
        el("label", {}, "Split", splitSel)
      ),
      el("label", { className: "pick" }, "Features ", ablSel),
      bodyHost
    );

    const drawBody = () => {
      bodyHost.replaceChildren();
      const target = targetSel.value;
      const split = splitSel.value;
      const abl = ablSel.value;
      const exp = scorecard.experiments?.[target]?.[abl];
      if (!exp) {
        bodyHost.append(el("p", { textContent: "No results for this combination." }));
        return;
      }
      const models = exp[split]?.models || {};
      const ens = models.ensemble_cal || models.lightgbm;
      const leaky = scorecard.leaky_random_demo?.[target];

      if (ens) {
        bodyHost.append(
          el("div", { className: "kpi-grid" },
            el("div", { className: "kpi" }, el("span", { textContent: "PR-AUC (Ens)" }), el("strong", { textContent: ens.pr_auc.toFixed(3) })),
            el("div", { className: "kpi" }, el("span", { textContent: "BSS vs Clim" }), el("strong", { textContent: `${ens.bss >= 0 ? "+" : ""}${ens.bss.toFixed(3)}` })),
            el("div", { className: "kpi" }, el("span", { textContent: "Top 5% Catch" }), el("strong", { textContent: `${(ens.top_5pct_capture * 100).toFixed(0)}%` })),
            el("div", { className: "kpi" }, el("span", { textContent: "Area R (.05)" }), el("strong", { textContent: `${ens.area_ratio_p05.toFixed(1)}×` }))
          )
        );
      }

      const tbl = el("table", { className: "sc-table" },
        el("thead", {}, el("tr", {},
          el("th", { textContent: "Model" }),
          el("th", { textContent: "PR-AUC" }),
          el("th", { textContent: "BSS" }),
          el("th", { textContent: "Top5%" })
        ))
      );
      const tb = el("tbody");
      Object.entries(models).forEach(([k, v]) => {
        tb.append(el("tr", {},
          el("td", { textContent: MODEL_LABELS[k] || k }),
          el("td", { textContent: v.pr_auc.toFixed(3) }),
          el("td", { textContent: `${v.bss >= 0 ? "+" : ""}${v.bss.toFixed(3)}` }),
          el("td", { textContent: `${(v.top_5pct_capture * 100).toFixed(0)}%` })
        ));
      });
      if (leaky && abl === "full") {
        tb.append(el("tr", { className: "leaky-row" },
          el("td", { textContent: "⚠ Random Split" }),
          el("td", { textContent: leaky.pr_auc.toFixed(3) }),
          el("td", { textContent: `${leaky.bss >= 0 ? "+" : ""}${leaky.bss.toFixed(3)}` }),
          el("td", { textContent: `${(leaky.top_5pct_capture * 100).toFixed(0)}%` })
        ));
      }
      tbl.append(tb);
      bodyHost.append(
        el("p", { className: "source", textContent: `Base rate: ${(ens?.base_rate * 100).toFixed(3)}% (${ens?.positives} pos / ${ens?.n.toLocaleString("en-US")} cell-days). Accuracy banned.` }),
        tbl
      );

      const rank = ranking?.targets?.[target];
      if (rank && split === "temporal_cv" && abl === "full") {
        const rows = Object.values(rank.scores).map((r) => el("tr", {},
          el("td", { textContent: r.label }),
          el("td", { textContent: `${(r.top_5pct_all_days * 100).toFixed(0)}%` }),
          el("td", { textContent: r.within_day_auc_small_days.toFixed(2) }),
          el("td", { textContent: r.within_day_auc_big_days.toFixed(2) })));
        const big = Object.values(rank.scores)[0].n_big_days;
        bodyHost.append(
          el("h2", { textContent: "Against the plain index" }),
          el("p", { className: "source", textContent: `Top 5%: share of burning squares in the riskiest 5% of the year. Small and big days: ranking within a day, where 0.5 is a coin toss (big = ${ranking.big_day_squares}+ burning squares, ${big} days).` }),
          el("table", { className: "sc-table", id: "rank-table" },
            el("thead", {}, el("tr", {}, ...["Score", "Top 5%", "Small days", "Big days"].map((t) => el("th", { textContent: t })))),
            el("tbody", {}, ...rows))
        );
      }

      if (ens?.calibration_bins?.length) {
        bodyHost.append(
          el("h2", { textContent: "ML calibration (quantile bins)" }),
          renderReliabilitySvg(ens.calibration_bins, "Ensemble calibration")
        );
      }
      const fimp = scorecard.feature_importances?.[target]?.[abl]?.lightgbm;
      if (fimp?.length) {
        bodyHost.append(el("h2", { textContent: "Top drivers (LightGBM)" }), renderFeatureBars(fimp));
      }
      if (predMeta?.dates?.length && onPaintOverlay) {
        const dSel = el("select", { id: "sc-map-date" },
          ...predMeta.dates.map((d) => el("option", { value: d, textContent: d }))
        );
        if (predMeta.dates.includes("2025-01-08")) dSel.value = "2025-01-08";
        const paintBtn = el("button", { type: "button", className: "wide-btn", textContent: "Show OOF probabilities on map" });
        paintBtn.addEventListener("click", async () => {
          const data = await get(`/predictions/map?date=${dSel.value}&target=${target}&model=ensemble`);
          onPaintOverlay(data, probColor, PROB_STOPS);
        });
        bodyHost.append(
          el("h2", { textContent: "Inspect on map" }),
          dSel,
          paintBtn
        );
      }
    };

    targetSel.addEventListener("change", drawBody);
    splitSel.addEventListener("change", drawBody);
    ablSel.addEventListener("change", drawBody);
    drawBody();
  }

  return {
    async show() {
      await ensureLoaded();
      render();
    },
  };
}
