"""Download a price file to disk, streaming (files can be tens of GB).

Also accepts local paths, which is how the demo fixtures and tests work.
Handles .zip and .gz wrappers, which some hospitals use.
"""

from __future__ import annotations

import gzip
import hashlib
import re
import shutil
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx

from .discover import USER_AGENT


def fetch(source: str, dest_dir: Path, client: httpx.Client | None = None) -> Path:
    """Return a local path to the (decompressed) price file."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    parsed = urlparse(source)

    if parsed.scheme in ("http", "https"):
        name = Path(parsed.path).name or "mrf"
        # Hash the URL so two hospitals with the same filename don't collide.
        prefix = hashlib.sha256(source.encode()).hexdigest()[:12]
        target = dest_dir / f"{prefix}_{name}"
        owns_client = client is None
        client = client or httpx.Client(headers={"User-Agent": USER_AGENT})
        try:
            with client.stream("GET", source, follow_redirects=True, timeout=120) as resp:
                resp.raise_for_status()
                # Links like ".../download" carry the real filename in a header.
                header_name = _filename_from_disposition(resp.headers.get("content-disposition"))
                if header_name:
                    target = dest_dir / f"{prefix}_{header_name}"
                tmp = target.with_suffix(target.suffix + ".part")
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1 << 20):
                        fh.write(chunk)
                tmp.replace(target)  # atomic: never leave a half-written file in place
        finally:
            if owns_client:
                client.close()
    else:
        target = Path(parsed.path if parsed.scheme == "file" else source)
        if not target.exists():
            raise FileNotFoundError(target)

    return _unwrap(target, dest_dir)


_DISPOSITION_NAME = re.compile(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', re.IGNORECASE)


def _filename_from_disposition(header: str | None) -> str | None:
    """'attachment; filename="x_standardcharges.csv"' -> 'x_standardcharges.csv' (basename only)."""
    if not header:
        return None
    names = _DISPOSITION_NAME.findall(header)
    if not names:
        return None
    name = Path(unquote(names[-1].strip())).name  # basename: never trust a path from a server
    return name or None


def _unwrap(path: Path, dest_dir: Path) -> Path:
    if path.suffix == ".gz":
        out = dest_dir / path.with_suffix("").name
        with gzip.open(path, "rb") as src, out.open("wb") as dst:
            shutil.copyfileobj(src, dst, length=1 << 20)
        return out
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            members = [m for m in zf.namelist() if m.lower().endswith((".json", ".csv"))]
            if not members:
                raise ValueError(f"no .json/.csv inside {path}")
            biggest = max(members, key=lambda m: zf.getinfo(m).file_size)
            out = dest_dir / Path(biggest).name
            with zf.open(biggest) as src, out.open("wb") as dst:
                shutil.copyfileobj(src, dst, length=1 << 20)
            return out
    return path
