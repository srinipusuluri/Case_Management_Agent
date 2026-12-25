"""Rep-facing 'Assist' chat: a small tool-calling loop. The case id is bound in code, not chosen by the model."""
import json

from . import config, db, jobs, llm, prompts, tools


def _tool(name, description, **props):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": props, "required": list(props)}}}


SPECS = [
    _tool("get_case", "Read this case's fields and rolling summary."),
    _tool("find_similar_cases", "Find solved cases and articles that match this case."),
    _tool("check_entitlement", "Get this customer's support plan and SLA hours."),
    _tool("draft_reply", "Write and save a reply draft for the rep to review. It is not sent."),
]


def ask(case_id, question):
    case = db.get_case(case_id)
    run = {
        "get_case": lambda a: tools.get_case(case_id),
        "find_similar_cases": lambda a: jobs.similar_for(case),
        "check_entitlement": lambda a: tools.check_entitlement(case["account_id"]),
        "draft_reply": lambda a: {"draft_id": jobs.draft(case_id), "saved": True, "sent": False},
    }
    messages = [{"role": "system", "content": prompts.ASSIST_SYSTEM}, {"role": "user", "content": question}]
    used = []
    for _ in range(5):
        reply = llm.chat(messages, job="assist", case_id=case_id, tools=SPECS)
        calls = reply.get("tool_calls")
        if not calls:
            return {"answer": reply.get("content", "").strip(), "tools": used}
        messages.append(reply)
        for call in calls:
            name = call["function"]["name"]
            used.append(name)
            result = run[name](call["function"].get("arguments") or {}) if name in run else "unknown tool"
            messages.append({"role": "tool", "tool_name": name,
                             "content": jobs.data(name, json.dumps(result, default=str))})
    return {"answer": "I could not finish that. Please check the case directly.", "tools": used}
