import json
from datetime import date

import pandas as pd
import pytest

from firerisk import firms
from firerisk.provenance import save_raw

HEAD = "latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,bright_ti5,frp,daynight"


def row(day, time, conf="n", frp=1.0, lat=34.2, lon=-118.2, version="2.0NRT"):
    return f"{lat},{lon},300,0.4,0.4,{day},{time},N,VIIRS,{conf},{version},290,{frp},N"


def csv(*rows, head=HEAD):
    return ("\n".join([head, *rows]) + "\n").encode()


def save(root, name, *rows, head=HEAD):
    save_raw("firms", name, csv(*rows, head=head), "u", root=root)


def daily(root, min_confidence="n", satellites=("VIIRS_SNPP",)):
    return pd.read_parquet(firms.build(min_confidence, root=root, out=root / "out", satellites=satellites))


def test_utc_to_los_angeles_day_boundary(tmp_path):
    # PDT (UTC-7): 06:59 is still the previous local day, 07:00 is the new one. acq_time drops leading zeros.
    # PST (UTC-8): 07:59 is still the previous local day.
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-01_3d.csv", row("2025-07-02", 659, frp=1), row("2025-07-02", 700, frp=2))
    save(tmp_path, "VIIRS_SNPP_SP_2025-01-01_3d.csv", row("2025-01-02", 759, frp=3))
    got = daily(tmp_path)
    assert dict(zip(got.max_frp, got.local_date)) == {
        1: date(2025, 7, 1), 2: date(2025, 7, 2), 3: date(2025, 1, 1)}


def test_incomplete_local_days_are_left_out(tmp_path):
    # Only UTC 07-02 was fetched: neither local 07-01 nor 07-02 is complete.
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-02_1d.csv", row("2025-07-02", 659), row("2025-07-02", 2000))
    assert daily(tmp_path).empty


def test_dedupe_overlap_rerun_and_sp_replaces_nrt(tmp_path):
    a, b = row("2025-07-02", 2000), row("2025-07-02", 2000, lat=34.3)
    save(tmp_path, "VIIRS_SNPP_NRT_2025-07-01_3d.csv", a, b)
    save(tmp_path, "VIIRS_SNPP_NRT_2025-07-02_2d.csv", a, b)  # overlapping chunk
    save(tmp_path, "VIIRS_SNPP_NRT_2025-07-02_2d.csv", a, b)  # rerun
    assert daily(tmp_path).n_detections.sum() == 2
    save(tmp_path, "VIIRS_NOAA20_NRT_2025-07-01_3d.csv", a)  # another satellite is a separate observation
    assert daily(tmp_path).n_detections.sum() == 3
    moved = row("2025-07-02", 2000, lat=34.2001, version="2")
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-02_2d.csv", moved + ",0", head=HEAD + ",type")
    assert daily(tmp_path).n_detections.sum() == 2  # SNPP: SP only, plus NOAA20


def test_confidence_and_type_filters(tmp_path):
    rows = [row("2025-07-02", 2000, c, lat=34.2 + i / 1000) + ",0" for i, c in enumerate("lnh")]
    static = row("2025-07-02", 2000, "h", lat=34.5) + ",2"
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-02_2d.csv", *rows, static, head=HEAD + ",type")
    for level, expected in (("l", 3), ("n", 2), ("h", 1)):
        assert daily(tmp_path, level).n_detections.sum() == expected
    with pytest.raises(ValueError):
        firms.to_daily(pd.DataFrame({"confidence": ["55"]}))


def test_cell_is_epsg_3310(tmp_path):
    # (lon -120, lat 38) lies on the Albers central meridian: x=0, y ~ 0 .. -> col 10000
    got = firms.to_daily(firms._read_csv(csv(row("2025-07-02", 2000, lat=38.0, lon=-119.999)), firms.REQUIRED))
    assert got.cell_id.iloc[0] % 100_000 == 10_000


def test_plan_chunks_sp_then_nrt_and_skips_unfinished_days():
    available = {"VIIRS_SNPP_SP": (date(2012, 1, 20), date(2025, 1, 7)),
                 "VIIRS_SNPP_NRT": (date(2025, 1, 1), date(2025, 2, 1))}
    got = firms.plan(date(2025, 1, 1), date(2025, 1, 12), available, last_complete=date(2025, 1, 10))
    assert got == [("VIIRS_SNPP_SP", date(2025, 1, 1), 5), ("VIIRS_SNPP_SP", date(2025, 1, 6), 2),
                   ("VIIRS_SNPP_NRT", date(2025, 1, 8), 3)]
    # local end date needs the following UTC day
    assert firms.plan(date(2025, 1, 1), date(2025, 1, 1), available, date(2025, 1, 10))[0][2] == 2


def test_day_with_a_missing_satellite_is_not_complete(tmp_path):
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-01_3d.csv", row("2025-07-02", 2000))
    save(tmp_path, "VIIRS_NOAA20_SP_2025-07-01_3d.csv")  # header only: fetched, nothing seen
    assert daily(tmp_path, satellites=firms.SATELLITES).empty
    save(tmp_path, "VIIRS_NOAA21_SP_2025-07-01_3d.csv")
    assert daily(tmp_path, satellites=firms.SATELLITES).local_date.tolist() == [date(2025, 7, 2)]


def test_satellites_are_only_required_while_they_deliver():
    assert firms.expected(date(2017, 7, 1)) == {"VIIRS_SNPP"}
    assert firms.expected(date(2020, 7, 1)) == {"VIIRS_SNPP", "VIIRS_NOAA20"}
    assert firms.expected(date(2025, 7, 1)) == set(firms.SATELLITES)
    assert firms.expected(date(2026, 12, 1)) == {"VIIRS_NOAA20", "VIIRS_NOAA21"}


