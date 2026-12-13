"""Hourly weather for each renewable hub, from Open-Meteo into hot.fact_hourly_hub_weather.

Two modes:

    python -m pipeline.extract_weather daily
        - last FORECAST_PAST_DAYS days + today's finished hours from the forecast API
        - re-pulls days 14..6 ago from the ERA5 archive, replacing forecast values

    python -m pipeline.extract_weather backfill [--start YYYY-MM-DD] [--end YYYY-MM-DD] [--hubs 1,2]
        - ERA5 archive, one request per hub per calendar year
        - default range: HOT_YEARS back from today until ARCHIVE_DELAY_DAYS ago
        - commits after every chunk, and skips chunks already loaded, so a
          timed-out run can simply be started again

Every write is an upsert, and archive rows are never overwritten by forecast rows.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

from pipeline import config
from pipeline.db import connect, log_run_end, log_run_start

log = logging.getLogger("extract_weather")
IST = ZoneInfo(config.TIMEZONE)

COLUMNS = [
    "hub_id", "ts_ist", "ghi_wm2", "dni_wm2", "cloud_pct", "temp_c",
    "wind_100m_ms", "solar_cf", "wind_cf", "source",
]
WEATHER_COLUMNS = list(config.OPEN_METEO_VAR_TO_COLUMN.values())


# --------------------------------------------------------------------------- formulas

def solar_capacity_factor(ghi_wm2: float | None) -> float | None:
    """Share of nameplate a PV plant would produce: GHI / 1000 W/m2 x performance ratio."""
    if ghi_wm2 is None:
        return None
    cf = max(ghi_wm2, 0.0) / 1000.0 * config.SOLAR_PERFORMANCE_RATIO
    return round(min(cf, 1.0), 4)


def wind_capacity_factor(speed_ms: float | None) -> float | None:
    """Generic turbine power curve on 100 m wind speed: cubic from cut-in to rated."""
    if speed_ms is None:
        return None
    if speed_ms < config.WIND_CUT_IN_MS or speed_ms >= config.WIND_CUT_OUT_MS:
        return 0.0
    if speed_ms >= config.WIND_RATED_MS:
        return 1.0
    span = config.WIND_RATED_MS - config.WIND_CUT_IN_MS
    return round(((speed_ms - config.WIND_CUT_IN_MS) / span) ** 3, 4)


# --------------------------------------------------------------------------- API

_session = requests.Session()
_session.headers["User-Agent"] = config.HTTP_USER_AGENT


class OpenMeteoQuotaExceeded(RuntimeError):
    """Open-Meteo's free daily or hourly request limit is used up for this IP.

    GitHub's runners share IP addresses with many other users, so this can
    happen even though this pipeline itself makes only a few dozen requests a
    day. Retrying within minutes cannot help, so the caller is told at once.
    """


def _is_quota_exhausted(resp: requests.Response) -> bool:
    if resp.status_code != 429:
        return False
    text = resp.text.lower()
    return "daily api request limit" in text or "hourly api request limit" in text


def _get_json(url: str, params: dict, retries: int = 4) -> dict:
    """GET with backoff on rate limits and server errors."""
    for attempt in range(retries + 1):
        resp = _session.get(url, params=params, timeout=config.HTTP_TIMEOUT_SECONDS)
        if resp.status_code == 200:
            return resp.json()
        if _is_quota_exhausted(resp):
            raise OpenMeteoQuotaExceeded(f"Open-Meteo HTTP 429: {resp.text[:300]}")
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            wait = 15 * 2 ** attempt
            log.warning("HTTP %s from Open-Meteo, retrying in %ss", resp.status_code, wait)
            time.sleep(wait)
            continue
        raise RuntimeError(f"Open-Meteo HTTP {resp.status_code}: {resp.text[:300]}")
    raise RuntimeError("unreachable")


def _base_params(hub: dict, variables: list[str]) -> dict:
    return {
        "latitude": float(hub["lat"]),
        "longitude": float(hub["lon"]),
        "hourly": ",".join(variables),
        "timezone": config.TIMEZONE,
        "wind_speed_unit": "ms",
    }


def fetch_forecast(hub: dict, past_days: int) -> dict:
    params = _base_params(hub, config.OPEN_METEO_FORECAST_VARS) | {
        "past_days": past_days, "forecast_days": 1,
    }
    return _get_json(config.OPEN_METEO_FORECAST_URL, params)


def fetch_archive(hub: dict, start: date, end: date) -> dict:
    params = _base_params(hub, config.OPEN_METEO_ARCHIVE_VARS) | {
        "start_date": start.isoformat(), "end_date": end.isoformat(),
    }
    return _get_json(config.OPEN_METEO_ARCHIVE_URL, params)


# --------------------------------------------------------------------------- transform

def _wind_100m_from_80_120(hourly: dict, n: int) -> list[float | None]:
    """Forecast API: estimate 100 m wind as the mean of 80 m and 120 m (one if the other is missing)."""
    w80 = hourly.get("wind_speed_80m") or [None] * n
    w120 = hourly.get("wind_speed_120m") or [None] * n
    out = []
    for a, b in zip(w80, w120):
        present = [v for v in (a, b) if v is not None]
        out.append(round(sum(present) / len(present), 2) if present else None)
    return out


def parse_payload(payload: dict, hub_id: int, source: str, not_after: datetime | None = None) -> list[tuple]:
    """Turn an Open-Meteo hourly payload into table rows.

    Hours where every weather variable is null (future hours, or ERA5 not yet
    published) are dropped. `not_after` drops hours later than that moment.
    """
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    n = len(times)
    series = {
        col: (hourly.get(var) or [None] * n)
        for var, col in config.OPEN_METEO_VAR_TO_COLUMN.items()
    }
    if "wind_speed_100m" not in hourly:
        series["wind_100m_ms"] = _wind_100m_from_80_120(hourly, n)

    rows = []
    for i, t in enumerate(times):
        ts = datetime.fromisoformat(t).replace(tzinfo=IST)
        if not_after is not None and ts > not_after:
            continue
        values = {col: series[col][i] for col in WEATHER_COLUMNS}
        if all(v is None for v in values.values()):
            continue
        rows.append((
            hub_id, ts,
            values["ghi_wm2"], values["dni_wm2"], values["cloud_pct"],
            values["temp_c"], values["wind_100m_ms"],
            solar_capacity_factor(values["ghi_wm2"]),
            wind_capacity_factor(values["wind_100m_ms"]),
            source,
        ))
    return rows


# --------------------------------------------------------------------------- load

_UPSERT_SQL = f"""
INSERT INTO hot.fact_hourly_hub_weather ({", ".join(COLUMNS)})
SELECT {", ".join(COLUMNS)} FROM stage_weather
ON CONFLICT (hub_id, ts_ist) DO UPDATE SET
    {", ".join(f"{c} = EXCLUDED.{c}" for c in COLUMNS[2:])},
    loaded_at = now()
