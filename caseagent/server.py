"""Local web app for reps, plus the event queue and SLA timer. Binds to 127.0.0.1 only."""
import json
import queue
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import assist, config, db, jobs, llm, service

EVENTS = queue.Queue()
BUSY = {}  # case_id -> number of queued or running jobs
LOCK = threading.Lock()
STATIC = Path(__file__).parent / "static" / "index.html"


def publish(event, case_id=None, arg=None):
    with LOCK:
        BUSY[case_id] = BUSY.get(case_id, 0) + 1
    EVENTS.put((event, case_id, arg))


def worker():
    while True:
        event, case_id, arg = EVENTS.get()
        try:
            jobs.handle(event, case_id, arg)
        except Exception as exc:  # one failed job must not stop the queue
            traceback.print_exc()
            if case_id:
                db.notify(case_id, config.TEAM_LEAD, f"Job '{event}' failed, handle by hand: {exc}")
        finally:
            with LOCK:
                BUSY[case_id] -= 1


def timer():
    while True:
        jobs.on_sla_timer()
        time.sleep(config.SLA_CHECK_EVERY)


def case_list():
    out = db.rows("SELECT c.id, c.subject, c.status, c.priority, c.category, c.queue, c.due_at, c.needs_human, "
                  "a.name account FROM cases c JOIN accounts a ON a.id=c.account_id ORDER BY c.id DESC")
    for c in out:
        c["busy"] = BUSY.get(c["id"], 0) > 0
    return out


def case_detail(case_id):
    case = db.get_case(case_id)
    if not case:
        return None
    suggestions = db.rows("SELECT * FROM suggestions WHERE case_id=? AND status='pending' ORDER BY id", case_id)
    for s in suggestions:
        s["payload"] = json.loads(s["payload"])
    return {"case": case, "busy": BUSY.get(case_id, 0) > 0, "account": jobs.account_for(case),
            "emails": db.rows("SELECT * FROM emails WHERE case_id=? ORDER BY id", case_id),
            "suggestions": suggestions,
            "notifications": db.rows("SELECT * FROM notifications WHERE case_id=? ORDER BY id DESC", case_id),
            "log": db.rows("SELECT * FROM action_log WHERE case_id=? ORDER BY id DESC LIMIT 40", case_id),
            "traces": db.rows("SELECT job, ms, prompt_tokens, output_tokens, ok FROM traces WHERE case_id=? "
                              "ORDER BY id DESC LIMIT 15", case_id)}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, kind="application/json"):
        raw = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def local(self):
        """Refuse other Host names (DNS rebinding)."""
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self.local():
            return self.send(403, {"error": "forbidden"})
        path = self.path.split("?")[0].strip("/").split("/")
        if path == [""]:
            return self.send(200, STATIC.read_text(), "text/html")
        if path == ["api", "options"]:
            return self.send(200, {"categories": config.CATEGORIES, "priorities": config.PRIORITIES,
                                   "queues": config.ALL_QUEUES, "codes": config.RESOLUTION_CODES,
                                   "mode": config.MODE, "model": config.MODEL,
                                   "accounts": db.rows("SELECT id, name, tier FROM accounts")})
        if path == ["api", "cases"]:
            return self.send(200, case_list())
        if path == ["api", "metrics"]:
            return self.send(200, service.metrics())
        if len(path) == 3 and path[:2] == ["api", "cases"] and path[2].isdigit():
            found = case_detail(int(path[2]))
            return self.send(200 if found else 404, found or {"error": "not found"})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        # Requiring JSON means another website cannot post here without a CORS preflight, which we never allow.
        if not self.local() or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(403, {"error": "forbidden"})
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 100_000)) or "{}")
            self.send(200, self.route(self.path.strip("/").split("/"), body))
        except service.Refused as exc:
            self.send(409, {"error": str(exc)})
        except llm.LLMError as exc:
            self.send(502, {"error": str(exc)})
        except (KeyError, ValueError, TypeError) as exc:
            self.send(400, {"error": f"bad request: {exc}"})

    def route(self, path, body):
        if path == ["api", "cases"]:
            case_id = service.create_case(int(body["account_id"]), body["subject"], body["description"],
                                          body.get("product", ""))
            publish("new_case", case_id)
            return {"id": case_id}
        if len(path) == 3 and path[1] == "suggestions":
            service.decide(int(path[2]), body["action"], body.get("value"), bool(body.get("confirm_issues")))
            return {"ok": True}
        case_id, action = int(path[2]), path[3]
        if not db.get_case(case_id):
            raise service.Refused("unknown case")
        if action == "email":
            publish("inbound_email", case_id, service.add_inbound_email(case_id, body["body"]))
        elif action == "send":
            service.send_reply(case_id, body["text"], bool(body.get("confirm_issues")))
        elif action == "field":
            service.set_human_field(case_id, body["field"], body["value"])
            if body["field"] == "status":
                publish("status_change", case_id, body["value"])
        elif action == "close":
            service.close_case(case_id, body["resolution_code"], body.get("notes", ""),
                               bool(body.get("customer_confirmed")))
        elif action == "draft":
            publish("draft_requested", case_id)
        elif action == "assist":
            return assist.ask(case_id, str(body["question"])[:2000])
        else:
            raise service.Refused("unknown action")
        return {"ok": True}


def serve(port=8790):
    db.init()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=timer, daemon=True).start()
    print(f"Case agent ({config.MODE} mode, {config.MODEL}) at http://127.0.0.1:{port}")
    server.serve_forever()
