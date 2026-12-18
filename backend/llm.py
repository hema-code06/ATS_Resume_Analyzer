"""LLM provider layer: Gemini -> Groq (-> caller's rule-based fallback).

* Plain HTTPS via `requests`; keys travel in headers, never in URLs.
* Per-request timeout, exponential backoff retries for 429 / 5xx / network /
  invalid JSON, plus an overall time budget so a slow provider cannot hang a
  request on a free-tier server.
* Every error string is passed through `redact` before it is stored, logged
  or returned.
* One JSON log line per HTTP call (task, provider, model, attempt, latency,
  token counts, error kind). Prompts and resume text are NEVER logged.
* The caller always learns which provider answered (`meta["provider"]`).
"""
import json
import logging
import random
import re
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

import requests

import config
from guardrails import GuardrailViolation, check_output

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
EMBED_BATCH = 100 

http_post = requests.post
_sleep = time.sleep
_clock = time.monotonic
_random = random.random

logger = logging.getLogger("llm")
if not logger.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(_h)
    logger.setLevel(logging.INFO)
    logger.propagate = False


# errors
class LLMError(Exception):
    def __init__(self, kind: str, message: str = "", retry_after: Optional[float] = None):
        super().__init__(redact(message) or kind)
        self.kind = kind
        self.retry_after = retry_after


class RetryableError(LLMError):
    pass


class FatalError(LLMError):
    pass


class InvalidOutput(RetryableError):
    """Model answered, but not with usable JSON / failed validation."""


class AllProvidersFailed(Exception):
    def __init__(self, fallbacks: List[Dict]):
        self.fallbacks = fallbacks
        self.message = user_message(fallbacks)
        super().__init__(self.message)


_KEY_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"gsk_[0-9A-Za-z]{20,}"),
    re.compile(r"sk-[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)bearer\s+[0-9A-Za-z._\-]{8,}"),
    re.compile(r"(?i)(api[_-]?key|key|token)=([^&\s\"']+)"),
]


def redact(text) -> str:
    """Remove API keys (known env values and common key shapes) from text."""
    out = str(text or "")
    for secret in (config.gemini_key(), config.groq_key()):
        if secret and len(secret) >= 8:
            out = out.replace(secret, "[redacted]")
    for pat in _KEY_PATTERNS:
        out = pat.sub("[redacted]", out)
    return out


def user_message(fallbacks: List[Dict]) -> str:
    kinds = {f.get("error", "") for f in fallbacks}
    if kinds and kinds <= {"not_configured"}:
        return (
            "No AI provider is configured on the server (GEMINI_API_KEY / GROQ_API_KEY not found "
            "in its environment), so rule-based results are shown."
        )
    if "rate_limited" in kinds:
        return "The AI service is rate-limited right now, so rule-based results are shown."
    if "timeout" in kinds:
        return "The AI service timed out, so rule-based results are shown."
    if any(k.startswith("guardrail") for k in kinds):
        return "The AI answer was blocked by a safety check, so rule-based results are shown."
    return "The AI service is temporarily unavailable, so rule-based results are shown."


# logging
def _log(task, provider, model, attempt, ok, latency_ms, tokens=None, error=None):
    line = {
        "event": "llm_call",
        "ts": round(time.time(), 3),
        "task": task,
        "provider": provider,
        "model": model,
        "attempt": attempt,
        "ok": ok,
        "latency_ms": latency_ms,
        "tokens": tokens or {"prompt": None, "completion": None, "total": None},
        "error": redact(error) if error else None,
    }
    logger.info(json.dumps(line))


# HTTP
def _post(url: str, headers: Dict, payload: Dict, timeout: float) -> Dict:
    try:
        resp = http_post(url, headers=headers, json=payload, timeout=timeout)
    except requests.Timeout as e:
        raise RetryableError("timeout", f"request timed out: {e}")
    except requests.RequestException as e:
        raise RetryableError("network", f"network error: {e}")

    status = resp.status_code
    if status == 200:
        try:
            return resp.json()
        except ValueError:
            raise InvalidOutput("invalid_json", "provider returned a non-JSON HTTP body")

    retry_after = None
    try:
        retry_after = float(resp.headers.get("Retry-After")) if resp.headers else None
    except (TypeError, ValueError):
        retry_after = None

    if status == 429:
        raise RetryableError("rate_limited", "HTTP 429", retry_after)
    if status >= 500:
        raise RetryableError("server_error", f"HTTP {status}", retry_after)
    if status in (401, 403):
        raise FatalError("auth_error", f"HTTP {status}: key rejected or not allowed")
    raise FatalError("bad_request", f"HTTP {status}")


