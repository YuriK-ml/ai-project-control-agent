import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.rag.index import VectorIndex
from src.rag.loader import load_directory, load_document, split_text, CHUNK_SCHEMA, MAX_CHUNK
from src.rag.search import search


def fake_embeddings(texts):
    return [[1.0, float('deadline' in text.lower()), 0.5] for text in texts]


class RagTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='rag2-test-'))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.documents = self.root / 'documents'
        self.documents.mkdir()
        (self.documents / 'Кодекс.txt').write_text('1. Requirements\n\n1.1. Check deadline.\n\n1.2. Update progress.', encoding='utf-8')
        (self.documents / 'Порядок.txt').write_text('5. Project stages\n\nPlanning | 7. Create the baseline. ; It must match the approved schedule. ; 8. Assign an owner.\n\n[Сноска 1] Supporting rule.', encoding='utf-8')
        self.embed = Mock(side_effect=fake_embeddings)
        self.index = VectorIndex(self.root / 'index', self.embed)

    def test_all_txt_and_structural_metadata(self):
        (self.documents / 'ignored.docx').write_bytes(b'not a document')
        (self.documents / 'Additional.txt').write_text('Additional checked requirement', encoding='utf-8')
        chunks = load_directory(self.documents)
        self.assertEqual(len(chunks), 6)
        self.assertEqual({c.source for c in chunks}, {'Кодекс.txt', 'Порядок.txt', 'Additional.txt'})
        baseline = next(c for c in chunks if c.clause == '7')
        self.assertEqual((baseline.section_number, baseline.section_title, baseline.scope), ('5', 'Project stages', 'Planning'))
        self.assertIn('must match', baseline.text)
        self.assertNotIn('Assign an owner', baseline.text)
        self.assertTrue(any(c.kind == 'note' and 'Supporting rule.' in c.text for c in chunks))
        with self.assertRaises(ValueError):
            load_document(self.documents / 'ignored.docx')

    def test_long_clause_parts_keep_context_no_loss(self):
        text = '1.1. ' + 'Keep the full normative provision. ' * 200
        (self.documents / 'Кодекс.txt').write_text('1. Requirements\n\n' + text, encoding='utf-8')
        chunks = load_document(self.documents / 'Кодекс.txt')
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(c.clause == '1.1' and len(c.text) <= MAX_CHUNK for c in chunks))
        self.assertEqual([c.part for c in chunks], list(range(1, len(chunks) + 1)))
        body = ' '.join(c.text.split('\n\n', 1)[1] for c in chunks)
        self.assertEqual(' '.join(body.split()), ' '.join(text.split()))
        raw = 'words. ' * 1000
        self.assertEqual(''.join(split_text(raw)), raw)
        with self.assertRaises(ValueError):
            split_text('x', 10, 5)

    def test_unrelated_sections_are_not_mixed(self):
        (self.documents / 'Кодекс.txt').write_text('1. Schedule\n\n1.1. Check dates.\n\n2. Resources\n\n2.1. Check staffing.', encoding='utf-8')
        chunks = load_document(self.documents / 'Кодекс.txt')
        self.assertEqual([c.section_number for c in chunks], ['1', '2'])
        self.assertNotIn('staffing', chunks[0].text)
        self.assertNotIn('Check dates', chunks[1].text)

    def test_build_reload_and_reproducible_metadata(self):
        stats = self.index.build(self.documents)
        self.assertEqual(stats, {'available': True, 'chunks': 5, 'documents': 2})
        old = self.index._active_name()
        self.embed.reset_mock()
        self.assertEqual(VectorIndex(self.root / 'index', self.embed).stats(), stats)
        self.embed.assert_not_called()
        before = self.index.collection().get(include=['documents', 'metadatas'])
        self.assertEqual(self.index.build(self.documents), stats)
        after = self.index.collection().get(include=['documents', 'metadatas'])
        self.assertEqual(before, after)
        self.assertNotEqual(self.index._active_name(), old)
        self.assertEqual(self.index.collection().metadata['chunk_schema'], CHUNK_SCHEMA)
        self.assertEqual(len(self.index._client().list_collections()), 2)
        self.assertEqual(self.index.build(self.documents), stats)
        self.assertEqual(len(self.index._client().list_collections()), 2)

    def test_vector_search_and_exact_clause_metadata(self):
        self.index.build(self.documents)
        self.embed.reset_mock()
        results = search(self.index, 'требование, пункт 7', top_k=3)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['clause'], '7')
        self.assertEqual(results[0]['source'], 'Порядок.txt')
        self.assertIn('baseline', results[0]['text'])
        self.embed.assert_called_once_with(['требование, пункт 7'])

    def test_failed_rebuild_preserves_old_manifest(self):
        self.index.build(self.documents)
        old = (self.index.directory / 'active.json').read_bytes()
        self.embed.side_effect = RuntimeError('offline')
        with self.assertRaises(RuntimeError):
            self.index.build(self.documents)
        self.assertEqual((self.index.directory / 'active.json').read_bytes(), old)
        self.assertEqual(len(self.index._client().list_collections()), 1)
        self.assertFalse((self.index.directory / 'build.lock').exists())

    def test_missing_empty_and_incompatible_index(self):
        self.assertFalse(self.index.stats()['available'])
        with self.assertRaisesRegex(ValueError, 'отсутствует'):
            search(self.index, 'x')
        self.index.build(self.documents)
        collection = self.index.collection()
        metadata = {**collection.metadata, 'chunk_schema': 'old'}
        metadata.pop('hnsw:space', None)
        collection.modify(metadata=metadata)
        with self.assertRaisesRegex(ValueError, 'несовместим'):
            search(self.index, 'x')
        self.assertFalse(self.index.stats()['available'])
        collection.modify(metadata={**metadata, 'chunk_schema': CHUNK_SCHEMA})
        collection.delete(ids=collection.get()['ids'])
        with self.assertRaisesRegex(ValueError, 'пуст'):
            search(self.index, 'x')
        with self.assertRaises(ValueError):
            search(self.index, ' ')

    def test_empty_set_or_empty_txt_fails_before_embeddings(self):
        (self.documents / 'Порядок.txt').unlink()
        (self.documents / 'Кодекс.txt').unlink()
        with self.assertRaises(ValueError):
            self.index.build(self.documents)
        self.embed.assert_not_called()
        (self.documents / 'Порядок.txt').write_text('', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.index.build(self.documents)

    def test_agent_tool_preserves_verified_sources_and_metadata(self):
        self.index.build(self.documents)
        with patch('src.agent.tools.VectorIndex', return_value=self.index):
            from src.agent.tools import search_regulations
            result = search_regulations('пункт 7')
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['fragments'][0]['clause'], '7')
        self.assertEqual(result['fragments'][0]['source'], 'Порядок.txt')
        from src.intelligence.assistant import retrieve_regulations
        (self.root / 'data').mkdir()
        (self.root / 'data/chroma_db').mkdir()
        (self.root / 'data/chroma_db/active.json').write_text('{}')
        with patch('src.rag.index.VectorIndex', return_value=self.index):
            found = retrieve_regulations(self.root, 'пункт 7')
        self.assertEqual(found[0]['clause'], '7')
