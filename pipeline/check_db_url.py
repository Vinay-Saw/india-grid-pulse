"""Check a pasted Neon connection string before the setup scripts save it.

Reads it from the CHECK_URL environment variable (so it never appears in the
process list), cleans common paste slips (spaces, quotes, a leading "psql" or
"NEON_DATABASE_URL="), rejects one pasted twice, and test-connects. Prints the
cleaned string on stdout only when it works; messages go to stderr and never
include the password. Exit code 0 = good.

    CHECK_URL=... python -m pipeline.check_db_url
"""

import os
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict


def clean(raw: str) -> str:
    u = raw.replace("\r", "").replace("\n", "").strip()
    for prefix in ("psql ", "NEON_DATABASE_URL=", "DATABASE_URL="):
        if u.startswith(prefix):
            u = u[len(prefix):].strip()
    return u.strip("'\"").strip()


def main() -> int:
    u = clean(os.environ.get("CHECK_URL", ""))
    if not u.startswith(("postgresql://", "postgres://")):
        print("   That doesn't start with postgresql:// - copy it from Neon > Connect.", file=sys.stderr)
        return 1
    if u.count("://") > 1:
        print("   It looks like it was pasted twice. Paste it once only.", file=sys.stderr)
        return 1
    try:
        info = conninfo_to_dict(u)
    except Exception as e:
        print(f"   Not a valid connection string ({str(e).splitlines()[0][:120]}).", file=sys.stderr)
        return 1
    try:
        with psycopg.connect(u, connect_timeout=20) as conn:
            conn.execute("SELECT 1")
    except Exception as e:
        msg = str(e).strip().splitlines()[0][:160] if str(e).strip() else type(e).__name__
        print(f"   Could not connect: {msg}", file=sys.stderr)
        if "timeout" in msg.lower() or "timed out" in msg.lower():
            print("   (Port 5432 may be blocked by a VPN, proxy or office network.)", file=sys.stderr)
        return 1
    print(f"   Connected to {info.get('host')} / {info.get('dbname')}", file=sys.stderr)
    print(u)
    return 0


if __name__ == "__main__":
    sys.exit(main())
