"""Semantic job-description matching (retrieval, nothing stored).

Pipeline per request:
  resume text -> chunks      job description -> requirement lines
  Gemini embeddings (one batch call) -> cosine similarity with numpy, in memory
  -> for every requirement: best resume chunk (cited), similarity, status.

If there is no Gemini key, the quota is exhausted, or any call fails, the
result is built from the existing regex skill engine instead, and every
requirement is labeled with the source that produced it.
"""
import re
from typing import Dict, List, Optional

import numpy as np

import config
import llm
from ai_analyzer import (
    analyze_against_job_description,
    detect_all_skills,
    has_related_skill,
)

_BULLETS = " \t\u2022\u00b7\u25aa\u25cf\u25e6\u2023-\u2013*"
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_CUES = re.compile(
    r"experience|proficien|knowledge|ability|familiar|skill|must|required|strong|"
    r"understanding|degree|expertise|hands-on|years|capable|responsible|build|design|develop",
    re.I,
)


# chunking
def _pack_sentences(text: str, target: int) -> List[str]:
    """Greedily pack sentences into pieces of about `target` characters (hard-split if needed)."""
    out, cur = [], ""
    for sent in _SENTENCE_SPLIT.split(text):
        sent = sent.strip()
        if not sent:
            continue
        if cur and len(cur) + 1 + len(sent) > target:
            out.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        out.append(cur)
    final = []
    for piece in out:
        while len(piece) > target * 1.5:
            cut = piece.rfind(" ", 0, target)
            cut = cut if cut > 0 else target
            final.append(piece[:cut].strip())
            piece = piece[cut:].strip()
        final.append(piece)
    return final


def chunk_resume(text: str, max_chunks: int = config.MAX_RESUME_CHUNKS, target: int = 380) -> List[Dict]:
    """Split resume text into citable chunks (about one bullet / short paragraph).

    Short lines (usually headings such as "Skills") are glued to the next line so a chunk
    always carries some context. Each chunk gets an id (R1, R2, ...) the coach can cite."""
    chunks: List[str] = []
    pending = ""
    for raw in (text or "").splitlines():
        line = raw.strip(_BULLETS).strip()
        if not line:
            continue
        # short lines are usually headings ("Skills", "Experience"): glue to the next line
        if len(line) < 45 and not line.endswith((".", ";")):
            if pending and len(pending) + 3 + len(line) > target:
                chunks.append(pending)  # a run of short lines must not grow into one giant chunk
                pending = ""
            pending = f"{pending} | {line}".strip(" |")
            continue
        merged = f"{pending} | {line}" if pending else line
        pending = ""
        if len(merged) > target:
            chunks.extend(_pack_sentences(merged, target))
        else:
            chunks.append(merged)
    if pending:
        chunks.append(pending)
    chunks = [c for c in chunks if len(c) >= 25][:max_chunks]
    return [{"id": f"R{i + 1}", "text": c} for i, c in enumerate(chunks)]


_INTRO_LINE = re.compile(
    r"^(we are (hiring|looking)|we're (hiring|looking)|about (us|the (company|role|team))|"
    r"join (us|our)|who we are|our (mission|company|team)|equal opportunity|apply (now|today))",
    re.I,
)
# Section headings that pass the length filter but are not requirements.
_HEADING_LINE = re.compile(
    r"^(job description|role\s*(&|and)\s*responsibilities|key responsibilities|responsibilities|"
    r"requirements|qualifications|skills( required)?|nice to have|preferred( qualifications| skills)?|"
    r"what you('|\u2019)ll (do|bring)|who you are|benefits|perks)\s*:?$",
    re.I,
)

def extract_requirements(jd_text: str, max_reqs: int = config.MAX_JD_REQUIREMENTS) -> List[str]:
    """Pick requirement-like lines/sentences from a job description."""
    candidates: List[str] = []
    for raw in (jd_text or "").splitlines():
        line = raw.strip(_BULLETS).strip()
        if not line:
            continue
        parts = _SENTENCE_SPLIT.split(line) if len(line) > 220 else [line]
        for part in parts:
            part = part.strip(_BULLETS).strip()
            if (
                20 <= len(part) <= 300
                and len(part.split()) >= 3
                and not _INTRO_LINE.match(part)
                and not _HEADING_LINE.match(part)
            ): 
                candidates.append(part)
    seen, unique = set(), []
    for c in candidates:
        key = c.lower()
        if key not in seen:
            seen.add(key)
            unique.append(c)
    if len(unique) <= max_reqs:
        return unique
    cued = [c for c in unique if _CUES.search(c)]
    chosen = set(cued[:max_reqs])
    for c in unique:
        if len(chosen) >= max_reqs:
            break
        chosen.add(c)
    return [c for c in unique if c in chosen]


# similarity
def cosine_matrix(requirements: List[List[float]], chunks: List[List[float]]) -> np.ndarray:
    """Matrix of cosine similarities: rows = requirements, columns = resume chunks."""
    r = np.asarray(requirements, dtype=float)
    c = np.asarray(chunks, dtype=float)
    r = r / np.maximum(np.linalg.norm(r, axis=1, keepdims=True), 1e-12)
    c = c / np.maximum(np.linalg.norm(c, axis=1, keepdims=True), 1e-12)
    return r @ c.T


