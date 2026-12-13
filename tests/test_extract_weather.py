"""Tests for the weather extractor.

Pure-function tests always run. Database tests run only when TEST_DATABASE_URL
points at a scratch Postgres that already has sql/*.sql applied, e.g.

    TEST_DATABASE_URL=postgresql://postgres@localhost/pulse_test pytest
"""

import os
from datetime import date, datetime, timedelta

import pytest

from pipeline import config, extract_weather as ew

IST = ew.IST


def payload(start: datetime, hours: int, ghi=500.0, wind=8.0, null_from: int | None = None,
            forecast: bool = False):
    """Build an Open-Meteo-shaped hourly payload (archive shape, or forecast shape with 80/120 m wind)."""
    times = [(start + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M") for i in range(hours)]

    def series(value):
        return [None if null_from is not None and i >= null_from else value for i in range(hours)]

    hourly = {
        "time": times,
        "shortwave_radiation": series(ghi),
        "direct_normal_irradiance": series(ghi * 1.2),
        "cloud_cover": series(10.0),
        "temperature_2m": series(30.0),
    }
    if forecast:
        hourly["wind_speed_80m"] = series(wind - 1)
        hourly["wind_speed_120m"] = series(wind + 1)
    else:
        hourly["wind_speed_100m"] = series(wind)
    return {"latitude": 27.54, "longitude": 71.91, "timezone": "Asia/Kolkata", "hourly": hourly}


# ------------------------------------------------------------------ formulas

def test_solar_cf():
    assert ew.solar_capacity_factor(None) is None
    assert ew.solar_capacity_factor(0) == 0
    assert ew.solar_capacity_factor(-5) == 0
    assert ew.solar_capacity_factor(1000) == pytest.approx(config.SOLAR_PERFORMANCE_RATIO)
    assert ew.solar_capacity_factor(2000) == 1.0


def test_wind_cf_power_curve():
    assert ew.wind_capacity_factor(None) is None
    assert ew.wind_capacity_factor(2.9) == 0.0
    assert ew.wind_capacity_factor(3.0) == 0.0
    assert ew.wind_capacity_factor(7.5) == pytest.approx(0.125)   # ((7.5-3)/9)^3
    assert ew.wind_capacity_factor(12.0) == 1.0
    assert ew.wind_capacity_factor(24.9) == 1.0
    assert ew.wind_capacity_factor(25.0) == 0.0                   # cut-out


# ------------------------------------------------------------------ parsing

def test_parse_drops_all_null_hours_and_future_hours():
    start = datetime(2026, 11, 28, 0, 0)
    p = payload(start, 72, null_from=60)
    cutoff = datetime(2026, 11, 30, 5, 0, tzinfo=IST)
    rows = ew.parse_payload(p, hub_id=1, source="forecast", not_after=cutoff)
    assert len(rows) == 54                          # 28th 00:00 .. 30th 05:00 inclusive
    first = rows[0]
    assert first[0] == 1
    assert first[1] == datetime(2026, 11, 28, 0, 0, tzinfo=IST)
    assert first[1].utcoffset() == timedelta(hours=5, minutes=30)
    assert first[-1] == "forecast"
    assert first[7] == pytest.approx(0.4)           # solar_cf at 500 W/m2
    assert first[8] == pytest.approx(((8 - 3) / 9) ** 3, abs=1e-4)


def test_parse_keeps_partially_null_hours():
    p = payload(datetime(2026, 1, 1), 2)
    p["hourly"]["cloud_cover"] = [None, None]
    rows = ew.parse_payload(p, 2, "archive")
    assert len(rows) == 2 and rows[0][4] is None


def test_forecast_wind_is_mean_of_80m_and_120m():
    rows = ew.parse_payload(payload(datetime(2026, 1, 1), 3, wind=8.0, forecast=True), 1, "forecast")
    assert [r[6] for r in rows] == [8.0, 8.0, 8.0]

    p = payload(datetime(2026, 1, 1), 2, forecast=True)
    p["hourly"]["wind_speed_120m"] = [None, None]
    assert [r[6] for r in ew.parse_payload(p, 1, "forecast")] == [7.0, 7.0]   # falls back to 80 m


def test_daily_windows_leave_no_gap():
    # newest archive day = today - ARCHIVE_DELAY_DAYS; oldest forecast day = today - FORECAST_PAST_DAYS
    assert config.FORECAST_PAST_DAYS >= config.ARCHIVE_DELAY_DAYS
    assert config.ARCHIVE_REFRESH_FROM_DAYS_AGO > config.ARCHIVE_DELAY_DAYS


def test_year_chunks_split_on_calendar_year():
    chunks = ew.year_chunks(date(2021, 11, 30), date(2023, 2, 1))
    assert chunks == [
        (date(2021, 11, 30), date(2021, 12, 31)),
        (date(2022, 1, 1), date(2022, 12, 31)),
        (date(2023, 1, 1), date(2023, 2, 1)),
    ]


def test_years_ago_handles_leap_day():
    assert ew.years_ago(date(2028, 2, 29), 5) == date(2023, 2, 28)


# ------------------------------------------------------------------ database

DB_URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setenv(config.DATABASE_URL_ENV, DB_URL)
    from pipeline.db import connect
    with connect() as c:
        c.execute("TRUNCATE hot.fact_hourly_hub_weather, ops.etl_run_log")
        c.commit()
        yield c


@needs_db
def test_upsert_is_idempotent_and_archive_wins(conn):
    start = datetime(2026, 11, 1)
    fc = ew.parse_payload(payload(start, 24, ghi=100), 1, "forecast")
    assert ew.upsert_rows(conn, fc) == 24
    assert ew.upsert_rows(conn, fc) == 24                 # same rows again: updated, not duplicated

    ar = ew.parse_payload(payload(start, 24, ghi=300), 1, "archive")
    ew.upsert_rows(conn, ar)
    ew.upsert_rows(conn, fc)                              # forecast must NOT overwrite archive
    count, src, ghi = conn.execute(
        "SELECT count(*), min(source), max(ghi_wm2) FROM hot.fact_hourly_hub_weather"
    ).fetchone()
    assert (count, src, ghi) == (24, "archive", 300)


@needs_db
def test_backfill_loads_skips_and_resumes(conn, monkeypatch):
    calls = []

    def fake_archive(hub, s, e):
        calls.append((hub["hub_id"], s, e))
        hours = ((e - s).days + 1) * 24
        return payload(datetime(s.year, s.month, s.day), hours)

    monkeypatch.setattr(ew, "fetch_archive", fake_archive)
    monkeypatch.setattr(ew.time, "sleep", lambda s: None)

    written, note = ew.run_backfill(conn, date(2025, 12, 20), date(2026, 1, 10), [1, 7], force=False)
    assert len(calls) == 4                                # 2 hubs x 2 calendar-year chunks
    assert written == 2 * 22 * 24

    calls.clear()
    written, note = ew.run_backfill(conn, date(2025, 12, 20), date(2026, 1, 10), [1, 7], force=False)
    assert calls == [] and written == 0 and "4 chunks skipped" in note


@needs_db
def test_daily_run(conn, monkeypatch):
    now = datetime.now(IST).replace(minute=0, second=0, microsecond=0)
    today = now.date()

    def fake_forecast(hub, past_days):
        start = datetime(today.year, today.month, today.day) - timedelta(days=past_days)
        return payload(start, (past_days + 1) * 24, forecast=True)   # includes future hours of today

    def fake_archive(hub, s, e):
        return payload(datetime(s.year, s.month, s.day), ((e - s).days + 1) * 24)

    monkeypatch.setattr(ew, "fetch_forecast", fake_forecast)
    monkeypatch.setattr(ew, "fetch_archive", fake_archive)
    monkeypatch.setattr(ew.time, "sleep", lambda s: None)

    _, _, partial = ew.run_daily(conn)
    assert partial is False
    future = conn.execute(
        "SELECT count(*) FROM hot.fact_hourly_hub_weather WHERE ts_ist > %s", (now,)
    ).fetchone()[0]
    hubs = conn.execute("SELECT count(DISTINCT hub_id) FROM hot.fact_hourly_hub_weather").fetchone()[0]
    sources = {r[0] for r in conn.execute("SELECT DISTINCT source FROM hot.fact_hourly_hub_weather")}
    assert future == 0
    assert hubs == 8
    assert sources == {"forecast", "archive"}


# ------------------------------------------------------------------ Open-Meteo quota

class _Resp:
    def __init__(self, status, text):
        self.status_code, self.text = status, text

    def json(self):
        return {}


def test_daily_quota_429_is_not_retried(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(url)
        return _Resp(429, '{"reason":"Daily API request limit exceeded. Please try again tomorrow.","error":true}')

    monkeypatch.setattr(ew._session, "get", fake_get)
    monkeypatch.setattr(ew.time, "sleep", lambda s: pytest.fail("should not wait on a daily quota"))
    with pytest.raises(ew.OpenMeteoQuotaExceeded):
        ew._get_json("https://example.test", {})
    assert len(calls) == 1


def test_minutely_429_is_still_retried(monkeypatch):
    responses = [_Resp(429, '{"reason":"Minutely API request limit exceeded."}'), _Resp(200, "{}")]
    monkeypatch.setattr(ew._session, "get", lambda url, params=None, timeout=None: responses.pop(0))
    monkeypatch.setattr(ew.time, "sleep", lambda s: None)
    assert ew._get_json("https://example.test", {}) == {}


class _FakeConn:
    def __init__(self):
        self.rolled_back = False

    def rollback(self):
        self.rolled_back = True


def test_daily_run_stops_as_partial_on_quota(monkeypatch):
    hubs = [{"hub_id": 1, "lat": 27.5, "lon": 71.9}, {"hub_id": 2, "lat": 10.0, "lon": 77.0}]
    monkeypatch.setattr(ew, "load_hubs", lambda conn: hubs)
    monkeypatch.setattr(ew.time, "sleep", lambda s: None)
    monkeypatch.setattr(ew, "upsert_rows", lambda conn, rows: len(rows))

    now = datetime.now(IST)
    start = datetime(now.year, now.month, now.day) - timedelta(days=1)

    def fake_forecast(hub, past_days):
        if hub["hub_id"] == 2:
            raise ew.OpenMeteoQuotaExceeded("Open-Meteo HTTP 429: daily limit")
        return payload(start, 24, forecast=True)

    monkeypatch.setattr(ew, "fetch_forecast", fake_forecast)
    conn = _FakeConn()
    written, note, partial = ew.run_daily(conn)
    assert partial is True
    assert written == 24          # hub 1's rows are kept
    assert "quota" in note and conn.rolled_back
