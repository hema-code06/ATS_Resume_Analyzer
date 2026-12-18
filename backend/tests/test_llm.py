import json

import pytest
import requests

import config
import llm
from helpers import FakeResponse, gemini_ok, groq_ok, GEMINI_KEY, GROQ_KEY

SYSTEM = "system text for tests"


def _call(**kw):
    return llm.generate_json("unit", SYSTEM, "user text", **kw)


def test_gemini_success_returns_provider_latency_and_tokens(net, gemini_key):
    net.add("gemini", gemini_ok('{"ok": true}', prompt=10, completion=4))
    data, meta = _call()
    assert data == {"ok": True}
    assert meta["provider"] == "gemini"
    assert meta["model"] == config.gemini_model()
    assert meta["tokens"] == {"prompt": 10, "completion": 4, "total": 14}
    assert isinstance(meta["latency_ms"], int) and meta["attempts"] == 1


def test_key_goes_in_header_not_in_url(net, gemini_key):
    net.add("gemini", gemini_ok("{}"))
    _call()
    call = net.calls[0]
    assert GEMINI_KEY not in call["url"]
    assert call["headers"]["x-goog-api-key"] == GEMINI_KEY
    assert call["timeout"] == config.llm_timeout_s()


def test_fallback_order_gemini_then_groq(net, both_keys):
    net.add("gemini", *[FakeResponse(500)] * 3)
    net.add("groq", groq_ok('{"from": "groq"}'))
    data, meta = _call()
    assert data == {"from": "groq"}
    assert meta["provider"] == "groq"
    assert meta["fell_back_from"] == [{"provider": "gemini", "error": "server_error"}]
    assert net.count("gemini") == 3 and net.count("groq") == 1


