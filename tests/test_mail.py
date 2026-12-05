import json
import smtplib
import tempfile
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch

from report_helpers import schedules, report
from src.agent.result import validate_result
from src.agent.trace import new_run, save_run
from src.mail.actions import load_actions, record_decision, approve_and_send
from src.mail.recipients import load_recipients, save_recipient
from src.mail.smtp import smtp_settings
from src.mail.smtp import can_retry
from src.mail.storage import file_lock, write_json


ENV = {"SMTP_HOST": "smtp.example.test", "SMTP_PORT": "465", "SMTP_USER": "synthetic-user",
       "SMTP_PASSWORD": "synthetic-password", "SMTP_FROM": "sender@example.test"}


class MailTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name); self.book = self.root / "recipients.json"; self.directory = self.root / "actions"
        sources = schedules()
        self.run = new_run("agent", sources, {}, date(2026, 12, 5), "synthetic-model")
        self.run["management_result"] = validate_result(json.dumps(report()), sources, [])
        self.run["status"] = "completed"
        self.run = save_run(self.run, self.root / "runs")
        self.drafts = {"run_id": self.run["run_id"], "prepared_at": self.run["finished_at"], "letters": [
            {"version_id": s.version_id, "name": s.name, "subject": "Исходная тема", "body": "Добрый день! Исходный черновик."}
            for s in sources
        ]}
        self.draft_file = self.root / "drafts.json"; write_json(self.draft_file, self.drafts)
        self.originals = {p: p.read_bytes() for p in (self.draft_file, self.root / "runs" / (self.run["run_id"] + ".json"))}
        self.recipient = save_recipient("Синтетический адресат", "recipient@example.test", path=self.book)
        self.factory = self.enterContext(patch("src.mail.smtp.smtplib.SMTP_SSL"))
        self.client = self.factory.return_value; self.client.send_message.return_value = {}
        self.enterContext(patch("openai.OpenAI", side_effect=AssertionError("No OpenAI allowed")))

    def actions(self):
        return load_actions(self.run, self.drafts, directory=self.directory)

    def decision(self, state="deferred", version="v1", recipient=None):
        return record_decision(self.run, self.drafts, version, "Новая тема", "Окончательный текст.",
                               recipient, state, directory=self.directory, recipients_path=self.book)

    def send(self, version="v1", **kwargs):
        return approve_and_send(self.run, self.drafts, version, "Согласованная тема", "Русский окончательный текст.",
                                self.recipient["id"], directory=self.directory, recipients_path=self.book,
                                env=kwargs.get("env", ENV))

    def test_old_report_without_actions_is_draft_and_opening_does_not_send_or_write(self):
        actions = self.actions()
        self.assertEqual([l["state"] for l in actions["letters"]], ["draft"] * 3)
        self.assertFalse(self.directory.exists())
        self.factory.assert_not_called()

    def test_recipient_directory_add_edit_validation_and_stable_id(self):
        updated = save_recipient("Новое ФИО", "new@example.test", recipient_id=self.recipient["id"], path=self.book)
        self.assertEqual(updated["id"], self.recipient["id"])
        self.assertEqual(load_recipients(self.book), [updated])
        for name, email in (("", "user@example.test"), ("Name", "bad"), ("Name", "a@example.test,b@example.test"),
                            ("Name", "bad@example.test\r\nBcc: other@example.test")):
            with self.subTest(email=email), self.assertRaises(ValueError):
                save_recipient(name, email, path=self.book)

    def test_deferred_edits_and_optional_recipient_survive_fresh_load(self):
        self.decision(recipient=self.recipient["id"])
        saved = self.actions()["letters"][0]
        self.assertEqual(saved["state"], "deferred")
        self.assertEqual(saved["subject"], "Новая тема")
        self.assertEqual(saved["body"], "Окончательный текст.")
        self.assertEqual(saved["recipient_email"], self.recipient["email"])
        self.assertIsNotNone(saved["decided_at"])
        self.decision(version="v2")
        self.assertIsNone(self.actions()["letters"][1]["recipient_id"])
        self.factory.assert_not_called()

    def test_rejection_never_sends_and_cannot_be_approved_implicitly(self):
        self.decision("rejected")
        self.assertEqual(self.actions()["letters"][0]["state"], "rejected")
        with self.assertRaises(ValueError): self.send()
        self.factory.assert_not_called()

    def test_explicit_retry_after_auth_fix_preserves_error_time_and_final_edits(self):
        self.client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Denied")
        failed = self.send()
        for _ in range(2): self.actions()
        self.client.login.assert_called_once()
        self.client.login.side_effect = None
        recipient = save_recipient("Другой адресат", "other@example.test", path=self.book)
        sent = approve_and_send(self.run, self.drafts, "v1", "Исправленная тема", "Новый текст", recipient["id"],
                                directory=self.directory, recipients_path=self.book, env=ENV)
        self.assertEqual(sent["state"], "sent")
        self.assertEqual(sent["previous_attempts"], [failed["send_attempt"]])
        self.assertEqual(sent["recipient_email"], recipient["email"])
        self.assertEqual(str(self.client.send_message.call_args.args[0]["Subject"]), "Исправленная тема")
        self.assertEqual(self.actions()["letters"][1]["state"], "draft")
        self.assertEqual(self.send()["state"], "sent")
        self.client.send_message.assert_called_once()
        for path, data in self.originals.items(): self.assertEqual(path.read_bytes(), data)

    def test_failed_attempt_survives_deferral_and_another_explicit_approval(self):
        self.client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Denied")
        failed = self.send()
        deferred = self.decision(recipient=self.recipient["id"])
        self.assertEqual(deferred["previous_attempts"], [failed["send_attempt"]])
        self.client.login.side_effect = None
        self.assertEqual(self.send()["previous_attempts"], [failed["send_attempt"]])

    def test_legacy_auth_error_can_retry_but_unclassified_old_failure_cannot(self):
        self.client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"Denied")
        self.send()
        path = self.directory / (self.run["run_id"] + ".json")
        value = self.actions()
        value["letters"][0].pop("previous_attempts")
        value["letters"][0]["send_attempt"].pop("stage")
        value["letters"][0]["send_attempt"].pop("retry_allowed")
        write_json(path, value)
        self.assertTrue(can_retry(self.actions()["letters"][0]["send_attempt"]))
        for error_type in ("SMTPException", "TimeoutError", "SMTPDataError"):
            value["letters"][0]["send_attempt"]["error_type"] = error_type
            write_json(path, value)
            with self.subTest(error_type=error_type), self.assertRaises(ValueError): self.send()
        self.client.login.assert_called_once()

    def test_protocol_phase_separates_safe_failures_from_unknown_submissions(self):
        for error, safe in ((TimeoutError(), False), (smtplib.SMTPException("unknown"), False),
                            (smtplib.SMTPResponseException(550, b"Unknown phase"), False),
                            (smtplib.SMTPDataError(451, b"Rejected data"), True),
                            (smtplib.SMTPSenderRefused(550, b"Rejected sender", "sender@example.test"), True),
                            (smtplib.SMTPDataError(250, b"Not a negative response"), False)):
            with self.subTest(error=type(error).__name__, safe=safe):
                # Each independent saved letter set starts with no previous attempt.
                path = self.directory / (self.run["run_id"] + ".json")
                path.unlink(missing_ok=True)
                self.client.send_message.side_effect = error
                result = self.send()
                self.assertEqual(can_retry(result["send_attempt"]), safe)
                self.assertEqual(result["state"], "send_failed" if safe else "send_unknown")
        self.client.send_message.side_effect = None
        path.unlink()
        self.client.login.side_effect = TimeoutError()
        self.assertTrue(can_retry(self.send()["send_attempt"]))

    def test_approval_sends_edited_message_to_exactly_one_chosen_recipient(self):
        sent = self.send()
        self.assertEqual(sent["state"], "sent")
        self.assertEqual(sent["send_attempt"]["result"], "accepted")
        self.factory.assert_called_once()
        self.assertEqual(self.factory.call_args.kwargs["context"].verify_mode.name, "CERT_REQUIRED")
        self.client.login.assert_called_once_with(ENV["SMTP_USER"], ENV["SMTP_PASSWORD"])
        call = self.client.send_message.call_args
        self.assertEqual(call.kwargs["to_addrs"], [self.recipient["email"]])
        message = call.args[0]
        self.assertEqual(str(message["To"]), self.recipient["email"])
        self.assertEqual(str(message["Subject"]), "Согласованная тема")
        self.assertEqual(message.get_content().strip(), "Русский окончательный текст.")
        self.assertIsNone(message["Cc"]); self.assertIsNone(message["Bcc"])
        self.assertFalse(message.is_multipart())

    def test_sent_is_immutable_and_repeat_approval_without_configuration_does_not_send(self):
        first = self.send()
        self.assertEqual(self.send(env={}), first)
        with self.assertRaises(ValueError): self.decision()
        save_recipient("Changed", "changed@example.test", recipient_id=self.recipient["id"], path=self.book)
        snapshot = self.actions()["letters"][0]
        self.assertEqual(snapshot["recipient_email"], "recipient@example.test")
        self.assertEqual(snapshot["recipient_name"], "Синтетический адресат")
        self.client.send_message.assert_called_once()

    def test_missing_smtp_configuration_blocks_only_send_not_view_or_deferral(self):
        with self.assertRaises(ValueError): self.send(env={})
        self.decision()
        self.assertEqual(self.actions()["letters"][0]["state"], "deferred")
        self.factory.assert_not_called()
        for port in ("", "bad", "0", "65536"):
            with self.assertRaises(ValueError): smtp_settings(dict(ENV, SMTP_PORT=port))

    def test_missing_recipient_or_empty_content_cannot_reach_transport(self):
        for recipient, subject, body in ((None, "Тема", "Текст"), (self.recipient["id"], "", "Текст"),
                                         (self.recipient["id"], "Тема", ""),
                                         (self.recipient["id"], "Тема\r\nBcc: other@example.test", "Текст")):
            with self.subTest(subject=subject), self.assertRaises(ValueError):
                approve_and_send(self.run, self.drafts, "v1", subject, body, recipient,
                                 directory=self.directory, recipients_path=self.book, env=ENV)
        self.factory.assert_not_called()
        self.assertEqual(self.actions()["letters"][0]["state"], "draft")

    def test_authentication_error_is_definite_without_password_or_server_text_in_file(self):
        self.client.login.side_effect = smtplib.SMTPAuthenticationError(535, b"PRIVATE-SERVER-ERROR")
        result = self.send()
        self.assertEqual(result["state"], "send_failed")
        self.assertEqual(result["send_attempt"]["error_type"], "SMTPAuthenticationError")
        self.client.send_message.assert_not_called()
        text = (self.directory / (self.run["run_id"] + ".json")).read_text(encoding="utf-8")
        self.assertNotIn(ENV["SMTP_PASSWORD"], text); self.assertNotIn("PRIVATE-SERVER-ERROR", text)
        self.assertTrue(can_retry(result["send_attempt"]))

    def test_uncertain_network_result_is_saved_and_not_retried(self):
        self.client.send_message.side_effect = smtplib.SMTPServerDisconnected("Synthetic connection lost")
        self.assertEqual(self.send()["state"], "send_unknown")
        with self.assertRaises(ValueError): self.send()
        self.client.send_message.assert_called_once()

    def test_quit_failure_after_positive_smtp_acceptance_does_not_invent_uncertainty(self):
        self.client.quit.side_effect = OSError("Synthetic quit failure")
        self.assertEqual(self.send()["state"], "sent")
        self.client.close.assert_called_once()

    def test_interruption_leaves_sending_and_prevents_duplicate_after_restart(self):
        with patch("src.mail.actions.send_email", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt): self.send()
        self.assertEqual(self.actions()["letters"][0]["state"], "sending")
        with self.assertRaises(ValueError): self.send()
        self.factory.assert_not_called()

    def test_final_persistence_failure_after_acceptance_keeps_reserved_sending_state(self):
        counter = 0
        def persist(path, value):
            nonlocal counter
            counter += 1
            if counter == 2: raise OSError("Synthetic final write failure")
            write_json(path, value)
        with patch("src.mail.actions.write_json", side_effect=persist):
            with self.assertRaises(OSError): self.send()
        self.assertEqual(self.actions()["letters"][0]["state"], "sending")
        with self.assertRaises(ValueError): self.send()
        self.client.send_message.assert_called_once()

    def test_initial_persistence_failure_prevents_smtp_side_effect(self):
        with patch("src.mail.actions.write_json", side_effect=OSError("Cannot reserve")):
            with self.assertRaises(OSError): self.send()
        self.factory.assert_not_called()

    def test_other_project_decisions_are_independent_and_original_files_unchanged(self):
        before = deepcopy(self.run), deepcopy(self.drafts)
        self.send("v1"); self.decision("deferred", "v2"); self.decision("rejected", "v3")
        self.assertEqual([l["state"] for l in self.actions()["letters"]], ["sent", "deferred", "rejected"])
        self.assertEqual((self.run, self.drafts), before)
        for path, data in self.originals.items(): self.assertEqual(path.read_bytes(), data)

    def test_corrupt_actions_or_wrong_draft_identity_fail_closed_without_smtp(self):
        self.decision()
        path = self.directory / (self.run["run_id"] + ".json")
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(ValueError): self.send()
        self.assertEqual(path.read_text(encoding="utf-8"), "{broken")
        self.factory.assert_not_called()
        wrong = deepcopy(self.drafts); wrong["run_id"] = "wrong"
        with self.assertRaises(ValueError): load_actions(self.run, wrong, directory=self.directory)

    def test_per_run_lock_blocks_concurrent_action_before_network(self):
        path = self.directory / (self.run["run_id"] + ".json")
        with file_lock(path):
            with self.assertRaises(RuntimeError): self.send()
        self.factory.assert_not_called()
