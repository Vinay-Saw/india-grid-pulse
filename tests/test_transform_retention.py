"""Tests for the summary refresh (sql/005) and retention (pipeline/retention.py).

Needs TEST_DATABASE_URL (a scratch Postgres with sql/*.sql applied).
"""

import os
from datetime import date, datetime, timedelta

import pytest

from pipeline import config, retention, transform
from pipeline.extract_weather import IST

DB_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set")
TODAY = date(2026, 11, 30)          # cutoff 2021-11-30: hourly before that day, states before Nov 2021


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setenv(config.DATABASE_URL_ENV, DB_URL)
    from pipeline.db import connect
    with connect() as c:
        c.execute("TRUNCATE hot.fact_hourly_hub_weather, mart.agg_daily_hub, "
                  "hot.fact_daily_grid_state, mart.agg_monthly_grid_state")
        c.commit()
        yield c


def add_day(conn, hub_id: int, day: date, solar_cf=0.5, wind_cf=0.6, hours=24, source="archive"):
    with conn.cursor() as cur:
        for h in range(hours):
            ts = datetime(day.year, day.month, day.day, h, tzinfo=IST)
            cur.execute(
                "INSERT INTO hot.fact_hourly_hub_weather (hub_id, ts_ist, ghi_wm2, wind_100m_ms, solar_cf, wind_cf, source) "
                "VALUES (%s, %s, 500, 8, %s, %s, %s)", (hub_id, ts, solar_cf, wind_cf, source))
    conn.commit()


def add_state_days(conn, code: str, first: date, n: int):
    with conn.cursor() as cur:
        for i in range(n):
            cur.execute("INSERT INTO hot.fact_daily_grid_state (report_date, state_code, max_demand_met_mw, "
                        "energy_met_mu, source) VALUES (%s, %s, %s, 10, 'mirror:grid-sentinel')",
                        (first + timedelta(days=i), code, 1000 + i))
    conn.commit()


# ------------------------------------------------------------------ summaries

def test_daily_summary_uses_capacity_in_effect_and_wind_scale(conn):
    add_day(conn, 1, date(2025, 1, 10), solar_cf=0.5)           # Bhadla 2,245 MW
    add_day(conn, 2, date(2024, 3, 1), solar_cf=0.25)           # Khavda 551 MW (before 11 Mar 2024)
    add_day(conn, 2, date(2024, 3, 20), solar_cf=0.25)          # Khavda 1,000 MW
    add_day(conn, 7, date(2025, 1, 10), wind_cf=0.6)            # Muppandal 1,500 MW, 0.6 x 1.8 capped at 1
    counts = transform.refresh(conn)
    assert counts["agg_daily_hub"] == 4
    got = dict(((r[0], r[1]), r[2:]) for r in conn.execute(
        "SELECT hub_id, day, est_solar_mwh, est_wind_mwh, capacity_factor, hours_count FROM mart.agg_daily_hub"))
    assert got[(1, date(2025, 1, 10))][0] == pytest.approx(24 * 0.5 * 2245)
    assert got[(2, date(2024, 3, 1))][0] == pytest.approx(24 * 0.25 * 551)
    assert got[(2, date(2024, 3, 20))][0] == pytest.approx(24 * 0.25 * 1000)
    assert got[(7, date(2025, 1, 10))][1] == pytest.approx(24 * 1500)
    assert got[(7, date(2025, 1, 10))][2] == pytest.approx(1.0)


def test_refresh_is_incremental(conn):
    add_day(conn, 1, date(2025, 1, 10))
    assert transform.refresh(conn)["agg_daily_hub"] == 1
    assert transform.refresh(conn)["agg_daily_hub"] == 0          # nothing changed
    conn.execute("UPDATE hot.fact_hourly_hub_weather SET solar_cf = 0.1, loaded_at = now() + interval '1 s'")
    conn.commit()
    assert transform.refresh(conn)["agg_daily_hub"] == 1          # detail changed -> re-summarised
    assert transform.refresh(conn, full=True)["agg_daily_hub"] == 1


def test_monthly_state_summary_only_complete_months(conn):
    add_state_days(conn, "GJ", date(2021, 10, 1), 31)
    counts = transform.refresh(conn)
    row = conn.execute("SELECT days_reported, days_in_month, peak_demand_mw, total_energy_mu "
                       "FROM mart.agg_monthly_grid_state").fetchone()
    assert counts["agg_monthly_grid_state"] == 1 and row == (31, 31, 1030, 310)


# ------------------------------------------------------------------ retention

def test_archive_then_purge_hourly(conn, tmp_path):
    add_day(conn, 1, date(2021, 11, 29))          # expired
    add_day(conn, 1, date(2021, 11, 30))          # kept (cutoff day)
    transform.refresh(conn)

    counts = retention.archive(conn, tmp_path, TODAY)
    assert counts["hourly"] == 24
    rows = retention.read_archive(tmp_path / "hourly" / "2021-11.csv.gz")
    assert len(rows) == 24 and rows[0]["ts_ist"].startswith("2021-11-29T00:00:00+05:30")

    first_bytes = (tmp_path / "hourly" / "2021-11.csv.gz").read_bytes()
    retention.archive(conn, tmp_path, TODAY)       # re-run: identical file, no churn
    assert (tmp_path / "hourly" / "2021-11.csv.gz").read_bytes() == first_bytes

    deleted = retention.purge(conn, tmp_path, TODAY)
    assert deleted["hourly"] == 24
    left = conn.execute("SELECT min((ts_ist AT TIME ZONE 'Asia/Kolkata')::date), count(*) "
                        "FROM hot.fact_hourly_hub_weather").fetchone()
    assert left == (date(2021, 11, 30), 24)
    assert conn.execute("SELECT count(*) FROM mart.agg_daily_hub WHERE day = '2021-11-29'").fetchone()[0] == 1

    transform.refresh(conn, full=True)            # a full rebuild must not touch purged days
    assert conn.execute("SELECT hours_count FROM mart.agg_daily_hub WHERE day = '2021-11-29'").fetchone()[0] == 24


def test_purge_refuses_without_archive_or_summary(conn, tmp_path):
    add_day(conn, 1, date(2021, 11, 29))
    transform.refresh(conn)
    assert retention.purge(conn, tmp_path, TODAY)["hourly"] == 0          # no archive file yet

    retention.archive(conn, tmp_path, TODAY)
    conn.execute("DELETE FROM mart.agg_daily_hub")
    conn.commit()
    assert retention.purge(conn, tmp_path, TODAY)["hourly"] == 0          # no summary
    assert conn.execute("SELECT count(*) FROM hot.fact_hourly_hub_weather").fetchone()[0] == 24


def test_grid_state_expires_by_whole_month(conn, tmp_path):
    add_state_days(conn, "GJ", date(2021, 10, 1), 31)    # whole month before Nov 2021: expires
    add_state_days(conn, "GJ", date(2021, 11, 1), 30)    # Nov 2021 contains the cutoff day: kept
    transform.refresh(conn)
    assert retention.archive(conn, tmp_path, TODAY)["grid_state"] == 31
    assert retention.purge(conn, tmp_path, TODAY)["grid_state"] == 31
    months = [r[0] for r in conn.execute(
        "SELECT DISTINCT date_trunc('month', report_date)::date FROM hot.fact_daily_grid_state")]
    assert months == [date(2021, 11, 1)]


def test_vacuum_runs_outside_a_transaction():
    # Regression: VACUUM inside the IST-session connection raised "cannot run
    # inside a transaction block" and failed the daily workflow.
    retention.vacuum(DB_URL)
