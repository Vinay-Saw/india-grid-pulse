"""Tests for the Grid-India PSP extractor.

Parser tests run on two real reports (oldest and newest spreadsheet layouts).
Database tests run only when TEST_DATABASE_URL is set (see test_extract_weather.py).
"""

import os
from datetime import date
from pathlib import Path

import pytest

from pipeline import config, extract_grid as eg

FIXTURES = Path(__file__).parent / "fixtures" / "psp"


@pytest.fixture(scope="module")
def nov22():
    return eg.parse_psp_xls((FIXTURES / "22.11.26_NLDC_PSP.xls").read_bytes())


@pytest.fixture(scope="module")
def jan01():
    return eg.parse_psp_xls((FIXTURES / "01.01.23_NLDC_PSP.xls").read_bytes())


# ------------------------------------------------------------------ helpers

def test_num_and_time_helpers():
    assert eg.num("1,234.5") == 1234.5
    assert eg.num("-") is None and eg.num("") is None and eg.num("753/ -469") is None
    assert eg.hhmm("9:37") == "09:37"
    assert eg.hhmm(0.5) == "12:00"
    assert eg.norm("  Bulk Consumer_NR\n ISTS ") == "bulk consumer_nr ists"


# ------------------------------------------------------------------ parser, Nov 2026 layout

def test_parse_2026_all_india(nov22):
    assert nov22["report_date"] == date(2026, 11, 22)      # "Date of Reporting" is the next day
    i = nov22["india"]
    assert i["evening_peak_demand_mw"] == 195361
    assert i["max_demand_met_mw"] == 223422 and i["max_demand_time"] == "09:37"
    assert i["wind_mu"] == pytest.approx(161.37)
    assert i["solar_mu"] == pytest.approx(624.924)
    assert i["energy_met_mu"] == pytest.approx(4472.38)
    assert i["freq_in_band_pct"] == pytest.approx(74.99)
    assert i["coal_mu"] == pytest.approx(3496.98)
    assert i["res_mu"] == pytest.approx(838.21)
    assert i["total_gen_mu"] == pytest.approx(4878.85)


def test_parse_2026_regions(nov22):
    reg = {r["region_code"]: r for r in nov22["regions"]}
    assert reg["SR"]["wind_mu"] == pytest.approx(43.83)
    assert reg["WR"]["solar_mu"] == pytest.approx(217.98)
    assert reg["ER"]["wind_mu"] is None                     # printed as "-"
    regional_total = sum(r["evening_peak_demand_mw"] for r in nov22["regions"])
    assert regional_total == nov22["india"]["evening_peak_demand_mw"]


def test_parse_2026_states(nov22):
    states = {s["name"]: s for s in nov22["states"]}
    assert len(states) == 39
    assert states["Gujarat"]["max_demand_met_mw"] == 24185
    assert states["Gujarat"]["energy_met_mu"] == pytest.approx(431.2)
    assert states["J&K(UT) & Ladakh(UT)"]["energy_met_mu"] == pytest.approx(55.27)
    assert states["Bulk Consumer_NER ISTS"]["region_hint"] == "NER"


# ------------------------------------------------------------------ parser, Jan 2023 layout

def test_parse_2023_layout(jan01):
    assert jan01["report_date"] == date(2023, 1, 1)
    assert jan01["india"]["wind_mu"] == pytest.approx(78.81)
    assert jan01["india"]["peak_shortage_mw"] == 0
    assert jan01["india"]["energy_shortage_mu"] == pytest.approx(5.28)
    states = {s["name"]: s for s in jan01["states"]}
    assert states["Gujarat"]["max_demand_met_mw"] == 18088
    assert states["Punjab"]["drawal_schedule_mu"] == pytest.approx(30.53)


# ------------------------------------------------------------------ mirror mapping

def test_mirror_daily_mapping():
    row = {"date": "2026-11-22", "wind_gen_total_mu": "161.37", "wind_gen_sr_mu": "43.83",
           "wind_gen_er_mu": "", "evening_peak_demand_total_mw": "195361.0", "gen_res_mu": "838.21",
           "freq_pct_499_5005": "74.99"}
    old = dict(row, date="2017-12-31")
    reports = eg.mirror_daily_to_reports([row, old], since=date(2018, 1, 1))
    assert list(reports) == [date(2026, 11, 22)]
    rep = reports[date(2026, 11, 22)]
    assert rep["india"]["wind_mu"] == pytest.approx(161.37)
    assert rep["india"]["res_mu"] == pytest.approx(838.21)
    regions = {r["region_code"]: r for r in rep["regions"]}
    assert regions["SR"]["wind_mu"] == pytest.approx(43.83) and regions["ER"]["wind_mu"] is None


# ------------------------------------------------------------------ database

DB_URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setenv(config.DATABASE_URL_ENV, DB_URL)
    from pipeline.db import connect
    with connect() as c:
        c.execute("TRUNCATE hot.fact_daily_grid_state, mart.agg_daily_grid_region, mart.agg_daily_grid_india")
        c.execute("DELETE FROM core.dim_state_alias WHERE state_code IN "
                  "(SELECT state_code FROM core.dim_state WHERE state_code LIKE 'NEW%')")
        c.execute("DELETE FROM core.dim_state WHERE state_code LIKE 'NEW%'")
        c.commit()
        yield c


