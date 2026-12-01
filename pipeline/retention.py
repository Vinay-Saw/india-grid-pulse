"""Rolling retention for the detail tables: archive, then purge, older than HOT_YEARS.

    python -m pipeline.retention archive    write archive/<table>/<YYYY-MM>.csv.gz for expired rows
    python -m pipeline.retention purge      delete expired rows that are summarised AND archived

Rules, so nothing is ever lost:
  * Hourly weather expires by whole day; a hub-day is deleted only if
    mart.agg_daily_hub has that day with the same hour count, and the archive
    file holds exactly the same number of rows for it.
  * Daily state grid rows expire by whole month (a monthly summary must never be
    rebuilt from a half-deleted month); a state-month is deleted only if
    mart.agg_monthly_grid_state has it with the same day count, and the archive
    holds the same number of rows.
  * Archive files are merged, sorted and written with a fixed gzip timestamp,
    so re-running produces identical bytes and no needless commits.
The daily workflow commits the archive files to the repo before it purges.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import logging
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

from pipeline import config
from pipeline.db import connect, log_run_end, log_run_start
from pipeline.extract_weather import years_ago

log = logging.getLogger("retention")
IST = ZoneInfo(config.TIMEZONE)
REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Spec:
    name: str
    table: str
    day_sql: str          # SQL expression giving the IST calendar day of a row
    key: tuple[str, ...]  # primary key columns
    cols: tuple[str, ...]
    by_month: bool        # expire whole months only


HOURLY = Spec(
    name="hourly",
    table="hot.fact_hourly_hub_weather",
    day_sql="(ts_ist AT TIME ZONE 'Asia/Kolkata')::date",
    key=("hub_id", "ts_ist"),
    cols=("hub_id", "ts_ist", "ghi_wm2", "dni_wm2", "cloud_pct", "temp_c", "wind_100m_ms",
          "solar_cf", "wind_cf", "source", "loaded_at"),
    by_month=False,
)
GRID_STATE = Spec(
    name="grid_state",
    table="hot.fact_daily_grid_state",
    day_sql="report_date",
    key=("report_date", "state_code"),
    cols=("report_date", "state_code", "max_demand_met_mw", "shortage_at_peak_mw", "energy_met_mu",
          "drawal_schedule_mu", "od_ud_mu", "energy_shortage_mu", "source", "loaded_at"),
    by_month=True,
)
SPECS = (HOURLY, GRID_STATE)


def cutoff(today: date) -> date:
    """Rows dated before this day are past the retention window."""
    return years_ago(today, config.HOT_YEARS)


def expire_before(spec: Spec, today: date) -> date:
    c = cutoff(today)
    return date(c.year, c.month, 1) if spec.by_month else c


# --------------------------------------------------------------------------- archive files

def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.astimezone(IST).isoformat()
    return str(v)


def archive_path(root: Path, spec: Spec, month: str) -> Path:
    return root / spec.name / f"{month}.csv.gz"


def read_archive(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with gzip.open(path, "rt", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_archive(path: Path, spec: Spec, rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: tuple(r[k] for k in spec.key))
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(spec.cols), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
        gz.write(buf.getvalue().encode("utf-8"))


def archive(conn, root: Path, today: date) -> dict[str, int]:
    """Write expired rows to monthly CSV.gz files, merging with what is already there."""
    written = {}
    for spec in SPECS:
        before = expire_before(spec, today)
        cur = conn.execute(
            f"SELECT {', '.join(spec.cols)}, to_char({spec.day_sql}, 'YYYY-MM') "
            f"FROM {spec.table} WHERE {spec.day_sql} < %s ORDER BY {', '.join(spec.key)}",
            (before,),
        )
        by_month: dict[str, list[dict]] = defaultdict(list)
        for row in cur:
            by_month[row[-1]].append({c: _fmt(v) for c, v in zip(spec.cols, row[:-1])})
        total = 0
        for month, rows in by_month.items():
            path = archive_path(root, spec, month)
            merged = {tuple(r[k] for k in spec.key): r for r in read_archive(path)}
            merged.update({tuple(r[k] for k in spec.key): r for r in rows})   # database wins
            write_archive(path, spec, list(merged.values()))
            total += len(rows)
        written[spec.name] = total
        log.info("archive %-10s rows before %s: %s in %s files", spec.name, before, total, len(by_month))
    return written


# --------------------------------------------------------------------------- purge

def _archived_counts(root: Path, spec: Spec, months: set[str]) -> dict[tuple, int]:
    """Rows per (group, day-or-month) found in the archive files."""
    counts: dict[tuple, int] = defaultdict(int)
    for month in months:
        for r in read_archive(archive_path(root, spec, month)):
            if spec is HOURLY:
                day = datetime.fromisoformat(r["ts_ist"]).astimezone(IST).date().isoformat()
                counts[(int(r["hub_id"]), day)] += 1
            else:
                counts[(r["state_code"], r["report_date"][:7])] += 1
    return counts


def purge(conn, root: Path, today: date) -> dict[str, int]:
    deleted = {}

    # Hourly weather: whole hub-days.
    before = expire_before(HOURLY, today)
    rows = conn.execute(
        f"""
        SELECT d.hub_id, d.day, d.n, a.hours_count
        FROM (SELECT hub_id, {HOURLY.day_sql} AS day, count(*) AS n
              FROM {HOURLY.table} WHERE {HOURLY.day_sql} < %s GROUP BY 1, 2) d
        LEFT JOIN mart.agg_daily_hub a ON a.hub_id = d.hub_id AND a.day = d.day
        """,
        (before,),
    ).fetchall()
    archived = _archived_counts(root, HOURLY, {r[1].strftime("%Y-%m") for r in rows})
    ok = [(hub, day) for hub, day, n, summary_n in rows
          if summary_n == n and archived.get((hub, day.isoformat())) == n]
    skipped = len(rows) - len(ok)
    n_del = 0
    for hub, day in ok:
        n_del += conn.execute(
            f"DELETE FROM {HOURLY.table} WHERE hub_id = %s AND {HOURLY.day_sql} = %s", (hub, day)
        ).rowcount
    deleted["hourly"] = n_del
    if skipped:
        log.warning("hourly: %s expired hub-days kept (summary or archive missing/mismatched)", skipped)

    # Daily grid states: whole state-months.
    before = expire_before(GRID_STATE, today)
    rows = conn.execute(
        """
        SELECT d.state_code, d.month, d.n, a.days_reported
        FROM (SELECT state_code, date_trunc('month', report_date)::date AS month, count(*) AS n
              FROM hot.fact_daily_grid_state WHERE report_date < %s GROUP BY 1, 2) d
        LEFT JOIN mart.agg_monthly_grid_state a ON a.state_code = d.state_code AND a.month = d.month
        """,
        (before,),
    ).fetchall()
    archived = _archived_counts(root, GRID_STATE, {r[1].strftime("%Y-%m") for r in rows})
    ok = [(code, month) for code, month, n, summary_n in rows
          if summary_n == n and archived.get((code, month.strftime("%Y-%m"))) == n]
    n_del = 0
    for code, month in ok:
        n_del += conn.execute(
            "DELETE FROM hot.fact_daily_grid_state WHERE state_code = %s "
            "AND date_trunc('month', report_date)::date = %s", (code, month)
        ).rowcount
    deleted["grid_state"] = n_del
    if len(rows) - len(ok):
        log.warning("grid_state: %s expired state-months kept (summary or archive missing/mismatched)",
                    len(rows) - len(ok))
    conn.commit()
    return deleted


def vacuum(database_url: str | None = None) -> None:
    """Let Postgres reuse the freed space.

    VACUUM cannot run inside a transaction, so this opens its own autocommit
    connection: `db.connect()` runs SET TIME ZONE first, which would already
    have opened one (the 1 Dec 2026 run failed exactly like that).
    """
    with psycopg.connect(database_url or config.database_url(), autocommit=True,
                         connect_timeout=30) as conn:
        for spec in SPECS:
            conn.execute(f"VACUUM (ANALYZE) {spec.table}")


# --------------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["archive", "purge"])
    parser.add_argument("--archive-dir", type=Path, default=REPO_ROOT / "archive")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    today = datetime.now(IST).date()

    with connect() as conn:
        run_id = log_run_start(conn, f"retention_{args.action}")
        try:
            if args.action == "archive":
                counts = archive(conn, args.archive_dir, today)
                conn.commit()
                log_run_end(conn, run_id, "success", loaded=sum(counts.values()),
                            message=f"cutoff {cutoff(today)}; archived {counts}")
            else:
                counts = purge(conn, args.archive_dir, today)
                log_run_end(conn, run_id, "success", deleted=sum(counts.values()),
                            message=f"cutoff {cutoff(today)}; deleted {counts}")
        except Exception as exc:
            conn.rollback()
            log_run_end(conn, run_id, "failed", message=f"{type(exc).__name__}: {exc}"[:1000])
            raise
    if args.action == "purge" and sum(counts.values()):
        vacuum()
    log.info("%s done: %s", args.action, counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
