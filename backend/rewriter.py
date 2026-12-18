"""Resume bullet rewriter.

Hard rule: never invent facts or numbers. The model may only reword what the
bullet already says; where a number would help it must insert the placeholder
"[add real number]". The output is machine-checked (validate_rewrite) and any
rewrite that adds a number, a tool/name or another placeholder is rejected."""
import re
from typing import Dict, List

import config
import guardrails
import llm

PLACEHOLDER = "[add real number]"
_PLACEHOLDER_RE = re.compile(r"\[\s*add real number\s*\]", re.I)
_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+#/-]*")
_NUMBER_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "dozen", "dozens", "hundred", "hundreds", "thousand", "thousands", "million",
    "millions", "billion", "double", "triple", "half",
}

TASK_RULES = f"""Task: rewrite ONE resume bullet so it is stronger.
Rules:
- Start with a strong action verb in past tense (present tense only if the bullet is clearly current work).
- Make the impact clearer by tightening the wording, but keep EVERY fact exactly as written.
- NEVER add numbers, percentages, team sizes, tools, technologies, employers, names or results that are not in the original.
- If a number or metric would make the bullet stronger and the original has none, insert exactly {PLACEHOLDER} where it belongs. Never guess a value.
- One bullet, one line, under 40 words, no bullet symbol.
Respond with ONLY this JSON object, no markdown fences:
{{"rewrite": "...", "notes": ["short note on what changed"]}}"""


def _numbers(text: str) -> set:
    return {n.replace(",", "") for n in _NUMBER_RE.findall(text)}


def validate_rewrite(original: str, rewrite: str) -> List[str]:
    """Return a list of problems; an empty list means the rewrite is acceptable."""
    problems: List[str] = []
    if not rewrite or not rewrite.strip():
        return ["empty rewrite"]
    if len(rewrite) > 600:
        problems.append("rewrite too long")

    for token in _BRACKET_RE.findall(rewrite):
        if not _PLACEHOLDER_RE.fullmatch(token):
            problems.append(f"unknown placeholder {token}")

    body = _PLACEHOLDER_RE.sub(" ", rewrite)
    new_numbers = _numbers(body) - _numbers(original)
    if new_numbers:
        problems.append("new number(s) not in the original: " + ", ".join(sorted(new_numbers)))

    orig_words = {w.lower() for w in _WORD_RE.findall(original)}
    rew_words = [w for w in _WORD_RE.findall(body)]
    new_number_words = {
        w.lower() for w in rew_words if w.lower() in _NUMBER_WORDS
    } - orig_words
    if new_number_words:
        problems.append("new quantity word(s): " + ", ".join(sorted(new_number_words)))

    new_names = []
    for idx, w in enumerate(rew_words):
        if idx == 0 or w.lower() in orig_words:
            continue
        capitalized = w[0].isupper() and not w.isupper()
        acronym = w.isupper() and len(w) > 1
        technical = bool(re.search(r"[0-9.+#/]", w.strip(".")))
        looks_named = capitalized or acronym or technical
        if looks_named:
            new_names.append(w)
    if new_names:
        problems.append("new name/tool term(s) not in the original: " + ", ".join(new_names[:5]))
    return problems


def _make_validator(original: str):
    def validate(data):
        if not isinstance(data, dict) or not isinstance(data.get("rewrite"), str):
            raise llm.InvalidOutput("invalid_output", "rewrite missing")
        rewrite = " ".join(data["rewrite"].split())
        problems = validate_rewrite(original, rewrite)
        if problems:
            raise llm.InvalidOutput("invalid_output", "; ".join(problems))
        raw_notes = data.get("notes")
        notes = [
            n.strip()
            for n in (raw_notes if isinstance(raw_notes, list) else [])
            if isinstance(n, str) and n.strip()
        ][:4]
        return {"rewrite": rewrite, "notes": notes}

    return validate


# rule-based fallback
_WEAK_OPENERS = [
    (re.compile(r"^(?:was |were )?responsible for\s+", re.I), "Owned "),
    (re.compile(r"^(?:was |were )?tasked with\s+", re.I), "Handled "),
    (re.compile(r"^worked on\s+", re.I), "Contributed to "),
    (re.compile(r"^(?:was |were )?involved in\s+", re.I), "Contributed to "),
    (re.compile(r"^participated in\s+", re.I), "Contributed to "),
    (re.compile(r"^helped (?:to |with )?", re.I), "Supported "),
    (re.compile(r"^assisted (?:in |with )?", re.I), "Supported "),
]
_GERUNDS = {
    "developing": "Developed", "building": "Built", "designing": "Designed",
    "implementing": "Implemented", "managing": "Managed", "creating": "Created",
    "leading": "Led", "optimizing": "Optimized", "testing": "Tested",
    "writing": "Wrote", "analyzing": "Analyzed", "deploying": "Deployed",
    "automating": "Automated", "maintaining": "Maintained",
}


def rule_based_rewrite(original: str) -> Dict:
    text = " ".join(original.split()).lstrip("\u2022-*\u2013 ").strip()
    notes: List[str] = []
    rewritten = text
    for pattern, verb in _WEAK_OPENERS:
        if pattern.match(rewritten):
            rest = pattern.sub("", rewritten, count=1)
            rewritten = verb + rest
            notes.append("Replaced a weak opener with a stronger action verb.")
            break
    else:
        first = rewritten.split(" ", 1)
        key = first[0].lower()
        if key in _GERUNDS:
            rewritten = _GERUNDS[key] + (" " + first[1] if len(first) > 1 else "")
            notes.append("Changed the opening word to past-tense action verb.")
    if rewritten and rewritten[0].islower():
        rewritten = rewritten[0].upper() + rewritten[1:]
    added_placeholder = not _NUMBER_RE.search(rewritten)
    if added_placeholder:
        rewritten = rewritten.rstrip(".") + f" {PLACEHOLDER}"
    if not notes:
        notes.append(
            "No weak opening was found, so only a placeholder was added."
            if added_placeholder
            else "The bullet already starts with an action verb; no safe automatic change."
        )
    return {"rewrite": rewritten, "notes": notes}


def rewrite_bullet(bullet: str) -> Dict:
    clean, report = guardrails.sanitize_untrusted(bullet, config.max_bullet_chars(), "bullet")
    clean = " ".join(clean.split())
    if not clean:
        raise ValueError("The bullet is empty.")

    nonce, canary = guardrails.new_nonce(), guardrails.new_canary()
    system = guardrails.build_system_prompt(TASK_RULES, canary, nonce)
    user = "Resume bullet:\n" + guardrails.wrap_untrusted("BULLET", clean, nonce)

    try:
        data, meta = llm.generate_json(
            "rewrite",
            system,
            user,
            validate=_make_validator(clean),
            max_tokens=1500,
            canary=canary,
            input_suspicious=report["suspicious"],
        )
        out = {"source": "ai", "provider": meta["provider"], "model": meta["model"], "meta": meta, **data}
        warnings: List[str] = []
    except llm.AllProvidersFailed as e:
        report = guardrails.add_blocked_finding(report, e.fallbacks)
        out = {
            "source": "rule-based",
            "provider": "rule-based",
            "model": None,
            "meta": None,
            **rule_based_rewrite(clean),
        }
        warnings = [e.message + " (Limited verb-only rewrite.)"]

    out.update(
        {
            "original": clean,
            "placeholders": len(_PLACEHOLDER_RE.findall(out["rewrite"])),
            "warnings": warnings,
            "guardrails": report,
        }
    )
    return out
