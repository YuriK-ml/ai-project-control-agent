import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from src.agent import cli, scheduler
from src.agent.settings import load_settings, settings_lock, _write_json
from report_helpers import schedules


class SchedulerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = datetime(2026, 12, 6, 10, tzinfo=timezone.utc)
        self.clock = patch.object(scheduler, "_now", side_effect=lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.prepare = patch.object(scheduler, "prepare_schedule_data", return_value=(schedules(1), {"v1": []}))
        self.load = self.prepare.start()
        self.addCleanup(self.prepare.stop)
        self.api = patch.object(scheduler, "run_agent", side_effect=self.agent)
        self.run = self.api.start()
        self.addCleanup(self.api.stop)

    def job(self, hours=1, enabled=True, name="Job", request="  Exact\nrequest  ", job_id=None):
        return scheduler.save_job(self.root, name=name, schedules=["schedule_01"], interval_hours=hours,
                                  analysis_request=request, enabled=enabled, job_id=job_id)

    def agent(self, *args, **kwargs):
        run_id = str(uuid4())
        path = kwargs["trace_directory"] / (run_id + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"status": "completed", "run_id": run_id}), encoding="utf-8")
        return {"status": "completed", "run_id": run_id}

    def test_multiple_intervals_only_due_and_no_duplicate_after_reload(self):
        ids = [self.job(h, name=str(h)) for h in (1, 3, 12, 24)]
        self.assertEqual(scheduler.run_due(self.root), [])
        self.run.assert_not_called()
        self.now += timedelta(hours=1)
        results = scheduler.run_due(self.root)
        self.assertEqual([r["job_id"] for r in results], ids[:1])
        self.assertEqual(self.run.call_args.kwargs["analysis_request"], "  Exact\nrequest  ")
        before = scheduler.load_state(self.root)
        self.assertEqual(scheduler.run_due(Path(str(self.root))), [])
        self.assertEqual(scheduler.load_state(self.root), before)
        self.now += timedelta(hours=2)
        self.assertEqual([r["job_id"] for r in scheduler.run_due(self.root)], ids[:2])

    def test_disabled_default_and_pause_reenable_interval_changes(self):
        job_id = scheduler.save_job(self.root, name="Paused", schedules=["schedule_01"], interval_hours=1)
        self.now += timedelta(days=2)
        self.assertEqual(scheduler.run_due(self.root), [])
        self.job(3, True, job_id=job_id)
        self.assertEqual(scheduler.load_state(self.root)["jobs"][job_id]["next_run_at"], (self.now + timedelta(hours=3)).isoformat())
        self.now += timedelta(hours=1)
        self.job(12, True, job_id=job_id)
        self.assertEqual(scheduler.load_state(self.root)["jobs"][job_id]["next_run_at"], (self.now + timedelta(hours=12)).isoformat())
        self.job(12, False, job_id=job_id)
        self.assertIsNone(scheduler.load_state(self.root)["jobs"][job_id]["next_run_at"])
        self.run.assert_not_called()

    def test_sequential_jobs_reservation_and_process_lock(self):
        ids = [self.job(name=str(n)) for n in (1, 2)]
        self.now += timedelta(hours=1)
        events = []
        def execute(*args, **kwargs):
            state = scheduler.load_state(self.root)
            self.assertEqual(sum(e["status"] == "running" for e in state["jobs"].values()), 1)
            events.append("start")
            with self.assertRaises(RuntimeError):
                scheduler.run_due(self.root)
            result = self.agent(*args, **kwargs)
            events.append("finish")
            return result
        self.run.side_effect = execute
        self.assertEqual([r["job_id"] for r in scheduler.run_due(self.root)], ids)
        self.assertEqual(events, ["start", "finish", "start", "finish"])
        code = "from pathlib import Path; from src.agent.scheduler import run_due; run_due(Path(" + repr(str(self.root)) + "))"
        with settings_lock(self.root):
            process = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn(b"RuntimeError", process.stderr)

    def test_failure_does_not_stop_other_job_or_retry_immediately(self):
        ids = [self.job(name=str(n)) for n in (1, 2)]
        self.now += timedelta(hours=1)
        def execute(*args, **kwargs):
            if self.run.call_count == 1:
                raise ValueError("PRIVATE-ERROR")
            return self.agent(*args, **kwargs)
        self.run.side_effect = execute
        results = scheduler.run_due(self.root)
        self.assertEqual([r["status"] for r in results], ["failed", "completed"])
        state = scheduler.load_state(self.root)
        self.assertEqual(state["jobs"][ids[0]]["error_type"], "ValueError")
        self.assertNotIn("PRIVATE-ERROR", json.dumps(state))
        self.assertEqual(scheduler.run_due(self.root), [])

    def test_interrupted_reservation_is_not_immediately_replayed(self):
        job_id = self.job()
        state = scheduler.load_state(self.root)
        state["jobs"][job_id].update(status="running", last_started_at=self.now.isoformat())
        _write_json(self.root / "data/agent_schedule_state.json", state)
        self.now += timedelta(days=1)
        self.assertEqual(scheduler.run_due(self.root), [])
        self.assertEqual(scheduler.load_state(self.root)["jobs"][job_id]["status"], "interrupted")
        self.run.assert_not_called()

    def test_missing_and_legacy_configuration_never_run_or_rewrite(self):
        self.assertEqual(scheduler.run_due(self.root), [])
        path = self.root / "data/agent_settings.json"
        legacy = {"schedules": ["schedule_01"], "interval_hours": 12, "analysis_request": "Old task"}
        path.write_text(json.dumps(legacy), encoding="utf-8")
        original = path.read_bytes()
        self.assertEqual(scheduler.run_due(self.root), [])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(load_settings(path)["legacy"], legacy)
        self.run.assert_not_called()

    def test_validation_delete_and_corrupt_state_fail_closed(self):
        job_id = self.job()
        path = self.root / "data/agent_settings.json"
        original = path.read_bytes()
        for values in ({"interval_hours": 2}, {"analysis_request": "x" * 2001}, {"name": ""}):
            config = dict(name="Test", schedules=["schedule_01"], interval_hours=1)
            config.update(values)
            with self.assertRaises(ValueError):
                scheduler.save_job(self.root, **config)
            self.assertEqual(path.read_bytes(), original)
        scheduler.delete_job(self.root, job_id)
        self.assertEqual(load_settings(path), {"jobs": []})
        self.assertEqual(scheduler.load_state(self.root), {"jobs": {}})
        self.job()
        (self.root / "data/agent_schedule_state.json").write_text("bad", encoding="utf-8")
        with self.assertRaises(ValueError):
            scheduler.run_due(self.root)
        self.run.assert_not_called()

    def test_reservation_write_failure_prevents_api_and_final_write_failure_defers_replay(self):
        job_id = self.job()
        self.now += timedelta(hours=1)
        def reserve_failure(path, value):
            if value["jobs"][job_id]["status"] == "running":
                raise OSError("Cannot reserve")
            _write_json(path, value)
        with patch.object(scheduler, "_write_json", side_effect=reserve_failure), self.assertRaises(OSError):
            scheduler.run_due(self.root)
        self.run.assert_not_called()
        def finish_failure(path, value):
            if value["jobs"][job_id]["status"] == "completed":
                raise OSError("Cannot finish")
            _write_json(path, value)
        with patch.object(scheduler, "_write_json", side_effect=finish_failure), self.assertRaises(OSError):
            scheduler.run_due(self.root)
        self.run.assert_called_once()
        self.assertEqual(scheduler.load_state(self.root)["jobs"][job_id]["status"], "running")
        self.assertEqual(scheduler.run_due(self.root), [])
        self.run.assert_called_once()

    def test_cli_run_due_uses_configuration_only_and_exit_status(self):
        self.job()
        self.now += timedelta(hours=1)
        with patch.object(cli, "__file__", str(self.root / "src/agent/cli.py")), patch.object(cli, "load_dotenv"), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["--run-due"]), 0)
            self.run.assert_called_once()
            for args in (["--run-due", "--check"], ["--run-due", "--date", "2026-12-05"], ["--run-due", "--schedule", "schedule_01"]):
                with self.assertRaises(SystemExit):
                    cli.main(args)
            self.now += timedelta(hours=1)
            self.run.side_effect = ValueError("No analysis")
            self.assertEqual(cli.main(["--run-due"]), 1)


if __name__ == "__main__":
    unittest.main()