@pytest.mark.parametrize("sp_rows", [[], [row("2025-07-02", 900, version="2") + ",0"]])
def test_sp_deletes_nrt_detections_it_no_longer_has(tmp_path, sp_rows):
    # NRT saw an overpass at 20:00 that reprocessing removed: SP has no row for that minute, or no rows at all.
    save(tmp_path, "VIIRS_SNPP_NRT_2025-07-02_2d.csv", row("2025-07-02", 2000), row("2025-07-03", 900))
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-02_1d.csv", *sp_rows, head=HEAD + ",type")
    df, _ = firms.load_raw(tmp_path)
    # UTC 07-02 comes from SP only; 07-03, which SP does not cover, stays NRT.
    assert sorted(zip(df.acq_date, df.acq_time)) == sorted(
        [("2025-07-02", 900)] * len(sp_rows) + [("2025-07-03", 900)])


def test_coverage_table_tells_no_fire_from_not_fetched(tmp_path):
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-01_2d.csv")
    save(tmp_path, "VIIRS_SNPP_NRT_2025-07-03_1d.csv")
    save(tmp_path, "VIIRS_NOAA20_SP_2025-07-01_2d.csv")
    assert daily(tmp_path, satellites=("VIIRS_SNPP", "VIIRS_NOAA20")).empty
    cov = pd.read_parquet(tmp_path / "out" / "coverage_daily.parquet")
    got = {(r.local_date.day, r.satellite_id): (r.covered, None if pd.isna(r.stream) else r.stream, r.complete)
           for r in cov.itertuples()}
    assert got[1, "VIIRS_SNPP"] == (True, "SP", True)  # zero detections here means no fire seen
    assert got[1, "VIIRS_NOAA20"] == (True, "SP", True)
    assert got[2, "VIIRS_SNPP"] == (True, "mixed", False)  # UTC 07-02 SP, 07-03 NRT
    assert got[2, "VIIRS_NOAA20"] == (False, None, False)  # UTC 07-03 not fetched
    assert cov.local_date.min() == date(2025, 6, 30) and not cov[cov.local_date == date(2025, 6, 30)].complete.any()


def test_load_raw_tolerates_an_orphan_data_file(tmp_path):
    save(tmp_path, "VIIRS_SNPP_NRT_2025-07-02_2d.csv", row("2025-07-02", 2000))
    (tmp_path / "firms" / "VIIRS_SNPP_NRT_2025-07-02_2d.csv.meta.json").unlink()  # left by the old write order
    assert len(firms.load_raw(tmp_path)[0]) == 1


class Response:
    ok, status_code = True, 200

    def __init__(self, content):
        self.content = content


def test_fetch_never_stores_or_reports_the_key(tmp_path, monkeypatch):
    key = "SECRETKEY123"

    def get(url, timeout):
        assert key in url
        if "data_availability" in url:
            return Response(b"data_id,min_date,max_date\nVIIRS_SNPP_SP,2012-01-20,2025-02-28\n")
        return Response(csv(row("2025-01-02", 2000)))

    monkeypatch.setattr(firms.requests, "get", get)
    paths = firms.fetch(date(2025, 1, 1), date(2025, 1, 7), key, root=tmp_path)
    assert len(paths) == 2
    assert all(key not in p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    assert "MAP_KEY" in json.loads((paths[0].parent / f"{paths[0].name}.meta.json").read_text())["url"]

    def boom(url, timeout):
        raise firms.requests.ConnectionError(url)

    monkeypatch.setattr(firms.requests, "get", boom)
    with pytest.raises(RuntimeError) as e:
        firms.fetch(date(2025, 1, 1), date(2025, 1, 7), key, root=tmp_path)
    assert key not in str(e.value) and e.value.__suppress_context__


def test_error_text_is_not_saved_as_data(tmp_path, monkeypatch):
    monkeypatch.setattr(firms.requests, "get", lambda url, timeout: Response(b"Invalid MAP_KEY."))
    with pytest.raises(RuntimeError, match="Invalid"):
        firms.fetch(date(2025, 1, 1), date(2025, 1, 2), "k3y", root=tmp_path)
    assert not list(tmp_path.rglob("*"))


def test_snpp_is_required_through_its_last_full_local_day():
    # NOAA: S-NPP data ceased 2026-11-02 15:40 UTC; local 11-01 is whole, local 11-02 is not
    assert "VIIRS_SNPP" in firms.expected(date(2026, 11, 1))
    assert "VIIRS_SNPP" not in firms.expected(date(2026, 11, 2))


def test_refetching_earlier_content_makes_it_newest_again(tmp_path):
    # Answers A, then B, then A again for the same request: A is the latest answer and must win.
    name, a, b = "VIIRS_SNPP_NRT_2025-07-02_2d.csv", row("2025-07-02", 2000), row("2025-07-02", 900)
    for r in (a, b, a):
        save(tmp_path, name, r)
    assert firms.load_raw(tmp_path)[0].acq_time.tolist() == [2000]


@pytest.mark.xfail(strict=True, reason="REVIEW.md finding 1: open, needs an owner decision")
def test_static_source_is_not_a_fire_label_after_the_sp_to_nrt_switch(tmp_path):
    flare = dict(lat=34.5, lon=-118.5)
    save(tmp_path, "VIIRS_SNPP_SP_2025-07-01_3d.csv", row("2025-07-02", 2000, **flare) + ",2", head=HEAD + ",type")
    save(tmp_path, "VIIRS_SNPP_NRT_2025-07-04_3d.csv", row("2025-07-05", 2000, **flare))
    assert daily(tmp_path).empty
