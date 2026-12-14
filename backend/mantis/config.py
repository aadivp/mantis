"""Settings and config-file loading.

Settings come from environment variables (12-factor style) so the same Docker
image works locally, in CI, and in production with different values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("MANTIS_DATA_DIR", REPO_ROOT / "data"))
    )
    config_dir: Path = field(
        default_factory=lambda: Path(os.environ.get("MANTIS_CONFIG_DIR", REPO_ROOT / "config"))
    )
    # Optional: when unset, Postgres features are skipped (handy for tests).
    database_url: str | None = field(default_factory=lambda: os.environ.get("DATABASE_URL"))
    cors_origins: list[str] = field(
        default_factory=lambda: os.environ.get("CORS_ORIGINS", "http://localhost:3000").split(",")
    )

    migrations_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get("MANTIS_MIGRATIONS_DIR", REPO_ROOT / "db" / "migrations")
        )
    )

    @property
    def knowledge_dir(self) -> Path:
        return self.config_dir / "knowledge"

    @property
    def prices_dir(self) -> Path:
        return self.data_dir / "prices"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"


@dataclass(frozen=True)
class HospitalConfig:
    id: str
    name: str
    website: str | None = None  # used to discover cms-hpt.txt
    mrf_url: str | None = None  # direct link (or local path) to the price file; skips discovery
    city: str | None = None
    state: str | None = None
    lat: float | None = None
    lon: float | None = None


@dataclass(frozen=True)
class Procedure:
    code: str
    code_type: str
    name: str
    category: str


def load_hospitals(path: Path) -> tuple[str, list[HospitalConfig]]:
    doc = yaml.safe_load(path.read_text())
    hospitals = [HospitalConfig(**h) for h in doc.get("hospitals", [])]
    ids = [h.id for h in hospitals]
    if len(ids) != len(set(ids)):
        raise ValueError(f"duplicate hospital ids in {path}")
    return doc.get("metro", "unknown"), hospitals


def load_procedures(path: Path) -> list[Procedure]:
    doc = yaml.safe_load(path.read_text())
    return [Procedure(**p) for p in doc.get("procedures", [])]
