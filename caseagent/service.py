"""Things that happen to cases: events from channels and decisions made by humans."""
import difflib
import time

from . import config, db, guardrails, jobs


class Refused(ValueError):
    pass


def create_case(account_id, subject, description, product, age_hours=0.0):
    account = db.row("SELECT * FROM accounts WHERE id=?", account_id)
    if not account or not subject.strip() or not description.strip():
        raise Refused("account, subject and description are required")
    created = time.time() - age_hours * 3600
    subject, description = guardrails.mask_pii(subject), guardrails.mask_pii(description)
    return db.insert("cases", account_id=account_id, subject=subject, description=description,
                     product=product, created_at=created, due_at=created + account["sla_hours"] * 3600)


def add_inbound_email(case_id, body):
    case = db.get_case(case_id)
    if not case or not body.strip():
        raise Refused("unknown case or empty email")
    account = jobs.account_for(case)
    masked = guardrails.mask_pii(body)  # raw card numbers and ids are never stored
    email_id = db.insert("emails", case_id=case_id, direction="in", sender=account["contact_name"],
                         body=masked, clean_body=guardrails.clean_email(masked), created_at=time.time())
    if not case["due_at"]:
        db.run("UPDATE cases SET due_at=?, sla_alerted=0, sla_breached=0 WHERE id=?",
               time.time() + account["sla_hours"] * 3600, case_id)
    return email_id


def send_reply(case_id, text, confirm_issues=False):
    """Human action only. No agent tool or job calls this."""
    case = db.get_case(case_id)
    if not case or not text.strip():
        raise Refused("unknown case or empty reply")
    if case["status"] == "Closed":
        raise Refused("case is closed")
    issues = guardrails.check_draft(text)
    if issues and not confirm_issues:
        raise Refused("Please review before sending: " + " ".join(issues))
    db.insert("emails", case_id=case_id, direction="out", sender="rep", body=text, clean_body=text,
              created_at=time.time())
    db.run("UPDATE cases SET due_at=NULL WHERE id=?", case_id)
    db.set_field(case_id, "status", "Waiting on customer", "human")
    db.run("UPDATE cases SET owner=COALESCE(owner,'rep') WHERE id=?", case_id)


def close_case(case_id, resolution_code, notes, customer_confirmed=False):
    case = db.get_case(case_id)
    if not case:
        raise Refused("unknown case")
    if not (case["fix_confirmed"] or customer_confirmed):
        raise Refused("Cannot close: the customer has not confirmed the fix.")
    if resolution_code not in config.RESOLUTION_CODES:
        raise Refused("unknown resolution code")
    db.run("UPDATE cases SET due_at=NULL, fix_confirmed=1 WHERE id=?", case_id)
    db.set_field(case_id, "resolution_code", resolution_code, "human")
    db.set_field(case_id, "closing_notes", notes, "human")
    db.set_field(case_id, "status", "Closed", "human")


def set_human_field(case_id, field, value):
    allowed = {"category": config.CATEGORIES, "priority": config.PRIORITIES, "queue": config.ALL_QUEUES,
               "status": [s for s in config.STATUSES if s != "Closed"], "owner": None, "summary": None}
    case = db.get_case(case_id)
    if not case or field not in allowed or (allowed[field] and value not in allowed[field]):
        raise Refused("field or value not allowed")
    if field == "queue" and case["queue"] and case["queue"] != value:
        db.run("UPDATE cases SET rerouted=1 WHERE id=?", case_id)
    db.set_field(case_id, field, value, "human")


def decide(suggestion_id, action, value=None, confirm_issues=False):
    """Accept / Edit / Reject. Every click is stored: it is the best eval data there is."""
    s = db.row("SELECT * FROM suggestions WHERE id=?", suggestion_id)
    if not s or s["status"] != "pending":
        raise Refused("suggestion is no longer pending")
    if action not in ("accept", "edit", "reject"):
        raise Refused("unknown action")
    import json
    case_id, kind, payload = s["case_id"], s["kind"], json.loads(s["payload"])
    edited = False
    if action != "reject":
        if action == "edit":
            if not isinstance(value, dict):
                raise Refused("edit needs a value")
            new = {**payload, **value}
        else:
            new = payload
        if kind == "triage":
            for field in ("category", "priority", "queue"):
                changed = new[field] != payload[field]
                actor = "human" if changed else "ai"
                edited |= changed
                allowed = {"category": config.CATEGORIES, "priority": config.PRIORITIES,
                           "queue": config.ALL_QUEUES}[field]
                if new[field] not in allowed:
                    raise Refused("value not allowed")
                db.set_field(case_id, field, new[field], actor, s["confidence"])
            db.set_field(case_id, "sentiment", new["sentiment"], "ai", s["confidence"])
        elif kind == "critical":
            set_human_field(case_id, "priority", "Critical")
        elif kind == "draft":
            ratio = difflib.SequenceMatcher(None, payload["text"], new["text"]).ratio()
            send_reply(case_id, new["text"], confirm_issues)
            edited = ratio < 0.999
            if ratio < 0.8:
                db.log_action(case_id, "draft_heavy_edit", "", f"{ratio:.2f}", "human")
        elif kind == "closing":
            close_case(case_id, new["resolution_code"], new["notes"])
            edited = new != payload
    status = {"accept": "accepted", "edit": "edited", "reject": "rejected"}[action]
    db.run("UPDATE suggestions SET status=?, edited=?, decided_at=? WHERE id=?",
           status, int(edited), time.time(), suggestion_id)
    db.log_action(case_id, f"suggestion:{kind}", "pending", status, "human", s["confidence"], status)


def metrics():
    def one(sql):
        return db.row(sql)["n"] or 0

    drafts = one("SELECT COUNT(*) n FROM suggestions WHERE kind='draft' AND status IN ('accepted','edited','rejected')")
    light = drafts and one("SELECT COUNT(*) n FROM suggestions WHERE kind='draft' AND status IN ('accepted','edited')") - \
        one("SELECT COUNT(*) n FROM action_log WHERE field='draft_heavy_edit'")
    unedited = one("SELECT COUNT(*) n FROM suggestions WHERE kind='draft' AND status IN ('accepted','edited') AND edited=0")
    routed = one("SELECT COUNT(*) n FROM cases WHERE queue IS NOT NULL")
    rerouted = one("SELECT COUNT(*) n FROM cases WHERE rerouted=1")
    pct = lambda a, b: f"{100 * a / b:.0f}%" if b else "n/a"
    return {
        "Draft acceptance (light or no edits)": pct(light, drafts),
        "Drafts sent unedited (spot-check these)": pct(unedited, drafts),
        "Routing first time right": pct(routed - rerouted, routed),
        "SLA breaches": one("SELECT COUNT(*) n FROM cases WHERE sla_breached=1"),
        "Model calls": one("SELECT COUNT(*) n FROM traces"),
        "Failed model calls": one("SELECT COUNT(*) n FROM traces WHERE ok=0"),
        "Avg model latency (s)": round(one("SELECT AVG(ms) n FROM traces") / 1000, 1),
    }
