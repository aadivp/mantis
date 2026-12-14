"""Check which hospital-system websites publish a readable cms-hpt.txt.

Usage:  .venv/bin/python scripts/probe_cms_hpt.py www.inova.org www.medstarhealth.org ...

Prints every location each site lists, with its price-file URL, so you can copy
exact location names into config/hospitals.yaml.
"""

from __future__ import annotations

import json
import sys

import httpx
from mantis.ingest.discover import USER_AGENT, parse_cms_hpt


def probe(host: str, client: httpx.Client) -> dict:
    for base in (f"https://{host}", f"https://www.{host}" if not host.startswith("www.") else None):
        if base is None:
            continue
        url = f"{base}/cms-hpt.txt"
        try:
            resp = client.get(url, follow_redirects=True, timeout=30)
        except httpx.HTTPError as exc:
            last = f"{type(exc).__name__}"
            continue
        if resp.status_code != 200:
            last = f"HTTP {resp.status_code}"
            continue
        entries = parse_cms_hpt(resp.text)
        if entries:
            return {"host": host, "url": url, "status": "ok",
                    "locations": [{"name": e.get("location-name", "").strip(),
                                   "mrf_url": e["mrf-url"]} for e in entries]}
        last = "no mrf-url entries (blocked page or bad format)"
    return {"host": host, "status": "failed", "reason": last}


def main() -> None:
    with httpx.Client(headers={"User-Agent": USER_AGENT}) as client:
        for host in sys.argv[1:]:
            print(json.dumps(probe(host, client)), flush=True)


if __name__ == "__main__":
    main()