WHERE hot.fact_hourly_hub_weather.source <> 'archive' OR EXCLUDED.source = 'archive'
"""


def upsert_rows(conn, rows: list[tuple]) -> int:
    """Bulk-load rows with COPY into a temp table, then upsert. Commits."""
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE IF NOT EXISTS stage_weather "
            "(LIKE hot.fact_hourly_hub_weather INCLUDING DEFAULTS) ON COMMIT DELETE ROWS"
        )
        cur.execute("TRUNCATE stage_weather")   # may hold rows from an earlier load in this transaction
        with cur.copy(f"COPY stage_weather ({', '.join(COLUMNS)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(_UPSERT_SQL)
        written = cur.rowcount
    conn.commit()
    return written


def load_hubs(conn, only: list[int] | None = None) -> list[dict]:
    rows = conn.execute(
        "SELECT hub_id, hub_name, lat, lon FROM core.dim_energy_hub ORDER BY hub_id"
    ).fetchall()
    hubs = [{"hub_id": r[0], "hub_name": r[1], "lat": r[2], "lon": r[3]} for r in rows]
    if only:
        hubs = [h for h in hubs if h["hub_id"] in only]
    return hubs


def archive_rows_present(conn, hub_id: int, start: date, end: date) -> int:
    return conn.execute(
        """
        SELECT count(*) FROM hot.fact_hourly_hub_weather
        WHERE hub_id = %s AND source = 'archive'
          AND ts_ist >= %s::date AND ts_ist < (%s::date + 1)
        """,
        (hub_id, start, end),
    ).fetchone()[0]


# --------------------------------------------------------------------------- modes

def year_chunks(start: date, end: date) -> list[tuple[date, date]]:
    """Split [start, end] at calendar-year boundaries."""
    chunks, cur = [], start
    while cur <= end:
        chunk_end = min(date(cur.year, 12, 31), end)
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks


def years_ago(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year - years, day=28)


def run_daily(conn) -> tuple[int, str, bool]:
    """Returns (rows written, note, partial).

    If Open-Meteo's request quota for this IP is used up, the rows already
    fetched are kept and the run is reported as partial instead of failing the
    whole workflow: the next scheduled run (or the backup run) fills the gap,
    and the weather-freshness data-quality check still fails if weather stays
    stale for more than a day.
    """
    progress = {"rows": 0, "notes": []}
    try:
        _run_daily(conn, progress)
    except OpenMeteoQuotaExceeded as exc:
        conn.rollback()  # rows already upserted were committed hub by hub
        progress["notes"].append(
            f"stopped early, Open-Meteo quota used up on this runner ({exc}); next run catches up")
        log.warning("Open-Meteo quota used up on this runner; keeping %s rows already written",
                    progress["rows"])
        return progress["rows"], "; ".join(progress["notes"]), True
    return progress["rows"], "; ".join(progress["notes"]), False


def _run_daily(conn, progress: dict) -> None:
    now_ist = datetime.now(IST).replace(minute=0, second=0, microsecond=0)
    today = now_ist.date()
    hubs = load_hubs(conn)

    for hub in hubs:
        payload = fetch_forecast(hub, config.FORECAST_PAST_DAYS)
        rows = parse_payload(payload, hub["hub_id"], "forecast", not_after=now_ist)
        progress["rows"] += upsert_rows(conn, rows)
        time.sleep(config.FORECAST_PAUSE_SECONDS)
    progress["notes"].append(f"forecast: {len(hubs)} hubs")

    refresh_start = today - timedelta(days=config.ARCHIVE_REFRESH_FROM_DAYS_AGO)
    refresh_end = today - timedelta(days=config.ARCHIVE_DELAY_DAYS)
    for hub in hubs:
        payload = fetch_archive(hub, refresh_start, refresh_end)
        rows = parse_payload(payload, hub["hub_id"], "archive")
        progress["rows"] += upsert_rows(conn, rows)
        time.sleep(config.ARCHIVE_PAUSE_SECONDS)
    progress["notes"].append(f"archive refresh {refresh_start}..{refresh_end}")


def run_backfill(conn, start: date, end: date, hub_ids: list[int] | None, force: bool) -> tuple[int, str]:
    hubs = load_hubs(conn, hub_ids)
    chunks = year_chunks(start, end)
    total, skipped, fetched = 0, 0, 0

    for hub in hubs:
        for c_start, c_end in chunks:
            expected = ((c_end - c_start).days + 1) * 24
            have = archive_rows_present(conn, hub["hub_id"], c_start, c_end)
            if not force and have >= expected * 0.98:
                skipped += 1
                log.info("skip  hub %s %s..%s (%s/%s rows already loaded)",
                         hub["hub_id"], c_start, c_end, have, expected)
                continue
            payload = fetch_archive(hub, c_start, c_end)
            rows = parse_payload(payload, hub["hub_id"], "archive")
            written = upsert_rows(conn, rows)
            total += written
            fetched += 1
            log.info("load  hub %s %-30s %s..%s  %5s rows",
                     hub["hub_id"], hub["hub_name"], c_start, c_end, written)
            time.sleep(config.ARCHIVE_PAUSE_SECONDS)

    note = f"{start}..{end}, {len(hubs)} hubs, {fetched} requests, {skipped} chunks skipped"
    return total, note


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("daily", help="forecast for recent days + ERA5 refresh")
    bf = sub.add_parser("backfill", help="ERA5 history in yearly chunks")
    bf.add_argument("--start", type=date.fromisoformat)
    bf.add_argument("--end", type=date.fromisoformat)
    bf.add_argument("--hubs", help="comma-separated hub_ids, default all")
    bf.add_argument("--force", action="store_true", help="re-download chunks already loaded")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    today = datetime.now(IST).date()

    if args.mode == "backfill":
        start = args.start or years_ago(today, config.HOT_YEARS)
        end = args.end or today - timedelta(days=config.ARCHIVE_DELAY_DAYS)
        if start > end:
            parser.error(f"start {start} is after end {end}")
        hub_ids = [int(x) for x in args.hubs.split(",")] if args.hubs else None

    with connect() as conn:
        job = f"weather_{args.mode}"
        run_id = log_run_start(conn, job)
        try:
            partial = False
            if args.mode == "daily":
                written, note, partial = run_daily(conn)
            else:
                written, note = run_backfill(conn, start, end, hub_ids, args.force)
        except Exception as exc:
            conn.rollback()
            log_run_end(conn, run_id, "failed", message=f"{type(exc).__name__}: {exc}"[:1000])
            raise
        log_run_end(conn, run_id, "partial" if partial else "success", loaded=written, message=note[:1000])

    log.info("%s finished: %s rows written (%s)", job, written, note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
