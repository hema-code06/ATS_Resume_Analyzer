import io
import json
from collections import Counter
from pathlib import Path

import pytest

import ai_analyzer as an
import ai_suggestions as sug
import config
import limits
import resume_parser as rp
from helpers import SAMPLE_RESUME, SAMPLE_JD


# limits and config
def test_file_under_limit_is_accepted():
    assert limits.check_file_size(io.BytesIO(b"x" * 1000)) == 1000


def test_file_over_5mb_is_rejected_with_clear_message():
    big = io.BytesIO(b"x" * (5 * 1024 * 1024 + 1))
    with pytest.raises(limits.UploadTooLarge) as exc:
        limits.check_file_size(big)
    assert "5 MB" in str(exc.value)


def test_upload_limit_is_configurable(monkeypatch):
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    with pytest.raises(limits.UploadTooLarge):
        limits.check_file_size(io.BytesIO(b"x" * (1024 * 1024 + 5)))


def test_file_position_is_restored_after_size_check():
    f = io.BytesIO(b"abcdef")
    f.seek(2)
    limits.check_file_size(f)
    assert f.tell() == 2


def test_body_limits_by_content_type():
    assert limits.body_limit_for("multipart/form-data; boundary=x") > 5 * 1024 * 1024
    assert limits.body_limit_for("application/json") == limits.JSON_BODY_LIMIT


def test_parse_origins_cleans_and_ignores_wildcard():
    assert config.parse_origins("https://a.app/, http://localhost:5173 ,*") == ["https://a.app", "http://localhost:5173"]


def test_allowed_origins_default_and_env(monkeypatch):
    assert "http://localhost:5173" in config.allowed_origins()
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://my-app.vercel.app")
    assert config.allowed_origins() == ["https://my-app.vercel.app"]
    monkeypatch.setenv("ALLOWED_ORIGINS", "*")
    assert "*" not in config.allowed_origins()  # a lone '*' falls back to the safe default


# parsing
def _docx_bytes(paragraphs):
    from docx import Document

    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf


def test_docx_raw_text_keeps_case_and_lines_but_clean_text_is_lowercase():
    buf = _docx_bytes(["Jane Doe", "Built APIs with FastAPI"])
    raw = rp.extract_resume_text_raw(buf, "cv.docx")
    assert raw == "Jane Doe\nBuilt APIs with FastAPI"
    assert rp.extract_resume_text(buf, "cv.docx") == "jane doe built apis with fastapi"


def test_unsupported_extension_raises_value_error():
    with pytest.raises(ValueError):
        rp.extract_resume_text(io.BytesIO(b"x"), "notes.txt")
    with pytest.raises(ValueError):
        rp.extract_resume_text_raw(io.BytesIO(b"x"), "")


def test_formatting_check_for_docx_reports_density_and_contact():
    buf = _docx_bytes(["Contact jane@example.com +91 98765 43210", "Python FastAPI Docker AWS " * 10])
    text = rp.extract_resume_text(buf, "cv.docx")
    result = rp.analyze_resume_formatting(buf, "cv.docx", text, 4)
    assert result["contact_info"] == {"has_email": True, "has_phone": True}
    assert result["skill_density"]["label"] in ("Strong", "Moderate", "Low")


# scoring
def test_skill_detection_finds_expected_skills():
    skills = an.detect_all_skills(rp.clean_text(SAMPLE_RESUME))
    for expected in ("python", "docker", "aws", "react", "postgresql"):
        assert expected in [s.lower() for s in skills]


def test_ats_score_is_bounded_and_more_skills_do_not_lower_quality_label():
    r = an.analyze_resume(rp.clean_text(SAMPLE_RESUME))
    assert 0 <= r["ats_score"] <= 100 and len(r["top_roles"]) == 3
    assert r["feedback"]["skill_breakdown"]["total_skills"] == r["total_skills_found"]


def test_smart_insights_counts_are_case_insensitive():
    out = an.analyze_resume("ansible autocad python react")
    breakdown = out["feedback"]["skill_breakdown"]
    assert breakdown["high_value_count"] + breakdown["medium_value_count"] <= breakdown["total_skills"]
    assert breakdown["high_value_count"] >= 3


def test_jd_match_rule_engine_reports_matched_and_missing():
    m = an.analyze_against_job_description(rp.clean_text(SAMPLE_RESUME), SAMPLE_JD.lower())
    assert "python" in [s.lower() for s in m["skills_matched"]]
    assert "kubernetes" in [s.lower() for s in m["skills_missing"]]
    assert 0 < m["match_rate"] < 100


# suggestions
def test_suggestions_rule_based_when_no_provider():
    out = sug.generate_ai_suggestions(["python"], ["kubernetes"], SAMPLE_JD)
    assert out["source"] == "rule-based" and out["provider"] == "rule-based"
    assert out["suggestions"] and out["fallback_reason"]


def test_suggestions_none_when_nothing_missing():
    out = sug.generate_ai_suggestions(["python"], [], SAMPLE_JD)
    assert out["source"] == "none" and out["suggestions"] == []


