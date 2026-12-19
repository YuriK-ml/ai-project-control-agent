import json
import os
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import streamlit_app as ui
import test_letters as letter_fixture
import test_mail_ui as mail_fixture
from src.agent.letters import regenerate_letters, load_letters
from src.agent.trace import delete_runs, load_run, save_run
from src.mail.actions import _initial, load_actions, record_decision
from src.mail.storage import file_lock, write_json


class ReportManagementTest(unittest.TestCase):
    setUp = letter_fixture.LetterGeneratorTest.setUp
    saved_run = letter_fixture.LetterGeneratorTest.saved_run
    invoke = letter_fixture.LetterGeneratorTest.invoke
    reply = letter_fixture.LetterGeneratorTest.reply

    def prepare(self):
        run = self.saved_run()
        self.reply()
        drafts = self.invoke(run)
        self.actions = self.root / "letter_actions"
        actions = _initial(run, drafts)
        for letter, state in zip(actions["letters"], ("rejected", "deferred", "sent")):
            letter.update(state=state, decided_at=run["finished_at"])
            if state == "sent":
                letter.update(recipient_id="test", recipient_name="Manager", recipient_email="test@example.test",
                              send_attempt={"started_at": run["finished_at"], "finished_at": run["finished_at"],
                                            "result": "accepted", "error_type": None})
        write_json(self.actions / (run["run_id"] + ".json"), actions)
        return run, drafts

    def regenerate(self, run, **kwargs):
        with patch.dict(sys.modules, {"openai": self.sdk}), patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
            return regenerate_letters(run, directory=self.directory, actions_directory=self.actions, **kwargs)

    def test_regeneration_replaces_rejected_deferred_sent_with_drafts_in_report_language(self):
        for lang, greeting in (("ru", "Добрый день!"), ("en", "Dear Project Manager,")):
            with self.subTest(lang=lang):
                run, old = self.prepare()
                path = self.root / "runs" / (run["run_id"] + ".json")
                report_bytes = path.read_bytes()
                run["output_language"] = lang
                self.reply()
                payload = json.loads(self.create.return_value.output_text)
                for letter in payload["letters"]:
                    letter["body"] = greeting + " New draft"
                self.create.return_value.output_text = json.dumps(payload)
                self.create.reset_mock()
                with patch("src.agent.runner.run_agent") as agent, patch("src.mail.actions.send_email") as smtp, patch(
                    "src.agent.preparation.prepare_schedule_data") as prepare:
                    new = self.regenerate(run, expected_prepared_at=old["prepared_at"])
                self.create.assert_called_once()
                self.assertIn("directly in " + ("Russian" if lang == "ru" else "English"), self.create.call_args.kwargs["instructions"])
                for unused in (agent, smtp, prepare):
                    unused.assert_not_called()
                self.assertNotEqual(new["prepared_at"], old["prepared_at"])
                self.assertEqual(len(new["letters"]), 3)
                self.assertTrue(all(l["body"].startswith(greeting) for l in new["letters"]))
                self.assertEqual(load_letters(run, directory=self.directory), new)
                states = load_actions(run, new, directory=self.actions)
                self.assertTrue(all(l["state"] == "draft" and l["recipient_id"] is None and not l["previous_attempts"] for l in states["letters"]))
                self.assertEqual(path.read_bytes(), report_bytes)

    def test_generation_or_publication_error_preserves_old_files_byte_for_byte(self):
        run, old = self.prepare()
        paths = [self.directory / (run["run_id"] + ".json"), self.actions / (run["run_id"] + ".json")]
        before = {p: p.read_bytes() for p in paths}
        self.create.side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            self.regenerate(run)
        self.create.side_effect = None
        self.reply()
        original_replace = Path.replace
        def fail_publication(path, target):
            if path == paths[0].with_suffix(".json.tmp"):
                raise OSError("cannot publish drafts")
            return original_replace(path, target)
        with patch.object(Path, "replace", fail_publication), self.assertRaises(OSError):
            self.regenerate(run)
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        self.assertEqual(load_letters(run, directory=self.directory), old)
        self.assertFalse(list(self.directory.glob("*.tmp")))

    def test_unknown_sending_locks_and_stale_confirmation_block_before_openai(self):
        run, old = self.prepare()
        action_path = self.actions / (run["run_id"] + ".json")
        value = json.loads(action_path.read_text(encoding="utf-8"))
        for state, result in (("sending", "pending"), ("send_unknown", "unknown")):
            value["letters"][2]["state"] = state
            value["letters"][2]["send_attempt"].update(result=result, finished_at=None if result == "pending" else run["finished_at"])
            write_json(action_path, value)
            self.create.reset_mock()
            with self.assertRaises(RuntimeError):
                self.regenerate(run)
            self.create.assert_not_called()
        with file_lock(action_path), self.assertRaises(RuntimeError):
            self.regenerate(run)
        marker = self.directory / (run["run_id"] + ".lock")
        marker.write_text("busy")
        with self.assertRaises(RuntimeError):
            self.regenerate(run)
        marker.unlink()
        with self.assertRaises(RuntimeError):
            self.regenerate(run, expected_prepared_at="outdated")
        self.create.assert_not_called()
        self.assertEqual(load_letters(run, directory=self.directory), old)

    def test_stale_mail_form_cannot_change_a_regenerated_or_deleted_set(self):
        run, old = self.prepare()
        self.reply()
        new = self.regenerate(run)
        with patch("src.agent.letters._letter_path", return_value=self.directory / (run["run_id"] + ".json")), patch(
            "src.mail.actions.ACTIONS_DIRECTORY", self.actions):
            with self.assertRaisesRegex(RuntimeError, "изменился"):
                record_decision(run, old, "v1", "Old edit", "Old body", None, "deferred")
            (self.directory / (run["run_id"] + ".json")).unlink()
            with self.assertRaises(RuntimeError):
                record_decision(run, new, "v1", "Old edit", "Old body", None, "deferred")

    def test_batch_delete_selected_reports_letters_actions_only(self):
        first, _ = self.prepare()
        second = self.saved_run()
        keep = self.saved_run()
        settings = self.root / "agent_settings.json"
        settings.write_text("unchanged", encoding="utf-8")
        keep_path = self.root / "runs" / (keep["run_id"] + ".json")
        keep_bytes = keep_path.read_bytes()
        self.assertEqual(delete_runs([first["run_id"], second["run_id"]], self.root / "runs",
                         letters_directory=self.directory, actions_directory=self.actions), 2)
        for folder in (self.root / "runs", self.directory, self.actions):
            for run in (first, second):
                self.assertFalse((folder / (run["run_id"] + ".json")).exists())
        self.assertEqual(keep_path.read_bytes(), keep_bytes)
        self.assertEqual(settings.read_text(encoding="utf-8"), "unchanged")
        self.assertEqual(load_run(keep_path), keep)

    def test_delete_checks_all_locks_and_busy_files_before_removing_anything(self):
        first, _ = self.prepare()
        second = self.saved_run()
        directory = self.root / "runs"
        paths = [directory / (r["run_id"] + ".json") for r in (first, second)]
        before = {p: p.read_bytes() for p in paths}
        for lock_path in (paths[1], self.actions / paths[1].name):
            with file_lock(lock_path), self.assertRaises(RuntimeError):
                delete_runs([first["run_id"], second["run_id"]], directory,
                            letters_directory=self.directory, actions_directory=self.actions)
        marker = self.directory / (second["run_id"] + ".lock")
        marker.write_text("busy")
        with self.assertRaises(RuntimeError):
            delete_runs([first["run_id"], second["run_id"]], directory, letters_directory=self.directory,
                        actions_directory=self.actions)
        marker.unlink()
        temporary = paths[1].with_suffix(".json.tmp")
        temporary.write_text("writing")
        with self.assertRaises(RuntimeError):
            delete_runs([second["run_id"]], directory, letters_directory=self.directory, actions_directory=self.actions)
        temporary.unlink()
        for path, content in before.items():
            self.assertEqual(path.read_bytes(), content)
        with file_lock(paths[0]), self.assertRaises(RuntimeError):
            save_run(first, directory)
        with self.assertRaises(ValueError):
            delete_runs(["../agent_settings"], directory)


