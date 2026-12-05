import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import date
from pathlib import Path
from unittest.mock import patch

from src.agent import cli
from src.agent.preparation import prepare_schedule_data
from report_helpers import schedules, report
from test_agent_runner import response
import test_planr_adapter
import test_project_server
from test_project_server import uid


class AgentCliTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        # Reuse synthetic fixture builders, never local corporate exports.
        self.planr = test_planr_adapter.PlanrAdapterTest()
        self.planr.setUp()
        self.addCleanup(self.planr.doCleanups)
        self.server = test_project_server.ProjectServerTest()
        self.server.setUp()
        self.addCleanup(self.server.doCleanups)
        import shutil
        destination = self.root / "data/fixtures"
        destination.mkdir(parents=True)
        shutil.copytree(self.planr.root, destination / "planr")
        shutil.copytree(self.server.fixtures, destination / "project_server")
        self.fixtures = destination / "planr"
        self.keys = ["schedule_01", "project_server:" + uid("project")]
        self.day = date(2026, 12, 5)
        self.file_patch = patch.object(cli, "__file__", str(self.root / "src/agent/cli.py"))
        self.file_patch.start()
        self.addCleanup(self.file_patch.stop)
        self.env = patch.object(cli, "load_dotenv")
        self.load_env = self.env.start()
        self.addCleanup(self.env.stop)

    def invoke(self, args):
        self.stdout, self.stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(self.stdout), redirect_stderr(self.stderr):
            return cli.main(args)

    def test_check_one_server_and_mixed_without_llm_rag_or_run_file(self):
        for keys in ([self.keys[0]], [self.keys[1]], self.keys):
            with self.subTest(keys=keys), patch("openai.OpenAI") as api, patch(
                "src.agent.tools.search_regulations") as rag, patch.object(cli, "run_agent") as agent:
                self.assertEqual(self.invoke(["--schedule", *keys, "--date", str(self.day), "--check"]), 0)
                api.assert_not_called()
                rag.assert_not_called()
                agent.assert_not_called()
                self.assertIn("check_ok", self.stdout.getvalue())
                self.assertFalse((self.root / "data/analysis_runs").exists())
        loaded, findings = prepare_schedule_data(self.fixtures, self.keys, self.day)
        self.assertEqual([s.version_id for s in loaded], ["v1", uid("project")])
        self.assertEqual([len(s.items) for s in loaded], [3, 3])
        self.assertEqual(set(findings), {"v1", uid("project")})
        self.load_env.assert_called_with(self.root / ".env")

    def test_real_loop_with_mock_openai_saves_one_joint_json(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic-secret"}), patch("openai.OpenAI") as api, patch(
            "src.agent.tools.search_regulations") as rag:
            create = api.return_value.__enter__.return_value.responses.create
            create.return_value = response(text=json.dumps(report(["v1", uid("project")])))
            self.assertEqual(self.invoke(["--schedule", *self.keys, "--date", str(self.day),
                                          "--request", "Check execution"]), 0)
            create.assert_called_once()
            rag.assert_not_called()
            context = json.loads(create.call_args.kwargs["input"][0]["content"])
            self.assertEqual(context["as_of_date"], str(self.day))
            self.assertEqual(len(context["schedules"]), 2)
        files = list((self.root / "data/analysis_runs").glob("*.json"))
        self.assertEqual(len(files), 1)
        saved = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["analysis_request"], "Check execution")
        self.assertEqual(saved["metrics"]["llm_calls"], 1)
        self.assertIn(saved["run_id"], self.stdout.getvalue())
        self.assertIn(str(files[0]).lower(), self.stdout.getvalue().lower())
        self.assertNotIn("synthetic-secret", self.stdout.getvalue())

    def test_failed_and_incomplete_runs_exit_nonzero_and_remain_saved(self):
        for status in ("failed", "incomplete"):
            with self.subTest(status=status), patch.dict(os.environ, {"OPENAI_API_KEY": "synthetic"}), patch(
                "openai.OpenAI") as api:
                api.return_value.__enter__.return_value.responses.create.return_value = response(status=status)
                self.assertEqual(self.invoke(["--schedule", "schedule_01"]), 1)
                self.assertIn(status, self.stdout.getvalue())
        self.assertEqual(len(list((self.root / "data/analysis_runs").glob("*.json"))), 2)

    def test_invalid_identifiers_missing_data_and_dates_never_start_agent(self):
        with patch.object(cli, "run_agent") as agent:
            for key in ("unknown", "../schedule_01", "project_server:bad", "schedule_03"):
                self.assertEqual(self.invoke(["--schedule", key]), 2)
            for value in ("2026-02-30", "20261205", "2026-W49-6", "bad"):
                with self.assertRaises(SystemExit) as error:
                    self.invoke(["--schedule", "schedule_01", "--date", value])
                self.assertEqual(error.exception.code, 2)
            with self.assertRaises(SystemExit):
                self.invoke([])
            agent.assert_not_called()

    def test_default_local_date_and_safe_error_on_save_failure(self):
        with patch.object(cli, "prepare_schedule_data", return_value=(schedules(1), {"v1": []})) as prepare, patch.object(
            cli, "run_agent", side_effect=OSError("synthetic-secret")):
            self.assertEqual(self.invoke(["--schedule", "schedule_01"]), 1)
            self.assertEqual(prepare.call_args.args[2], date.today())
            self.assertNotIn("synthetic-secret", self.stderr.getvalue())

    def test_structure_validation_and_duplicate_selection(self):
        for keys in ([], ["schedule_01", "schedule_01"]):
            with self.assertRaises(ValueError):
                prepare_schedule_data(self.fixtures, keys, self.day)
        bad = schedules(1)[0]
        bad.items[0].parent_id = "missing"
        with patch("src.agent.preparation.load_project_schedule", return_value=bad), self.assertRaises(ValueError):
            prepare_schedule_data(self.fixtures, ["schedule_01"], self.day)

    def test_python_module_entrypoint_needs_no_streamlit(self):
        # Import hook rejects even indirect Streamlit imports; --help needs no data/API.
        code = """import sys, runpy
class NoStreamlit:
    def find_spec(self, fullname, *args):
        if fullname.split('.')[0] == 'streamlit': raise AssertionError('Streamlit imported')
sys.meta_path.insert(0, NoStreamlit())
sys.argv = ['src.agent.cli', '--help']
runpy.run_module('src.agent.cli', run_name='__main__')
"""
        completed = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn(b"--schedule", completed.stdout)
        code = code[:code.index("sys.argv =")] + (
            "from src.agent import cli\n"
            f"cli.__file__ = {str(self.root / 'src/agent/cli.py')!r}\n"
            "raise SystemExit(cli.main(['--schedule', 'schedule_01', '--check']))\n"
        )
        completed = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn(b"check_ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()
