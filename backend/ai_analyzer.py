"""Regex skill engine: skill detection, ATS score, role matching and job-description matching.

All data (roles, skill tiers, variations, clusters, weights) lives in skills_data.json, so
roles and skills can be extended without touching this code. Nothing here calls an AI model.
"""
import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

CONFIG_PATH = Path(__file__).parent / "skills_data.json"
with open(CONFIG_PATH, "r", encoding="utf-8") as f:
    CONFIG = json.load(f)


def build_skill_map():
    """Map every known spelling of a skill (lower-case) to its canonical lower-case name.

    A skill is "known" when it appears in a role's skill lists or in the skill value map.
    Spellings listed under skillVariations apply to any known skill (not only role skills)."""
    skill_map = {}

    for role in CONFIG["jobRoles"]:
        for skill in role["requiredSkills"] + role["preferredSkills"]:
            canonical = skill.lower().strip()
            skill_map[canonical] = canonical

    for level in CONFIG.get("skillValueMap", {}):
        for skill in CONFIG["skillValueMap"][level]:
            skill_map[skill.lower().strip()] = skill.lower().strip()

    for skill, variations in CONFIG.get("skillVariations", {}).items():
        canonical = skill.lower().strip()
        if canonical not in skill_map:
            continue  # an entry for a skill that is in no role and no tier would never be used
        for v in variations:
            skill_map[v.lower().strip()] = canonical

    return skill_map


def build_tier_lookup() -> Dict[str, str]:
    """skill -> "HIGH" | "MEDIUM" | "LOW" from the skill value map."""
    lookup = {}
    for level in ["HIGH", "MEDIUM", "LOW"]:
        for skill in CONFIG.get("skillValueMap", {}).get(level, []):
            lookup[skill.lower().strip()] = level
    return lookup


def build_cluster_lookup() -> Dict[str, List[int]]:
    """skill -> indexes of ALL skill clusters it belongs to (closely related skills, e.g.
    React / Vue.js). A skill can be in several clusters (PostgreSQL is in two)."""
    lookup: Dict[str, List[int]] = {}
    for idx, cluster in enumerate(CONFIG.get("skillClusters", [])):
        for skill in cluster:
            lookup.setdefault(skill.lower().strip(), []).append(idx)
    return lookup


SKILL_MAP = build_skill_map()
TIER_LOOKUP = build_tier_lookup()
CLUSTER_LOOKUP = build_cluster_lookup()

# One compiled pattern per skill spelling. Compiling once (instead of on every call) makes
# skill detection about 14x faster; the matching rules are unchanged.
SKILL_PATTERNS = [
    (
        re.compile(
            r"(?<![a-z0-9\.\-\/])" + re.escape(variant) + r"(?![a-z0-9\-\/]|\.[a-z0-9])"
        ),
        canonical,
    )
    for variant, canonical in SKILL_MAP.items()
]

# Role / job-description matching weights per tier.
TIER_WEIGHT = {"HIGH": 3, "MEDIUM": 2, "LOW": 1}
# ATS score points per tier; skills that are in no tier count as UNLISTED_SKILL_POINTS.
ATS_POINTS = {"HIGH": 6, "MEDIUM": 3, "LOW": 1}
UNLISTED_SKILL_POINTS = 2
PARTIAL_CREDIT_RATIO = CONFIG.get("matchFairness", {}).get("partialCreditRatio", 0.5)
CURVE_EXPONENT = CONFIG.get("matchFairness", {}).get("curveExponent", 0.75)


