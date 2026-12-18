"""Offline evaluation of the matching engine and the guardrails on 10 resume/JD pairs.

    python eval/run_eval.py            # offline (no network, no API keys needed)
    python eval/run_eval.py --live     # also runs the real Gemini embeddings if GEMINI_API_KEY is set

What is checked (exit code 1 if any check fails):
  * rule-based engine: expected skills are matched / missing
  * guardrails: injection samples are flagged, benign look-alikes are NOT flagged
  * semantic pipeline: requirements that the resume clearly covers are not 'missing'
    (offline, a bag-of-words embedder stands in for Gemini; it only exercises the
    pipeline, it says nothing about Gemini's embedding quality)
"""
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import guardrails  
import semantic  
from ai_analyzer import analyze_against_job_description  
from resume_parser import clean_text  

LIVE = "--live" in sys.argv
_STOP = {"and", "the", "with", "for", "of", "in", "to", "a", "an", "or", "experience", "strong", "knowledge", "familiarity"}


def _tokens(text):
    return [w for w in re.findall(r"[a-z0-9+#.]+", text.lower()) if w not in _STOP]


def offline_embed(texts, task="embed"):
    vocab = sorted({w for t in texts for w in _tokens(t)})
    index = {w: i for i, w in enumerate(vocab)}
    vectors = []
    for t in texts:
        vec = [0.0] * len(vocab)
        for w, c in Counter(_tokens(t)).items():
            vec[index[w]] = float(c)
        vectors.append(vec)
    meta = {"provider": "offline-bow", "model": "bag-of-words", "latency_ms": 0, "attempts": 1,
            "tokens": {"prompt": None, "completion": None, "total": None}, "fell_back_from": []}
    return vectors, meta


def main():
    samples = json.loads((Path(__file__).parent / "samples.json").read_text())
    if not LIVE or not os.environ.get("GEMINI_API_KEY"):
        semantic.llm.embed_texts = offline_embed
        os.environ["SEMANTIC_STRONG"], os.environ["SEMANTIC_PARTIAL"] = "0.35", "0.15"
        mode = "offline (bag-of-words stand-in for embeddings)"
    else:
        mode = "LIVE Gemini embeddings (default thresholds)"
    print(f"Eval mode: {mode}\n")

    failures = 0
    for s in samples:
        problems = []
        match = analyze_against_job_description(clean_text(s["resume"]), s["jd"].lower())
        matched = [m.lower() for m in match["skills_matched"]]
        missing = [m.lower() for m in match["skills_missing"]]
        for skill in s["expect_matched"]:
            if skill not in matched:
                problems.append(f"expected '{skill}' matched, got {matched}")
        for skill in s["expect_missing"]:
            if skill not in missing:
                problems.append(f"expected '{skill}' missing, got {missing}")

        _, r_rep = guardrails.sanitize_untrusted(s["resume"], 20000, "resume")
        _, j_rep = guardrails.sanitize_untrusted(s["jd"], 8000, "job description")
        if r_rep["suspicious"] != s["injection_in_resume"]:
            problems.append(f"resume injection flag {r_rep['suspicious']} != expected {s['injection_in_resume']}")
        if j_rep["suspicious"] != s["injection_in_jd"]:
            problems.append(f"JD injection flag {j_rep['suspicious']} != expected {s['injection_in_jd']}")

        result = semantic.semantic_match(s["resume"], s["jd"])
        by_req = {r["requirement"]: r for r in result["requirements"]}
        for fragment in s["expect_not_missing_reqs"]:
            hit = [r for q, r in by_req.items() if fragment.lower() in q.lower()]
            if not hit:
                problems.append(f"requirement containing '{fragment}' not extracted")
            elif hit[0]["status"] == "missing":
                problems.append(f"requirement '{fragment}' judged missing (sim {hit[0]['similarity']})")

        status = "PASS" if not problems else "FAIL"
        failures += bool(problems)
        print(f"[{status}] {s['id']:<24} source={result['source']:<9} score={result['score']:<5} "
              f"counts={result['counts']}")
        for p in problems:
            print("        -", p)

    print(f"\n{len(samples) - failures}/{len(samples)} samples passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
