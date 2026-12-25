"""All tunable settings. Environment variables override the defaults."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("CASE_DB", ROOT / "cases.db"))
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.getenv("CASE_MODEL", "qwen3:8b")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")

# Rollout step from the guide: crawl (suggest only), walk (auto-triage), run (full assist)
MODE = os.getenv("CASE_MODE", "crawl")

COMPANY = "Acme Devices"
BRAND_VOICE = "Warm, plain and brief. Acknowledge the problem, give clear next steps, never over-promise."

CATEGORIES = ["Billing", "Login", "Sync", "Hardware", "Other"]
PRIORITIES = ["Low", "Medium", "High", "Critical"]
AGENT_PRIORITIES = ["Low", "Medium", "High"]  # the agent can never write Critical
SENTIMENTS = ["positive", "neutral", "negative", "angry"]
STATUSES = ["New", "Open", "Waiting on customer", "Resolved", "Closed"]
RESOLUTION_CODES = ["Fixed", "Workaround", "Information given", "Refund/Credit", "Duplicate", "Not reproducible"]
QUEUES = {"Billing": "Billing", "Login": "Identity", "Sync": "Sync Support",
          "Hardware": "Hardware", "Other": "General"}
ALL_QUEUES = sorted(set(QUEUES.values()) | {"General", "Escalations"})

CONFIDENCE_THRESHOLD = 0.7
SLA_ALERT_SECONDS = 3600
SLA_CHECK_EVERY = 30
TEAM_LEAD = "team.lead"
