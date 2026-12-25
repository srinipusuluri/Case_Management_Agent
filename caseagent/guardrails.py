"""Three checkpoints: input, action, output. Plain code, so the model cannot talk its way past them."""
import re

from . import config

# ---------- Before: input checks ----------

_HISTORY = re.compile(
    r"^(On .{0,200}wrote:\s*$|-{2,}\s*Original Message\s*-{2,}|-{2,}\s*Forwarded message\s*-{2,}|"
    r"Begin forwarded message:|From:\s.+@.+|_{10,}\s*$)", re.I)
_SIGNOFF = re.compile(r"^(--|best|best regards|kind regards|regards|thanks|thank you|cheers|sincerely|"
                      r"sent from my .+)[,!.]?\s*$", re.I)


def clean_email(body):
    """Drop quoted replies, forwarded text and signatures."""
    lines = []
    for line in body.replace("\r\n", "\n").split("\n"):
        if _HISTORY.match(line.strip()):
            break
        if not line.lstrip().startswith(">"):
            lines.append(line.rstrip())
    for i, line in enumerate(lines):
        tail = [t for t in lines[i + 1:] if t.strip()]
        # A sign-off counts only when little follows it, so real content is never cut.
        if i > 0 and _SIGNOFF.match(line.strip()) and len(tail) <= 6 and all(len(t) < 60 for t in tail):
            lines = lines[:i]
            break
    cleaned = "\n".join(lines).strip()
    return cleaned or body.strip()


def _luhn(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def mask_pii(text):
    def card(match):
        digits = re.sub(r"\D", "", match.group())
        return "[CARD]" if _luhn(digits) else match.group()

    text = re.sub(r"\b\d(?:[ -]?\d){12,18}\b", card, text)
    text = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[SSN]", text)
    text = re.sub(r"\b\d{4}\s\d{4}\s\d{4}\b", "[ID]", text)
    text = re.sub(r"(?i)\b(passport|national id|tax id)(\s*(?:no\.?|number|#)?\s*[:\-]?\s*)[A-Z0-9-]{6,}",
                  r"\1\2[ID]", text)
    text = re.sub(r"(?i)\b(password|passcode|pin|api[ _-]?key|token)(\s*(?:is|:|=)\s*)\S+", r"\1\2[SECRET]", text)
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+\w", "[EMAIL]", text)
    text = re.sub(r"(?<![\w+])\+?\d{1,3}?[ .-]?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b", "[PHONE]", text)
    return text


_FLAGS = {
    "legal": r"\b(lawyer|attorney|lawsuit|legal action|sue (you|your)|suing|in court|small claims)\b",
    "security": r"\b(data breach|security breach|hacked|unauthori[sz]ed (access|login|charge)|"
                r"compromised|phishing|someone else (logged|is logged|accessed))\b",
    "data_loss": r"\b(data loss|lost (all|everything)|(files|data|photos|records) (are |is |were )?"
                 r"(gone|missing|deleted|lost)|deleted (all|everything))\b",
}


def flags(text):
    return sorted(name for name, rx in _FLAGS.items() if re.search(rx, text, re.I))


# ---------- During: action checks ----------

def apply_priority_rules(priority, tier):
    """Premium tier raises priority by one level, never above High. Applied in code, not by the model."""
    if tier == "Premium" and priority in ("Low", "Medium"):
        return config.PRIORITIES[config.PRIORITIES.index(priority) + 1]
    return priority


def handoff_reasons(case, account, confidence):
    reasons = []
    if confidence < config.CONFIDENCE_THRESHOLD:
        reasons.append("low triage confidence")
    reasons += [f"mentions {f.replace('_', ' ')}" for f in case["flags"]]
    if case["reopen_count"] >= 2:
        reasons.append("reopened twice")
    if account["vip"] or account["strategic"]:
        reasons.append("VIP or strategic account")
    return reasons


# ---------- After: output checks ----------

_PROMISES = r"\b(refund|credit(ed)? (you|your)|compensat\w+|free of charge|free replacement|guarantee\w*|" \
            r"we will (have|get) (this|it) (fixed|resolved)|will be (fixed|resolved) (by|within))\b"


def check_draft(text):
    issues = []
    if re.search(_PROMISES, text, re.I):
        issues.append("Makes a promise (refund, credit, guarantee or fix date). Check entitlement and policy.")
    if re.search(r"\b(SC|KB)-\d+\b", text):
        issues.append("Mentions an internal case or article id.")
    if re.search(r"\[[^\]]+\]|\{\{.*?\}\}", text):
        issues.append("Contains a placeholder or masked value.")
    if re.search(r"(?i)\b(stupid|obviously|your fault|as i already (said|told))\b", text):
        issues.append("Tone may sound dismissive.")
    return issues
