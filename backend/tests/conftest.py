from pathlib import Path

import pytest

from mantis.config import Settings

REPO = Path(__file__).resolve().parents[2]
SAMPLES = REPO / "samples"


@pytest.fixture
def samples() -> Path:
    return SAMPLES


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Settings pointing at a temp data dir and the real config/, with no Postgres."""
    return Settings(data_dir=tmp_path / "data", config_dir=REPO / "config", database_url=None)
