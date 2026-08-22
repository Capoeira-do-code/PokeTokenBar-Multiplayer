import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / "fixtures"
SAVES = FIXTURES / "saves"


@pytest.fixture
def fixtures():
    return FIXTURES


@pytest.fixture
def load_save():
    def _load(name: str) -> dict:
        return json.loads((SAVES / name).read_text(encoding="utf-8"))
    return _load


@pytest.fixture
def load_save_bytes():
    def _load(name: str) -> bytes:
        return (SAVES / name).read_bytes()
    return _load
