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

from src.agent.letters import generate_letters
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
        self.date = date(2026, 11, 14)
        self.schedules = synthetic_schedules()
        self.findings = {
            schedule.version_id: check_schedule_actuality(schedule.items, self.date)
            for schedule in self.schedules
        }
        self.analysis = validate_result(json.dumps(report([s.version_id for s in self.schedules])), self.schedules, [])
        self.sdk = ModuleType("openai")
        self.sdk.APIError = RuntimeError
        self.sdk.OpenAI = MagicMock()
        self.create = self.sdk.OpenAI.return_value.__enter__.return_value.responses.create

    def invoke(self, schedules=None):
        with patch.dict(sys.modules, {"openai": self.sdk}), patch.dict(
            os.environ, {"OPENAI_API_KEY": "test"}
        ):
            return generate_letters(
                self.schedules if schedules is None else schedules,
                self.findings, self.analysis, self.date,
            )

    def test_one_or_three_letters_with_one_request_and_isolated_project_inputs(self):
        self.analysis = validate_result(json.dumps(report([s.version_id for s in self.schedules], [
            issue(s.version_id, "shared-id", "A-1") for s in self.schedules
        ])), self.schedules, [])
        for count in (1, 3):
            schedules = self.schedules[:count]
            self.create.reset_mock()
            self.create.return_value = SimpleNamespace(
                status="completed",
                output_text=json.dumps({"letters": [draft(s) for s in reversed(schedules)]}),
            )
            with self.subTest(count=count), patch(
                "src.agent.analyzer.analyze_project"
            ) as analyze, patch(
                "src.workflows.schedule_actuality.check_schedule_actuality"
            ) as check, patch("src.rag.search.search") as retrieve:
                result = self.invoke(schedules)
                self.create.assert_called_once()
                analyze.assert_not_called()
                check.assert_not_called()
                retrieve.assert_not_called()
                self.assertEqual([letter["version_id"] for letter in result],
                                 [schedule.version_id for schedule in schedules])
                payload = json.loads(self.create.call_args.kwargs["input"])
                for schedule, project, letter in zip(schedules, payload["projects"], result):
                    self.assertEqual(project["version_id"], schedule.version_id)
                    self.assertEqual(project["referenced_items"][0]["name"],
                                     schedule.items[0].name)
                    self.assertEqual(project["findings"][0]["name"], schedule.items[0].name)
                    self.assertEqual(len(project["analysis"]["issues"]), 1)
                    encoded = json.dumps(project, ensure_ascii=False)
                    self.assertNotIn("Общий вывод", encoded)
                    for other in self.schedules:
                        if other.version_id != schedule.version_id:
                            self.assertNotIn(other.name, encoded)
                            self.assertNotIn(other.name, letter["subject"] + letter["body"])
                options = self.create.call_args.kwargs
                self.assertFalse(options["store"])
                self.assertTrue(options["text"]["format"]["strict"])

    def test_no_findings_or_analysis_passes_no_invented_items(self):
        self.findings["v1"] = []
        self.create.return_value = SimpleNamespace(
            status="completed", output_text=json.dumps({"letters": [{
                "version_id": "v1", "subject": "Результат проверки проекта «Альфа»",
                "body": "Добрый день!\nПо представленным данным существенных замечаний не выявлено.",
            }]}),
        )
        self.invoke(self.schedules[:1])
        project = json.loads(self.create.call_args.kwargs["input"])["projects"][0]
        self.assertEqual(project["referenced_items"], [])
        self.assertEqual(project["findings"], [])
        self.assertEqual(project["analysis"]["issues"], [])

    def test_invalid_incomplete_duplicate_or_unknown_letters_are_rejected(self):
        for letters in (
            [],
            [draft(self.schedules[0])] * 3,
            [dict(draft(s), version_id="unknown") for s in self.schedules],
            [dict(draft(s), subject="") for s in self.schedules],
            [dict(draft(s), body="Wrong greeting") for s in self.schedules],
        ):
            with self.subTest(letters=letters):
                self.create.return_value = SimpleNamespace(
                    status="completed", output_text=json.dumps({"letters": letters})
                )
                with self.assertRaises(RuntimeError):
                    self.invoke()
        self.create.return_value = SimpleNamespace(status="incomplete", output_text="")
        with self.assertRaises(RuntimeError):
            self.invoke()

    def test_api_error_is_reported(self):
        self.create.side_effect = RuntimeError("offline")
        with self.assertRaisesRegex(RuntimeError, "OpenAI"):
            self.invoke()