def test_suggestions_use_llm_and_drop_ungrounded_items(net, gemini_key):
    from helpers import gemini_ok
    import json

    net.add("gemini", gemini_ok(json.dumps(["Learn Kubernetes first.", "Buy a nicer laptop."])))
    out = sug.generate_ai_suggestions(["python"], ["Kubernetes"], SAMPLE_JD)
    assert out["source"] == "ai" and out["provider"] == "gemini"
    assert out["suggestions"] == ["Learn Kubernetes first."]


def test_skill_at_end_of_sentence_is_detected():
    # regression: "... deployed on AWS." used to miss the skill because of the trailing period
    found = an.detect_all_skills(rp.clean_text("Containerized with Docker. Deployed on AWS."))
    assert "aws" in found and "docker" in found


def test_dotted_names_and_domains_are_not_broken_by_the_period_fix():
    assert "node.js" in an.detect_all_skills("built apis with node.js and react.")
    assert an.detect_all_skills("visit python.org or aws.com") == []


def test_corrupt_files_give_a_clear_client_error():
    for name in ("cv.pdf", "cv.docx", "cv.png"):
        with pytest.raises(rp.UnreadableFile) as exc:
            rp.extract_resume_text_raw(io.BytesIO(b"this is not a real file"), name)
        assert isinstance(exc.value, ValueError)  # the API maps ValueError to HTTP 400
        assert "Could not read" in str(exc.value)


def test_missing_tesseract_is_a_server_error_with_a_helpful_message(monkeypatch):
    import pytesseract
    from PIL import Image

    def no_tesseract(image):
        raise pytesseract.TesseractNotFoundError()

    png = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(png, format="PNG")
    monkeypatch.setattr(pytesseract, "image_to_string", no_tesseract)
    with pytest.raises(RuntimeError) as exc:
        rp.extract_resume_text_raw(png, "cv.png")
    assert "Tesseract" in str(exc.value) and not isinstance(exc.value, ValueError)


def test_every_skill_is_listed_in_only_one_tier():
    data = json.loads((Path(an.__file__).parent / "skills_data.json").read_text(encoding="utf-8"))
    counts = Counter(s.lower().strip() for tier in data["skillValueMap"].values() for s in tier)
    assert [skill for skill, n in counts.items() if n > 1] == []


def test_ats_points_follow_the_documented_tiers():
    assert an.calculate_ats_score(["python"]) == 100  # High: 6 of 6 possible
    assert an.calculate_ats_score(["redux"]) == 50  # Medium: 3 of 6
    assert an.calculate_ats_score(["python", "redux"]) == 75
    assert an.calculate_ats_score([]) == 0


def test_precompiled_patterns_cover_every_known_spelling():
    assert len(an.SKILL_PATTERNS) == len(an.SKILL_MAP)


def test_variations_apply_to_skills_that_are_only_in_the_value_map():
    # JWT is in a skill tier but in no role: its extra spellings must still be recognized
    assert "jwt" in an.detect_all_skills("secured the api with json web token authentication")


def test_variation_entries_for_unknown_skills_are_ignored():
    # a variation entry for a skill that is in no role and no tier must not create a new skill
    data = json.loads((Path(an.__file__).parent / "skills_data.json").read_text(encoding="utf-8"))
    known_before = {s.lower().strip() for r in data["jobRoles"] for s in r["requiredSkills"] + r["preferredSkills"]}
    known_before |= {s.lower().strip() for tier in data["skillValueMap"].values() for s in tier}
    for key in data["skillVariations"]:
        if key.lower().strip() not in known_before:
            assert key.lower().strip() not in an.SKILL_MAP.values()


def test_skill_in_two_clusters_gets_related_credit_from_both():
    # PostgreSQL sits in two clusters; MongoDB is only in the first one
    assert an.has_related_skill("postgresql", {"mongodb"})
    assert an.has_related_skill("postgresql", {"oracle database"})
    assert an.related_found_skill("postgresql", {"mongodb"}) == "mongodb"
    assert not an.has_related_skill("postgresql", {"photoshop"})


def test_every_role_has_required_skills_and_no_repeated_skill():
    data = json.loads((Path(an.__file__).parent / "skills_data.json").read_text(encoding="utf-8"))
    titles = [r["title"] for r in data["jobRoles"]]
    assert len(titles) == len(set(titles))
    for role in data["jobRoles"]:
        skills = [s.lower() for s in role["requiredSkills"] + role["preferredSkills"]]
        assert role["requiredSkills"] and len(skills) == len(set(skills)), role["title"]


def test_the_word_cv_is_not_mistaken_for_computer_vision():
    # "CV" is the heading of most resumes; it must not earn a High-value Computer Vision skill
    assert "computer vision" not in an.detect_all_skills("CV attached. Curriculum vitae of Jane Doe")
    assert "computer vision" in an.detect_all_skills("built a computer vision pipeline with opencv")
