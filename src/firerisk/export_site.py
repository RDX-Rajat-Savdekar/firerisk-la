"""The public copy of the map: the same page, with every answer stored as a file instead of asked from the API.

    uv run python -m firerisk.export_site OUT

The grid is stored once and each day holds only its numbers, so the whole year stays small enough for a static host.
Simulating a fire from a point needs the Python model, so the public copy shows the nine scored tests only.
"""
import argparse
import json
import shutil
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from firerisk.api import LAYERS, WEB, Tables, create_app, described
from firerisk.grid import cells_from_ids
from firerisk.static import PROCESSED

PLAIN = ["layers", "hourly/variables", "spread/tests", "scorecard", "scorecard/spread", "scorecard/ranking",
         "scorecard/wind-bias", "predictions/models", "wui/summary", "wui/urban-gap", "metadata/provenance"]


def export(out: Path, processed: Path = PROCESSED) -> int:
    """Write the site to `out`, which must be new or an earlier copy. Returns its size in bytes."""
    if out.exists() and any(out.iterdir()) and not (out / "data" / "layers.json").exists():
        raise SystemExit(f"{out} holds something else")
    shutil.copytree(WEB, out, dirs_exist_ok=True)
    (out / "public-source.js").replace(out / "source.js")
    (out / ".nojekyll").touch()

    api = TestClient(create_app(processed))

    def ask(path: str):
        answer = api.get(path)
        answer.raise_for_status()
        return answer.json()

    def save(name: str, body) -> None:
        path = out / "data" / f"{name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(body, allow_nan=False, separators=(",", ":")))

    for path in PLAIN:
        save(path.replace("/", "_"), ask(f"/{path}"))
    save("wui_cells", ask("/wui/cells?variable=wui_class"))
    for test in ask("/spread/tests")["tests"]:
        save(f"spread_tests_{test['window']}", ask(f"/spread/tests/{test['window']}"))

    days = ask("/layers")["days"]
    first = ask(f"/cells?layer=elev_mean_m&date={days['weather'][0]}")["features"]
    ids = [f["id"] for f in first]
    centres = cells_from_ids(ids).geometry.centroid.to_crs("EPSG:4326")
    save("grid", {"ids": ids, "rings": [f["geometry"]["coordinates"][0] for f in first],
                  "centres": [{"lon": round(p.x, 5), "lat": round(p.y, 5)} for p in centres]})

    tables = Tables(processed)

    def group(name: str, day: str) -> dict:
        on = date.fromisoformat(day)
        source = tables.provenance(name, on)
        return {"provenance": source, "warnings": tables.warnings(name, on), "values": {
            layer: [described(layer, v, source["status"])["value"] for v in tables.values(layer, on)]
            for layer, info in LAYERS.items() if info.group == name}}

    for day in days["weather"]:
        save(f"weather/{day}", group("weather", day))
    for day in days["detections"]:
        body = group("detections", day)
        body["values"] = {n: {i: v for i, v in enumerate(vs) if v} for n, vs in body["values"].items()}
        save(f"detections/{day}", body)
    save("static", group("static", days["weather"][0]))

    for variable in ask("/hourly/variables"):
        hours = ask(f"/hourly?variable={variable['name']}")
        save(f"hourly_{variable['name']}", hours)
    one = dict(zip(hours["point"], hours["cells"]))  # the wind direction belongs to a forecast point: ask one cell of each
    save("hourly_wind_from", [ask(f"/hourly/cells/{one[p]}")["wind_from_deg"] for p in range(len(one))])

    models = ask("/predictions/models")
    for target in models["targets"]:
        for day in models["dates"]:
            body = ask(f"/predictions/map?date={day}&target={target}&model=ensemble")
            save(f"predictions/{target}-{day}", body | {"values": [body["values"].get(str(i)) for i in ids]})
    return sum(f.stat().st_size for f in out.rglob("*") if f.is_file())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--processed", type=Path, default=PROCESSED)
    given = parser.parse_args()
    print(f"{export(given.out, given.processed) / 1e6:.0f} MB written to {given.out}")
