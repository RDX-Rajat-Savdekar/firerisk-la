"""Generate single-file interactive slide deck ``docs/slides.html`` directly from real JSON artifacts.

Result numbers come from the JSON files in ``data/processed/artifacts``, so a rerun updates the deck.
"""
from __future__ import annotations

import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROCESSED = ROOT / "data" / "processed"
ART = PROCESSED / "artifacts"
OUT = ROOT / "docs" / "slides.html"


def _load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _svg_reliability(bins: list[dict], max_v: float = 1.0, stroke: str = "#a44020") -> str:
    W, H = 460, 300
    pl, pr, pt, pb = 54, 20, 20, 44
    iw, ih = W - pl - pr, H - pt - pb
    sx = lambda v: pl + (v / max_v) * iw
    sy = lambda v: pt + ih - (v / max_v) * ih
    lines = [
        f'<svg viewBox="0 0 {W} {H}" class="chart" role="img">',
        f'<line x1="{sx(0):.1f}" y1="{sy(0):.1f}" x2="{sx(max_v):.1f}" y2="{sy(max_v):.1f}" stroke="#94a3b8" stroke-dasharray="6 4" stroke-width="1.5"/>',
    ]
    for i in range(5):
        v = max_v * i / 4
        lines.append(f'<line x1="{pl}" y1="{sy(v):.1f}" x2="{W-pr}" y2="{sy(v):.1f}" stroke="#e2e8f0"/>')
        lines.append(f'<text x="{pl-8}" y="{sy(v)+4:.1f}" text-anchor="end" font-size="11" fill="#475569">{v*100:.{0 if max_v >= 0.5 else 2}f}%</text>')
        lines.append(f'<text x="{sx(v):.1f}" y="{H-20}" text-anchor="middle" font-size="11" fill="#475569">{v*100:.{0 if max_v >= 0.5 else 2}f}%</text>')
    lines.append(f'<text x="{pl+iw/2:.1f}" y="{H-4}" text-anchor="middle" font-size="11" fill="#334155">Predicted share / probability</text>')
    lines.append(f'<text transform="rotate(-90 16 {pt+ih/2:.1f})" x="16" y="{pt+ih/2:.1f}" text-anchor="middle" font-size="11" fill="#334155">Observed rate</text>')
    pts = [b for b in bins if b.get("n", 0) > 0 and b.get("mean_pred") is not None and b.get("obs_rate") is not None]
    if len(pts) > 1:
        d = " ".join(f"{'M' if i==0 else 'L'}{sx(b['mean_pred']):.1f},{sy(b['obs_rate']):.1f}" for i, b in enumerate(pts))
        lines.append(f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="3"/>')
    for b in pts:
        lines.append(f'<circle cx="{sx(b["mean_pred"]):.1f}" cy="{sy(b["obs_rate"]):.1f}" r="5.5" fill="{stroke}"/>')
    lines.append("</svg>")
    return "\n".join(lines)


def build_slides() -> str:
    sc = _load(ART / "scorecard.json")
    sp = _load(ART / "spread_diagnostics.json")
    wb = _load(ART / "asos_wind_bias.json")
    fm = _load(PROCESSED / "features_manifest.json")
    snpp = _load(ART / "snpp_drill.json")
    rk = _load(ART / "ranking_check.json")

    sp_sum = sp["summary"] if sp else {}
    sp_rel_svg = _svg_reliability(sp["reliability"]["aoi_5km"], max_v=1.0, stroke="#a44020") if sp else "<p>Run spread_diagnostics.py</p>"

    # Model table rows (y_new_ignition, full, temporal_cv)
    ml_rows_html = ""
    ml_cal_svg = "<p>Run train.py</p>"
    leaky_note = ""
    ds_note = "2025 LA County SP-only benchmark"
    if sc:
        ds = sc["dataset"]
        ds_note = f"{ds['n_dates']} days × {ds['n_cells']:,} cells = {ds['n_rows']:,} cell-days ({ds['date_min']} to {ds['date_max']}, SP only)"
        exp = sc["experiments"].get("y_new_ignition", {}).get("full", {})
        models = exp.get("temporal_cv", {}).get("models", {})
        names = {
            "climatology": "Climatology",
            "persistence": "Persistence (D-2)",
            "fosberg_fwi": "Fosberg, refitted per fold",
            "logreg": "Logistic Regression",
            "hist_gbm": "HistGBM",
            "lightgbm": "LightGBM",
            "ensemble_cal": "Blend of three models",
        }
        rows = []
        for k, v in models.items():
            cls = ' class="hi"' if k == "ensemble_cal" else ""
            rows.append(f"<tr{cls}><td>{html.escape(names.get(k, k))}</td><td>{v['pr_auc']:.4f}</td><td>{v['roc_auc']:.4f}</td><td>{v['bss']:+.4f}</td><td>{v['ece_quantile']:.5f}</td><td>{v['top_5pct_capture']*100:.1f}%</td><td>{v['area_ratio_p05']:.1f}×</td></tr>")
        leaky = sc.get("leaky_random_demo", {}).get("y_new_ignition")
        if leaky:
            rows.append(f'<tr class="warn"><td>⚠ Leaky Random Split</td><td>{leaky["pr_auc"]:.4f}</td><td>{leaky["roc_auc"]:.4f}</td><td>{leaky["bss"]:+.4f}</td><td>{leaky["ece_quantile"]:.5f}</td><td>{leaky["top_5pct_capture"]*100:.1f}%</td><td>{leaky["area_ratio_p05"]:.1f}×</td></tr>')
            leaky_note = f"Random pixel splitting inflated PR-AUC to <strong>{leaky['pr_auc']:.4f}</strong> (vs <strong>{models.get('lightgbm', {}).get('pr_auc', 0):.4f}</strong> held-out dates)."
        ml_rows_html = "\n".join(rows)
        ens = models.get("ensemble_cal") or models.get("lightgbm")
        if ens and ens.get("calibration_bins"):
            max_v = 1.1 * max(max(b["mean_pred"], b["obs_rate"]) for b in ens["calibration_bins"])
            ml_cal_svg = _svg_reliability(ens["calibration_bins"], max_v=max_v, stroke="#1e40af")

    # Urban gap rows
    gap_rows = ""
    if sp:
        gap_rows = "\n".join(
            f"<tr><td>{w['window']}</td><td>{w['model_iou']:.2f} vs {w['ring_iou']:.2f}</td><td>{w['area_ratio']}×</td><td>{w['urban_gap']['urban_91_pct']}%</td><td>{w['urban_gap']['burnable_near_wui_pct']}%</td></tr>"
            for w in sp["windows"]
        )

    # Wind bias rows
    wb_rows = ""
    if wb:
        wb_rows = "\n".join(
            f"<tr><td>{r['regime']}</td><td>{r['n_obs']:,}</td><td>{r['bias_ms']:+.2f} m/s</td><td>{r['mae_ms']:.2f} m/s</td></tr>"
            for r in wb["by_wind_speed"]
        )

    # S-NPP drill summary line
    snpp_html = ""
    if snpp:
        fy = snpp["full_year_2025"]
        snpp_html = f'<p style="font-size:13px;margin-top:8px;"><strong>S-NPP Retirement Drill (ended Nov 2026):</strong> Removing S-NPP drops <strong>{fy["pct_lost_without_snpp"]}%</strong> of 2025 LA County detections ({fy["total_detections"]:,} → {fy["no_snpp_detections"]:,}), skewing trend charts unless normalized per satellite.</p>'

    # Trained models against the untouched index
    rank_rows, rank_line = "", "Run ranking.py"
    if rk:
        t = rk["targets"]["y_new_ignition"]
        rank_rows = "\n".join(
            f"<tr{' class=hi' if k == 'ffwi_max' else ''}><td>{html.escape(v['label'])}</td><td>{v['top_5pct_all_days']*100:.0f}%</td>"
            f"<td>{v['within_day_auc_small_days']:.2f}</td><td>{v['within_day_auc_big_days']:.2f}</td></tr>"
            for k, v in t["scores"].items())
        rank_line = (f"{t['positives']} newly burning squares, {t['top_2_days_share']*100:.0f}% of them on two days. "
                     f"Big = {rk['big_day_squares']} or more squares ({t['scores']['ffwi_max']['n_big_days']} days). 0.5 is a coin toss.")

    top = sp["reliability"]["aoi_5km"][-1] if sp else {"mean_pred": 0, "obs_rate": 0}
    low = sp["reliability"]["aoi_5km"][0] if sp else {"mean_pred": 0, "obs_rate": 0}
    n_win, n_fire = (sp["n_windows"], sp["n_fires"]) if sp else (0, 0)
    gap = {w["window"]: w for w in sp["windows"]} if sp else {}
    urban = lambda name: gap[name]["urban_gap"]["urban_91_pct"] if name in gap else "?"

    # Event CV rows (Leave-One-Event-Out)
    ev_rows_html = ""
    if sc:
        ev_models = sc["experiments"].get("y_new_ignition", {}).get("full", {}).get("event_cv", {}).get("models", {})
        if ev_models:
            names = {"climatology": "Climatology", "persistence": "Persistence (D-2)", "fosberg_fwi": "Fosberg, refitted per fold", "logreg": "Logistic Regression", "hist_gbm": "HistGBM", "lightgbm": "LightGBM", "ensemble_cal": "Blend of three models"}
            ev_rows_html = "\n".join(
                f"<tr><td>{html.escape(names.get(k, k))}</td><td>{v['pr_auc']:.4f}</td><td>{v['roc_auc']:.4f}</td><td>{v['bss']:+.4f}</td><td>{v['top_5pct_capture']*100:.1f}%</td></tr>"
                for k, v in ev_models.items()
            )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>firerisk-la — Technical Showcase Deck</title>
<style>
  :root {{ --bg: #faf9f6; --ink: #18181b; --muted: #52525b; --accent: #a44020; --line: #d4d4d8; --card: #ffffff; }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font: 17px/1.45 -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif; background: #18181b; color: var(--ink); }}
  .deck {{ display: flex; align-items: center; justify-content: center; min-height: 100dvh; padding: 20px; }}
  .slide {{ display: none; width: min(1160px, 100%); aspect-ratio: 16 / 9; background: var(--bg); padding: 48px 56px; border-radius: 6px; box-shadow: 0 24px 60px rgba(0,0,0,.45); position: relative; flex-direction: column; justify-content: space-between; overflow: hidden; }}
  .slide.active {{ display: flex; }}
  .kicker {{ font-size: 12px; letter-spacing: .12em; text-transform: uppercase; color: var(--accent); font-weight: 700; margin: 0 0 8px; }}
  h1 {{ font-size: 46px; line-height: 1.08; margin: 0 0 14px; letter-spacing: -0.02em; }}
  h2 {{ font-size: 32px; line-height: 1.15; margin: 0 0 14px; letter-spacing: -0.015em; }}
  p {{ margin: 0 0 10px; color: var(--muted); }}
  .grid2 {{ display: grid; grid-template-columns: 1.15fr 1fr; gap: 28px; align-items: start; }}
  .grid3 {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px; }}
  .card {{ background: var(--card); border: 1px solid var(--line); border-radius: 4px; padding: 18px 20px; }}
  .card strong.big {{ display: block; font-size: 34px; color: var(--accent); margin: 4px 0; font-variant-numeric: tabular-nums; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 14px; font-variant-numeric: tabular-nums; background: #fff; border: 1px solid var(--line); }}
  th, td {{ padding: 7px 10px; border-top: 1px solid var(--line); text-align: right; }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{ background: #f4f4f0; font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: #3f3f46; }}
  tr.hi td {{ background: #fef3c7; font-weight: 700; }}
  tr.warn td {{ background: #fee2e2; color: #991b1b; }}
  .chart {{ width: 100%; max-height: 290px; background: #fff; border: 1px solid var(--line); border-radius: 4px; }}
  ul {{ margin: 6px 0 0; padding-left: 20px; }}
  li {{ margin: 6px 0; color: #27272a; }}
  .foot {{ display: flex; justify-content: space-between; font-size: 12px; color: #71717a; border-top: 1px solid var(--line); padding-top: 10px; }}
  .nav {{ position: fixed; bottom: 16px; right: 24px; display: flex; gap: 8px; z-index: 10; }}
  .nav button {{ background: #27272a; color: #fff; border: 1px solid #52525b; border-radius: 4px; padding: 6px 14px; cursor: pointer; font-size: 14px; }}
  @media print {{ body {{ background: #fff; }} .deck {{ display: block; padding: 0; }} .slide {{ display: flex !important; box-shadow: none; page-break-after: always; width: 100%; border-radius: 0; }} .nav {{ display: none; }} }}
</style>
</head>
<body>
<div class="deck">

<section class="slide active">
  <div>
    <p class="kicker">Technical Showcase · Los Angeles County</p>
    <h1>firerisk-la:<br>Proving When a Wildfire Forecast Works</h1>
    <p style="font-size:20px;max-width:740px;">End-to-end geospatial data engineering, held-out tests of trained models, and fire spread scored against satellites.</p>
  </div>
  <div class="grid3">
    <div class="card"><span class="kicker">Dataset</span><strong class="big">365 days</strong><p>2025 FIRMS VIIRS SP across 3 satellites, 10,995 cells, 12.2M 30 m LANDFIRE pixels.</p></div>
    <div class="card"><span class="kicker">Spread Check</span><strong class="big">{sp_sum.get("mean_model_iou", 0):.2f} vs {sp_sum.get("mean_ring_iou", 0):.2f}</strong><p>Overlap on new ground, simulator vs a plain ring, {n_win} windows from {n_fire} fires.</p></div>
    <div class="card"><span class="kicker">Calibration</span><strong class="big">{top["mean_pred"]*100:.1f}% → {top["obs_rate"]*100:.0f}%</strong><p>Where nearly all runs burned the ground, satellites saw fire on {top["obs_rate"]*100:.0f}%.</p></div>
  </div>
  <div class="foot"><span>firerisk-la</span><span>Use ← / → keys · Print for PDF</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">01 · The Problem</p>
    <h2>Making a fire map is easy. Proving it is right is the frontier.</h2>
    <div class="grid3" style="margin-top:24px;">
      <div class="card"><h3>Accuracy Illusion</h3><p>Fires are rare (about 0.1% of the square-days tested). Predicting "no fire" hits &gt;99.8% accuracy while missing every fire. We ban accuracy and use PR-AUC, BSS, ECE, and Top-K% capture.</p></div>
      <div class="card"><h3>Label Shift (+48%)</h3><p>NRT FIRMS files omit <code>type</code>, counting industrial flares &amp; offshore heat as fire. On Jan 2025 alone: 905 vs 611 vegetation cell-days. Training enforces SP-only.</p></div>
      <div class="card"><h3>Uncalibrated Runs</h3><p>An ensemble of 20 perturbed physics simulations produces a <em>vote share</em>, not a probability. Showing raw agreement misleads people badly at the high end.</p></div>
    </div>
  </div>
  <div class="foot"><span>firerisk-la · Problem Framing</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">02 · System Architecture</p>
    <h2>Modular FastAPI services, provenance sidecars &amp; cloud-ready storage</h2>
    <div class="card" style="margin-top:16px;">
      <svg viewBox="0 0 980 230" style="width:100%;" role="img">
        <defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#52525b"/></marker></defs>
        <rect x="10" y="20" width="180" height="190" rx="6" fill="#fff" stroke="#18181b"/><text x="100" y="48" text-anchor="middle" font-weight="700" font-size="14">Data Sources</text>
        <text x="100" y="80" text-anchor="middle" font-size="12">NOAA HRRR 18Z D-1</text><text x="100" y="106" text-anchor="middle" font-size="12">NASA FIRMS VIIRS SP</text>
        <text x="100" y="132" text-anchor="middle" font-size="12">LANDFIRE 30 m (LF2024)</text><text x="100" y="158" text-anchor="middle" font-size="12">NIFC WFIGS Perimeters</text><text x="100" y="184" text-anchor="middle" font-size="12">IEM ASOS Wind (11 stn)</text>

        <line x1="190" y1="115" x2="235" y2="115" stroke="#52525b" stroke-width="2" marker-end="url(#a)"/>
        <rect x="240" y="35" width="210" height="160" rx="6" fill="#fef3c7" stroke="#a44020"/><text x="345" y="64" text-anchor="middle" font-weight="700" font-size="14">Pipelines with leak checks</text>
        <text x="345" y="96" text-anchor="middle" font-size="12">SHA-256 Provenance</text><text x="345" y="122" text-anchor="middle" font-size="12">LF2024 Vintage Guard</text>
        <text x="345" y="148" text-anchor="middle" font-size="12">30 m WUI Edge Density</text><text x="345" y="174" text-anchor="middle" font-size="12">StorageBackend (Local/GCS)</text>

        <line x1="450" y1="115" x2="495" y2="115" stroke="#52525b" stroke-width="2" marker-end="url(#a)"/>
        <rect x="500" y="20" width="210" height="190" rx="6" fill="#fff" stroke="#18181b"/><text x="605" y="48" text-anchor="middle" font-weight="700" font-size="14">Models &amp; Physics</text>
        <text x="605" y="80" text-anchor="middle" font-size="12">Baselines (Clim/Pers/FFWI)</text><text x="605" y="106" text-anchor="middle" font-size="12">LogReg · HistGBM · LightGBM</text>
        <text x="605" y="132" text-anchor="middle" font-size="12">Blend of three models</text><text x="605" y="158" text-anchor="middle" font-size="12">pyretechnics Spread (20×)</text><text x="605" y="184" text-anchor="middle" font-size="12">ASOS Wind-Bias Check</text>

        <line x1="710" y1="115" x2="755" y2="115" stroke="#52525b" stroke-width="2" marker-end="url(#a)"/>
        <rect x="760" y="35" width="205" height="160" rx="6" fill="#eff6ff" stroke="#1e40af"/><text x="862" y="64" text-anchor="middle" font-weight="700" font-size="14">FastAPI + Map UI</text>
        <text x="862" y="96" text-anchor="middle" font-size="12">/landfire · /wui · /hourly</text><text x="862" y="122" text-anchor="middle" font-size="12">/spread · /predictions</text>
        <text x="862" y="148" text-anchor="middle" font-size="12">/scorecard · /metadata</text><text x="862" y="174" text-anchor="middle" font-size="12">Docker · CI · pytest · Playwright</text>
      </svg>
    </div>
    <p style="margin-top:12px;">Every 1 km cell uses the 3 km HRRR point nearest its centroid (<strong>1,320 unique points</strong> across 10,995 cells — compact Zstd Parquet is <strong>~0.7 MB/day</strong> vs 210 MB raw GRIB2).</p>
  </div>
  <div class="foot"><span>firerisk-la · Architecture</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">03 · Trained models, newly burning squares</p>
    <h2>Four held-out blocks of dates, against a leaky random split</h2>
    <p>{html.escape(ds_note)}</p>
    <table style="margin-top:12px;">
      <thead><tr><th>Model</th><th>PR-AUC</th><th>ROC-AUC</th><th>BSS</th><th>ECE (Q)</th><th>Top 5%</th><th>Area R (.05)</th></tr></thead>
      <tbody>{ml_rows_html}</tbody>
    </table>
    <p style="margin-top:12px;color:#991b1b;">{leaky_note}</p>
    <p style="font-size:12.5px;margin-top:6px;">Each block is scored by a model that may have trained on later dates. The 75 days were picked partly because they had fires, so the base rate is higher than in a normal year. "Newly burning" includes a known fire growing into a new square.</p>
  </div>
  <div class="foot"><span>firerisk-la · ML Evaluation</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">03a · Against something simple</p>
    <h2>The trained models did not beat the plain fire weather index when it mattered</h2>
    <p>{rank_line}</p>
    <table style="margin-top:12px;">
      <thead><tr><th>Score</th><th>Caught in top 5% of the year</th><th>Ranking, small days</th><th>Ranking, big days</th></tr></thead>
      <tbody>{rank_rows}</tbody>
    </table>
    <ul style="margin-top:14px;">
      <li>The index knows <strong>which days</strong> are dangerous, and ranks squares better on the big days.</li>
      <li>The models do better on small days. Part of that is places where fire was already seen in the past month.</li>
      <li>Six big days from one year are too few to call either one good.</li>
    </ul>
  </div>
  <div class="foot"><span>firerisk-la · Ranking check</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">03b · Leave one period out</p>
    <h2>On periods the models never saw, the index does best</h2>
    <p>Each fold holds out an entire seasonal/fire period (Jan outbreak, Hughes late Jan, Spring, Summer, Fall).</p>
    <table style="margin-top:14px;">
      <thead><tr><th>Model</th><th>PR-AUC</th><th>ROC-AUC</th><th>BSS</th><th>Top 5%</th></tr></thead>
      <tbody>{ev_rows_html}</tbody>
    </table>
    <p style="margin-top:14px;font-size:14px;">BSS near or below zero means the chances are no better than always saying the average. There is no gap of days between periods here, so a fire running across a boundary could leak a little.</p>
  </div>
  <div class="foot"><span>firerisk-la · Event-Grouped CV</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">04 · Calibration Reality Check</p>
    <h2>Do the stated chances match what happened?</h2>
    <div class="grid2" style="margin-top:14px;">
      <div>
        <h3 style="margin:0 0 8px;">Blend of models, held-out dates</h3>
        {ml_cal_svg}
        <p style="font-size:13px;margin-top:6px;">No calibration step was fitted. Points on the dashed line would be right.</p>
      </div>
      <div>
        <h3 style="margin:0 0 8px;">Fire spread ({n_win} windows, ground within 5 km)</h3>
        {sp_rel_svg}
        <p style="font-size:13px;margin-top:6px;"><strong>{top["mean_pred"]*100:.1f}% of runs → {top["obs_rate"]*100:.0f}% burned.</strong> Where almost no run burned, {low["obs_rate"]*100:.1f}% burned anyway.</p>
      </div>
    </div>
  </div>
  <div class="foot"><span>firerisk-la · Calibration</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">05 · The WUI / Urban Gap</p>
    <h2>Why wildland physics models stop at the neighborhood edge</h2>
    <div class="grid2" style="margin-top:14px;">
      <div>
        <table>
          <thead><tr><th>Window</th><th>IoU vs Ring</th><th>Burned / seen</th><th>Urban 91</th><th>Near WUI</th></tr></thead>
          <tbody>{gap_rows}</tbody>
        </table>
      </div>
      <div class="card">
        <h3>Key Diagnosis</h3>
        <ul>
          <li><strong>{urban("palisades-1")}%</strong> of missed ground in Palisades 1 and <strong>{urban("eaton-1")}%</strong> in Eaton 1 is mapped as city, which this model cannot burn.</li>
          <li>It burned far too little on the first night and far too much later. Nobody fights the fire in this model, which is a likely reason; not tested.</li>
          <li>One speed setting cannot fix both errors. Embers, house-to-house spread and crews are all missing.</li>
        </ul>
      </div>
    </div>
  </div>
  <div class="foot"><span>firerisk-la · WUI &amp; Spread</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">06 · Weather Verification &amp; Engineering Rigor</p>
    <h2>Checking HRRR against real LA stations — and keeping the build verifiable</h2>
    <div class="grid2" style="margin-top:14px;">
      <div>
        <h3 style="margin:0 0 8px;">HRRR Day-Ahead vs 11 ASOS Stations (2025)</h3>
        <table>
          <thead><tr><th>Wind Regime</th><th>Hours</th><th>Bias</th><th>MAE</th></tr></thead>
          <tbody>{wb_rows}</tbody>
        </table>
        <p style="font-size:13px;margin-top:8px;">Sorting by the observed wind makes any forecast look too low on windy hours, so part of this pattern is expected.</p>
        {snpp_html}
      </div>
      <div class="card">
        <h3>Habits</h3>
        <ul>
          <li><strong>No peeking:</strong> weather issued the day before, fire history up to two days before, fuel map from before 2025.</li>
          <li><strong>Missing ≠ Zero:</strong> Nulls hatched on map, status flags in every API payload.</li>
          <li><strong>Reproducible:</strong> <code>uv</code> lockfile, Docker (<code>libgomp1</code>), GitHub Actions CI, <code>pytest</code> + Playwright browser verification.</li>
          <li><strong>Licence honesty:</strong> <code>pyretechnics</code> carries Commons Clause (non-commercial showcase only).</li>
        </ul>
      </div>
    </div>
  </div>
  <div class="foot"><span>firerisk-la · Verification</span><span>#</span></div>
</section>

<section class="slide">
  <div>
    <p class="kicker">07 · What's Next</p>
    <h2>Honest limits and next steps</h2>
    <div class="grid2" style="margin-top:20px;">
      <div class="card">
        <h3>Current Limits </h3>
        <ul>
          <li>75 days from one year, picked partly because they had fires. Most of the fire is in two days.</li>
          <li>No live fuel moisture (LFMC), aerial camera feed, or firefighting suppression logs.</li>
          <li><code>fuel == 91</code> is a 30 m land-cover proxy, not parcel-level building footprints or roof data.</li>
          <li>Live NRT inference still needs a pre-cutoff static-flare mask.</li>
        </ul>
      </div>
      <div class="card">
        <h3>Next steps</h3>
        <ul>
          <li><strong>More years:</strong> enough big fire days to tell whether a trained model adds anything.</li>
          <li><strong>Data Assimilation:</strong> Weight ensemble members dynamically as fresh fire outlines arrive.</li>
          <li><strong>Parcel-Level WUI:</strong> Add building density, separation distances &amp; radiative spotting between structures.</li>
        </ul>
      </div>
    </div>
  </div>
  <div class="foot"><span>firerisk-la · Roadmap</span><span>#</span></div>
</section>

</div>
<div class="nav">
  <button id="prev" type="button">← Prev</button>
  <button id="next" type="button">Next →</button>
</div>
<script>
const slides = [...document.querySelectorAll('.slide')];
let i = Math.max(0, Math.min(slides.length - 1, (parseInt(location.hash.replace('#slide-', ''), 10) || 1) - 1));
const show = (k) => {{
  i = (k + slides.length) % slides.length;
  slides.forEach((s, j) => s.classList.toggle('active', j === i));
  history.replaceState(null, '', '#slide-' + (i + 1));
}};
document.getElementById('prev').onclick = () => show(i - 1);
document.getElementById('next').onclick = () => show(i + 1);
document.addEventListener('keydown', (e) => {{
  if (e.key === 'ArrowRight' || e.key === ' ') show(i + 1);
  if (e.key === 'ArrowLeft') show(i - 1);
  if (e.key === 'Home') show(0);
  if (e.key === 'End') show(slides.length - 1);
}});
show(i);
</script>
</body>
</html>
"""
    total = page.count('<section class="slide')
    for n in range(2, total + 1):  # the first slide has no number
        page = page.replace("<span>#</span>", f"<span>{n} / {total}</span>", 1)
    return page


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build_slides(), encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
