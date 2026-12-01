"""Isolated config for unit tests: temp data dir, known API key, no network LLM."""
import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="memora-test-")
os.environ["MEMORA_DATA_DIR"] = _TMP
os.environ["MEMORA_DB_PATH"] = str(Path(_TMP) / "memora.db")
os.environ["MEMORA_API_KEY"] = "test-key"
os.environ["MEMORA_AUTH_DISABLED"] = "false"
os.environ["MEMORA_CORS_ORIGINS"] = "https://memora.bar"
os.environ["MEMORA_EMBEDDING_ENABLED"] = "false"
os.environ.pop("MEMORA_DATABASE_URL", None)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def client():
    from backend.app import app
    with TestClient(app) as c:  # runs lifespan: proves the app boots
        yield c


@pytest.fixture
def auth():
    return {"X-API-Key": "test-key"}


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    from backend import security
    security._hits.clear()
    yield
    security._hits.clear()
