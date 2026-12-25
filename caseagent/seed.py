"""Synthetic accounts, solved cases and articles. All fictional."""
import json

from . import config, db, llm

ACCOUNTS = [  # name, contact, email, tier, region, language, health, vip, strategic, plan, sla_hours
    ("Northwind Traders", "Maya Chen", "maya@northwind.example", "Standard", "US", "English", "good", 0, 0, "Basic support", 24),
    ("Contoso Clinics", "Luis Ortega", "luis@contoso.example", "Premium", "US", "English", "at risk", 0, 0, "Premium support", 8),
    ("Fabrikam Retail", "Priya Nair", "priya@fabrikam.example", "Premium", "IN", "English", "good", 1, 1, "Premium 24x7", 4),
    ("Tailspin Studio", "Chloé Martin", "chloe@tailspin.example", "Standard", "FR", "French", "good", 0, 0, "Basic support", 24),
]

KNOWLEDGE = [  # ref, kind, category, problem, resolution
    ("SC-1001", "case", "Sync", "Sync fails after upgrading the app to version 5.2; reinstall and new token did not help.", "Clear the device cache in Settings > Storage > Clear cache, then sign in again."),
    ("SC-1002", "case", "Sync", "Files stop syncing after the 5.2 update and the spinner never ends.", "Clearing the device cache fixed the stale sync index."),
    ("SC-1003", "case", "Login", "Password reset email never arrives.", "Company spam filter blocked it; allow-list the sender domain and resend."),
    ("SC-1004", "case", "Login", "Two-factor codes rejected on a new phone.", "Phone clock was wrong; turn on automatic date and time."),
    ("SC-1005", "case", "Billing", "Customer charged twice for the same month.", "Duplicate authorization; billing team verifies and reverses the second charge."),
    ("SC-1006", "case", "Hardware", "Hub shows error 503 after firmware 2.1.", "Power-cycle for 30 seconds, then install firmware 2.1.1."),
    ("SC-1007", "case", "Hardware", "Hub blinks amber and drops off Wi-Fi.", "Move the hub to the 2.4 GHz network and update the router firmware."),
    ("KB-21", "article", "Billing", "How to download invoices.", "Go to Account > Billing > Invoices and choose Download PDF."),
    ("KB-22", "article", "Other", "How to add another user to the account.", "Account owners invite users under Settings > Team > Invite."),
]


def seed():
    config.DB_PATH.unlink(missing_ok=True)
    for suffix in ("-wal", "-shm"):
        config.DB_PATH.with_name(config.DB_PATH.name + suffix).unlink(missing_ok=True)
    db.init()
    for a in ACCOUNTS:
        db.insert("accounts", **dict(zip(("name", "contact_name", "contact_email", "tier", "region",
                  "language", "health", "vip", "strategic", "plan", "sla_hours"), a)))
    for ref, kind, category, problem, resolution in KNOWLEDGE:
        db.insert("knowledge", ref=ref, kind=kind, category=category, product="AcmeHub", problem=problem,
                  resolution=resolution, embedding=json.dumps(llm.embed(problem, "document")))
