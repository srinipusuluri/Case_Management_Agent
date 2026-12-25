"""Small event-driven jobs. Each is short and testable; the job selector maps events to them."""
import json
import time

from . import config, db, guardrails, llm, prompts, tools


def account_for(case):
    return db.row("SELECT * FROM accounts WHERE id=?", case["account_id"])


def data(label, text):
    safe = str(text).replace("</data>", "")
    return f'<data name="{label}">\n{safe}\n</data>'


def latest_email(case_id):
    return db.row("SELECT * FROM emails WHERE case_id=? AND direction='in' ORDER BY id DESC LIMIT 1", case_id)


def case_text(case):
    return guardrails.mask_pii(f"Subject: {case['subject']}\n{guardrails.clean_email(case['description'])}")


def context(case, similar=None):
    """Context engineering: rolling summary + latest message + account facts + top 3. Never the full thread."""
    acc = account_for(case)
    due = f"{(case['due_at'] - time.time()) / 3600:.1f} hours from now" if case["due_at"] else "none running"
    others = db.rows("SELECT category, problem, status FROM cases WHERE account_id=? AND id!=? "
                     "ORDER BY id DESC LIMIT 5", case["account_id"], case["id"])
    mail = latest_email(case["id"])
    parts = [f"Account tier: {acc['tier']}. Language: {acc['language']}. SLA response due: {due}. "
             f"Product: {case['product']}. Customer contact: {acc['contact_name']}.",
             data("case summary", case["summary"] or case_text(case))]
    if mail:
        parts.append(data("latest customer message", mail["clean_body"]))
    if others:
        parts.append(data("other cases for this account",
                          "\n".join(f"- {o['category']}: {o['problem']} ({o['status']})" for o in others)))
    if similar is not None:
        parts.append(data("similar solved cases and articles", "\n".join(
            f"- Problem: {s['problem']} Fix: {s['resolution']}" for s in similar) or "none found"))
    return "\n\n".join(parts)


# ---------- jobs ----------

def summarize(case_id, event):
    case = db.get_case(case_id)
    user = "\n\n".join([data("previous summary", case["summary"] or "none"),
                        data("case", case_text(case)), data("new event", event)])
    s = llm.chat_json(prompts.SUMMARY_SYSTEM, user, prompts.SUMMARY_SCHEMA, job="summarize", case_id=case_id)
    text = "\n".join([f"Issue: {s['issue']}", f"Tried: {s['steps_tried']}", f"Status: {s['status']}",
                      f"Next step: {s['next_step']}", f"Open questions: {s['open_questions']}"])
    db.set_field(case_id, "summary", guardrails.mask_pii(text))


def classify(case, account):
    """The triage model call plus code rules. No writes, so evals can call it directly."""
    user = f"Product: {case['product']}\n" + data("case", case_text(case))
    t = llm.chat_json(prompts.TRIAGE_SYSTEM, user, prompts.TRIAGE_SCHEMA, job="triage", case_id=case.get("id"))
    t["confidence"] = max(0.0, min(1.0, float(t["confidence"])))
    priority = guardrails.apply_priority_rules(t["priority"], account["tier"])
    if {"security", "data_loss"} & set(case["flags"]) and priority in ("Low", "Medium"):
        priority = "High"
    t["priority"] = priority
    return t


def pick_queue(category, confidence, case_flags, reopen_count):
    if case_flags or reopen_count >= 2:
        return "Escalations"
    if confidence < config.CONFIDENCE_THRESHOLD:
        return "General"
    return config.QUEUES[category]


def triage(case_id):
    case = db.get_case(case_id)
    account = account_for(case)
    try:
        t = classify(case, account)
    except llm.LLMError as exc:  # safe fallback: a human classifies
        tools.route_case(case_id, "General")
        db.set_field(case_id, "needs_human", "triage failed")
        tools.notify_owner(case_id, config.TEAM_LEAD, f"Triage failed, classify by hand: {exc}")
        return
    confident = t["confidence"] >= config.CONFIDENCE_THRESHOLD
    queue = pick_queue(t["category"], t["confidence"], case["flags"], case["reopen_count"])
    reasons = guardrails.handoff_reasons(case, account, t["confidence"])
    db.set_field(case_id, "problem", guardrails.mask_pii(t["problem"]))

    agent_priority = "High" if t["priority"] == "Critical" else t["priority"]
    if config.MODE != "crawl" and confident:
        tools.set_triage_fields(case_id, t["category"], agent_priority, t["sentiment"], t["confidence"])
    else:
        db.suggest(case_id, "triage", {"category": t["category"], "priority": agent_priority,
                                       "sentiment": t["sentiment"], "queue": queue}, t["confidence"])
    if config.MODE != "crawl":
        tools.route_case(case_id, queue, t["confidence"])  # low confidence goes to General
    if t["priority"] == "Critical":
        db.suggest(case_id, "critical", {"priority": "Critical"}, t["confidence"])
        tools.notify_owner(case_id, config.TEAM_LEAD, "Agent suggests CRITICAL priority. Please confirm.")
    if reasons:
        db.set_field(case_id, "needs_human", "; ".join(reasons))
        tools.notify_owner(case_id, config.TEAM_LEAD, "Human handoff: " + "; ".join(reasons))
    if t["sentiment"] == "angry":
        escalate(case_id, "customer is angry")


