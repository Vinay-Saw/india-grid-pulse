"""Create or update the database schema by running every file in sql/ in order.

Every SQL file is written to be safe to re-run, so this script can be used
both for first-time setup and after adding new tables or views.

Usage:
    python -m scripts.setup_db
"""

from pathlib import Path

from pipeline.db import connect

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def main() -> None:
    files = sorted(SQL_DIR.glob("*.sql"))
    if not files:
        raise SystemExit(f"No .sql files found in {SQL_DIR}")

    with connect() as conn:
        for path in files:
            print(f"Running {path.name} ...")
            conn.execute(path.read_text(encoding="utf-8"))
            conn.commit()

        counts = conn.execute(
            """
            SELECT (SELECT count(*) FROM core.dim_energy_hub),
                   (SELECT count(*) FROM core.dim_state),
                   (SELECT count(*) FROM core.dim_date)
            """
        ).fetchone()
    print(f"Done. hubs={counts[0]} states={counts[1]} dates={counts[2]}")


if __name__ == "__main__":
    main()
