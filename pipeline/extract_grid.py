"""Grid-India daily Power Supply Position (PSP) into the database.

Three modes, all writing the same tables:

    python -m pipeline.extract_grid mirror [--since YYYY-MM-DD]
        Reads the public Grid-Sentinel CSVs on GitHub (parsed copies of the same
        PSP reports). Used for history, and as a daily fallback. Works anywhere.

    python -m pipeline.extract_grid direct [--date YYYY-MM-DD | --since YYYY-MM-DD]
        Downloads the PSP spreadsheet from Grid-India and parses it. Grid-India
        refuses connections from outside India, so this runs on a PC in India.
        Without options it catches up: every day from the one after the newest
        report already in the database up to yesterday (at least the last
        GRID_DIRECT_LOOKBACK_DAYS days), so it can be run daily, weekly or
        whenever - nothing is skipped.

    python -m pipeline.extract_grid file PATH.xls [PATH.xls ...]
        Parses PSP spreadsheets already on disk.

Tables:
    mart.agg_daily_grid_india   All-India, one row per day (forever)
    mart.agg_daily_grid_region  NR/WR/SR/ER/NER per day (forever)
    hot.fact_daily_grid_state   state / entity per day (rolling HOT_YEARS)

Rows from Grid-India directly are never overwritten by mirror rows.
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from pipeline import config
from pipeline.db import connect, log_run_end, log_run_start

log = logging.getLogger("extract_grid")
IST = ZoneInfo(config.TIMEZONE)
REGIONS = ["NR", "WR", "SR", "ER", "NER"]
REGION_NAMES = {"NR": "Northern", "WR": "Western", "SR": "Southern", "ER": "Eastern", "NER": "North-Eastern"}

INDIA_COLS = [
    "evening_peak_demand_mw", "peak_shortage_mw", "energy_met_mu", "hydro_mu", "wind_mu",
    "solar_mu", "energy_shortage_mu", "max_demand_met_mw", "max_demand_time",
    "freq_in_band_pct", "coal_mu", "lignite_mu", "nuclear_mu", "gas_mu", "res_mu", "total_gen_mu",
]
REGION_COLS = [
    "evening_peak_demand_mw", "peak_shortage_mw", "energy_met_mu", "hydro_mu", "wind_mu",
    "solar_mu", "energy_shortage_mu", "max_demand_met_mw", "max_demand_time",
]
STATE_COLS = [
    "max_demand_met_mw", "shortage_at_peak_mw", "energy_met_mu",
    "drawal_schedule_mu", "od_ud_mu", "energy_shortage_mu",
]


# =========================================================================== helpers

def norm(text) -> str:
    """Lower-case, collapse whitespace: the key used for labels and aliases."""
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def num(value) -> float | None:
    """Parse a numeric cell; '-', '', 'NA' and text become None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", "")
    if s in ("", "-", "--", "na", "NA", "nan", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def hhmm(value) -> str | None:
    """Time cells come as '09:37' text or as an Excel day fraction."""
    if value is None or value == "":
        return None
    if isinstance(value, float) and 0 <= value < 1:
        minutes = round(value * 24 * 60)
        return f"{minutes // 60:02d}:{minutes % 60:02d}"
    s = str(value).strip()
    m = re.match(r"^(\d{1,2}):(\d{2})", s)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


# =========================================================================== direct: parse the spreadsheet

# Section A row labels -> field. Matched on the start of the normalised label.
_SECTION_A = [
    ("demand met during evening", "evening_peak_demand_mw"),
    ("demand met (mw) during evening", "evening_peak_demand_mw"),
    ("peak shortage", "peak_shortage_mw"),
    ("shoratge (mw) during", "peak_shortage_mw"),       # spelling used in 2026 reports
    ("shortage (mw) during", "peak_shortage_mw"),
    ("energy met", "energy_met_mu"),
    ("hydro gen", "hydro_mu"),
    ("wind gen", "wind_mu"),
    ("solar gen", "solar_mu"),
    ("energy shortage", "energy_shortage_mu"),
    ("maximum demand met", "max_demand_met_mw"),
    ("time of maximum demand", "max_demand_time"),
]
_SECTION_G = [
    ("coal", "coal_mu"), ("lignite", "lignite_mu"), ("hydro", None), ("nuclear", "nuclear_mu"),
    ("gas", "gas_mu"), ("res", "res_mu"), ("total", "total_gen_mu"),
]


def _rows(sheet) -> list[list]:
    return [sheet.row_values(r) for r in range(sheet.nrows)]


def _first_text(row) -> tuple[int, str]:
    for i, v in enumerate(row):
        if isinstance(v, str) and v.strip():
            return i, v
    return -1, ""


def _find_row(rows, prefix: str, start: int = 0) -> int:
    for r in range(start, len(rows)):
        if norm(_first_text(rows[r])[1]).startswith(prefix):
            return r
    return -1


def parse_psp_xls(data: bytes) -> dict:
    """Parse one Grid-India PSP spreadsheet (2023+ XLS format)."""
    import xlrd  # only needed for direct/file modes

    book = xlrd.open_workbook(file_contents=data)
    sheet = book.sheet_by_name("MOP_E") if "MOP_E" in book.sheet_names() else book.sheet_by_index(0)
    rows = _rows(sheet)

    # Report date: "Date of Reporting: 23-Nov-2026" covers the previous day.
    report_date = None
    for row in rows[:10]:
        cells = [str(c).strip() for c in row]
        for i, c in enumerate(cells):
            if norm(c).startswith("date of reporting"):
                for j in range(i + 1, len(row)):
                    if isinstance(row[j], float) and row[j] > 40000:   # Excel serial date
                        report_date = xlrd.xldate_as_datetime(row[j], book.datemode).date() - timedelta(days=1)
                        break
                if report_date:
                    break
                for nxt in cells[i + 1:] + [c.split(":", 1)[-1]]:
                    try:
                        report_date = datetime.strptime(nxt.strip(), "%d-%b-%Y").date() - timedelta(days=1)
                        break
                    except ValueError:
                        continue
        if report_date:
            break
    if report_date is None:
        raise ValueError("could not find 'Date of Reporting'")

    # ---- Section A: All India and regional
    a_start = _find_row(rows, "a. power supply")
    header_r = next(r for r in range(a_start, a_start + 4) if "NR" in [str(c).strip() for c in rows[r]])
    colmap = {str(c).strip(): i for i, c in enumerate(rows[header_r]) if str(c).strip() in REGIONS + ["TOTAL"]}
    india: dict = {}
    regions = {code: {} for code in REGIONS}
    b_start = _find_row(rows, "b. frequency", header_r)
    for r in range(header_r + 1, b_start):
        label = norm(_first_text(rows[r])[1])
        field = next((f for p, f in _SECTION_A if label.startswith(p)), None)
        if not field:
            continue
        conv = hhmm if field == "max_demand_time" else num
        india[field] = conv(rows[r][colmap["TOTAL"]])
        for code in REGIONS:
            regions[code][field] = conv(rows[r][colmap[code]])

    # ---- Section B: % of the day within the 49.90-50.05 Hz band
    for r in range(b_start + 1, b_start + 4):
        hdr = [norm(c) for c in rows[r]]
        if "49.9 - 50.05" in hdr:
            band_col = hdr.index("49.9 - 50.05")
            all_india = _find_row(rows, "all india", r + 1)
            india["freq_in_band_pct"] = num(rows[all_india][band_col])
            break

    # ---- Section C: states and other entities
    c_start = _find_row(rows, "c. power supply", b_start)
    d_start = _find_row(rows, "d. transnational", c_start)
    hdr_rows = [r for r in range(c_start + 1, c_start + 4) if any(norm(c) for c in rows[r])][:2]
    ncols = max(len(rows[r]) for r in hdr_rows)
    headers = [" ".join(norm(rows[r][c]) if c < len(rows[r]) else "" for r in hdr_rows).strip() for c in range(ncols)]
    name_col = next(i for i, h in enumerate(headers) if "states" in h)

    def col(*keywords, after: int = name_col) -> int | None:
        for i in range(after + 1, ncols):
            if all(k in headers[i] for k in keywords):
                return i
        return None

    c_max = col("max.demand") or col("met during")
    c_short = col("shortage", "maximum demand")
    c_energy = col("energy met")
    c_drawal = col("drawal")
    c_odud = col("od(+)")
    c_eshort = max(i for i in range(name_col + 1, ncols) if "energy" in headers[i] and "shortage" in headers[i])

    states, current_region = [], None
    for r in range(hdr_rows[-1] + 1, d_start):
        row = rows[r]
        region_cell = str(row[name_col - 1]).strip() if name_col > 0 else ""
        if region_cell in REGIONS:
            current_region = region_cell
        name = str(row[name_col]).strip()
        if not name or num(row[c_max]) is None:
            continue
        m = re.search(r"_(NR|WR|SR|ER|NER)\b", name)
        states.append({
            "name": name,
            "region_hint": m.group(1) if m else region_cell if region_cell in REGIONS else None,
            "max_demand_met_mw": num(row[c_max]),
            "shortage_at_peak_mw": num(row[c_short]) if c_short is not None else None,
            "energy_met_mu": num(row[c_energy]) if c_energy is not None else None,
            "drawal_schedule_mu": num(row[c_drawal]) if c_drawal is not None else None,
            "od_ud_mu": num(row[c_odud]) if c_odud is not None else None,
            "energy_shortage_mu": num(row[c_eshort]),
        })

    # ---- Section G: source-wise generation (All India column)
    g_start = _find_row(rows, "g. sourcewise", d_start)
    if g_start >= 0:
        g_hdr = next(r for r in range(g_start, g_start + 3) if "All India" in [str(c).strip() for c in rows[r]])
        g_col = [str(c).strip() for c in rows[g_hdr]].index("All India")
        for r in range(g_hdr + 1, g_hdr + 10):
            label = norm(_first_text(rows[r])[1])
            for prefix, field in _SECTION_G:
                if field and label.startswith(prefix):
                    india[field] = num(rows[r][g_col])
                    break

    return {
        "report_date": report_date,
        "india": india,
        "regions": [{"region_code": c, **regions[c]} for c in REGIONS],
        "states": states,
    }


# =========================================================================== direct: download

_session = requests.Session()
_session.headers["User-Agent"] = config.HTTP_USER_AGENT


def find_psp_url(day: date) -> str | None:
    """Locate the report on Grid-India's CDN. Files are published the day
    after, as files/grdw/<YYYY>/<MM>/<dd.mm.yy>_NLDC_PSP_<n>.xls, so list the prefix."""
    pub = day + timedelta(days=1)
    stem = day.strftime("%d.%m.%y")
    urls = []
    for folder in {(pub.year, pub.month), (day.year, day.month)}:
        prefix = f"files/grdw/{folder[0]}/{folder[1]:02d}/{stem}_NLDC_PSP"
        resp = _session.get(config.GRID_CDN_BASE, params={"list-type": "2", "prefix": prefix}, timeout=60)
        if resp.status_code != 200:
            continue
        try:
            keys = [e.text for e in ET.fromstring(resp.content).iter() if e.tag.endswith("Key") and e.text]
        except ET.ParseError:
            keys = re.findall(r"files/grdw/[^<\"']+_NLDC_PSP[^<\"']*", resp.text)
        urls += [f"{config.GRID_CDN_BASE}/{k}" for k in keys if k.lower().endswith((".xls", ".xlsx"))]
    return sorted(urls)[-1] if urls else None   # latest revision if several


def download_psp(day: date) -> bytes | None:
    url = find_psp_url(day)
    if not url:
        return None
    resp = _session.get(url, timeout=120)
    resp.raise_for_status()
    log.info("downloaded %s (%s bytes)", url, len(resp.content))
    return resp.content


# =========================================================================== mirror

def _mirror_sha() -> str:
    """Newest commit of the mirror, so both CSVs are read from the same snapshot.

    Unauthenticated GitHub API calls are limited to 60 an hour per IP, and
    GitHub's runners share IPs, so the workflow passes its own GITHUB_TOKEN.
    If the lookup still fails, read the CSVs from the `main` branch instead:
    raw.githubusercontent.com is not covered by that API limit.
    """
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        resp = _session.get(f"https://api.github.com/repos/{config.GRID_MIRROR_REPO}/commits/main",
                            headers=headers, timeout=60)
        resp.raise_for_status()
        return resp.json()["sha"]
    except requests.RequestException as exc:
        log.warning("mirror commit lookup failed (%s); reading the main branch instead", exc)
        return "main"


def _mirror_csv(sha: str, path: str) -> list[dict]:
    url = f"https://raw.githubusercontent.com/{config.GRID_MIRROR_REPO}/{sha}/{path}"
    resp = _session.get(url, timeout=180)
    resp.raise_for_status()
    return list(csv.DictReader(io.StringIO(resp.text)))


def mirror_daily_to_reports(rows: list[dict], since: date) -> dict[date, dict]:
    """study1_daily.csv rows -> {date: {"india": {...}, "regions": [...]}}."""
    out = {}
    for row in rows:
        d = date.fromisoformat(row["date"])
        if d < since:
            continue

        def g(name):
            return num(row.get(name))

        def region_vals(suffix: str) -> dict:
            return {
                "evening_peak_demand_mw": g(f"evening_peak_demand_{suffix}_mw"),
                "peak_shortage_mw": g(f"peak_shortage_{suffix}_mw"),
                "energy_met_mu": g(f"energy_met_{suffix}_mu"),
                "hydro_mu": g(f"hydro_gen_{suffix}_mu"),
                "wind_mu": g(f"wind_gen_{suffix}_mu"),
                "solar_mu": g(f"solar_gen_{suffix}_mu"),
                "energy_shortage_mu": g(f"energy_shortage_{suffix}_mu"),
                "max_demand_met_mw": g(f"max_demand_met_{suffix}_mw"),
                "max_demand_time": None,
            }

        india = region_vals("total") | {
            "freq_in_band_pct": g("freq_pct_499_5005"),
            "coal_mu": g("gen_coal_mu"), "lignite_mu": g("gen_lignite_mu"),
            "nuclear_mu": g("gen_nuclear_mu"), "gas_mu": g("gen_gas_mu"),
            "res_mu": g("gen_res_mu"), "total_gen_mu": g("gen_total_mu"),
        }
        out[d] = {
            "india": india,
            "regions": [{"region_code": c, **region_vals(c.lower())} for c in REGIONS],
            "states": [],
        }
    return out


def mirror_states_by_date(rows: list[dict], since: date) -> dict[date, list[dict]]:
    out: dict[date, list[dict]] = {}
    for row in rows:
        d = date.fromisoformat(row["date"])
        if d < since:
            continue
        out.setdefault(d, []).append({
            "name": row["state"],
            "region_hint": row.get("region") if row.get("region") in REGIONS else None,
            "max_demand_met_mw": num(row.get("max_demand_met_mw")),
            "shortage_at_peak_mw": num(row.get("shortage_max_demand_mw")),
            "energy_met_mu": num(row.get("energy_met_mu")),
            "drawal_schedule_mu": num(row.get("drawal_schedule_mu")),
            "od_ud_mu": num(row.get("od_ud_mu")),
            "energy_shortage_mu": num(row.get("energy_shortage_mu")),
        })
    return out


# =========================================================================== load

def bulk_upsert(conn, table: str, keys: list[str], cols: list[str], rows: list[tuple]) -> int:
    """COPY rows into a temp table, then one INSERT ... ON CONFLICT.
    Rows from Grid-India directly are never replaced by mirror rows. Caller commits."""
    if not rows:
        return 0
    all_cols = keys + cols + ["source"]
    stage = "stage_" + table.split(".")[-1]
    with conn.cursor() as cur:
        cur.execute(f"CREATE TEMP TABLE IF NOT EXISTS {stage} "
                    f"(LIKE {table} INCLUDING DEFAULTS) ON COMMIT DELETE ROWS")
        cur.execute(f"TRUNCATE {stage}")   # may hold rows from an earlier load in this transaction
        with cur.copy(f"COPY {stage} ({', '.join(all_cols)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(f"""
            INSERT INTO {table} ({", ".join(all_cols)}, loaded_at)
            SELECT {", ".join(all_cols)}, now() FROM {stage}
            ON CONFLICT ({", ".join(keys)}) DO UPDATE SET
                {", ".join(f"{c} = EXCLUDED.{c}" for c in cols + ["source"])}, loaded_at = now()
            WHERE {table}.source <> '{config.GRID_SOURCE_DIRECT}'
               OR EXCLUDED.source = '{config.GRID_SOURCE_DIRECT}'
        """)
        return cur.rowcount


class StateResolver:
    """Maps PSP names to state_code through core.dim_state_alias, adding new entities when needed."""

    def __init__(self, conn):
        self.conn = conn
        self.aliases = dict(conn.execute("SELECT alias, state_code FROM core.dim_state_alias").fetchall())
        name_to_code = {v: k for k, v in REGION_NAMES.items()}
        self.region_of = {code: name_to_code[region] for code, region in
                          conn.execute("SELECT state_code, region FROM core.dim_state").fetchall()}
        self.codes = set(self.region_of)
        self.added: list[str] = []

    def code(self, name: str, region_hint: str | None) -> str | None:
        key = norm(name)
        if key in self.aliases:
            return self.aliases[key]
        if not region_hint:
            log.warning("unknown grid entity %r with no region; skipped", name)
            return None
        code = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:16] or "UNKNOWN"
        base, n = code, 2
        while code in self.codes:
            code, n = f"{base}_{n}", n + 1
        self.conn.execute(
            "INSERT INTO core.dim_state (state_code, state_name, region, entity_type) VALUES (%s, %s, %s, 'entity')",
            (code, name, REGION_NAMES[region_hint]),
        )
        self.conn.execute("INSERT INTO core.dim_state_alias (alias, state_code) VALUES (%s, %s)", (key, code))
        self.aliases[key] = code
        self.codes.add(code)
        self.region_of[code] = region_hint
        self.added.append(f"{name}->{code}")
        log.warning("new grid entity %r added as %s (%s)", name, code, region_hint)
        return code


def merge_states(resolver: StateResolver, states: list[dict]) -> dict[str, dict]:
    """Resolve names to codes; sum rows that share a code (DD + DNH before June 2022)."""
    merged: dict[str, dict] = {}
    last_region = None
    for s in states:
        # A new entity's region: its own hint, else the region of the row above
        # (reports list each region's rows together).
        code = resolver.code(s["name"], s.get("region_hint") or last_region)
        if code is None:
            continue
        last_region = resolver.region_of.get(code, last_region)
        if code in merged:
            for c in STATE_COLS:
                a, b = merged[code].get(c), s.get(c)
                merged[code][c] = None if a is None and b is None else (a or 0) + (b or 0)
        else:
            merged[code] = {c: s.get(c) for c in STATE_COLS}
    return merged


def load_reports(conn, resolver: StateResolver, reports: dict[date, dict], source: str,
                 states_since: date) -> int:
    """Upsert many days at once: {report_date: {"india", "regions", "states"}}. Caller commits."""
    india_rows, region_rows, state_rows = [], [], []
    for d in sorted(reports):
        rep = reports[d]
        if rep.get("india"):
            india_rows.append((d, *[rep["india"].get(c) for c in INDIA_COLS], source))
        for reg in rep.get("regions") or []:
            region_rows.append((d, reg["region_code"], *[reg.get(c) for c in REGION_COLS], source))
        if d >= states_since:
            for code, vals in merge_states(resolver, rep.get("states") or []).items():
                state_rows.append((d, code, *[vals[c] for c in STATE_COLS], source))
    written = bulk_upsert(conn, "mart.agg_daily_grid_india", ["report_date"], INDIA_COLS, india_rows)
    written += bulk_upsert(conn, "mart.agg_daily_grid_region", ["report_date", "region_code"], REGION_COLS, region_rows)
    written += bulk_upsert(conn, "hot.fact_daily_grid_state", ["report_date", "state_code"], STATE_COLS, state_rows)
    return written


# =========================================================================== modes

def hot_cutoff(today: date) -> date:
    from pipeline.extract_weather import years_ago
    return years_ago(today, config.HOT_YEARS)


def run_mirror(conn, since: date, today: date) -> tuple[int, str]:
    sha = _mirror_sha()
    daily = mirror_daily_to_reports(_mirror_csv(sha, config.GRID_MIRROR_DAILY_CSV), since)
    states_since = max(since, hot_cutoff(today))
    states = mirror_states_by_date(_mirror_csv(sha, config.GRID_MIRROR_STATES_CSV), states_since)
    for d, st in states.items():
        daily.setdefault(d, {"india": {}, "regions": [], "states": []})["states"] = st

    resolver = StateResolver(conn)
    written = load_reports(conn, resolver, daily, config.GRID_SOURCE_MIRROR, states_since)
    conn.commit()
    latest = max(daily) if daily else None
    lag = (today - latest).days if latest else None
    note = (f"mirror@{sha[:7]} {since}..{latest}, {len(daily)} days, lag {lag} days"
            + (f", new entities: {', '.join(resolver.added)}" if resolver.added else ""))
    return written, note


def direct_days(conn, today: date, since: date | None = None) -> list[date]:
    """Days a direct run should cover, oldest first, ending yesterday.

    Starts the day after the newest report loaded straight from Grid-India
    (before the first direct load: the newest from any source), but always
    covers at least the last GRID_DIRECT_LOOKBACK_DAYS days (late or revised
    reports) and never reaches back more than GRID_DIRECT_MAX_CATCHUP_DAYS.
    Runs can therefore be irregular: a run after a three-week break loads all
    three weeks."""
    if since is None:
        direct, any_source = conn.execute(
            "SELECT max(report_date) FILTER (WHERE source = %s), max(report_date) "
            "FROM mart.agg_daily_grid_india", (config.GRID_SOURCE_DIRECT,)).fetchone()
        newest = direct or any_source
        since = newest + timedelta(days=1) if newest else today - timedelta(days=config.GRID_DIRECT_MAX_CATCHUP_DAYS)
        since = min(since, today - timedelta(days=config.GRID_DIRECT_LOOKBACK_DAYS))
        since = max(since, today - timedelta(days=config.GRID_DIRECT_MAX_CATCHUP_DAYS))
    yesterday = today - timedelta(days=1)
    return [since + timedelta(days=i) for i in range((yesterday - since).days + 1)]


def run_direct(conn, days: list[date], today: date, skip_loaded: bool = True) -> tuple[int, str, list[date]]:
    resolver = StateResolver(conn)
    written, loaded, missing = 0, [], []
    if skip_loaded:   # days already loaded straight from Grid-India need no new download
        have = {r[0] for r in conn.execute(
            "SELECT report_date FROM mart.agg_daily_grid_india WHERE source = %s AND report_date = ANY(%s)",
            (config.GRID_SOURCE_DIRECT, days)).fetchall()}
        days = [d for d in days if d not in have]
    for d in days:
        data = download_psp(d)
        if data is None:
            missing.append(d)
            continue
        report = parse_psp_xls(data)
        if report["report_date"] != d:
            log.warning("file for %s reports date %s", d, report["report_date"])
        written += load_reports(conn, resolver, {report["report_date"]: report},
                                config.GRID_SOURCE_DIRECT, hot_cutoff(today))
        conn.commit()
        loaded.append(report["report_date"])
        time.sleep(2)
    note = f"direct: loaded {[str(x) for x in loaded]}, not yet published {[str(x) for x in missing]}"
    return written, note, missing


def run_files(conn, paths: list[Path], today: date) -> tuple[int, str]:
    resolver = StateResolver(conn)
    written, dates = 0, []
    for p in paths:
        report = parse_psp_xls(p.read_bytes())
        written += load_reports(conn, resolver, {report["report_date"]: report},
                                config.GRID_SOURCE_DIRECT, hot_cutoff(today))
        conn.commit()
        dates.append(str(report["report_date"]))
    return written, f"files: {dates}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    m = sub.add_parser("mirror", help="load from the public Grid-Sentinel CSVs")
    m.add_argument("--since", type=date.fromisoformat, default=date.fromisoformat(config.GRID_HISTORY_START))
    d = sub.add_parser("direct", help="download from Grid-India (India server only)")
    g = d.add_mutually_exclusive_group()
    g.add_argument("--date", type=date.fromisoformat, help="load just this day (even if loaded before)")
    g.add_argument("--since", type=date.fromisoformat, help="catch up from this day instead of the newest in the database")
    f = sub.add_parser("file", help="parse PSP spreadsheets on disk")
    f.add_argument("paths", nargs="+", type=Path)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    today = datetime.now(IST).date()

    with connect() as conn:
        job = f"grid_{args.mode}"
        run_id = log_run_start(conn, job)
        status = "success"
        try:
            if args.mode == "mirror":
                written, note = run_mirror(conn, args.since, today)
            elif args.mode == "direct":
                days = [args.date] if args.date else direct_days(conn, today, args.since)
                log.info("direct: checking %s day(s), %s to %s", len(days),
                         days[0] if days else "-", days[-1] if days else "-")
                written, note, missing = run_direct(conn, days, today, skip_loaded=not args.date)
                if days:
                    note = f"{days[0]}..{days[-1]} " + note
                if today - timedelta(days=1) in missing:
                    status = "partial"   # yesterday's report not out yet; a later run picks it up
            else:
                written, note = run_files(conn, args.paths, today)
        except Exception as exc:
            conn.rollback()
            log_run_end(conn, run_id, "failed", message=f"{type(exc).__name__}: {exc}"[:1000])
            raise
        log_run_end(conn, run_id, status, loaded=written, message=note[:1000])

    log.info("%s %s: %s rows written (%s)", job, status, written, note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
