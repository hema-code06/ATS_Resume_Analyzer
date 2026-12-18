"""FastAPI application: routes, request-size limit and CORS.

Business logic lives in the other modules; this file only validates input, calls them and
turns errors into clear HTTP responses. Nothing is stored: files and texts exist only for
the duration of a request.
"""
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import config
import guardrails
import limits
import llm
from resume_parser import (
    extract_resume_text_raw,
    clean_text,
    analyze_resume_formatting,
    detect_hidden_text,
)
from ai_analyzer import analyze_resume, analyze_against_job_description
from ai_suggestions import generate_ai_suggestions
from semantic import semantic_match
from coach import coach_answer
from rewriter import rewrite_bullet

app = FastAPI(title="ATS Resume Analyzer API")

@app.middleware("http")
async def limit_request_size(request: Request, call_next):
    if request.method == "POST":
        content_type = request.headers.get("content-type", "")
        declared = request.headers.get("content-length")
        try:
            declared_size = int(declared) if declared is not None else None
        except ValueError:
            declared_size = None
        if declared_size is not None and declared_size > limits.body_limit_for(content_type):
            return JSONResponse(
                status_code=413, content={"detail": limits.too_large_message(content_type)}
            )
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=config.allowed_origins(),
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

def _server_error(prefix: str, exc: Exception) -> HTTPException:
    """HTTP 500 whose message can never contain an API key."""
    return HTTPException(status_code=500, detail=f"{prefix}: {llm.redact(str(exc))}")


def _read_resume(file: UploadFile):
    """Validate size, extract the text once. Returns (raw_text, cleaned_text)."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="File is required")
    try:
        limits.check_file_size(file.file)
    except limits.UploadTooLarge as e:
        raise HTTPException(status_code=413, detail=str(e))

    raw = extract_resume_text_raw(file.file, file.filename)
    text = clean_text(raw)
    if not text:
        raise HTTPException(status_code=400, detail="Could not extract text from file!!")
    return raw, text


def _resume_report(raw_text: str, file: UploadFile):
    """Suspicious-content report for a resume: text patterns plus hidden (white/tiny) text."""
    _, text_report = guardrails.sanitize_untrusted(raw_text, config.max_resume_chars(), "resume")
    hidden = guardrails.hidden_text_report(detect_hidden_text(file.file, file.filename))
    return guardrails.merge_reports(text_report, hidden)


def _check_text(value: str, name: str, limit: int) -> str:
    """Trim and validate user text: 400 when empty, 413 when longer than `limit`."""
    value = (value or "").strip()
    if not value:
        raise HTTPException(status_code=400, detail=f"{name} is required")
    if len(value) > limit:
        raise HTTPException(
            status_code=413, detail=f"{name} is too long (limit {limit} characters)."
        )
    return value


# routes
@app.get("/")
def health_check():
    return {
        "message": "ATS Resume Analyzer API running successfully..",
        "llm": llm.status(),
    }


@app.post("/upload")
def upload_resume(file: UploadFile = File(...)):
    try:
        raw, text = _read_resume(file)

        result = analyze_resume(text)
        formatting = analyze_resume_formatting(
            file.file, file.filename, text, result["total_skills_found"]
        )

        return {
            "filename": file.filename,
            "analysis": {
                "ats_score": result["ats_score"],
                "total_skills_found": result["total_skills_found"],
                "found_skills": result["found_skills"],
                "top_roles": result["top_roles"],
            },
            "formatting_check": formatting,
            "feedback": result["feedback"],
            "resume_text": raw[: config.max_resume_chars()],
            "guardrails": _resume_report(raw, file),
        }

    except HTTPException:
        raise

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    except Exception as e:
        raise _server_error("Resume processing failed", e)


@app.post("/match-jd")
def match_job_description(
    file: UploadFile = File(...), job_description: str = Form(...)
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="File is required")

    job_description = _check_text(
        job_description, "Job description", config.max_jd_chars()
    )

    try:
        raw, text = _read_resume(file)

        match = analyze_against_job_description(text, job_description)

        if not match["jd_skills_detected"]:
            raise HTTPException(
                status_code=400,
                detail="Could not detect any recognizable skills in the job description.",
            )

        ai = generate_ai_suggestions(
            match["skills_matched"], match["skills_missing"], job_description
        )

        report = guardrails.merge_reports(
            _resume_report(raw, file), ai.get("guardrails")
        )

        return {
            "filename": file.filename,
            "match_rate": match["match_rate"],
            "jd_skills_detected": match["jd_skills_detected"],
            "skills_matched": match["skills_matched"],
            "skills_missing": match["skills_missing"],
            "ai_suggestions": ai,
            "guardrails": report,
        }

    except HTTPException:
        raise

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    except Exception as e:
        raise _server_error("Job description matching failed", e)


class SemanticRequest(BaseModel):
    resume_text: str = ""
    job_description: str = ""


class CoachRequest(BaseModel):
    resume_text: str = ""
    job_description: str = ""
    question: str = ""


class BulletRequest(BaseModel):
    bullet: str = ""


@app.post("/semantic-match")
def semantic_match_route(body: SemanticRequest):
    resume = _check_text(body.resume_text, "Resume text", config.max_resume_chars())
    jd = _check_text(body.job_description, "Job description", config.max_jd_chars())
    try:
        clean_resume, r_rep = guardrails.sanitize_untrusted(resume, config.max_resume_chars(), "resume")
        clean_jd, j_rep = guardrails.sanitize_untrusted(jd, config.max_jd_chars(), "job description")
        result = semantic_match(clean_resume, clean_jd)
        result["guardrails"] = guardrails.merge_reports(r_rep, j_rep)
        return result
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise _server_error("Semantic matching failed", e)


@app.post("/coach")
def coach_route(body: CoachRequest):
    resume = _check_text(body.resume_text, "Resume text", config.max_resume_chars())
    jd = _check_text(body.job_description, "Job description", config.max_jd_chars())
    question = _check_text(body.question, "Question", config.max_question_chars())
    try:
        return coach_answer(resume, jd, question)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise _server_error("Coach failed", e)


@app.post("/rewrite-bullet")
def rewrite_bullet_route(body: BulletRequest):
    bullet = _check_text(body.bullet, "Bullet", config.max_bullet_chars())
    try:
        return rewrite_bullet(bullet)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise _server_error("Bullet rewrite failed", e)
