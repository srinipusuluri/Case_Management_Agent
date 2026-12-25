"""SQLite stand-in for the CRM, email server, entitlements and knowledge base."""
import json
import sqlite3
import time

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id INTEGER PRIMARY KEY, name TEXT, contact_name TEXT, contact_email TEXT, tier TEXT, region TEXT,
  language TEXT, health TEXT, vip INTEGER, strategic INTEGER, plan TEXT, sla_hours REAL);
CREATE TABLE IF NOT EXISTS cases(
  id INTEGER PRIMARY KEY, account_id INTEGER, subject TEXT, description TEXT, product TEXT,
  status TEXT DEFAULT 'New', priority TEXT, category TEXT, sentiment TEXT, problem TEXT,
  queue TEXT, owner TEXT, summary TEXT DEFAULT '', created_at REAL, due_at REAL,
  reopen_count INTEGER DEFAULT 0, fix_confirmed INTEGER DEFAULT 0, needs_human TEXT DEFAULT '',
  flags TEXT DEFAULT '[]', human_fields TEXT DEFAULT '[]', ai_fields TEXT DEFAULT '[]',
  resolution_code TEXT, closing_notes TEXT, sla_alerted INTEGER DEFAULT 0,
  sla_breached INTEGER DEFAULT 0, rerouted INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS emails(
  id INTEGER PRIMARY KEY, case_id INTEGER, direction TEXT, sender TEXT, body TEXT,
  clean_body TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS suggestions(
  id INTEGER PRIMARY KEY, case_id INTEGER, kind TEXT, payload TEXT, confidence REAL,
  status TEXT DEFAULT 'pending', edited INTEGER DEFAULT 0, created_at REAL, decided_at REAL);
CREATE TABLE IF NOT EXISTS action_log(
  id INTEGER PRIMARY KEY, case_id INTEGER, field TEXT, old_value TEXT, new_value TEXT,
  confidence REAL, actor TEXT, accepted TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY, case_id INTEGER, user TEXT, message TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS traces(
  id INTEGER PRIMARY KEY, case_id INTEGER, job TEXT, model TEXT, ms INTEGER,
  prompt_tokens INTEGER, output_tokens INTEGER, ok INTEGER, detail TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS knowledge(
  id INTEGER PRIMARY KEY, ref TEXT, kind TEXT, category TEXT, product TEXT, problem TEXT,
  resolution TEXT, embedding TEXT);
"""


def connect():
    con = sqlite3.connect(config.DB_PATH, timeout=30, isolation_level=None)  # autocommit
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init():
    with connect() as con:
        con.executescript(SCHEMA)


def rows(sql, *args):
    con = connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


def row(sql, *args):
    found = rows(sql, *args)
    return found[0] if found else None


def run(sql, *args):
    con = connect()
    try:
        return con.execute(sql, args).lastrowid
    finally:
        con.close()


def insert(table, **values):
    cols = ",".join(values)
    marks = ",".join("?" * len(values))
    return run(f"INSERT INTO {table}({cols}) VALUES({marks})", *values.values())


def get_case(case_id):
    case = row("SELECT * FROM cases WHERE id=?", case_id)
    if case:
        for key in ("flags", "human_fields", "ai_fields"):
            case[key] = json.loads(case[key])
    return case


def set_field(case_id, field, value, actor="ai", confidence=None):
    """Single write path for case fields: stores old value, new value and the 'set by AI' flag."""
    case = get_case(case_id)
    old = case[field]
    if old == value:
        return
    run(f"UPDATE cases SET {field}=? WHERE id=?", value, case_id)
    ai, human = set(case["ai_fields"]), set(case["human_fields"])
    if actor == "ai":
        ai.add(field)
    else:
        ai.discard(field)
        human.add(field)
    run("UPDATE cases SET ai_fields=?, human_fields=? WHERE id=?",
        json.dumps(sorted(ai)), json.dumps(sorted(human)), case_id)
    log_action(case_id, field, old, value, actor, confidence)


def log_action(case_id, field, old, new, actor="ai", confidence=None, accepted=None):
    insert("action_log", case_id=case_id, field=field, old_value=str(old if old is not None else ""),
           new_value=str(new if new is not None else ""), confidence=confidence, actor=actor,
           accepted=accepted, created_at=time.time())


def suggest(case_id, kind, payload, confidence=None):
    """A new suggestion replaces any older pending one of the same kind."""
    run("UPDATE suggestions SET status='superseded' WHERE case_id=? AND kind=? AND status='pending'",
        case_id, kind)
    return insert("suggestions", case_id=case_id, kind=kind, payload=json.dumps(payload),
                  confidence=confidence, created_at=time.time())


def notify(case_id, user, message):
    insert("notifications", case_id=case_id, user=user, message=message, created_at=time.time())
