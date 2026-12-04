"""Find a hospital's price file via its cms-hpt.txt.

Since 2024, CMS requires every hospital to host a plain-text file at
https://<hospital-website>/cms-hpt.txt that points to its machine-readable
price file. Format: blocks of "key: value" lines separated by blank lines, e.g.

    location-name: Example General Hospital
    source-page-url: https://example.org/price-transparency
    mrf-url: https://example.org/files/123456789_example-general_standardcharges.json
    contact-name: Jane Doe
    contact-email: pricing@example.org
"""

from __future__ import annotations

from urllib.parse import urljoin

import httpx

USER_AGENT = "mantis-price-transparency/0.1 (+open-source research project)"


def parse_cms_hpt(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            if current:
                entries.append(current)
                current = {}
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue  # tolerate junk lines
        key = key.strip().lower()
        # A new "location-name" also starts a new block, even without a blank line.
        if key == "location-name" and "location-name" in current:
            entries.append(current)
            current = {}
        current[key] = value.strip()
    if current:
        entries.append(current)
    return [e for e in entries if e.get("mrf-url")]


def discover_mrf_urls(website: str, client: httpx.Client) -> list[dict[str, str]]:
    url = urljoin(website.rstrip("/") + "/", "cms-hpt.txt")
    resp = client.get(url, follow_redirects=True, timeout=30)
    resp.raise_for_status()
    return parse_cms_hpt(resp.text)
