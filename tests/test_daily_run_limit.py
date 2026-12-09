import json
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from src.agent import scheduler, cli
from src.agent.settings import load_settings, settings_lock, _write_json
import test_agent_scheduler as scheduler_fixture
import test_agent_cli as cli_fixture
import test_agent_settings as ui_fixture


class DailyRunLimitTest(unittest.TestCase):
    setUp = scheduler_fixture.SchedulerTest.setUp
    agent = scheduler_fixture.SchedulerTest.agent
    job = scheduler_fixture.SchedulerTest.job

    def usage(self):
        return scheduler.daily_usage(scheduler.load_state(self.root), self.now)

    def seed(self, count):
        state = scheduler.load_state(self.root)
        state["daily_usage"] = {"date": self.usage()["date"], "count": count}
        _write_json(self.root / "data/agent_schedule_state.json", state)

    def test_old_state_is_read_without_rewrite_and_reservation_precedes_preparation_under_lock(self):
        job_id = self.job(enabled=False)
        path = self.root / "data/agent_schedule_state.json"
        old = path.read_bytes()
        self.assertNotIn("daily_usage", scheduler.load_state(self.root))
        self.assertEqual(self.usage()["count"], 0)
        self.assertEqual(path.read_bytes(), old)
        def prepare(*args):
            self.assertEqual(self.usage()["count"], 1)
            with self.assertRaises(RuntimeError):
                with settings_lock(self.root):
                    pass
            raise ValueError("Preparation failed")
        self.load.side_effect = prepare
        self.assertEqual(scheduler.run_due(self.root, job_id=job_id)[0]["status"], "failed")
        self.assertEqual(self.usage()["count"], 1)
        self.run.assert_not_called()

    def test_twelve_due_jobs_start_only_ten_then_all_are_persistently_disabled(self):
        ids = [self.job(name=str(n)) for n in range(12)]
        self.now += timedelta(hours=1)
        self.assertEqual([r["job_id"] for r in scheduler.run_due(self.root)], ids[:10])
        self.assertEqual(self.run.call_count, 10)
        self.assertEqual(self.usage()["remaining"], 0)
        self.assertTrue(all(not job["enabled"] for job in load_settings(self.root / "data/agent_settings.json")["jobs"]))
        state = scheduler.load_state(self.root)
        self.assertTrue(all(not entry["enabled"] and entry["next_run_at"] is None for entry in state["jobs"].values()))
        self.assertEqual(scheduler.run_due(self.root), [])
        with self.assertRaises(scheduler.DailyRunLimitError):
            scheduler.run_due(self.root, job_id=ids[-1])
        with self.assertRaises(scheduler.DailyRunLimitError):
            self.job(job_id=ids[-1], enabled=True)
        self.assertEqual(self.run.call_count, 10)

    def test_failed_manual_attempts_share_the_budget_and_pause_other_jobs(self):
        first = self.job(enabled=False)
        self.job(name="Active")
        self.run.side_effect = ValueError("No analysis")
        for count in range(1, 11):
            result = scheduler.run_due(self.root, job_id=first)
            self.assertEqual(result[0]["status"], "failed")
            self.assertEqual(self.usage()["count"], count)
        with self.assertRaises(scheduler.DailyRunLimitError):
            scheduler.run_due(self.root, job_id=first)
        self.assertEqual(self.run.call_count, 10)
        self.assertFalse(any(j["enabled"] for j in load_settings(self.root / "data/agent_settings.json")["jobs"]))

    def test_moscow_midnight_resets_budget_without_reenabling_jobs(self):
        self.now = datetime(2026, 12, 6, 20, 59, 59, tzinfo=timezone.utc)
        job_id = self.job()
        self.seed(9)
        scheduler.run_due(self.root, job_id=job_id)
        self.assertEqual(self.usage()["date"], "2026-12-06")
        self.now += timedelta(seconds=1)
        self.assertEqual(self.usage(), {"date": "2026-12-07", "count": 0, "remaining": 10})
        self.assertEqual(scheduler.run_due(self.root), [])
        self.assertFalse(load_settings(self.root / "data/agent_settings.json")["jobs"][0]["enabled"])
        self.assertEqual(self.run.call_count, 1)
        self.job(job_id=job_id, enabled=True)
        self.assertEqual(scheduler.load_state(self.root)["jobs"][job_id]["next_run_at"], (self.now + timedelta(hours=1)).isoformat())
        scheduler.run_due(self.root, job_id=job_id)
        self.assertEqual(self.usage()["count"], 1)

    def test_pause_write_failure_is_recovered_before_next_day_rollover(self):
        job_id = self.job()
        self.seed(9)
        with patch.object(scheduler, "save_settings", side_effect=OSError("Cannot pause")), self.assertRaises(OSError):
            scheduler.run_due(self.root, job_id=job_id)
        self.assertEqual(self.usage()["count"], 10)
        self.run.assert_not_called()
        self.now += timedelta(days=1)
        self.assertEqual(scheduler.run_due(self.root), [])
        self.assertEqual(self.usage()["count"], 0)
        self.assertFalse(load_settings(self.root / "data/agent_settings.json")["jobs"][0]["enabled"])
        self.run.assert_not_called()

    def test_reservation_and_final_write_failures_never_refund_or_start_without_reservation(self):
        job_id = self.job(enabled=False)
        def fail_reservation(path, value):
            if value.get("daily_usage", {}).get("count") == 1:
                raise OSError("No reservation")
            _write_json(path, value)
        with patch.object(scheduler, "_write_json", side_effect=fail_reservation), self.assertRaises(OSError):
            scheduler.run_due(self.root, job_id=job_id)
        self.run.assert_not_called()
        self.assertEqual(self.usage()["count"], 0)
        def fail_finish(path, value):
            if value["jobs"][job_id]["status"] == "completed":
                raise OSError("No final write")
            _write_json(path, value)
        with patch.object(scheduler, "_write_json", side_effect=fail_finish), self.assertRaises(OSError):
            scheduler.run_due(self.root, job_id=job_id)
        self.assertEqual(self.usage()["count"], 1)
        self.assertEqual(scheduler.run_due(self.root), [])
        self.assertEqual(self.usage()["count"], 1)

    def test_deleting_jobs_does_not_remove_budget_and_new_jobs_cannot_bypass_it(self):
        job_id = self.job(enabled=False)
        self.seed(10)
        scheduler.delete_job(self.root, job_id)
        self.assertEqual(self.usage()["count"], 10)
        with self.assertRaises(scheduler.DailyRunLimitError):
            self.job()
        new_id = self.job(enabled=False)
        with self.assertRaises(scheduler.DailyRunLimitError):
            scheduler.run_due(self.root, job_id=new_id)
        self.run.assert_not_called()

    def test_invalid_budget_is_rejected_without_agent_calls(self):
        job_id = self.job()
        path = self.root / "data/agent_schedule_state.json"
        original = scheduler.load_state(self.root)
        for value in (None, {}, {"date": "2026-12-06", "count": True},
                      {"date": "2026-12-06", "count": 11}, {"date": "bad", "count": 0}):
            with self.subTest(value=value):
                _write_json(path, {**original, "daily_usage": value})
                with self.assertRaises(ValueError):
                    scheduler.run_due(self.root, job_id=job_id)
        self.run.assert_not_called()


