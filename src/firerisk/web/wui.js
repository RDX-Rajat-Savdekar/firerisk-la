// WUI & Provenance panel: 30 m LANDFIRE interface metrics, SWUIFT urban-gap breakdown, ASOS wind bias & raw SHA-256 audit.
import { el, get } from "./common.js";

const WUI_COLORS = {
  wildland: "#2d6a4f",
  wui_interface: "#d97706",
  urban_core: "#6b7280",
  non_burnable: "#cbd5e1",
  missing: "#e5e7eb",
};

export function createWuiPanel({ onPaintWui }) {
  let wuiSum = null, prov = null, gap = null, windBias = null;

  async function ensureLoaded() {
    if (!wuiSum) { try { wuiSum = await get("/wui/summary"); } catch {} }
    if (!prov) { try { prov = await get("/metadata/provenance"); } catch {} }
    if (!gap) { try { gap = await get("/wui/urban-gap"); } catch {} }
    if (!windBias) { try { windBias = await get("/scorecard/wind-bias"); } catch {} }
  }

  function render() {
    const host = document.getElementById("wui-content");
    if (!host) return;
    host.replaceChildren();

    if (wuiSum) {
      const btn = el("button", { type: "button", className: "wide-btn", textContent: "Paint WUI classes on map" });
      btn.addEventListener("click", async () => {
        const data = await get("/wui/cells?variable=wui_class");
        onPaintWui?.(data, WUI_COLORS);
      });
      host.append(
        el("h2", { textContent: "Wildland-Urban Interface (30 m)" }),
        el("p", { className: "source", textContent: `${wuiSum.total_30m_pixels.toLocaleString("en-US")} native 30 m pixels · Mean edge ${wuiSum.mean_wui_edge_density_km_km2} km/km²` }),
        el("div", { className: "kpi-grid" },
          el("div", { className: "kpi" }, el("span", { textContent: "WUI Interface" }), el("strong", { textContent: (wuiSum.class_counts.wui_interface || 0).toLocaleString("en-US") })),
          el("div", { className: "kpi" }, el("span", { textContent: "Wildland" }), el("strong", { textContent: (wuiSum.class_counts.wildland || 0).toLocaleString("en-US") })),
          el("div", { className: "kpi" }, el("span", { textContent: "Urban Core" }), el("strong", { textContent: (wuiSum.class_counts.urban_core || 0).toLocaleString("en-US") })),
          el("div", { className: "kpi" }, el("span", { textContent: "Non-burnable" }), el("strong", { textContent: (wuiSum.class_counts.non_burnable || 0).toLocaleString("en-US") }))
        ),
        btn,
        el("p", { className: "source", textContent: wuiSum.proxy_note })
      );
    }

    if (gap?.windows?.length) {
      const tbl = el("table", { className: "sc-table" },
        el("thead", {}, el("tr", {},
          el("th", { textContent: "Window" }),
          el("th", { textContent: "Urban 91" }),
          el("th", { textContent: "Near WUI" }),
          el("th", { textContent: "Wildland" })
        ))
      );
      const tb = el("tbody");
      gap.windows.forEach((w) => {
        const g = w.urban_gap;
        tb.append(el("tr", {},
          el("td", { textContent: w.window }),
          el("td", { textContent: g.urban_91_pct != null ? `${g.urban_91_pct}%` : "—" }),
          el("td", { textContent: g.burnable_near_wui_pct != null ? `${g.burnable_near_wui_pct}%` : "—" }),
          el("td", { textContent: g.burnable_wildland_pct != null ? `${g.burnable_wildland_pct}%` : "—" })
        ));
      });
      tbl.append(tb);
      host.append(
        el("h2", { textContent: "Missed fire ground" }),
        el("p", { className: "source", textContent: "Ground that burned but fewer than half the runs reached, by fuel. Later windows missed very little, so their shares rest on few pixels." }),
        tbl
      );
    }

    if (windBias?.by_wind_speed?.length) {
      const tbl = el("table", { className: "sc-table" },
        el("thead", {}, el("tr", {},
          el("th", { textContent: "Observed regime" }),
          el("th", { textContent: "Bias" }),
          el("th", { textContent: "MAE" }),
          el("th", { textContent: "n" })
        ))
      );
      const tb = el("tbody");
      windBias.by_wind_speed.forEach((r) => {
        tb.append(el("tr", {},
          el("td", { textContent: r.regime }),
          el("td", { textContent: `${r.bias_ms >= 0 ? "+" : ""}${r.bias_ms} m/s` }),
          el("td", { textContent: `${r.mae_ms} m/s` }),
          el("td", { textContent: r.n_obs.toLocaleString("en-US") })
        ));
      });
      tbl.append(tb);
      host.append(
        el("h2", { textContent: "HRRR vs ASOS wind bias" }),
        el("p", { className: "source", textContent: `${windBias.n_pairs.toLocaleString("en-US")} matched station-hours across 11 stations. Sorting by the observed wind makes any forecast look too low on windy hours, so part of this pattern is expected.` }),
        tbl
      );
    }

    if (prov) {
      const srcRows = Object.entries(prov.raw_sources || {}).map(([name, info]) =>
        el("li", { textContent: `${name}: ${info.total_mb} MB (${info.n_sidecars} sidecars)` })
      );
      host.append(
        el("h2", { textContent: "Provenance & vintage guards" }),
        el("p", { className: "source", textContent: `Storage backend: ${prov.storage_backend} · SP days: ${prov.firms_coverage.complete_local_days}` }),
        el("ul", {},
          ...srcRows,
          el("li", { textContent: prov.vintage_guards.fuels }),
          el("li", { textContent: prov.vintage_guards.weather }),
          el("li", { textContent: prov.vintage_guards.labels })
        )
      );
    }
  }

  return {
    async show() {
      await ensureLoaded();
      render();
    },
  };
}
