"""Central configuration. Everything is read from environment variables at
call time (not import time) so tests and deployments can change it freely.
No secret is ever hard-coded here."""
import os
from typing import List

try:  
    from dotenv import load_dotenv

    load_dotenv()
except ImportError: 
    pass

DEFAULT_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def parse_origins(raw: str) -> List[str]:
    """Turn 'https://a.app, http://localhost:5173/' into a clean list.
    A bare '*' is ignored on purpose: CORS must be an explicit allow-list."""
    origins = []
    for item in (raw or "").split(","):
        item = item.strip().rstrip("/")
        if item and item != "*":
            origins.append(item)
    return origins


def allowed_origins() -> List[str]:
    return parse_origins(os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS)) or parse_origins(
        DEFAULT_ORIGINS
    )


# limits 
def max_upload_bytes() -> int:
    return _int("MAX_UPLOAD_MB", 5) * 1024 * 1024


def max_resume_chars() -> int:
    return _int("MAX_RESUME_CHARS", 20000)


def max_jd_chars() -> int:
    return _int("MAX_JD_CHARS", 8000)


def max_question_chars() -> int:
    return _int("MAX_QUESTION_CHARS", 500)


def max_bullet_chars() -> int:
    return _int("MAX_BULLET_CHARS", 400)


# LLM providers 
def gemini_key() -> str:
    return os.environ.get("GEMINI_API_KEY", "").strip()


def groq_key() -> str:
    return os.environ.get("GROQ_API_KEY", "").strip()


def gemini_model() -> str:
    return os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")


def gemini_embed_model() -> str:
    return os.environ.get("GEMINI_EMBED_MODEL", "gemini-embedding-2")


def groq_model() -> str:
    return os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b")


def provider_order() -> List[str]:
    raw = os.environ.get("LLM_PROVIDER_ORDER", "gemini,groq")
    return [p.strip().lower() for p in raw.split(",") if p.strip()]


def llm_timeout_s() -> float:
    return _float("LLM_TIMEOUT_S", 20.0)


def llm_max_attempts() -> int:
    return max(1, _int("LLM_MAX_ATTEMPTS", 3))


def llm_backoff_base_s() -> float:
    return _float("LLM_BACKOFF_BASE_S", 0.6)


def llm_total_budget_s() -> float:
    return _float("LLM_TOTAL_BUDGET_S", 45.0)


# semantic matching thresholds (heuristic defaults, tune with real data)
def semantic_strong() -> float:
    return _float("SEMANTIC_STRONG", 0.72)


def semantic_partial() -> float:
    return _float("SEMANTIC_PARTIAL", 0.55)


MAX_RESUME_CHUNKS = 60
MAX_JD_REQUIREMENTS = 25
