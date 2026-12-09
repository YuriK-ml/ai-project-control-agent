import importlib.util
import json
import os
import sys
import unittest
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

from src.agent.letters import generate_letters, load_letters
from src.agent.trace import new_run, save_run
import tempfile
from copy import deepcopy
from report_helpers import report, issue
from src.agent.result import validate_result
from src.canonical.model import ProjectSchedule, ScheduleItem
from src.workflows.schedule_actuality import check_schedule_actuality


def synthetic_schedules():
    item = ScheduleItem(
        id="shared-id", code="A-1", name="Работа Альфа", type="work",
        parent_id=None, level=0, start=None,
        finish=datetime(2026, 11, 12, tzinfo=timezone.utc),
        progress=50, status="in_progress", predecessors=None, successors=None,
    )
    return [
        ProjectSchedule("v1", "Альфа", [item], []),
        ProjectSchedule("v2", "Бета", [replace(item, name="Работа Бета")], []),
        ProjectSchedule("v3", "Гамма", [replace(item, name="Работа Гамма")], []),
    ]


def draft(schedule):
    return {
        "version_id": schedule.version_id,
        "subject": "Уточнение состояния проекта «" + schedule.name + "»",
        "body": (
            "Добрый день!\n\n"
            "По работе A-1 просим уточнить фактическое состояние и причины отклонения "
            "от указанного срока окончания. При необходимости просим актуализировать график."
        ),
    }


class LetterGeneratorTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.directory = self.root / "letters"
        self.schedules = synthetic_schedules()
        self.date = date(2026, 11, 14)
        self.sdk = ModuleType("openai")
        self.sdk.APIError = RuntimeError
        self.sdk.OpenAI = MagicMock()
        self.create = self.sdk.OpenAI.return_value.__enter__.return_value.responses.create

    def saved_run(self, mode="manual", count=3, with_issues=True):
        chosen = self.schedules[:count]
        findings = {s.version_id: check_schedule_actuality(s.items, self.date) for s in chosen}
        run = new_run(mode, chosen, findings, self.date, "original-analysis-model")
        run["management_result"] = validate_result(json.dumps(report(
            [s.version_id for s in chosen],
            [issue(s.version_id, "shared-id", "A-1") for s in chosen] if with_issues else []
        )), chosen, [])
        run["status"] = "completed"
        return save_run(run, self.root / "runs")

    def invoke(self, run):
        with patch.dict(sys.modules, {"openai": self.sdk}), patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
            return generate_letters(run, directory=self.directory)

    def reply(self, count=3):
        self.create.return_value = SimpleNamespace(
            status="completed", output_text=json.dumps({"letters": [draft(s) for s in reversed(self.schedules[:count])]}),
            usage=SimpleNamespace(input_tokens=20, output_tokens=10, total_tokens=30),
        )

    def test_manual_and_agent_json_generate_one_or_three_isolated_letters_without_sources(self):
        for mode in ("manual", "agent"):
            for count in (1, 3):
                with self.subTest(mode=mode, count=count):
                    run = self.saved_run(mode, count)
                    before = deepcopy(run)
                    path = self.root / "runs" / (run["run_id"] + ".json")
                    original = path.read_bytes()
                    self.create.reset_mock(); self.reply(count)
                    with patch("src.agent.analyzer.analyze_project") as analyze, patch(
                        "src.adapters.planr.adapter.load_project_schedule") as load, patch(
                        "src.workflows.schedule_actuality.check_schedule_actuality") as checks, patch(
                        "src.rag.search.search") as search:
                        result = self.invoke(run)
                    for unused in (analyze, load, checks, search): unused.assert_not_called()
                    self.create.assert_called_once()
                    self.assertEqual(result["run_id"], run["run_id"])
                    self.assertEqual(result["metrics"]["total_tokens"], 30)
                    self.assertEqual([l["version_id"] for l in result["letters"]], [p["version_id"] for p in run["projects"]])
                    for letter, project in zip(result["letters"], run["projects"]):
                        self.assertEqual(letter["name"], project["name"])
                    payload = json.loads(self.create.call_args.kwargs["input"])
                    self.assertEqual(payload["as_of_date"], run["analysis_date"])
                    for project in payload["projects"]:
                        self.assertNotIn("referenced_items", project)
                        self.assertNotIn("management_result", project)
                        for other in run["projects"]:
                            if other["version_id"] != project["version_id"]:
                                self.assertNotIn(other["name"], json.dumps(project, ensure_ascii=False))
                    self.assertFalse(self.create.call_args.kwargs["store"])
                    self.assertEqual(path.read_bytes(), original)
                    self.assertEqual(run, before)
                    stored = json.loads((self.directory / (run["run_id"] + ".json")).read_text(encoding="utf-8"))
                    self.assertEqual(stored, result)
                    self.assertNotIn("management_result", stored)
                    self.assertEqual(datetime.fromisoformat(stored["prepared_at"]).utcoffset().total_seconds(), 0)

    def test_reopening_existing_drafts_never_uses_api_or_key(self):
        run = self.saved_run(); self.reply()
        first = self.invoke(run)
        self.sdk.OpenAI.reset_mock()
        with patch.dict(sys.modules, {"openai": self.sdk}), patch.dict(os.environ, {}, clear=True):
            for _ in range(3):
                self.assertEqual(generate_letters(run, directory=self.directory), first)
                self.assertEqual(load_letters(run, directory=self.directory), first)
        self.sdk.OpenAI.assert_not_called()
        self.assertEqual(len(list(self.directory.glob("*.json"))), 1)

    def test_invalid_incomplete_duplicate_unknown_letters_do_not_change_analysis(self):
        run = self.saved_run()
        original = deepcopy(run)
        for letters in ([], [draft(self.schedules[0])] * 3,
                        [dict(draft(s), version_id="unknown") for s in self.schedules],
                        [dict(draft(s), subject="") for s in self.schedules],
                        [dict(draft(s), body="Wrong greeting") for s in self.schedules]):
            with self.subTest(letters=letters):
                self.create.return_value = SimpleNamespace(status="completed", output_text=json.dumps({"letters": letters}))
                with self.assertRaises(RuntimeError): self.invoke(run)
                self.assertEqual(run, original)
                self.assertEqual(list(self.directory.iterdir()), [])
        self.create.return_value = SimpleNamespace(status="incomplete", output_text="")
        with self.assertRaises(RuntimeError): self.invoke(run)
        self.create.return_value = SimpleNamespace(status="completed", output_text="invalid JSON")
        with self.assertRaises(RuntimeError): self.invoke(run)

    def test_saved_letters_validate_run_project_name_and_identity_without_overwrite(self):
        run = self.saved_run(); self.reply(); valid = self.invoke(run)
        path = self.directory / (run["run_id"] + ".json")
        invalid = []
        bad = deepcopy(valid); bad["run_id"] = "unknown"; invalid.append(bad)
        bad = deepcopy(valid); bad["letters"][0]["version_id"] = "unknown"; invalid.append(bad)
        bad = deepcopy(valid); bad["letters"][0]["name"] = "wrong"; invalid.append(bad)
        bad = deepcopy(valid); bad["letters"][1] = deepcopy(bad["letters"][0]); invalid.append(bad)
        self.sdk.OpenAI.reset_mock()
        for value in invalid:
            path.write_text(json.dumps(value), encoding="utf-8")
            before = path.read_bytes()
            with self.assertRaises(RuntimeError): self.invoke(run)
            self.assertEqual(path.read_bytes(), before)
        self.sdk.OpenAI.assert_not_called()

    def test_unknown_usage_is_null_and_failed_api_or_write_preserve_original(self):
        run = self.saved_run()
        self.create.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "OpenAI"): self.invoke(run)
        self.assertEqual(list(self.directory.iterdir()), [])
        self.create.side_effect = None; self.reply(); self.create.return_value.usage = None
        with patch.object(Path, "replace", side_effect=OSError("Cannot save")):
            with self.assertRaises(OSError): self.invoke(run)
        self.assertEqual(list(self.directory.iterdir()), [])
        result = self.invoke(run)
        self.assertEqual(result["metrics"], {"input_tokens": None, "output_tokens": None, "total_tokens": None})

    def test_project_without_issues_uses_only_saved_evidence(self):
        run = self.saved_run(count=1, with_issues=False)
        run["control_findings"]["v1"] = []
        self.reply(1); self.invoke(run)
        payload = json.loads(self.create.call_args.kwargs["input"])
        self.assertEqual(payload["projects"][0]["analysis"]["issues"], [])
        self.assertEqual(payload["projects"][0]["findings"], [])

    def test_existing_generation_lock_does_not_call_api(self):
        run = self.saved_run(); self.directory.mkdir()
        lock = self.directory / (run["run_id"] + ".lock"); lock.write_text("")
        with self.assertRaisesRegex(RuntimeError, "уже готовятся"): self.invoke(run)
        self.sdk.OpenAI.assert_not_called()
        self.assertTrue(lock.exists())

    def test_direct_ru_en_generation_single_call_schema_and_reopening(self):
        schemas = []
        for language, greeting in (("ru", "Добрый день!"), ("en", "Dear Project Manager,")):
            for count in (1, 3):
                with self.subTest(language=language, count=count):
                    run = self.saved_run("agent", count)
                    run["output_language"] = language
                    original = deepcopy(run)
                    self.reply(count)
                    if language == "en":
                        payload = {"letters": [{
                            "version_id": s.version_id,
                            "subject": "Schedule clarification: " + s.name,
                            "body": "Dear Project Manager,\n\nPlease clarify the status of A-1, «" + s.items[0].name + "», against the scheduled finish date."
                        } for s in self.schedules[:count]]}
                        self.create.return_value.output_text = json.dumps(payload)
                    self.create.reset_mock()
                    result = self.invoke(run)
                    self.create.assert_called_once()
                    instructions = self.create.call_args.kwargs["instructions"]
                    self.assertIn("directly in " + ("English" if language == "en" else "Russian"), instructions)
                    self.assertIn('Start each body with "' + greeting + '"', instructions)
                    self.assertNotIn('Start each body with "' + ("Добрый день!" if language == "en" else "Dear Project Manager,") + '"', instructions)
                    self.assertIn("Preserve original project and work names, WBS, codes", instructions)
                    schemas.append(deepcopy(self.create.call_args.kwargs["text"]["format"]["schema"]))
                    for letter, source in zip(result["letters"], self.schedules[:count]):
                        self.assertTrue(letter["body"].startswith(greeting))
                        self.assertIn(source.name, letter["subject"])
                        self.assertIn("A-1", letter["body"])
                    path = self.directory / (run["run_id"] + ".json")
                    before = path.read_bytes()
                    self.sdk.OpenAI.reset_mock()
                    with patch.dict(sys.modules, {"openai": self.sdk}), patch.dict(os.environ, {}, clear=True):
                        self.assertEqual(load_letters(run, directory=self.directory), result)
                        self.assertEqual(generate_letters(run, directory=self.directory), result)
                    self.sdk.OpenAI.assert_not_called()
                    self.assertEqual(path.read_bytes(), before)
                    self.assertEqual(run, original)
        self.assertEqual(schemas[0], schemas[2])
        self.assertEqual(schemas[1], schemas[3])

    def test_legacy_russian_drafts_for_english_reports_remain_unchanged(self):
        run = self.saved_run(count=1)
        run.pop("output_language")
        self.reply(1)
        original = self.invoke(run)
        self.assertIn('Start each body with "Добрый день!"', self.create.call_args.kwargs["instructions"])
        path = self.directory / (run["run_id"] + ".json")
        before = path.read_bytes()
        run["output_language"] = "en"
        self.sdk.OpenAI.reset_mock()
        with patch.dict(sys.modules, {"openai": self.sdk}), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(load_letters(run, directory=self.directory), original)
            self.assertEqual(generate_letters(run, directory=self.directory), original)
        self.sdk.OpenAI.assert_not_called()
        self.assertEqual(path.read_bytes(), before)

    def test_new_greeting_must_match_report_language(self):
        for language, wrong in (("en", "Добрый день!"), ("ru", "Dear Project Manager,")):
            with self.subTest(language=language):
                run = self.saved_run(count=1)
                run["output_language"] = language
                self.reply(1)
                payload = {"letters": [dict(draft(self.schedules[0]), body=wrong + "\nClarify the schedule.")]}
                self.create.return_value.output_text = json.dumps(payload)
                self.create.reset_mock()
                with self.assertRaises(RuntimeError):
                    self.invoke(run)
                self.create.assert_called_once()
                self.assertFalse((self.directory / (run["run_id"] + ".json")).exists())
