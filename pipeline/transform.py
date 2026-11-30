"""Refresh the summary tables from the detail tables.

    python -m pipeline.transform           incremental: only days/months whose detail changed
    python -m pipeline.transform --full    rebuild every summary that still has detail rows
                                           (run after editing core.hub_capacity or core.model_param)

The logic lives in SQL functions (sql/005_transform.sql) so it can also be run
straight from a SQL console: SELECT mart.refresh_agg_daily_hub();
"""

from __future__ import annotations

import argparse
import logging
import sys

from pipeline.db import connect, log_run_end, log_run_start

log = logging.getLogger("transform")


def refresh(conn, full: bool = False) -> dict[str, int]:
    hub = conn.execute("SELECT mart.refresh_agg_daily_hub(%s)", (full,)).fetchone()[0]
    state = conn.execute("SELECT mart.refresh_agg_monthly_grid_state(%s)", (full,)).fetchone()[0]
    conn.commit()
    return {"agg_daily_hub": hub, "agg_monthly_grid_state": state}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    with connect() as conn:
        run_id = log_run_start(conn, "transform")
        try:
            counts = refresh(conn, args.full)
        except Exception as exc:
            conn.rollback()
            log_run_end(conn, run_id, "failed", message=f"{type(exc).__name__}: {exc}"[:1000])
            raise
        log_run_end(conn, run_id, "success", rolled=sum(counts.values()),
                    message=f"{'full' if args.full else 'incremental'}: {counts}")
    log.info("summaries refreshed: %s", counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
