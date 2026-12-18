import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm  

ENV_KEYS = [
    "GEMINI_API_KEY", "GROQ_API_KEY", "GEMINI_MODEL", "GEMINI_EMBED_MODEL", "GROQ_MODEL",
    "LLM_PROVIDER_ORDER", "LLM_TIMEOUT_S", "LLM_MAX_ATTEMPTS", "LLM_BACKOFF_BASE_S",
    "LLM_TOTAL_BUDGET_S", "MAX_UPLOAD_MB", "ALLOWED_ORIGINS", "SEMANTIC_STRONG",
    "SEMANTIC_PARTIAL", "MAX_RESUME_CHARS", "MAX_JD_CHARS",
]

from helpers import FakeNetwork, GEMINI_KEY, GROQ_KEY  


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LLM_BACKOFF_BASE_S", "1")
    monkeypatch.setattr(llm, "_random", lambda: 0.0)
    sleeps = []
    monkeypatch.setattr(llm, "_sleep", lambda s: sleeps.append(s))
    return sleeps


@pytest.fixture
def sleeps(clean_env):
    return clean_env


@pytest.fixture
def net(monkeypatch):
    fake = FakeNetwork()
    monkeypatch.setattr(llm, "http_post", fake)
    return fake


@pytest.fixture
def both_keys(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    monkeypatch.setenv("GROQ_API_KEY", GROQ_KEY)


@pytest.fixture
def gemini_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