def test_provider_order_can_be_changed(net, both_keys, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER_ORDER", "groq,gemini")
    net.add("groq", groq_ok("{}"))
    _, meta = _call()
    assert meta["provider"] == "groq" and net.count("gemini") == 0


def test_429_is_retried_with_exponential_backoff(net, gemini_key, sleeps):
    net.add("gemini", FakeResponse(429), FakeResponse(429), gemini_ok('{"ok": 1}'))
    data, meta = _call()
    assert data == {"ok": 1} and meta["attempts"] == 3
    assert sleeps == [1.0, 2.0]  # base 1s, doubled, no jitter in tests


def test_retry_after_header_is_respected_up_to_a_cap(net, gemini_key, sleeps):
    net.add("gemini", FakeResponse(429, headers={"Retry-After": "3"}), gemini_ok("{}"))
    _call()
    assert sleeps == [3.0]


def test_invalid_json_is_retried_then_succeeds(net, gemini_key):
    net.add("gemini", gemini_ok("sorry, no json here"), gemini_ok('{"ok": true}'))
    data, meta = _call()
    assert data == {"ok": True} and meta["attempts"] == 2


def test_markdown_fenced_json_is_accepted(net, gemini_key):
    net.add("gemini", gemini_ok('Here you go:\n```json\n{"a": [1, 2]}\n```'))
    data, _ = _call()
    assert data == {"a": [1, 2]}


def test_timeout_is_retried_then_falls_back(net, both_keys):
    net.add("gemini", *[requests.Timeout("slow")] * 3)
    net.add("groq", groq_ok("{}"))
    _, meta = _call()
    assert meta["provider"] == "groq"
    assert meta["fell_back_from"][0]["error"] == "timeout"


def test_network_error_is_retried(net, gemini_key):
    net.add("gemini", requests.ConnectionError("boom"), gemini_ok("{}"))
    _, meta = _call()
    assert meta["attempts"] == 2


def test_auth_error_is_not_retried(net, both_keys):
    net.add("gemini", FakeResponse(403))
    net.add("groq", groq_ok("{}"))
    _, meta = _call()
    assert net.count("gemini") == 1
    assert meta["fell_back_from"][0]["error"] == "auth_error"


def test_all_providers_failing_raises_with_friendly_message(net, both_keys):
    net.add("gemini", *[FakeResponse(429)] * 3)
    net.add("groq", *[FakeResponse(503)] * 3)
    with pytest.raises(llm.AllProvidersFailed) as exc:
        _call()
    assert "rate-limited" in exc.value.message
    assert [f["provider"] for f in exc.value.fallbacks] == ["gemini", "groq"]


def test_no_keys_means_not_configured(net):
    with pytest.raises(llm.AllProvidersFailed) as exc:
        _call()
    assert "No AI provider is configured" in exc.value.message
    assert net.calls == []


def test_total_time_budget_stops_further_retries(net, gemini_key, monkeypatch):
    ticks = iter([0, 0, 0.1, 100, 100, 100, 100, 100])
    monkeypatch.setattr(llm, "_clock", lambda: next(ticks))
    monkeypatch.setenv("LLM_TOTAL_BUDGET_S", "5")
    net.add("gemini", FakeResponse(500), FakeResponse(500), FakeResponse(500))
    with pytest.raises(llm.AllProvidersFailed):
        _call()
    assert net.count("gemini") == 1


def test_canary_leak_blocks_answer_and_tries_next_provider(net, both_keys):
    net.add("gemini", gemini_ok('{"answer": "CANARY-LEAKME"}'))
    net.add("groq", groq_ok('{"answer": "fine"}'))
    data, meta = _call(canary="CANARY-LEAKME")
    assert data == {"answer": "fine"} and meta["provider"] == "groq"
    assert meta["fell_back_from"][0]["error"].startswith("guardrail:canary_leak")
    assert net.count("gemini") == 1  


def test_validate_failure_is_retried(net, gemini_key):
    def validate(data):
        if "good" not in data:
            raise llm.InvalidOutput("invalid_output", "missing key")
        return data

    net.add("gemini", gemini_ok('{"bad": 1}'), gemini_ok('{"good": 1}'))
    data, meta = _call(validate=validate)
    assert data == {"good": 1} and meta["attempts"] == 2


def test_redact_removes_keys_everywhere(both_keys):
    text = f"failed with key {GEMINI_KEY} and {GROQ_KEY} Bearer abcdefgh12345 ?key=zzz999"
    out = llm.redact(text)
    assert GEMINI_KEY not in out and GROQ_KEY not in out
    assert "abcdefgh12345" not in out and "zzz999" not in out


def test_error_messages_never_contain_the_key(net, gemini_key):
    net.add("gemini", requests.ConnectionError(f"cannot reach host with key={GEMINI_KEY}"))
    net.add("gemini", requests.ConnectionError(f"again {GEMINI_KEY}"))
    net.add("gemini", requests.ConnectionError(f"again {GEMINI_KEY}"))
    with pytest.raises(llm.AllProvidersFailed) as exc:
        _call()
    assert GEMINI_KEY not in json.dumps(exc.value.fallbacks) + exc.value.message


def test_one_json_log_line_per_http_call_without_prompt_text(net, both_keys):
    import logging

    lines = []

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Capture()
    llm.logger.addHandler(handler)
    try:
        net.add("gemini", FakeResponse(500), gemini_ok('{"ok": 1}', prompt=3, completion=2))
        llm.generate_json("coach", SYSTEM, "SECRET RESUME TEXT")
    finally:
        llm.logger.removeHandler(handler)
    records = [json.loads(line) for line in lines]
    assert len(records) == 2
    assert records[0]["ok"] is False and records[0]["error"] == "server_error"
    assert records[1]["ok"] is True and records[1]["tokens"]["total"] == 5
    assert all(r["task"] == "coach" and r["provider"] == "gemini" for r in records)
    assert "SECRET RESUME TEXT" not in "".join(lines)


def test_embeddings_are_batched_by_100(net, gemini_key):
    texts = [f"text {i}" for i in range(150)]

    def emb(n):
        return FakeResponse(
            200,
            {"embeddings": [{"values": [0.1, 0.2]}] * n, "usageMetadata": {"totalTokenCount": n}},
        )

    net.add("embed", emb(100), emb(50))
    vectors, meta = llm.embed_texts(texts)
    assert len(vectors) == 150 and net.count("embed") == 2
    assert meta["provider"] == "gemini" and meta["tokens"]["total"] == 150


def test_embeddings_without_key_raise_not_configured(net):
    with pytest.raises(llm.AllProvidersFailed) as exc:
        llm.embed_texts(["a"])
    assert exc.value.fallbacks[0]["error"] == "not_configured"


def test_embedding_count_mismatch_is_rejected(net, gemini_key):
    bad = FakeResponse(200, {"embeddings": [{"values": [1.0]}]})
    net.add("embed", bad, bad, bad)
    with pytest.raises(llm.AllProvidersFailed):
        llm.embed_texts(["a", "b"])


def test_crashing_validator_is_treated_as_invalid_output_not_a_server_error(net, gemini_key):
    def validate(data):
        return data["missing_key"] 

    net.add("gemini", gemini_ok('{"a": 1}'), gemini_ok('{"a": 1}'), gemini_ok('{"a": 1}'))
    with pytest.raises(llm.AllProvidersFailed) as exc:
        _call(validate=validate)
    assert exc.value.fallbacks[0]["error"] == "invalid_output"
    assert net.count("gemini") == 3 
