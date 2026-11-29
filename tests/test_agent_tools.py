import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agent.tools import TOOLS, execute_tool
from src.rag.index import VectorIndex


class AgentToolsTest(unittest.TestCase):
    def test_schema_and_existing_search_return_sources_without_indexing(self):
        fragments = [{"text": f"Rule {n}", "source": f"Source {n}.docx"} for n in range(4)]
        with patch("src.agent.tools.VectorIndex") as index, patch(
            "src.agent.tools.search", return_value=fragments
        ) as retrieve:
            result = execute_tool("search_regulations", json.dumps({"query": "Сроки проекта"}))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(result["fragments"]), 3)
        self.assertEqual(result["fragments"][0]["source"], "Source 0.docx")
        retrieve.assert_called_once_with(index.return_value, "Сроки проекта", top_k=3)
        index.return_value.build.assert_not_called()
        self.assertEqual(len(TOOLS), 1)
        self.assertEqual(TOOLS[0]["name"], "search_regulations")
        self.assertTrue(TOOLS[0]["strict"])
        self.assertFalse(TOOLS[0]["parameters"]["additionalProperties"])

    def test_unknown_tool_or_invalid_arguments_never_execute_search(self):
        values = [
            None, "invalid-json", "[]", "{}", '{"query": null}', '{"query": 1}',
            '{"query": " "}', '{"query":"valid","extra":true}',
            json.dumps({"query": "x" * 2001}),
        ]
        with patch("src.agent.tools.search_regulations") as execute:
            self.assertEqual(execute_tool("arbitrary_code", "{}")["error"]["type"], "unknown_tool")
            for arguments in values:
                with self.subTest(arguments=arguments):
                    result = execute_tool("search_regulations", arguments)
                    self.assertEqual(result["error"]["type"], "invalid_arguments")
            execute.assert_not_called()

    def test_absent_empty_and_unavailable_index_are_safe_tool_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            index = VectorIndex(Path(directory) / "missing")
            with patch("src.agent.tools.VectorIndex", return_value=index), patch(
                "openai.OpenAI"
            ) as client:
                result = execute_tool("search_regulations", '{"query":"Сроки"}')
                self.assertEqual(result["error"]["type"], "regulations_unavailable")
                client.assert_not_called()
                self.assertFalse(index.directory.exists())
        for outcome in ([], ValueError("PRIVATE-DATA"), RuntimeError("PRIVATE-KEY")):
            with patch("src.agent.tools.search") as retrieve:
                if isinstance(outcome, Exception):
                    retrieve.side_effect = outcome
                else:
                    retrieve.return_value = outcome
                result = execute_tool("search_regulations", '{"query":"Сроки"}')
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["fragments"], [])
                self.assertNotIn("PRIVATE-", json.dumps(result))