class CliDailyLimitTest(unittest.TestCase):
    setUp = cli_fixture.AgentCliTest.setUp
    invoke = cli_fixture.AgentCliTest.invoke

    def test_standalone_cli_uses_same_budget_and_check_does_not_consume_it(self):
        with patch.object(cli, "run_agent", side_effect=ValueError("Failed analysis")) as agent:
            for count in range(1, 11):
                self.assertEqual(self.invoke(["--schedule", "schedule_01"]), 1)
                self.assertEqual(scheduler.daily_usage(scheduler.load_state(self.root))["count"], count)
            self.assertEqual(self.invoke(["--schedule", "schedule_01"]), 1)
            self.assertEqual(agent.call_count, 10)
            self.assertEqual(self.invoke(["--schedule", "schedule_01", "--check"]), 0)
            self.assertEqual(agent.call_count, 10)
            self.assertEqual(scheduler.daily_usage(scheduler.load_state(self.root))["count"], 10)


class DailyLimitInterfaceTest(unittest.TestCase):
    setUp = ui_fixture.AgentSettingsInterfaceTest.setUp

    def test_counter_and_disabled_manual_run_in_both_languages_without_api_calls(self):
        job_id = scheduler.save_job(self.root, name="Job", schedules=self.keys, interval_hours=1)
        state = scheduler.load_state(self.root)
        state["daily_usage"] = {"date": scheduler.daily_usage(state)["date"], "count": 10}
        _write_json(self.root / "data/agent_schedule_state.json", state)
        scheduler.run_due(self.root)
        app = AppTest.from_string('import streamlit_app as ui\nui.main()').run(timeout=20)
        self.assertFalse(app.exception, app.exception)
        self.assertIn("Использовано 10 из 10 запусков. Осталось 0", [c.value for c in app.caption])
        self.assertTrue(app.button(key="agent_job_run").disabled)
        self.assertTrue(app.checkbox(key="agent_job_enabled_" + job_id).disabled)
        app.selectbox(key="ui_language").set_value("EN").run(timeout=20)
        self.assertIn("Used 10 of 10 runs. Remaining: 0", [c.value for c in app.caption])
        self.assertTrue(app.button(key="agent_job_run").disabled)
        self.api.assert_not_called()
        self.generate.assert_not_called()