@needs_db
def test_load_file_maps_every_entity(conn, nov22):
    resolver = eg.StateResolver(conn)
    eg.load_reports(conn, resolver, {nov22["report_date"]: nov22}, config.GRID_SOURCE_DIRECT, date(2021, 1, 1))
    conn.commit()
    assert resolver.added == []                                   # every 2026 name is a known alias
    n_states, gj = conn.execute(
        "SELECT count(*), max(max_demand_met_mw) FILTER (WHERE state_code='GJ') FROM hot.fact_daily_grid_state"
    ).fetchone()
    assert (n_states, gj) == (39, 24185)
    assert conn.execute("SELECT count(*) FROM mart.agg_daily_grid_region").fetchone()[0] == 5
    assert conn.execute("SELECT wind_mu FROM mart.agg_daily_grid_india").fetchone()[0] == pytest.approx(161.37)


@needs_db
def test_direct_rows_win_over_mirror(conn, nov22):
    d = nov22["report_date"]
    resolver = eg.StateResolver(conn)
    eg.load_reports(conn, resolver, {d: nov22}, config.GRID_SOURCE_DIRECT, date(2021, 1, 1))
    fake = {"india": dict(nov22["india"], wind_mu=999.0), "regions": [], "states": []}
    eg.load_reports(conn, resolver, {d: fake}, config.GRID_SOURCE_MIRROR, date(2021, 1, 1))
    conn.commit()
    wind, src = conn.execute("SELECT wind_mu, source FROM mart.agg_daily_grid_india").fetchone()
    assert (wind, src) == (pytest.approx(161.37), config.GRID_SOURCE_DIRECT)


@needs_db
def test_new_entity_gets_region_of_row_above_and_dd_dnh_are_summed(conn):
    states = [
        {"name": "Gujarat", "region_hint": None, "max_demand_met_mw": 100.0, "energy_met_mu": 2.0},
        {"name": "New Smelter Ltd", "region_hint": None, "max_demand_met_mw": 50.0, "energy_met_mu": 1.0},
        {"name": "DD", "region_hint": None, "max_demand_met_mw": 300.0, "energy_met_mu": 7.0},
        {"name": "DNH", "region_hint": None, "max_demand_met_mw": 900.0, "energy_met_mu": 20.0},
    ]
    resolver = eg.StateResolver(conn)
    eg.load_reports(conn, resolver, {date(2022, 3, 1): {"states": states}}, config.GRID_SOURCE_MIRROR,
                    date(2021, 1, 1))
    conn.commit()
    assert resolver.added == ["New Smelter Ltd->NEW_SMELTER_LTD"]
    region = conn.execute("SELECT region FROM core.dim_state WHERE state_code='NEW_SMELTER_LTD'").fetchone()[0]
    dd = conn.execute("SELECT max_demand_met_mw, energy_met_mu FROM hot.fact_daily_grid_state "
                      "WHERE state_code='DD'").fetchone()
    assert region == "Western"
    assert dd == (1200, 27)


@needs_db
def test_direct_mode_downloads_each_day_once(conn, monkeypatch):
    calls = []
    data = (FIXTURES / "22.11.26_NLDC_PSP.xls").read_bytes()

    def fake_download(day):
        calls.append(day)
        return data if day == date(2026, 11, 22) else None    # 21st "not published"

    monkeypatch.setattr(eg, "download_psp", fake_download)
    monkeypatch.setattr(eg.time, "sleep", lambda s: None)
    days = [date(2026, 11, 21), date(2026, 11, 22)]
    _, note, missing = eg.run_direct(conn, days, date(2026, 11, 23))
    assert calls == days and missing == [date(2026, 11, 21)]

    calls.clear()
    eg.run_direct(conn, days, date(2026, 11, 23))
    assert calls == [date(2026, 11, 21)]                       # 22nd already loaded directly


@needs_db
def test_direct_days_catch_up_from_newest_loaded_day(conn):
    today = date(2026, 12, 20)
    add = lambda d, src: conn.execute(
        "INSERT INTO mart.agg_daily_grid_india (report_date, source) VALUES (%s, %s)", (d, src))

    # empty database: go back the full catch-up limit
    days = eg.direct_days(conn, today)
    assert days[-1] == date(2026, 12, 19) and len(days) == config.GRID_DIRECT_MAX_CATCHUP_DAYS

    # only mirror rows (lagging): start the day after the newest mirror day
    add(date(2026, 11, 20), config.GRID_SOURCE_MIRROR)
    assert eg.direct_days(conn, today)[0] == date(2026, 11, 21)

    # a direct load exists: start after it, even after a three-week break
    add(date(2026, 11, 25), config.GRID_SOURCE_DIRECT)
    days = eg.direct_days(conn, today)
    assert days[0] == date(2026, 11, 26) and days[-1] == date(2026, 12, 19) and len(days) == 24

    # recent direct load: still re-check at least the last week
    add(date(2026, 12, 19), config.GRID_SOURCE_DIRECT)
    assert eg.direct_days(conn, today)[0] == date(2026, 12, 13)

    # explicit --since wins
    assert eg.direct_days(conn, today, date(2026, 12, 1))[0] == date(2026, 12, 1)


# ------------------------------------------------------------------ mirror commit lookup

class _Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise eg.requests.HTTPError(f"{self.status_code} Client Error: rate limit exceeded")

    def json(self):
        return self._body


def test_mirror_sha_sends_token(monkeypatch):
    seen = {}

    def fake_get(url, headers=None, timeout=None):
        seen.update(headers or {})
        return _Resp(200, {"sha": "abc1234def"})

    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    monkeypatch.setattr(eg._session, "get", fake_get)
    assert eg._mirror_sha() == "abc1234def"
    assert seen["Authorization"] == "Bearer t0ken"


def test_mirror_sha_falls_back_to_main_on_rate_limit(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(eg._session, "get", lambda url, headers=None, timeout=None: _Resp(403))
    assert eg._mirror_sha() == "main"
