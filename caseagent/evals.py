"""Score each job separately against hand-labeled sets. Uses a throwaway database."""
import json
import tempfile
import time
from pathlib import Path

from . import config, db, guardrails, jobs


def load(name):
    return json.loads((config.ROOT / "data" / name).read_text())


def triage_eval():
    print(f"\nTriage ({config.MODEL})")
    scores, misses = {}, []
    for item in load("eval_triage.json"):
        case = {"subject": item["subject"], "description": item["description"], "product": "AcmeHub",
                "flags": guardrails.flags(item["description"]), "reopen_count": 0}
        t = jobs.classify(case, {"tier": item["tier"]})
        cat, pri = t["category"] == item["category"], t["priority"] == item["priority"]
        scores.setdefault(item["set"], []).append(
            (cat, pri, cat and pri, t["confidence"] < config.CONFIDENCE_THRESHOLD))
        if not (cat and pri):
            misses.append(f"  {item['subject']}: got {t['category']}/{t['priority']} "
                          f"({t['confidence']:.2f}), expected {item['category']}/{item['priority']}")
        print(".", end="", flush=True)
    print()
    for name, got in scores.items():
        n = len(got)
        cat, pri, both, low = (100 * sum(col) / n for col in zip(*got))
        print(f"  {name:8} n={n:2}  category {cat:3.0f}%  priority {pri:3.0f}%  both {both:3.0f}% "
              f"(target >90%)  sent to human for low confidence {low:3.0f}%")
    print("Misses:", *misses or ["  none"], sep="\n")


def summary_eval():
    print("\nRolling summary on long threads (share of key facts still present at the end)")
    for item in load("eval_threads.json"):
        case_id = db.insert("cases", account_id=1, subject=item["subject"], description=item["description"],
                            product="AcmeHub", created_at=time.time())
        jobs.summarize(case_id, "Case created.")
        for event in item["events"]:
            jobs.summarize(case_id, f"Customer email: {event}")
        summary = db.get_case(case_id)["summary"].lower()
        missing = [f[0] for f in item["facts"] if not any(alt in summary for alt in f)]
        total = len(item["facts"])
        print(f"  {item['subject']}: {total - len(missing)}/{total}" + (f"  missing: {', '.join(missing)}" if missing else ""))


def run():
    with tempfile.TemporaryDirectory() as tmp:
        config.DB_PATH = Path(tmp) / "eval.db"
        db.init()
        db.insert("accounts", name="Eval", tier="Standard", contact_name="Eval", language="English")
        triage_eval()
        summary_eval()
