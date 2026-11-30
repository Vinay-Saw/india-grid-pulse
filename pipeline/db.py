"""Database helpers: one place that opens connections with the right settings."""

from contextlib import contextmanager

import psycopg

from pipeline.config import TIMEZONE, database_url


@contextmanager
def connect():
    """Open a Neon connection with the session time zone set to IST.

    Setting the time zone here means `ts_ist::date` and `current_date`
    always follow Indian calendar days in every query.
    """
    with psycopg.connect(database_url(), connect_timeout=30) as conn:
        conn.execute(f"SET TIME ZONE '{TIMEZONE}'")
        yield conn


def log_run_start(conn, job: str) -> int:
    row = conn.execute(
        "INSERT INTO ops.etl_run_log (job) VALUES (%s) RETURNING run_id", (job,)
    ).fetchone()
    conn.commit()
    return row[0]


def log_run_end(conn, run_id: int, status: str, *, loaded=0, rolled=0, deleted=0, message=None):
    conn.execute(
        """
        UPDATE ops.etl_run_log
           SET finished_at = now(), status = %s,
               rows_loaded = %s, rows_rolled = %s, rows_deleted = %s, message = %s
         WHERE run_id = %s
        """,
        (status, loaded, rolled, deleted, message, run_id),
    )
    conn.commit()
