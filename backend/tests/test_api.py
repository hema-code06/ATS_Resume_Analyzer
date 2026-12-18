"""Endpoint tests. They need FastAPI + httpx (see requirements-dev.txt) and are
skipped automatically when those packages are not installed."""
import importlib
import io
import json

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient 

from helpers import gemini_ok, SAMPLE_RESUME, SAMPLE_JD  

ORIGIN = "https://my-app.vercel.app"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", ORIGIN + ",http://localhost:5173")
    import main

    importlib.reload(main)
    return TestClient(main.app)


def _docx(text_lines):
    from docx import Document

    doc = Document()
    for line in text_lines:
        doc.add_paragraph(line)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def test_health_check_still_has_message(client):
    body = client.get("/").json()
    assert "running" in body["message"] and body["llm"] == {"gemini": False, "groq": False}


def test_upload_keeps_old_fields_and_adds_resume_text_and_guardrails(client):
    data = _docx(SAMPLE_RESUME.splitlines())
    r = client.post("/upload", files={"file": ("cv.docx", data, DOCX_MIME)})
    assert r.status_code == 200
    body = r.json()
    for key in ("filename", "analysis", "formatting_check", "feedback"):
        assert key in body
    assert body["resume_text"].startswith("Jane Doe") and "guardrails" in body


def test_upload_over_5mb_returns_413_with_clear_message(client):
    big = b"x" * (5 * 1024 * 1024 + 10)
    r = client.post("/upload", files={"file": ("cv.docx", big, DOCX_MIME)})
    assert r.status_code == 413 and "5 MB" in r.json()["detail"]


def test_cors_allows_configured_origin_only(client):
    ok = client.get("/", headers={"Origin": ORIGIN})
    bad = client.get("/", headers={"Origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == ORIGIN
    assert "access-control-allow-origin" not in bad.headers


def test_match_jd_still_works_and_labels_provider(client):
    data = _docx(SAMPLE_RESUME.splitlines())
    r = client.post("/match-jd", files={"file": ("cv.docx", data, DOCX_MIME)}, data={"job_description": SAMPLE_JD})
    assert r.status_code == 200
    body = r.json()
    assert body["ai_suggestions"]["provider"] == "rule-based" and "guardrails" in body


def test_coach_endpoint_validates_and_answers(client, net, gemini_key):
    net.add("gemini", gemini_ok(json.dumps({"answer": "Add Kubernetes.", "citations": [{"chunk_id": "R1"}], "suggestions": []})))
    r = client.post("/coach", json={"resume_text": SAMPLE_RESUME, "job_description": SAMPLE_JD, "question": "Improve?"})
    assert r.status_code == 200 and r.json()["provider"] == "gemini"
    assert client.post("/coach", json={"resume_text": "", "job_description": SAMPLE_JD, "question": "x"}).status_code == 400


def test_rewrite_bullet_endpoint_and_length_limit(client):
    r = client.post("/rewrite-bullet", json={"bullet": "Worked on REST APIs"})
    assert r.status_code == 200 and "[add real number]" in r.json()["rewrite"]
    assert client.post("/rewrite-bullet", json={"bullet": "x" * 1000}).status_code == 413


def test_semantic_match_endpoint_falls_back_without_key(client):
    r = client.post("/semantic-match", json={"resume_text": SAMPLE_RESUME, "job_description": SAMPLE_JD})
    assert r.status_code == 200 and r.json()["source"] == "rule-based"


def test_corrupt_upload_returns_400_with_a_clear_message(client):
    r = client.post("/upload", files={"file": ("cv.pdf", b"not a real pdf", "application/pdf")})
    assert r.status_code == 400 and "Could not read" in r.json()["detail"]
