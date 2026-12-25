"""The seven tools from the guide. Read tools are free; write tools take picklist values and ONE case."""
import json
import math

from . import config, db, guardrails, llm

SIMILARITY_FLOOR = 0.6


def get_case(case_id):
    case = db.get_case(case_id)
    keys = ("id", "subject", "problem", "status", "priority", "category", "sentiment", "queue",
            "owner", "product", "summary")
    return {k: case[k] for k in keys}


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) or 1)


def find_similar_cases(problem_text, top=3):
    query = llm.embed(problem_text, "query")
    scored = []
    for item in db.rows("SELECT * FROM knowledge"):
        score = _cosine(query, json.loads(item["embedding"]))
        if score >= SIMILARITY_FLOOR:
            scored.append({"ref": item["ref"], "kind": item["kind"], "score": round(score, 3),
                           "problem": guardrails.mask_pii(item["problem"]),
                           "resolution": guardrails.mask_pii(item["resolution"])})
    return sorted(scored, key=lambda s: -s["score"])[:top]


def check_entitlement(account_id):
    """Read only. The agent has no tool that changes entitlements or contract terms."""
    acc = db.row("SELECT plan, sla_hours, tier FROM accounts WHERE id=?", account_id)
    return dict(acc)


def set_triage_fields(case_id, category, priority, sentiment, confidence=None):
    if category not in config.CATEGORIES:
        raise ValueError(f"category not allowed: {category}")
    if priority not in config.AGENT_PRIORITIES:
        raise ValueError(f"priority not allowed for the agent: {priority}")
    if sentiment not in config.SENTIMENTS:
        raise ValueError(f"sentiment not allowed: {sentiment}")
    case = db.get_case(case_id)
    for field, value in (("category", category), ("priority", priority), ("sentiment", sentiment)):
        if field in case["human_fields"]:
            continue  # never overwrite what a rep set
        if field == "priority" and case["priority"] == "Critical":
            continue
        db.set_field(case_id, field, value, "ai", confidence)
    return "ok"


def route_case(case_id, queue, confidence=None):
    if queue not in config.ALL_QUEUES:
        raise ValueError(f"unknown queue: {queue}")
    case = db.get_case(case_id)
    if "queue" not in case["human_fields"]:
        db.set_field(case_id, "queue", queue, "ai", confidence)
    return db.get_case(case_id)["owner"] or "unassigned"


def draft_reply(case_id, text):
    """Saves a draft. There is deliberately no send tool."""
    return db.suggest(case_id, "draft", {"text": text, "issues": guardrails.check_draft(text)})


def notify_owner(case_id, user, message):
    db.notify(case_id, user, message)
    return "sent"
