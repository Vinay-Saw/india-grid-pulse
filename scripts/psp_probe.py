"""One-off probe: can a GitHub runner download Grid-India PSP reports, and in what formats?

Tries the known URL pattern (PDF, XLS, XLSX) for sample dates across 2021-2026,
plus a few listing pages, and writes the files and a summary.json to probe_out/.
Used once to design the parser; not part of the daily pipeline.
"""

import json
import time
from datetime import date
from pathlib import Path

import requests

OUT = Path("probe_out")
BASE = "https://report.grid-india.in/ReportData/Daily%20Report/PSP%20Report"
DATES = [
    date(2021, 12, 1), date(2022, 6, 11), date(2023, 6, 7), date(2024, 1, 15),
    date(2024, 6, 15), date(2025, 1, 15), date(2025, 6, 15), date(2026, 1, 15),
    date(2026, 6, 15), date(2026, 11, 27), date(2026, 11, 28), date(2026, 11, 29),
]
LISTING_PAGES = [
    "https://report.grid-india.in/",
    "https://report.grid-india.in/index.php?p=Daily+Report/PSP+Report",
    f"{BASE}/",
    "https://grid-india.in/en/reports/daily-psp-report",
]
HEADERS = {"User-Agent": "Mozilla/5.0 (india-grid-pulse probe; github.com/Vinay-Saw/india-grid-pulse)"}


def fy_folder(d: date) -> str:
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{start + 1}"


def report_urls(d: date) -> dict[str, str]:
    folder = f"{BASE}/{fy_folder(d)}/{d.strftime('%B')}%20{d.year}"
    stem = f"{d.strftime('%d.%m.%y')}_NLDC_PSP"
    return {ext: f"{folder}/{stem}.{ext}" for ext in ("pdf", "xls", "xlsx")}


def fetch(url: str) -> dict:
    t0 = time.time()
    try:
        r = requests.get(url, headers=HEADERS, timeout=60, allow_redirects=True)
        return {"url": url, "status": r.status_code, "type": r.headers.get("content-type"),
                "bytes": len(r.content), "seconds": round(time.time() - t0, 2),
                "final_url": r.url, "_content": r.content}
    except requests.RequestException as exc:
        return {"url": url, "status": None, "error": f"{type(exc).__name__}: {exc}"[:300],
                "seconds": round(time.time() - t0, 2)}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    summary = []

    for d in DATES:
        for ext, url in report_urls(d).items():
            res = fetch(url)
            content = res.pop("_content", b"")
            looks_real = res.get("status") == 200 and not content[:200].lower().lstrip().startswith(b"<")
            if looks_real:
                (OUT / f"{d.isoformat()}_psp.{ext}").write_bytes(content)
            res.update(date=d.isoformat(), ext=ext, saved=looks_real)
            summary.append(res)
            print(res["date"], ext, res.get("status"), res.get("bytes"), res.get("error", ""))
            time.sleep(1)

    for i, url in enumerate(LISTING_PAGES):
        res = fetch(url)
        content = res.pop("_content", b"")
        if content:
            (OUT / f"listing_{i}.html").write_bytes(content[:2_000_000])
        res.update(kind="listing")
        summary.append(res)
        print("listing", url, res.get("status"), res.get("bytes"), res.get("error", ""))
        time.sleep(1)

    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
