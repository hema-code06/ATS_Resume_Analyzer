import hashlib

import semantic as sem
from helpers import FakeResponse, SAMPLE_RESUME, SAMPLE_JD

VOCAB = ["python", "react", "sql", "postgres", "docker", "kubernetes", "aws", "api"]


def fake_embed(texts, task="embed"):
    """Deterministic keyword embedding so no network is needed."""
    vecs = []
    for t in texts:
        low = t.lower()
        v = [1.0 if w in low else 0.0 for w in VOCAB]
        if any(v):
            v += [0.0] * 24
        else: 
            digest = hashlib.sha256(low.encode()).digest()
            v = [0.0] * len(VOCAB) + [(b - 127.5) / 127.5 for b in digest[:24]]
        vecs.append(v)
    meta = {"provider": "gemini", "model": "fake-embed", "latency_ms": 5, "attempts": 1,
            "tokens": {"prompt": 1, "completion": None, "total": 1}, "fell_back_from": []}
    return vecs, meta


def test_chunk_resume_merges_headings_and_cites_ids():
    chunks = sem.chunk_resume(SAMPLE_RESUME)
    texts = [c["text"] for c in chunks]
    assert chunks[0]["id"] == "R1"
    assert any("Skills | Python, FastAPI" in t for t in texts) 
    assert any("Containerized services with Docker" in t for t in texts)


def test_chunk_resume_respects_max_chunks_and_long_text():
    text = "\n".join(f"Built service number {i} using Python and SQL databases daily." for i in range(100))
    assert len(sem.chunk_resume(text, max_chunks=10)) == 10
    long_line = "Implemented feature work. " * 100
    assert all(len(c["text"]) <= 600 for c in sem.chunk_resume(long_line))


def test_extract_requirements_skips_headings_and_caps():
    reqs = sem.extract_requirements(SAMPLE_JD)
    assert "Requirements:" not in reqs
    assert "We are hiring a Backend Engineer." not in reqs
    assert "Hands-on experience with Docker and Kubernetes" in reqs
    many = "\n".join(f"Experience with technology number {i} is required here" for i in range(40))
    assert len(sem.extract_requirements(many, max_reqs=25)) == 25


def test_status_thresholds_follow_config(monkeypatch):
    assert sem.status_for(0.9) == "strong"
    assert sem.status_for(0.6) == "partial"
    assert sem.status_for(0.2) == "missing"
    monkeypatch.setenv("SEMANTIC_STRONG", "0.95")
    assert sem.status_for(0.9) == "partial"


def test_cosine_matrix_identity_and_orthogonal():
    m = sem.cosine_matrix([[1, 0], [0, 1]], [[2, 0], [0, 3]])
    assert round(float(m[0][0]), 6) == 1.0 and round(float(m[0][1]), 6) == 0.0


def test_semantic_match_returns_cited_snippets_and_labels(monkeypatch):
    monkeypatch.setattr(sem.llm, "embed_texts", fake_embed)
    monkeypatch.setenv("SEMANTIC_STRONG", "0.7")  
    monkeypatch.setenv("SEMANTIC_PARTIAL", "0.4")
    result = sem.semantic_match(SAMPLE_RESUME, SAMPLE_JD)
    assert result["source"] == "semantic" and result["provider"] == "gemini"
    by_req = {r["requirement"]: r for r in result["requirements"]}
    docker = by_req["Hands-on experience with Docker and Kubernetes"]
    assert docker["source"] == "semantic" and docker["snippet"]["chunk_id"].startswith("R")
    assert "Docker" in docker["snippet"]["text"] and docker["status"] in ("strong", "partial")
    assert result["rule_based"]["source"] == "rule-based"  # the old score is kept and labeled
    assert set(result["counts"]) == {"strong", "partial", "missing"}
    assert 0 <= result["score"] <= 100


def test_missing_requirement_gets_low_status(monkeypatch):
    monkeypatch.setattr(sem.llm, "embed_texts", fake_embed)
    res = sem.semantic_match("Worked as a florist arranging flowers for weddings and events.",
                             "Strong experience building REST APIs in Python\nHands-on Docker and Kubernetes experience")
    assert all(r["status"] == "missing" for r in res["requirements"])
    assert res["score"] == 0.0


def test_fallback_when_no_key_uses_regex_engine_and_labels_it():
    result = sem.semantic_match(SAMPLE_RESUME, SAMPLE_JD)
    assert result["source"] == "rule-based" and result["provider"] == "rule-based"
    assert "No AI provider is configured" in result["fallback_reason"]
    assert result["requirements"] and all(r["source"] == "rule-based" for r in result["requirements"])
    statuses = {r["requirement"]: r["status"] for r in result["requirements"]}
    assert statuses["python"] == "strong" and statuses["kubernetes"] == "partial"  


def test_fallback_when_quota_is_hit(net, gemini_key):
    net.add("embed", *[FakeResponse(429)] * 3)
    result = sem.semantic_match(SAMPLE_RESUME, SAMPLE_JD)
    assert result["source"] == "rule-based"
    assert "rate-limited" in result["fallback_reason"]
    assert net.count("embed") == 3


def test_fallback_on_unexpected_provider_error(monkeypatch):
    def boom(texts, task="embed"):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(sem.llm, "embed_texts", boom)
    result = sem.semantic_match(SAMPLE_RESUME, SAMPLE_JD)
    assert result["source"] == "rule-based" and result["fallback_reason"]


def test_rule_based_marks_related_skill_as_partial():
    chunks = sem.chunk_resume("Built dashboards with React and TypeScript for the support team daily.")
    reqs = sem.rule_based_requirements(chunks, "Built dashboards with React and TypeScript for the support team daily.", "We need Vue.js experience")
    status = {r["requirement"]: r["status"] for r in reqs}
    assert status.get("vue.js") == "partial"


def test_run_of_short_lines_does_not_become_one_giant_chunk():
    text = "\n".join(f"Skill number {i} listed here" for i in range(60))
    chunks = sem.chunk_resume(text)
    assert len(chunks) > 3 and all(len(c["text"]) <= 420 for c in chunks)


def test_section_headings_are_not_treated_as_requirements():
    jd = "Job description\nRole & responsibilities\nKey responsibilities:\nStrong experience building REST APIs in Python\n"
    assert sem.extract_requirements(jd) == ["Strong experience building REST APIs in Python"]