def status_for(similarity: float) -> str:
    """Strong / partial / missing from a similarity score (thresholds come from config)."""
    if similarity >= config.semantic_strong():
        return "strong"
    if similarity >= config.semantic_partial():
        return "partial"
    return "missing"


_STATUS_POINTS = {"strong": 1.0, "partial": 0.5, "missing": 0.0}


def _summarize(requirements: List[Dict]) -> Dict:
    """Counts per status and the coverage score: (strong + 0.5 * partial) / total * 100."""
    counts = {"strong": 0, "partial": 0, "missing": 0}
    for r in requirements:
        counts[r["status"]] += 1
    score = (
        round(100 * sum(_STATUS_POINTS[r["status"]] for r in requirements) / len(requirements), 1)
        if requirements
        else 0.0
    )
    return {"score": score, "counts": counts}


def semantic_requirements(chunks: List[Dict], requirements: List[str], vectors: List[List[float]]) -> List[Dict]:
    """vectors = requirement embeddings followed by chunk embeddings."""
    req_vecs, chunk_vecs = vectors[: len(requirements)], vectors[len(requirements) :]
    sims = cosine_matrix(req_vecs, chunk_vecs)
    results = []
    for i, req in enumerate(requirements):
        j = int(np.argmax(sims[i]))
        sim = float(sims[i][j])
        chunk = chunks[j]
        results.append(
            {
                "id": f"Q{i + 1}",
                "requirement": req,
                "status": status_for(sim),
                "similarity": round(sim, 3),
                "snippet": {"chunk_id": chunk["id"], "text": chunk["text"][:320]},
                "source": "semantic",
            }
        )
    return results


# rule-based fallback
def rule_based_requirements(chunks: List[Dict], resume_text: str, jd_text: str) -> List[Dict]:
    """One 'requirement' per skill found in the JD, judged by the regex engine."""
    match = analyze_against_job_description(resume_text.lower(), jd_text.lower())
    matched = {s.lower() for s in match["skills_matched"]}
    resume_skills = {s.lower() for s in detect_all_skills(resume_text.lower())}
    chunk_skills = [(c, {s.lower() for s in detect_all_skills(c["text"].lower())}) for c in chunks]

    results = []
    for i, skill in enumerate(match["jd_skills_detected"]):
        key = skill.lower()
        if key in matched:
            status = "strong"
        else:
            related = has_related_skill(key, resume_skills)
            status = "partial" if related else "missing"
        snippet = None
        for chunk, skills in chunk_skills:
            if key in skills:
                snippet = {"chunk_id": chunk["id"], "text": chunk["text"][:320]}
                break
        results.append(
            {
                "id": f"Q{i + 1}",
                "requirement": skill,
                "status": status,
                "similarity": None,
                "snippet": snippet,
                "source": "rule-based",
            }
        )
    return results


# public entry
def semantic_match(resume_text: str, jd_text: str) -> Dict:
    """Never raises for provider problems: falls back to the regex engine."""
    chunks = chunk_resume(resume_text)
    requirements = extract_requirements(jd_text)
    rule = analyze_against_job_description(resume_text.lower(), jd_text.lower())
    rule_block = {
        "source": "rule-based",
        "match_rate": rule["match_rate"],
        "jd_skills_detected": rule["jd_skills_detected"],
        "skills_matched": rule["skills_matched"],
        "skills_missing": rule["skills_missing"],
    }
    thresholds = {"strong": config.semantic_strong(), "partial": config.semantic_partial()}

    base = {
        "rule_based": rule_block,
        "thresholds": thresholds,
        "chunk_count": len(chunks),
        "requirement_count": len(requirements),
    }

    fallback_reason: Optional[str] = None
    meta: Optional[Dict] = None
    results: List[Dict] = []

    if not chunks or not requirements:
        fallback_reason = "Not enough text to compare (need resume text and job-description lines)."
    else:
        try:
            vectors, meta = llm.embed_texts(requirements + [c["text"] for c in chunks])
            results = semantic_requirements(chunks, requirements, vectors)
        except llm.AllProvidersFailed as e:
            fallback_reason = e.message
        except Exception as e:  # defensive: matching must never 500 because of the AI layer
            fallback_reason = "Semantic matching failed unexpectedly, so rule-based results are shown."
            llm.logger.info(
                '{"event":"semantic_error","error":"%s"}' % llm.redact(type(e).__name__)
            )

    if results:
        summary = _summarize(results)
        base.update(
            {
                "source": "semantic",
                "provider": "gemini",
                "model": meta["model"],
                "requirements": results,
                "meta": meta,
                "fallback_reason": None,
                **summary,
            }
        )
        return base

    rb = rule_based_requirements(chunks, resume_text, jd_text) if jd_text.strip() else []
    base.update(
        {
            "source": "rule-based",
            "provider": "rule-based",
            "model": None,
            "requirements": rb,
            "meta": None,
            "fallback_reason": fallback_reason,
            **_summarize(rb),
        }
    )
    return base
