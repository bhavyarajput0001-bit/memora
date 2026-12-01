"""MEMORA configuration. Every setting comes from a MEMORA_* env var.

Secrets (LLM / embedding API keys, the server API key) have no defaults and
must never be committed. See .env.example for the full list.
"""
import os
from pathlib import Path


def _bool(name: str, default: str = "false") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes")


def _csv(name: str, default: str) -> list[str]:
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = Path(os.environ.get("MEMORA_DATA_DIR", BASE_DIR / "data"))
UPLOAD_DIR = DATA_DIR / "uploads"
DEMO_DIR = DATA_DIR / "demo"
DB_PATH = Path(os.environ.get("MEMORA_DB_PATH", DATA_DIR / "memora.db"))

# LLM — any OpenAI-compatible endpoint. Provider only picks the default base URL.
_LLM_BASE_URLS = {
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "hermes": "http://localhost:31416/v1",
}
LLM_PROVIDER = os.environ.get("MEMORA_LLM_PROVIDER", "hermes").strip().lower()
LLM_BASE_URL = os.environ.get("MEMORA_LLM_BASE_URL", _LLM_BASE_URLS.get(LLM_PROVIDER, _LLM_BASE_URLS["hermes"]))
LLM_API_KEY = os.environ.get("MEMORA_LLM_API_KEY", "")
LLM_MODEL_FAST = os.environ.get("MEMORA_LLM_MODEL_FAST", "deepseek-v4-flash")
LLM_MODEL_STRONG = os.environ.get("MEMORA_LLM_MODEL_STRONG", "nemotron-3-ultra-550b")
LLM_MODEL_VISION = os.environ.get("MEMORA_LLM_MODEL_VISION", "auto")
LLM_TIMEOUT_S = float(os.environ.get("MEMORA_LLM_TIMEOUT_S", "60"))

EMBEDDING_ENABLED = _bool("MEMORA_EMBEDDING_ENABLED", "true")

MAX_FILE_SIZE_MB = int(os.environ.get("MEMORA_MAX_FILE_SIZE_MB", "50"))
ALLOWED_EXTENSIONS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".txt", ".md",
    ".csv", ".json", ".eml", ".html", ".docx",
}

DEMO_MODE = _bool("MEMORA_DEMO_MODE")
TRACE_ENABLED = _bool("MEMORA_TRACE_ENABLED", "true")
HOST = os.environ.get("MEMORA_HOST", "0.0.0.0")
PORT = int(os.environ.get("MEMORA_PORT", "8000"))

# Security
# Clients send this in the X-API-Key header. If it is unset, /api/* answers 503
# (fail closed) unless MEMORA_AUTH_DISABLED=true, which is for local dev only.
API_KEY = os.environ.get("MEMORA_API_KEY", "")
AUTH_DISABLED = _bool("MEMORA_AUTH_DISABLED")
CORS_ORIGINS = _csv(
    "MEMORA_CORS_ORIGINS",
    "http://localhost:3001,https://memora.bar,https://www.memora.bar",
)
RATE_LIMIT_WINDOW_S = int(os.environ.get("MEMORA_RATE_LIMIT_WINDOW", "60"))
RATE_LIMIT_MAX = int(os.environ.get("MEMORA_RATE_LIMIT_MAX", "30"))
MAX_QUERY_LENGTH = int(os.environ.get("MEMORA_MAX_QUERY_LENGTH", "5000"))

for d in (DATA_DIR, UPLOAD_DIR, DEMO_DIR):
    d.mkdir(parents=True, exist_ok=True)

# Embeddings (also read by backend.config.embeddings)
EMBEDDING_MODEL = os.environ.get("MEMORA_EMBEDDING_MODEL", "all-MiniLM-L6-v2")
EMBEDDING_BACKEND = os.environ.get("MEMORA_EMBEDDING_BACKEND", "local").lower()
EMBEDDING_BATCH_SIZE = int(os.environ.get("MEMORA_EMBEDDING_BATCH_SIZE", "32"))
EMBEDDING_MAX_LENGTH = int(os.environ.get("MEMORA_EMBEDDING_MAX_LENGTH", "256"))
EMBEDDING_DIM = int(os.environ.get("MEMORA_EMBEDDING_DIM", "384"))
EMBEDDING_API_BASE_URL = os.environ.get("MEMORA_EMBEDDING_API_BASE_URL", "")
EMBEDDING_API_KEY = os.environ.get("MEMORA_EMBEDDING_API_KEY", "")
EMBEDDING_API_MODEL = os.environ.get("MEMORA_EMBEDDING_API_MODEL", "text-embedding-3-small")
