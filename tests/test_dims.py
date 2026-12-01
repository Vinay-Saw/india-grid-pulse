"""Tests for the dimension seed (sql/002_dims.sql) and the dashboard hub view.

Needs TEST_DATABASE_URL (a scratch Postgres with sql/*.sql applied).
"""

import os
from pathlib import Path

import psycopg
import pytest

DB_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="TEST_DATABASE_URL not set")
SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def test_every_hub_has_a_unique_short_name():
    with psycopg.connect(DB_URL) as conn:
        rows = conn.execute(
            "SELECT hub_name, hub_short_name FROM core.dim_energy_hub ORDER BY hub_id").fetchall()
    shorts = [s for _, s in rows]
    assert len(rows) == 8
    assert all(shorts), rows
    assert len(set(shorts)) == len(shorts)
    for full, short in rows:
        assert len(short) <= 12, short
        assert short.split()[0] in full, (full, short)   # short name is recognisable from the full name


def test_short_name_kept_on_rerun_and_exposed_to_dashboard():
    with psycopg.connect(DB_URL) as conn:
        conn.execute("UPDATE core.dim_energy_hub SET hub_short_name = 'Rewa UMSP' WHERE hub_id = 6")
        conn.execute((SQL_DIR / "002_dims.sql").read_text(encoding="utf-8"))
        kept = conn.execute("SELECT hub_short_name FROM core.dim_energy_hub WHERE hub_id = 6").fetchone()[0]
        cols = [r[0] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'dash_hub_daily' ORDER BY ordinal_position")]
        conn.rollback()
    assert kept == "Rewa UMSP"
    assert cols.index("hub_short") == cols.index("hub") + 1