def escalate(case_id, why):
    """Stand-in for the Human Escalation Agent (agent 4)."""
    tools.notify_owner(case_id, config.TEAM_LEAD, f"Escalation: {why}")
    case = db.get_case(case_id)
    if why not in case["needs_human"]:
        db.set_field(case_id, "needs_human", "; ".join(filter(None, [case["needs_human"], why])))


def similar_for(case):
    return tools.find_similar_cases(case["problem"] or case_text(case))


def suggest_fix(case_id):
    similar = similar_for(db.get_case(case_id))
    if similar:
        db.suggest(case_id, "fix", {"matches": similar}, similar[0]["score"])
    return similar


def draft(case_id):
    case = db.get_case(case_id)
    text = llm.chat([{"role": "system", "content": prompts.DRAFT_SYSTEM},
                     {"role": "user", "content": context(case, similar_for(case))}],
                    job="draft", case_id=case_id, temperature=0.3)["content"].strip()
    return tools.draft_reply(case_id, text)


def auto_draft(case_id):
    case = db.get_case(case_id)
    if config.MODE == "run" and "legal" not in case["flags"]:  # legal matters stay with people
        draft(case_id)


def closing(case_id):
    case = db.get_case(case_id)
    if not case["fix_confirmed"]:
        return
    c = llm.chat_json(prompts.CLOSING_SYSTEM, context(case), prompts.CLOSING_SCHEMA,
                      job="closing", case_id=case_id)
    db.suggest(case_id, "closing", c)


# ---------- event handlers ----------

def on_new_case(case_id, _=None):
    case = db.get_case(case_id)
    found = guardrails.flags(f"{case['subject']}\n{guardrails.clean_email(case['description'])}")
    db.run("UPDATE cases SET flags=? WHERE id=?", json.dumps(found), case_id)
    triage(case_id)
    db.set_field(case_id, "status", "Open")
    summarize(case_id, "Case created.")
    suggest_fix(case_id)
    auto_draft(case_id)


def on_email(case_id, email_id):
    case = db.get_case(case_id)
    mail = db.row("SELECT * FROM emails WHERE id=? AND case_id=?", email_id, case_id)
    body = mail["clean_body"]
    found = sorted(set(case["flags"]) | set(guardrails.flags(body)))
    new_flags = set(found) - set(case["flags"])
    db.run("UPDATE cases SET flags=? WHERE id=?", json.dumps(found), case_id)
    r = llm.chat_json(prompts.REPLY_SYSTEM, data("email", body), prompts.REPLY_SCHEMA,
                      job="read_reply", case_id=case_id)
    if "sentiment" not in case["human_fields"] and config.MODE != "crawl":
        db.set_field(case_id, "sentiment", r["sentiment"])
    fixed = r["confirms_fix"] and not r["still_failing"]
    db.run("UPDATE cases SET fix_confirmed=? WHERE id=?", int(fixed), case_id)
    if case["status"] in ("Resolved", "Closed") and r["still_failing"]:
        db.run("UPDATE cases SET reopen_count=reopen_count+1, resolution_code=NULL WHERE id=?", case_id)
        db.set_field(case_id, "status", "Open")
        if db.get_case(case_id)["reopen_count"] >= 2:
            escalate(case_id, "reopened twice")
            tools.route_case(case_id, "Escalations")
    elif case["status"] != "Closed":
        db.set_field(case_id, "status", "Open")
    if new_flags:
        escalate(case_id, "mentions " + ", ".join(sorted(new_flags)).replace("_", " "))
        if config.MODE != "crawl":
            tools.route_case(case_id, "Escalations")
    if r["sentiment"] == "angry":
        escalate(case_id, "customer sentiment turned very negative")
    summarize(case_id, f"Customer email: {body}")
    if fixed and config.MODE == "run":
        closing(case_id)
    elif not fixed:
        auto_draft(case_id)


def on_status_change(case_id, status):
    summarize(case_id, f"Status changed to {status}.")


def on_sla_timer(case_id=None, _=None):
    """No model needed: alert owner and lead one hour before the deadline."""
    now = time.time()
    for c in db.rows("SELECT * FROM cases WHERE due_at IS NOT NULL AND status NOT IN ('Resolved','Closed')"):
        left = c["due_at"] - now
        if left < 0 and not c["sla_breached"]:
            db.run("UPDATE cases SET sla_breached=1 WHERE id=?", c["id"])
            for user in {c["owner"] or "queue:" + str(c["queue"]), config.TEAM_LEAD}:
                tools.notify_owner(c["id"], user, "SLA BREACHED")
        elif 0 <= left <= config.SLA_ALERT_SECONDS and not c["sla_alerted"]:
            db.run("UPDATE cases SET sla_alerted=1 WHERE id=?", c["id"])
            for user in {c["owner"] or "queue:" + str(c["queue"]), config.TEAM_LEAD}:
                tools.notify_owner(c["id"], user, f"SLA due in {int(left / 60)} minutes")


def on_assist_draft(case_id, _=None):
    draft(case_id)


# Job selector: event -> handler
JOBS = {"new_case": on_new_case, "inbound_email": on_email, "status_change": on_status_change,
        "sla_timer": on_sla_timer, "draft_requested": on_assist_draft}


def handle(event, case_id=None, arg=None):
    JOBS[event](case_id, arg)
