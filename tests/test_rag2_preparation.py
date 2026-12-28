import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import prepare_rag_documents as prepare
from src.rag.loader import documents_lock, load_directory

DOCUMENTS = ("Alpha.txt", "Beta.txt")


class PreparationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in DOCUMENTS:
            (self.root / name).write_text('1. Old section\n\n1.1. Old checked rule.', encoding='utf-8')
        self.old = {name: (self.root / name).read_bytes() for name in DOCUMENTS}

    def test_suspicious_content_returns_nonzero_and_preserves_pair_without_disclosure(self):
        out = io.StringIO()
        (self.root / 'Rule.docx').write_bytes(b'synthetic')
        extractor = SimpleNamespace(extract=lambda: '1. Rule\n\n1.1. Атомэнергосбыт.', stats={})
        with patch.object(prepare, 'ZipFile'), patch.object(prepare, 'Extractor', return_value=extractor), contextlib.redirect_stdout(out):
            code = prepare.main(self.root)
        self.assertNotEqual(code, 0)
        self.assertNotIn('Атомэнергосбыт', out.getvalue())
        self.assertFalse(json.loads(out.getvalue())['updated'])
        self.assertEqual(self.old, {name: (self.root / name).read_bytes() for name in DOCUMENTS})

    def test_second_replace_failure_restores_both_outputs(self):
        real_replace = os.replace
        def fail_second(source, target):
            if Path(source).name == '.Beta.txt.pending':
                raise OSError('synthetic publication error')
            return real_replace(source, target)
        with patch.object(prepare.os, 'replace', side_effect=fail_second):
            with self.assertRaises(OSError):
                prepare.publish_documents(self.root, [(name, 'new', {}) for name in DOCUMENTS])
        self.assertEqual(self.old, {name: (self.root / name).read_bytes() for name in DOCUMENTS})
        self.assertFalse((self.root / '.rag_documents.pending').exists())

    def test_interrupted_pair_is_not_indexed_and_can_be_recovered(self):
        for name in DOCUMENTS:
            (self.root / ('.' + name + '.previous')).write_bytes(self.old[name])
        (self.root / DOCUMENTS[0]).write_text('incomplete new value')
        (self.root / '.rag_documents.pending').write_text(json.dumps({name: True for name in DOCUMENTS}))
        with self.assertRaisesRegex(ValueError, 'не завершена'):
            load_directory(self.root)
        with documents_lock(self.root):
            prepare.recover_documents(self.root)
        self.assertEqual(self.old, {name: (self.root / name).read_bytes() for name in DOCUMENTS})

    def test_successful_pair_replacement_is_reproducible(self):
        prepared = [(name, '1. New section\n\n1.1. Checked rule.\n', {}) for name in DOCUMENTS]
        prepare.publish_documents(self.root, prepared)
        first = {name: (self.root / name).read_bytes() for name in DOCUMENTS}
        prepare.publish_documents(self.root, prepared)
        self.assertEqual(first, {name: (self.root / name).read_bytes() for name in DOCUMENTS})
        self.assertEqual(len(load_directory(self.root)), 2)
        self.assertFalse(list(self.root.glob('*.tmp')))
