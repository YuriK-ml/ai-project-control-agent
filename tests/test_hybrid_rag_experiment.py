"""Synthetic checks for the isolated experiment; no index or API access."""
import tempfile
from pathlib import Path
import unittest

from scripts.experiment_hybrid_rag import BM25, fingerprint, fuse, signature, tokenize


class HybridExperimentTest(unittest.TestCase):
    def test_russian_inflections_and_yo(self):
        self.assertEqual(tokenize("сроков проектов графиков"), tokenize("срок проекта график"))
        self.assertEqual(tokenize("ОТЧЁТЫ"), tokenize("отчеты"))
        self.assertEqual(tokenize("пункт 4.2.1.3.2"), ["пункт", "4.2.1.3.2"])

    def test_bm25_relevance_without_zero_score_fillers(self):
        index = BM25([{"id": "1", "text": "Корректирующие мероприятия при отклонении сроков"},
                      {"id": "2", "text": "Архив учетных записей"}])
        self.assertEqual([r["id"] for r in index.rank("корректирующих мероприятий")], ["1"])
        self.assertEqual(index.rank("несуществующий"), [])

    def test_rrf_deduplication_by_real_id_and_exact_score(self):
        semantic = [{"id": "a"}, {"id": "b"}]
        lexical = [{"id": "b"}, {"id": "c"}]
        result = fuse(semantic, lexical)
        self.assertEqual(result[0]["id"], "b")
        self.assertAlmostEqual(result[0]["rrf_score"], 1 / 62 + 1 / 61)
        self.assertEqual(result[0]["found_by"], {"embeddings": 2, "bm25": 1})
        self.assertEqual(len(result), 3)
        self.assertAlmostEqual(fuse([{"id": "a"}, {"id": "a"}], [])[0]["rrf_score"], 1 / 61)

    def test_twenty_candidates_per_method_without_quotas(self):
        a = [{"id": f"a{i}"} for i in range(25)]
        b = [{"id": f"b{i}"} for i in range(25)]
        result = fuse(a, b)
        self.assertEqual(len(result), 40)
        self.assertNotIn("a20", {r["id"] for r in result})
        shared = [{"id": f"a{i}"} for i in reversed(range(20))]
        self.assertEqual(len(fuse(a, shared)), 20)

    def test_same_clause_different_scopes_or_parts_are_distinct(self):
        row = {"source": "Procedure.txt", "chunk": 1, "part": 1, "text": "Provision"}
        self.assertNotEqual(signature(row), signature({**row, "chunk": 2}))
        self.assertNotEqual(signature(row), signature({**row, "part": 2}))

    def test_hashes_detect_content_change(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test"
            path.write_text("original")
            original = fingerprint(Path(temp))
            self.assertEqual(original, fingerprint(Path(temp)))
            path.write_text("modified")
            self.assertNotEqual(original, fingerprint(Path(temp)))


if __name__ == "__main__":
    unittest.main()
