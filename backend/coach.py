"""Resume-grounded AI coach. Stateless: the client sends the resume text and
job description with every request; nothing is stored. Answers must come only
from those two texts and cite resume chunks (R1, R2, ...)."""
from typing import Dict

import config
import guardrails
import llm
from ai_analyzer import analyze_against_job_description, detect_all_skills
from ai_suggestions import generate_rule_based_suggestions
from semantic import chunk_resume

REFUSAL = "I can only answer questions about your resume and this job description."
MAX_SUGGESTIONS = 5
MAX_ANSWER_CHARS = 1500

TASK_RULES = f"""Task: answer the candidate's QUESTION about their resume compared with the job description.
Rules:
- Use ONLY facts found in the resume chunks and the job description. Never invent employers,
  tools, dates, numbers or achievements. If the resume does not say it, say it is not in the resume.
- Every statement about the resume must be backed by a citation: the id of a resume chunk, such as R3.
- If the question is not about this resume or job, answer exactly: "{REFUSAL}" with no citations.
- Never rate or score the candidate and never say whether to hire them.
- Answer in at most 150 words, then give up to {MAX_SUGGESTIONS} concrete suggestions.
Respond with ONLY this JSON object, no markdown fences:
{{"answer": "...", "citations": [{{"chunk_id": "R1"}}], "suggestions": ["..."]}}"""


def _make_validator(chunk_map: Dict[str, str]):
    def validate(data):
        if not isinstance(data, dict):
            raise llm.InvalidOutput("invalid_output", "coach answer was not a JSON object")
        answer = data.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            raise llm.InvalidOutput("invalid_output", "coach answer text missing")
        citations, dropped = [], 0
        seen = set()
        raw_citations = data.get("citations")
        for item in raw_citations if isinstance(raw_citations, list) else []:
            cid = item.get("chunk_id") if isinstance(item, dict) else item
            if isinstance(cid, str) and cid in chunk_map:
                if cid not in seen:
                    seen.add(cid)
                    citations.append({"chunk_id": cid, "text": chunk_map[cid][:320]})
            else:
                dropped += 1
        raw_suggestions = data.get("suggestions")
        suggestions = [
            s.strip()
            for s in (raw_suggestions if isinstance(raw_suggestions, list) else [])
            if isinstance(s, str) and s.strip()
        ][:MAX_SUGGESTIONS]
        return {
            "answer": answer.strip()[:MAX_ANSWER_CHARS],
            "citations": citations,
            "suggestions": suggestions,
            "dropped_citations": dropped,
        }

    return validate


def _rule_based(chunks, clean_resume: str, clean_jd: str) -> Dict:
    match = analyze_against_job_description(clean_resume.lower(), clean_jd.lower())
    matched = match["skills_matched"]
    missing = match["skills_missing"]
    if match["jd_skills_detected"]:
        answer = (
            "Rule-based skill-gap summary. "
            f"Your resume covers about {match['match_rate']}% of the skills this job asks for. "
            f"Matched: {', '.join(matched[:8]) or 'none'}. Missing: {', '.join(missing[:8]) or 'none'}."
        )
    else:
        answer = (
            "No recognizable skills were found in the job description, so no rule-based "
            "summary is possible."
        )
    cites, used = [], set()
    wanted = {s.lower() for s in matched}
    for chunk in chunks:
        if wanted & {s.lower() for s in detect_all_skills(chunk["text"].lower())}:
            if chunk["id"] not in used:
                used.add(chunk["id"])
                cites.append({"chunk_id": chunk["id"], "text": chunk["text"][:320]})
        if len(cites) >= 3:
            break
    return {
        "answer": answer,
        "citations": cites,
        "suggestions": generate_rule_based_suggestions(matched, missing),
        "answered_question": False,
    }


def coach_answer(resume_text: str, jd_text: str, question: str) -> Dict:
    clean_resume, r_rep = guardrails.sanitize_untrusted(resume_text, config.max_resume_chars(), "resume")
    clean_jd, j_rep = guardrails.sanitize_untrusted(jd_text, config.max_jd_chars(), "job description")
    clean_q, q_rep = guardrails.sanitize_untrusted(question, config.max_question_chars(), "question")
    report = guardrails.merge_reports(r_rep, j_rep, q_rep)

    chunks = chunk_resume(clean_resume)
    if not chunks:
        raise ValueError("The resume text is too short to analyze.")
    chunk_map = {c["id"]: c["text"] for c in chunks}

    nonce, canary = guardrails.new_nonce(), guardrails.new_canary()
    system = guardrails.build_system_prompt(TASK_RULES, canary, nonce)
    resume_block = "\n".join(f"[{c['id']}] {c['text']}" for c in chunks)
    user = (
        "Resume chunks:\n"
        + guardrails.wrap_untrusted("RESUME", resume_block, nonce)
        + "\n\nJob description:\n"
        + guardrails.wrap_untrusted("JD", clean_jd, nonce)
        + "\n\nCandidate question:\n"
        + guardrails.wrap_untrusted("QUESTION", clean_q, nonce)
    )

    try:
        data, meta = llm.generate_json(
            "coach",
            system,
            user,
            validate=_make_validator(chunk_map),
            max_tokens=2500,
            canary=canary,
            input_suspicious=report["suspicious"],
            allowed_phrases=(REFUSAL,),
        )
        refused = data["answer"].strip() == REFUSAL
        warnings = []
        if not data["citations"] and not refused:
            warnings.append(
                "The AI did not cite any resume text for this answer, so treat it with caution."
            )
        if data["dropped_citations"]:
            warnings.append(
                f"{data['dropped_citations']} citation(s) pointed to text that is not in your resume and were removed."
            )
        return {
            "answer": data["answer"],
            "citations": data["citations"],
            "suggestions": data["suggestions"],
            "grounded": bool(data["citations"]) or refused,
            "answered_question": True,
            "source": "ai",
            "provider": meta["provider"],
            "model": meta["model"],
            "meta": meta,
            "warnings": warnings,
            "guardrails": report,
        }
    except llm.AllProvidersFailed as e:
        fb = _rule_based(chunks, clean_resume, clean_jd)
        return {
            **fb,
            "grounded": bool(fb["citations"]),
            "source": "rule-based",
            "provider": "rule-based",
            "model": None,
            "meta": None,
            "warnings": [e.message],
            "guardrails": guardrails.add_blocked_finding(report, e.fallbacks),
        }