def _tokens(prompt, completion, total) -> Dict:
    return {"prompt": prompt, "completion": completion, "total": total}


# providers
def gemini_generate(system: str, user: str, max_tokens: int) -> Tuple[str, Dict]:
    model = config.gemini_model()
    url = f"{GEMINI_BASE}/models/{model}:generateContent"
    headers = {"x-goog-api-key": config.gemini_key(), "Content-Type": "application/json"}
    payload = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"maxOutputTokens": max_tokens},
    }
    data = _post(url, headers, payload, config.llm_timeout_s())
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise FatalError("blocked", f"Gemini returned no answer ({reason})")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    usage = data.get("usageMetadata") or {}
    return text, _tokens(
        usage.get("promptTokenCount"),
        usage.get("candidatesTokenCount"),
        usage.get("totalTokenCount"),
    )


def groq_generate(system: str, user: str, max_tokens: int) -> Tuple[str, Dict]:
    headers = {
        "Authorization": f"Bearer {config.groq_key()}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": config.groq_model(),
        "max_tokens": max_tokens,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    data = _post(GROQ_URL, headers, payload, config.llm_timeout_s())
    choices = data.get("choices") or []
    if not choices:
        raise InvalidOutput("invalid_output", "Groq returned no choices")
    text = (choices[0].get("message") or {}).get("content") or ""
    usage = data.get("usage") or {}
    return text, _tokens(
        usage.get("prompt_tokens"), usage.get("completion_tokens"), usage.get("total_tokens")
    )


def gemini_embed_batch(texts: List[str]) -> Tuple[List[List[float]], Dict]:
    model = config.gemini_embed_model()
    url = f"{GEMINI_BASE}/models/{model}:batchEmbedContents"
    headers = {"x-goog-api-key": config.gemini_key(), "Content-Type": "application/json"}
    payload = {
        "requests": [
            {"model": f"models/{model}", "content": {"parts": [{"text": t}]}} for t in texts
        ]
    }
    data = _post(url, headers, payload, config.llm_timeout_s())
    embeddings = data.get("embeddings") or []
    vectors = [e.get("values") or [] for e in embeddings]
    if len(vectors) != len(texts) or any(not v for v in vectors):
        raise InvalidOutput("invalid_output", "embedding response did not match the request")
    usage = data.get("usageMetadata") or {}
    total = usage.get("totalTokenCount") or usage.get("promptTokenCount")
    return vectors, _tokens(total, None, total)


_GENERATORS = {"gemini": gemini_generate, "groq": groq_generate}


def configured(name: str) -> bool:
    if name == "gemini":
        return bool(config.gemini_key())
    if name == "groq":
        return bool(config.groq_key())
    return False


def status() -> Dict:
    """Which providers have a key (booleans only; never the key itself)."""
    return {"gemini": configured("gemini"), "groq": configured("groq")}


def model_for(name: str) -> str:
    return config.gemini_model() if name == "gemini" else config.groq_model()


# retry loop
def _backoff_delay(attempt: int, err: LLMError) -> float:
    base = config.llm_backoff_base_s()
    delay = base * (2 ** (attempt - 1)) + _random() * base / 2
    if err.retry_after:
        delay = max(delay, min(err.retry_after, 5.0))
    return delay


def _run_with_retries(task: str, provider: str, model: str, op: Callable, deadline: float):
    """Run op() until it succeeds. Returns (result, tokens, attempts, latency_ms)."""
    attempts = 0
    started = _clock()
    max_attempts = config.llm_max_attempts()
    while True:
        attempts += 1
        t0 = _clock()
        try:
            result, tokens = op()
            _log(task, provider, model, attempts, True, int((_clock() - t0) * 1000), tokens)
            return result, tokens, attempts, int((_clock() - started) * 1000)
        except RetryableError as e:
            _log(task, provider, model, attempts, False, int((_clock() - t0) * 1000), None, e.kind)
            if attempts >= max_attempts:
                raise
            delay = _backoff_delay(attempts, e)
            if _clock() + delay >= deadline:
                raise
            _sleep(delay)
        except (FatalError, GuardrailViolation) as e:
            kind = e.kind if isinstance(e, LLMError) else "guardrail:" + ",".join(e.findings)
            _log(task, provider, model, attempts, False, int((_clock() - t0) * 1000), None, kind)
            raise


def extract_json(raw: str):
    """Parse a JSON object/array out of a model answer (handles ``` fences)."""
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    for open_c, close_c in (("{", "}"), ("[", "]")):
        i, j = text.find(open_c), text.rfind(close_c)
        if 0 <= i < j:
            try:
                return json.loads(text[i : j + 1])
            except ValueError:
                continue
    raise InvalidOutput("invalid_json", "model output was not valid JSON")


def generate_json(
    task: str,
    system: str,
    user: str,
    *,
    validate: Optional[Callable] = None,
    max_tokens: int = 900,
    canary: Optional[str] = None,
    input_suspicious: bool = False,
    allowed_phrases: Tuple[str, ...] = (),
) -> Tuple[object, Dict]:
    """Ask the providers in order; return (parsed_json, meta).

    `validate(data)` may raise InvalidOutput (retried) and may return a
    cleaned version of data. Raises AllProvidersFailed when every provider
    failed or none is configured - the caller then uses its rule-based path.
    """
    deadline = _clock() + config.llm_total_budget_s()
    fallbacks: List[Dict] = []

    for name in config.provider_order():
        if name not in _GENERATORS or not configured(name):
            fallbacks.append({"provider": name, "error": "not_configured"})
            continue
        generate = _GENERATORS[name]
        model = model_for(name)

        def op():
            raw, tokens = generate(system, user, max_tokens)
            violations = check_output(
                raw, canary or "", system, input_suspicious, allowed_phrases
            )
            if violations:
                raise GuardrailViolation(violations)
            data = extract_json(raw)
            if validate is not None:
                try:
                    data = validate(data)
                except LLMError:
                    raise
                except Exception as e: 
                    raise InvalidOutput("invalid_output", f"validation error: {type(e).__name__}")
            return data, tokens

        try:
            data, tokens, attempts, latency = _run_with_retries(task, name, model, op, deadline)
        except GuardrailViolation as e:
            fallbacks.append({"provider": name, "error": "guardrail:" + ",".join(e.findings)})
            continue
        except LLMError as e:
            fallbacks.append({"provider": name, "error": e.kind})
            continue

        meta = {
            "provider": name,
            "model": model,
            "latency_ms": latency,
            "attempts": attempts,
            "tokens": tokens,
            "fell_back_from": fallbacks,
        }
        return data, meta

    raise AllProvidersFailed(fallbacks)


def embed_texts(texts: List[str], task: str = "embed") -> Tuple[List[List[float]], Dict]:
    """Embed texts with Gemini only (the Groq setup here has no embeddings)."""
    if not configured("gemini"):
        raise AllProvidersFailed([{"provider": "gemini", "error": "not_configured"}])
    model = config.gemini_embed_model()
    deadline = _clock() + config.llm_total_budget_s()
    vectors: List[List[float]] = []
    total_tokens = 0
    total_latency = 0
    attempts_total = 0
    try:
        for i in range(0, len(texts), EMBED_BATCH):
            batch = texts[i : i + EMBED_BATCH]
            vecs, tokens, attempts, latency = _run_with_retries(
                task, "gemini", model, lambda b=batch: gemini_embed_batch(b), deadline
            )
            vectors.extend(vecs)
            total_tokens += tokens.get("total") or 0
            total_latency += latency
            attempts_total += attempts
    except LLMError as e:
        raise AllProvidersFailed([{"provider": "gemini", "error": e.kind}])
    meta = {
        "provider": "gemini",
        "model": model,
        "latency_ms": total_latency,
        "attempts": attempts_total,
        "tokens": _tokens(total_tokens or None, None, total_tokens or None),
        "fell_back_from": [],
    }
    return vectors, meta
