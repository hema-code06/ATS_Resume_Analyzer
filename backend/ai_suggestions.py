"""Skill-gap suggestions for the job description match.

Provider order: Gemini -> Groq -> rule-based. The response always says which
one answered (`provider`) and keeps the old `source` field ("ai" when any LLM
answered, "rule-based" otherwise, "none" when nothing is missing)."""
from typing import Dict, List

import guardrails
import llm
from ai_analyzer import CLUSTER_LOOKUP, CONFIG, get_tier_weight

MAX_SUGGESTIONS = 5
JD_EXCERPT_CHARS = 1500

TASK_RULES = f"""Task: a candidate's resume is being compared with a job description.
You get the skills the candidate already has and the skills the job needs that the
candidate is missing. Give up to {MAX_SUGGESTIONS} short, specific, prioritized suggestions
about which MISSING skills to learn first and briefly why. Mention only skills from the
missing list. Do not comment on resume formatting or wording and do not rate the candidate.
Respond with ONLY a JSON array of strings: no other text, no markdown fences."""


def generate_rule_based_suggestions(
    skills_matched: List[str], skills_missing: List[str]
) -> List[str]:
    matched_set = set(s.lower().strip() for s in skills_matched)
    ranked = sorted(skills_missing, key=get_tier_weight, reverse=True)[:MAX_SUGGESTIONS]

    suggestions = []
    for skill in ranked:
        cluster_id = CLUSTER_LOOKUP.get(skill.lower().strip())
        related = None
        if cluster_id is not None:
            for c_skill in CONFIG["skillClusters"][cluster_id]:
                if c_skill.lower().strip() in matched_set:
                    related = c_skill
                    break

        if related:
            suggestions.append(
                f"Learn {skill} next - you already know {related}, a closely related "
                f"skill, so this should be a fairly natural next step."
            )
        else:
            suggestions.append(
                f"Learn {skill} - it's one of the higher-priority skills this job is looking for."
            )

    return suggestions


def _make_validator(skills_missing: List[str]):
    missing_lower = [s.lower() for s in skills_missing]

    def validate(data):
        if not isinstance(data, list):
            raise llm.InvalidOutput("invalid_output", "suggestions were not a JSON array")
        good = []
        for item in data:
            if not isinstance(item, str) or not item.strip() or len(item) > 400:
                continue
            # grounding check: each suggestion must name at least one missing skill
            if any(skill in item.lower() for skill in missing_lower):
                good.append(item.strip())
        if not good:
            raise llm.InvalidOutput("invalid_output", "no suggestion named a missing skill")
        return good[:MAX_SUGGESTIONS]

    return validate


def generate_ai_suggestions(
    skills_matched: List[str], skills_missing: List[str], jd_text: str
) -> Dict:
    if not skills_missing:
        return {
            "available": True,
            "source": "none",
            "provider": "none",
            "suggestions": [],
            "guardrails": guardrails.empty_report(),
        }

    clean_jd, report = guardrails.sanitize_untrusted(
        jd_text, JD_EXCERPT_CHARS, "job description"
    )
    nonce, canary = guardrails.new_nonce(), guardrails.new_canary()
    system = guardrails.build_system_prompt(TASK_RULES, canary, nonce)
    user = (
        f"Skills the candidate already has that match this job: {', '.join(skills_matched) or 'none'}\n"
        f"Skills this job needs that the candidate is missing: {', '.join(skills_missing)}\n\n"
        "Job description excerpt:\n" + guardrails.wrap_untrusted("JD", clean_jd, nonce)
    )

    fallback_reason = None
    try:
        suggestions, meta = llm.generate_json(
            "suggestions",
            system,
            user,
            validate=_make_validator(skills_missing),
            max_tokens=2048,
            canary=canary,
            input_suspicious=report["suspicious"],
        )
        return {
            "available": True,
            "source": "ai",
            "provider": meta["provider"],
            "model": meta["model"],
            "meta": meta,
            "suggestions": suggestions,
            "guardrails": report,
        }
    except llm.AllProvidersFailed as e:
        fallback_reason = e.message
        report = guardrails.add_blocked_finding(report, e.fallbacks)

    return {
        "available": True,
        "source": "rule-based",
        "provider": "rule-based",
        "model": None,
        "meta": None,
        "fallback_reason": fallback_reason,
        "suggestions": generate_rule_based_suggestions(skills_matched, skills_missing),
        "guardrails": report,
    }