class ReportManagementInterfaceTest(unittest.TestCase):
    setUp = mail_fixture.MailInterfaceTest.setUp
    app = mail_fixture.MailInterfaceTest.app
    widget = staticmethod(mail_fixture.MailInterfaceTest.widget)

    def test_regeneration_requires_confirmation_resets_form_and_does_not_send(self):
        key = self.run["run_id"]
        def replacement(run, **kwargs):
            self.assertEqual(kwargs["expected_prepared_at"], self.drafts["prepared_at"])
            new = deepcopy(self.drafts)
            new["prepared_at"] = "2026-12-19T12:00:00+00:00"
            for letter in new["letters"]:
                letter["subject"] = "New subject"
            self.draft_path.write_text(json.dumps(new), encoding="utf-8")
            return new
        with patch.object(ui, "regenerate_letters", side_effect=replacement) as regenerate:
            app = self.app()
            self.widget(app.text_input, "mail_subject_", "v1").set_value("Unsaved old subject")
            app.button(key="letters_regenerate_" + key).click().run(timeout=20)
            regenerate.assert_not_called()
            app.button(key="letters_regenerate_cancel_" + key).click().run(timeout=20)
            regenerate.assert_not_called()
            app.button(key="letters_regenerate_" + key).click().run(timeout=20)
            app.button(key="letters_regenerate_apply_" + key).click().run(timeout=20)
            regenerate.assert_called_once()
            self.assertFalse(app.exception, app.exception)
            self.assertEqual(self.widget(app.text_input, "mail_subject_", "v1").value, "New subject")
            app.run(timeout=20)
            regenerate.assert_called_once()
        self.smtp.assert_not_called()
        self.openai.assert_not_called()
        self.loader.assert_not_called()

    def test_regeneration_error_preserves_old_ui_and_unknown_status_disables_button(self):
        key = self.run["run_id"]
        with patch.object(ui, "regenerate_letters", side_effect=RuntimeError("offline")):
            app = self.app()
            app.button(key="letters_regenerate_" + key).click().run(timeout=20)
            app.button(key="letters_regenerate_apply_" + key).click().run(timeout=20)
            self.assertTrue(app.error)
            self.assertEqual(self.draft_path.read_bytes(), self.source_bytes[self.draft_path])
        with patch.object(ui, "check_replaceable", side_effect=RuntimeError("unknown")):
            app = self.app()
            self.assertTrue(app.button(key="letters_regenerate_" + key).disabled)
        self.smtp.assert_not_called()
        self.openai.assert_not_called()

    def test_bulk_delete_confirmation_cancel_ru_en_and_empty_archive(self):
        from streamlit.testing.v1 import AppTest
        other = deepcopy(self.run)
        other["run_id"] = "00000000-0000-4000-8000-000000000099"
        other_path = self.root / "runs" / (other["run_id"] + ".json")
        other_path.write_text(json.dumps(other), encoding="utf-8")
        code = 'import streamlit as st\nst.selectbox("RU / EN", ("RU", "EN"), key="ui_language")\n' + self.code
        with patch.object(ui, "delete_runs", wraps=lambda ids, folder: delete_runs(
            ids, folder, letters_directory=self.letters, actions_directory=self.actions)) as delete:
            app = AppTest.from_string(code).run(timeout=20)
            app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
            self.assertIn("Manage reports", [e.label for e in app.expander])
            app.button(key="reports_select_all").click().run(timeout=20)
            self.assertEqual(app.button(key="reports_delete").label, "Delete selected (2)")
            app.button(key="reports_select_none").click().run(timeout=20)
            self.assertTrue(app.button(key="reports_delete").disabled)
            app.checkbox(key="report_delete_" + other["run_id"]).check().run(timeout=20)
            app.button(key="reports_delete").click().run(timeout=20)
            delete.assert_not_called()
            app.button(key="reports_delete_cancel").click().run(timeout=20)
            delete.assert_not_called()
            app.button(key="reports_delete").click().run(timeout=20)
            app.button(key="reports_delete_confirm").click().run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            self.assertFalse(other_path.exists())
            self.assertTrue(self.draft_path.exists())
            app.selectbox(key="ui_language").set_value("RU").run(timeout=20)
            app.button(key="reports_select_all").click().run(timeout=20)
            self.assertEqual(app.button(key="reports_delete").label, "Удалить выбранные (1)")
            app.button(key="reports_delete").click().run(timeout=20)
            app.button(key="reports_delete_confirm").click().run(timeout=20)
            self.assertFalse(app.exception, app.exception)
            self.assertTrue(any("Сохранённых анализов пока нет" in i.value for i in app.info))
            self.assertFalse(self.draft_path.exists())
            self.assertEqual(delete.call_count, 2)
        self.smtp.assert_not_called()
        self.openai.assert_not_called()
