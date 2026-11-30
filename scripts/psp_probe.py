"""One-off probe: which Indian power-data hosts can a GitHub runner reach?

Round 1 showed report.grid-india.in does not resolve from GitHub runners and
grid-india.in resets the connection. Round 2 checks DNS against several
public resolvers, then tries HTTPS to Grid-India (by name and by IP) and to
other official sources (CEA, NPP, Vidyut Pravah). Writes probe_out/summary.json
plus the first part of each page, so the parser source can be chosen.
"""

import json
import socket
import time
from pathlib import Path

import dns.resolver
import requests
import urllib3

urllib3.disable_warnings()
OUT = Path("probe_out")
HOSTS = [
    "report.grid-india.in", "webcdn.grid-india.in", "grid-india.in", "www.grid-india.in", "webapi.grid-india.in",
    "posoco.in", "cea.nic.in", "npp.gov.in", "vidyutpravah.in", "meritindia.in",
]
RESOLVERS = {"system": None, "google": "8.8.8.8", "cloudflare": "1.1.1.1", "quad9": "9.9.9.9"}
PAGES = [
    "https://webcdn.grid-india.in/?list-type=2&prefix=files/grdw/2026/11/27.11.26_NLDC_PSP",
    "https://webcdn.grid-india.in/?list-type=2&prefix=files/grdw/2026/11/",
    "https://grid-india.in/",
    "https://www.grid-india.in/",
    "https://grid-india.in/en/reports/daily-psp-report",
    "https://posoco.in/en/reports/daily-reports/",
    "https://cea.nic.in/daily-renewable-generation-report/?lang=en",
    "https://cea.nic.in/daily-generation-report/?lang=en",
    "https://npp.gov.in/",
    "https://vidyutpravah.in/",
    "https://report.grid-india.in/ReportData/Daily%20Report/PSP%20Report/2023-2024/June%202023/07.06.23_NLDC_PSP.pdf",
]
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}


def resolve(host: str, server: str | None) -> list[str] | str:
    try:
        if server is None:
            return sorted({ai[4][0] for ai in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})
        r = dns.resolver.Resolver(configure=False)
        r.nameservers = [server]
        r.lifetime = 8
        return sorted(a.to_text() for a in r.resolve(host, "A"))
    except Exception as exc:  # noqa: BLE001 - we want every failure recorded
        return f"ERR {type(exc).__name__}: {exc}"[:200]


def get(url: str, ip: str | None = None) -> dict:
    t0 = time.time()
    target, headers = url, dict(HEADERS)
    if ip:
        host = url.split("/")[2]
        target = url.replace(host, ip, 1)
        headers["Host"] = host
    try:
        r = requests.get(target, headers=headers, timeout=30, verify=ip is None, allow_redirects=True)
        return {"status": r.status_code, "type": r.headers.get("content-type"), "bytes": len(r.content),
                "seconds": round(time.time() - t0, 2), "final_url": r.url, "_content": r.content}
    except Exception as exc:  # noqa: BLE001
        return {"status": None, "error": f"{type(exc).__name__}: {exc}"[:300], "seconds": round(time.time() - t0, 2)}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    summary = {"dns": {}, "http": []}

    for host in HOSTS:
        summary["dns"][host] = {name: resolve(host, srv) for name, srv in RESOLVERS.items()}
        print("dns", host, summary["dns"][host])

    for i, url in enumerate(PAGES):
        res = get(url)
        content = res.pop("_content", b"")
        if content:
            (OUT / f"page_{i}.bin").write_bytes(content[:1_500_000])
        res["url"] = url
        summary["http"].append(res)
        print("http", url, res.get("status"), res.get("bytes"), res.get("error", ""))

        if res.get("status") is None:  # retry by IP from a public resolver, if one answers
            host = url.split("/")[2]
            for srv in ("8.8.8.8", "1.1.1.1"):
                ips = resolve(host, srv)
                if isinstance(ips, list) and ips:
                    res2 = get(url, ip=ips[0])
                    c2 = res2.pop("_content", b"")
                    if c2:
                        (OUT / f"page_{i}_via_ip.bin").write_bytes(c2[:1_500_000])
                    res2.update(url=url, via_ip=ips[0], resolver=srv)
                    summary["http"].append(res2)
                    print("  via ip", ips[0], res2.get("status"), res2.get("bytes"), res2.get("error", ""))
                    break
        time.sleep(1)

    (OUT / "summary.json").write_text(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
