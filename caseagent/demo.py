"""Play the life of a few cases through the real jobs and model."""
from . import db, jobs, service

CASES = [
    (2, "Sync broken after 5.2 upgrade", "Hi, since we upgraded to v5.2 our tablets stopped syncing patient schedules. We reinstalled the app and generated a new token, still failing. Please help, this is slowing the whole front desk.\n\nThanks,\nLuis Ortega\nOps Manager, Contoso Clinics", 3),
    (1, "Charged twice", "I see two charges for this month on my card 4111 1111 1111 1111. Can you check?", 0),
    (3, "Possible hacked account", "Someone else logged into our admin account last night and some files are gone. I want this looked at now or our lawyer gets involved.", 3.5),
    (4, "Question sur les factures", "Bonjour, comment puis-je télécharger mes factures ? Merci.", 0),
]


def run():
    ids = []
    for account, subject, description, age in CASES:
        case_id = service.create_case(account, subject, description, "AcmeHub", age)
        print(f"-> case {case_id}: {subject}", flush=True)
        jobs.handle("new_case", case_id)
        ids.append(case_id)
    print(f"-> follow-up email on case {ids[0]}", flush=True)
    mail = service.add_inbound_email(ids[0], "Still failing after trying again today. This is really getting frustrating.\n\n"
                                        "On Tue, Support wrote:\n> Have you tried reinstalling?")
    jobs.handle("inbound_email", ids[0], mail)
    jobs.handle("sla_timer")
    for c in db.rows("SELECT id, category, priority, sentiment, queue, needs_human FROM cases"):
        print(c)
