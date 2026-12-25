"""Fast tests with a fake model: guardrails and workflow rules. No Ollama needed."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from caseagent import config, db, guardrails, jobs, llm, service, tools


class Guardrails(unittest.TestCase):
    def test_clean_email(self):
        body = "Still broken.\n\nThanks,\nMaya\n\nOn Tue, Bob wrote:\n> old problem"
        self.assertEqual(guardrails.clean_email(body), "Still broken.")

    def test_thanks_mid_message_is_kept(self):
        body = "Thanks,\nbut it still fails."
        self.assertIn("still fails", guardrails.clean_email(body))

    def test_mask_pii(self):
        out = guardrails.mask_pii("card 4111 1111 1111 1111, ssn 123-45-6789, password: hunter2, a@b.com")
        for secret in ("4111", "6789", "hunter2", "a@b.com"):
            self.assertNotIn(secret, out)

    def test_flags(self):
        self.assertEqual(guardrails.flags("Our lawyer says files are gone"), ["data_loss", "legal"])
        self.assertEqual(guardrails.flags("How do I download an invoice?"), [])

    def test_priority_rules(self):
        self.assertEqual(guardrails.apply_priority_rules("Medium", "Premium"), "High")
        self.assertEqual(guardrails.apply_priority_rules("High", "Premium"), "High")
        self.assertEqual(guardrails.apply_priority_rules("Critical", "Premium"), "Critical")

    def test_draft_check(self):
        self.assertTrue(guardrails.check_draft("We will refund you."))
        self.assertFalse(guardrails.check_draft("Please clear the cache and tell us how it goes."))


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in (("DB_PATH", Path(tmp.name) / "t.db"), ("MODE", "walk")):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        db.init()
        db.insert("accounts", name="A", contact_name="C", tier="Standard", language="English",
                  vip=0, strategic=0, sla_hours=4)
        self.case = service.create_case(1, "Sync", "Sync fails", "Hub")

    def triage_returns(self, **over):
        result = {"category": "Sync", "priority": "Medium", "sentiment": "neutral",
                  "problem": "Sync fails.", "confidence": 0.9, **over}
        with mock.patch.object(llm, "chat_json", return_value=result):
            jobs.triage(self.case)
        return db.get_case(self.case)

    def test_confident_triage_writes_and_flags(self):
        case = self.triage_returns()
        self.assertEqual((case["category"], case["queue"]), ("Sync", "Sync Support"))
        self.assertIn("category", case["ai_fields"])

    def test_low_confidence_goes_to_general(self):
        case = self.triage_returns(confidence=0.4)
        self.assertIsNone(case["category"])
        self.assertEqual(case["queue"], "General")

    def test_agent_never_writes_critical(self):
        case = self.triage_returns(priority="Critical")
        self.assertEqual(case["priority"], "High")
        self.assertTrue(db.row("SELECT 1 x FROM suggestions WHERE kind='critical'"))
        with self.assertRaises(ValueError):
            tools.set_triage_fields(self.case, "Sync", "Critical", "neutral")

    def test_human_value_is_not_overwritten(self):
        service.set_human_field(self.case, "category", "Billing")
        self.assertEqual(self.triage_returns()["category"], "Billing")

    def test_crawl_only_suggests(self):
        with mock.patch.object(config, "MODE", "crawl"):
            case = self.triage_returns()
        self.assertIsNone(case["category"])
        self.assertIsNone(case["queue"])

    def test_cannot_close_without_confirmation(self):
        with self.assertRaises(service.Refused):
            service.close_case(self.case, "Fixed", "done")

    def test_risky_reply_needs_second_confirmation_and_sends_once(self):
        draft = tools.draft_reply(self.case, "We will refund you.")
        with self.assertRaises(service.Refused):
            service.decide(draft, "accept")
        service.decide(draft, "accept", confirm_issues=True)
        with self.assertRaises(service.Refused):
            service.decide(draft, "accept", confirm_issues=True)
        self.assertEqual(db.row("SELECT COUNT(*) n FROM emails")["n"], 1)

    def test_sla_alert_fires_once(self):
        db.run("UPDATE cases SET due_at=? WHERE id=?", time.time() + 600, self.case)
        jobs.on_sla_timer()
        jobs.on_sla_timer()
        self.assertEqual(db.row("SELECT COUNT(*) n FROM notifications")["n"], 2)  # owner + lead


if __name__ == "__main__":
    unittest.main()
