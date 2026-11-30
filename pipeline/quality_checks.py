"""Run the data-quality checks (ops.run_dq_checks) and fail loudly on problems.

    python -m pipeline.quality_checks

Prints one line per check. Exit code 1 if any check fails, so the GitHub
workflow turns red and GitHub emails the owner. Warnings do not fail the run.
Every result is kept in ops.dq_check_log for the pipeline-health dashboard.
"""

from __future__ import annotations

import sys

from pipeline.db import connect, log_run_end, log_run_start

ICON = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}


def main() -> int:
    with connect() as conn:
        run_id = log_run_start(conn, "quality_checks")
        results = conn.execute("SELECT * FROM ops.run_dq_checks()").fetchall()
        conn.commit()
        for name, status, observed, detail in results:
            print(f"{ICON[status]:4}  {name:30} {observed!s:>8}  {detail}")
        fails = [r[0] for r in results if r[1] == "fail"]
        warns = [r[0] for r in results if r[1] == "warn"]
        status = "failed" if fails else "partial" if warns else "success"
        log_run_end(conn, run_id, status, message=f"fail: {fails or '-'}; warn: {warns or '-'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