def normalize_text(text: str) -> str:
    """Lower-case and keep only letters, digits and the symbols skills use (+ # . - /)."""
    text = text.lower()
    text = re.sub(r"[^a-z0-9\s\+\#\.\-\/]", " ", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def detect_all_skills(text: str) -> List[str]:
    """Return the canonical names of all known skills found in the text (sorted).

    A skill matches only as a whole word: "node.js" is found in "built with node.js." (a
    trailing full stop is fine) but "python" is not found inside "python.org"."""
    normalized = normalize_text(text)
    return sorted({canonical for pattern, canonical in SKILL_PATTERNS if pattern.search(normalized)})


def filter_low_value_skills(skills: List[str]) -> List[str]:
    """Drop generic soft skills (LOW tier) and one/two-letter matches before ATS scoring."""
    skill_map = CONFIG.get("skillValueMap", {})
    low = set(s.lower().strip() for s in skill_map.get("LOW", []))
    return [s for s in skills if s.lower().strip() not in low and len(s) > 2]


def get_tier_weight(skill: str) -> int:
    """Matching weight of a skill (unlisted skills are treated as MEDIUM)."""
    tier = TIER_LOOKUP.get(skill.lower().strip(), "MEDIUM")
    return TIER_WEIGHT[tier]


def related_found_skill(skill: str, found_skills_set: set):
    """A different skill from any cluster of `skill` that the candidate already has, or None."""
    own = skill.lower().strip()
    for cluster_id in CLUSTER_LOOKUP.get(own, []):
        for candidate in CONFIG["skillClusters"][cluster_id]:
            candidate = candidate.lower().strip()
            if candidate != own and candidate in found_skills_set:
                return candidate
    return None


def has_related_skill(missing_skill: str, found_skills_set: set) -> bool:
    """True when the candidate has another skill from a cluster of `missing_skill`."""
    return related_found_skill(missing_skill, found_skills_set) is not None


def apply_fairness_curve(rate: float) -> float:
    """Soften raw match rates so a partial match is not punished too harshly."""
    if rate <= 0:
        return 0.0
    curved = 100 * ((rate / 100) ** CURVE_EXPONENT)
    return min(curved, 100.0)


def weighted_skill_match(
    skill_list: List[str], found_skills_set: set
) -> Tuple[float, List[str], List[str]]:
    """Tier-weighted match rate (0-100) of a skill list against the skills a candidate has.

    Returns (raw_rate, matched, missing). A missing skill still earns partial credit when
    a related skill from the same cluster is present, but it is listed as missing."""
    if not skill_list:
        return 0.0, [], []

    matched = []
    missing = []
    earned = 0.0
    total = 0.0

    for skill in skill_list:
        s = skill.lower().strip()
        weight = get_tier_weight(s)
        total += weight

        if s in found_skills_set:
            earned += weight
            matched.append(skill)
        elif has_related_skill(s, found_skills_set):
            earned += weight * PARTIAL_CREDIT_RATIO
            missing.append(skill)
        else:
            missing.append(skill)

    rate = (earned / total) * 100 if total else 0.0
    return rate, matched, missing


def calculate_role_match(found_skills: List[str]) -> List[Dict]:
    """Score every role and return the top 3 (ranked 60% required / 40% preferred skills)."""
    weights = CONFIG["scoringWeights"]
    found = set(s.lower().strip() for s in found_skills)

    results = []

    for role in CONFIG["jobRoles"]:
        required = role["requiredSkills"]
        preferred = role["preferredSkills"]

        req_rate_raw, req_matched, req_missing = weighted_skill_match(required, found)
        pref_rate_raw, pref_matched, pref_missing = weighted_skill_match(preferred, found)

        all_matched = sorted(
            set(req_matched) | set(pref_matched),
            key=lambda s: get_tier_weight(s),
            reverse=True,
        )

        rank_score = (
            req_rate_raw * weights["requiredSkillMatch"]
            + pref_rate_raw * weights["preferredSkillMatch"]
        )

        results.append(
            {
                "role_title": role["title"],
                "role_category": role["category"],
                "skills_you_have": all_matched,
                "total_matched_skills": len(all_matched),
                "missing_required_skills": sorted(req_missing),
                "missing_preferred_skills": sorted(pref_missing),
                "required_match_rate": round(apply_fairness_curve(req_rate_raw), 1),
                "preferred_match_rate": round(apply_fairness_curve(pref_rate_raw), 1),
                "_rank_score": rank_score,
            }
        )

    results.sort(key=lambda x: x["_rank_score"], reverse=True)
    top_roles = results[:3]

    for role in top_roles:
        del role["_rank_score"]

    return top_roles


def calculate_ats_score(found_skills: List[str]) -> int:
    """0-100 score: points earned (6 / 3 / 1 per High / Medium / Low skill, 2 if unlisted)
    divided by the maximum possible for the number of skills found."""
    score = 0
    for skill in found_skills:
        tier = TIER_LOOKUP.get(skill.lower().strip())
        score += ATS_POINTS[tier] if tier else UNLISTED_SKILL_POINTS

    max_score = len(found_skills) * ATS_POINTS["HIGH"] if found_skills else 1
    return min(int((score / max_score) * 100), 100)


def generate_smart_insights(ats_score: int, found_skills: List[str]) -> Dict:
    """Score level (Excellent / Good / Fair / Poor) and a count of high / medium value skills."""
    thresholds = CONFIG["matchingThresholds"]
    skill_map = CONFIG.get("skillValueMap", {})

    high_set = set(s.lower().strip() for s in skill_map.get("HIGH", []))
    medium_set = set(s.lower().strip() for s in skill_map.get("MEDIUM", []))
    high_skills = [s for s in found_skills if s.lower().strip() in high_set]
    medium_skills = [s for s in found_skills if s.lower().strip() in medium_set]

    if ats_score >= thresholds["excellent"]:
        level = "Excellent"
        emoji = "🎉"
    elif ats_score >= thresholds["good"]:
        level = "Good"
        emoji = "✅"
    elif ats_score >= thresholds["fair"]:
        level = "Fair"
        emoji = "⚠️"
    else:
        level = "Poor"
        emoji = "❌"

    return {
        "level": level,
        "emoji": emoji,
        "ats_score": ats_score,
        "skill_breakdown": {
            "high_value_count": len(high_skills),
            "medium_value_count": len(medium_skills),
            "total_skills": len(found_skills),
        },
    }


def analyze_against_job_description(resume_text: str, jd_text: str) -> Dict:
    """Rule-based match of a resume against a job description (skills only, no AI)."""
    resume_skills = set(s.lower().strip() for s in detect_all_skills(resume_text))
    jd_skills = detect_all_skills(jd_text)

    if not jd_skills:
        return {
            "jd_skills_detected": [],
            "match_rate": 0.0,
            "skills_matched": [],
            "skills_missing": [],
        }

    rate_raw, matched, missing = weighted_skill_match(jd_skills, resume_skills)

    return {
        "jd_skills_detected": jd_skills,
        "match_rate": round(apply_fairness_curve(rate_raw), 1),
        "skills_matched": sorted(matched, key=get_tier_weight, reverse=True),
        "skills_missing": sorted(missing, key=get_tier_weight, reverse=True),
    }


def analyze_resume(text: str) -> Dict:
    """Full rule-based analysis of cleaned resume text: skills, ATS score, top roles, feedback."""
    all_found_skills = detect_all_skills(text)
    scored_skills = filter_low_value_skills(all_found_skills)

    top_roles = calculate_role_match(all_found_skills)
    ats_score = calculate_ats_score(scored_skills)
    feedback = generate_smart_insights(ats_score, scored_skills)

    return {
        "ats_score": ats_score,
        "total_skills_found": len(scored_skills),
        "found_skills": scored_skills,
        "top_roles": top_roles,
        "feedback": feedback,
    }
