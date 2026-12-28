import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from docx import Document
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

from scripts import prepare_rag_documents as prepare
from scripts.pdf_to_text import extract_pdf
from src.rag.loader import load_directory
from src.rag.index import VectorIndex


def docx(path, text="1.1. Check deadlines."):
    document = Document()
    document.add_paragraph("1. Requirements")
    document.add_paragraph(text)
    document.save(path)


def pdf(path, texts=("1.1. Check deadlines.",), encrypted=False):
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                     NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
            stream = DecodedStreamObject()
            stream.set_data(("BT /F1 12 Tf 72 700 Td (" + text + ") Tj ET").encode("ascii"))
            page[NameObject("/Contents")] = stream
        else:
            image = DecodedStreamObject()
            image.set_data(b"\xff\xff\xff")
            image.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Image"),
                          NameObject("/ColorSpace"): NameObject("/DeviceRGB")})
            from pypdf.generic import NumberObject
            for key, value in (("/Width", 1), ("/Height", 1), ("/BitsPerComponent", 8)):
                image[NameObject(key)] = NumberObject(value)
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): image})})
            stream = DecodedStreamObject()
            stream.set_data(b"q 100 0 0 100 0 0 cm /Im0 Do Q")
            page[NameObject("/Contents")] = stream
    if encrypted:
        writer.encrypt("synthetic-password")
    with path.open("wb") as handle:
        writer.write(handle)


class UniversalPreparationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def run_prepare(self, **kwargs):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = prepare.main(self.root, **kwargs)
        return status, json.loads(output.getvalue())

    def txt(self):
        return {p.name: p.read_bytes() for p in self.root.glob("*.txt")}

    def test_one_two_and_mixed_set_including_prepared_txt(self):
        docx(self.root / "First.docx")
        self.assertEqual(self.run_prepare()[0], 0)
        self.assertEqual({c.source for c in load_directory(self.root)}, {"First.txt"})
        docx(self.root / "Second.DOCX", "2.1. Assign an owner.")
        self.assertEqual(self.run_prepare()[0], 0)
        self.assertEqual(len(self.txt()), 2)
        pdf(self.root / "Third.PDF")
        (self.root / "Manual.TXT").write_text("3.1. Review the baseline.", encoding="utf-8")
        self.assertEqual(self.run_prepare()[0], 0)
        self.assertEqual({c.source for c in load_directory(self.root)}, {"First.txt", "Second.txt", "Third.txt", "Manual.TXT"})
        before = self.txt()
        self.assertEqual(self.run_prepare()[0], 0)
        self.assertEqual(self.txt(), before)
        embeddings = lambda texts: [[1.0, 0.5] for _ in texts]
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as index_directory:
            stats = VectorIndex(Path(index_directory), embeddings).build(self.root)
        self.assertEqual(stats["documents"], 4)

    def test_names_collide_before_extraction_or_publication(self):
        for first, second in (("Rule.docx", "Rule.pdf"), ("Rule.docx", "rule.pdf"), ("Café.docx", "Cafe\u0301.pdf")):
            with self.subTest(first=first, second=second):
                a, b = self.root / first, self.root / second
                a.write_bytes(b"not parsed"); b.write_bytes(b"not parsed")
                with patch.object(prepare, "Extractor") as extractor:
                    with self.assertRaisesRegex(ValueError, "conflicting"):
                        self.run_prepare()
                    extractor.assert_not_called()
                self.assertEqual(self.txt(), {})
                a.unlink(); b.unlink()
        docx(self.root / "Rule.docx")
        (self.root / "rule.txt").write_text("Preserved manual text", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "conflicting"):
            self.run_prepare()
        self.assertEqual(self.txt(), {"rule.txt": b"Preserved manual text"})

    def test_legacy_alias_migration_uses_content_not_special_names(self):
        docx(self.root / "1. Full regulation title.docx")
        self.run_prepare()
        full = self.root / "1. Full regulation title.txt"
        data = full.read_bytes()
        full.rename(self.root / "Short.txt")
        status, report = self.run_prepare()
        self.assertEqual(status, 0)
        self.assertEqual(self.txt(), {full.name: data})
        self.assertEqual(report["retired_txt"], {"Short.txt": full.name})
        (self.root / "Old approved title.txt").write_text("Previous edition", encoding="utf-8")
        status, _ = self.run_prepare(replacements=[("Old approved title.txt", full.name)])
        self.assertEqual(status, 0)
        self.assertEqual(set(self.txt()), {full.name})

    def test_failed_migration_restores_alias_and_previous_outputs(self):
        docx(self.root / "Full.docx")
        (self.root / "Short.txt").write_text("Previous approved edition", encoding="utf-8")
        before = self.txt()
        unlink = Path.unlink
        def fail_alias(path, *args, **kwargs):
            if path.name == "Short.txt":
                raise OSError("synthetic retirement failure")
            return unlink(path, *args, **kwargs)
        with patch.object(Path, "unlink", fail_alias):
            with self.assertRaises(OSError):
                self.run_prepare(replacements=[("Short.txt", "Full.txt")])
        self.assertEqual(self.txt(), before)
        self.assertFalse((self.root / ".rag_documents.pending").exists())

    def test_exclusion_does_not_read_third_source(self):
        docx(self.root / "Approved.docx")
        unrelated = self.root / "Unreviewed instruction.docx"
        unrelated.write_bytes(b"not a normative source")
        before = unrelated.read_bytes()
        self.assertEqual(self.run_prepare(exclude_sources=[unrelated.name])[0], 0)
        self.assertEqual(set(self.txt()), {"Approved.txt"})
        self.assertEqual(unrelated.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, "excluded_source_not_found"):
            self.run_prepare(exclude_sources=["missing.docx"])

    def test_pdf_text_only_scanned_mixed_encrypted_and_corrupt(self):
        path = self.root / "Regulation.pdf"
        pdf(path)
        text, stats = extract_pdf(path)
        self.assertIn("Check deadlines", text)
        self.assertEqual(stats, {"pages": 1, "pages_without_text": 0})
        (self.root / "Existing.txt").write_text("1.1. Previous checked text.", encoding="utf-8")
        before = self.txt()
        pdf(path, texts=(None,))
        with self.assertRaisesRegex(ValueError, "no_extractable_text"):
            self.run_prepare()
        pdf(path, texts=("Available text", None))
        status, report = self.run_prepare()
        self.assertEqual(status, 2)
        self.assertTrue(report["review_required"])
        self.assertEqual(self.txt(), before)
        pdf(path, encrypted=True)
        with self.assertRaisesRegex(ValueError, "encrypted"):
            self.run_prepare()
        path.write_bytes(b"corrupt PDF")
        with self.assertRaises(Exception):
            self.run_prepare()
        self.assertEqual(self.txt(), before)

    def test_docx_table_numbering_note_and_metadata_are_preserved_or_excluded(self):
        path = self.root / "Document.docx"
        document = Document()
        document.core_properties.author = "PRIVATE AUTHOR"
        document.add_paragraph("1. Requirements")
        document.add_paragraph("Update the schedule", style="List Number")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Planning"
        table.cell(0, 1).text = "7. Create the baseline."
        document.save(path)
        with ZipFile(path) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        body = ET.fromstring(entries["word/document.xml"])
        reference = ET.SubElement(ET.SubElement(body.find(prepare.W + "body")[0], prepare.W + "r"), prepare.W + "footnoteReference")
        reference.set(prepare.W + "id", "1")
        entries["word/document.xml"] = ET.tostring(body)
        entries["word/footnotes.xml"] = ('<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:footnote w:id="1"><w:p><w:r><w:t>Supporting note.</w:t></w:r></w:p></w:footnote></w:footnotes>').encode()
        with ZipFile(path, "w") as archive:
            for name, value in entries.items(): archive.writestr(name, value)
        self.assertEqual(self.run_prepare()[0], 0)
        text = (self.root / "Document.txt").read_text(encoding="utf-8")
        self.assertIn("1. Update the schedule", text)
        self.assertIn("Planning | 7. Create the baseline.", text)
        self.assertIn("[Сноска 1] Supporting note.", text)
        self.assertNotIn("PRIVATE AUTHOR", text)

    def test_interrupted_set_restores_created_and_retired_files_and_rejects_traversal(self):
        (self.root / ".Old.txt.previous").write_bytes(b"checked old text")
        (self.root / "New.txt").write_text("partially published", encoding="utf-8")
        marker = self.root / ".rag_documents.pending"
        marker.write_text(json.dumps({"Old.txt": True, "New.txt": False}))
        prepare.recover_documents(self.root)
        self.assertEqual(self.txt(), {"Old.txt": b"checked old text"})
        marker.write_text(json.dumps({"../outside.txt": False}))
        with self.assertRaises(ValueError):
            prepare.recover_documents(self.root)

    def test_empty_invalid_or_suspicious_manual_txt_blocks_publication(self):
        docx(self.root / "New.docx")
        manual = self.root / "Manual.txt"
        manual.write_text("", encoding="utf-8")
        with self.assertRaises(ValueError): self.run_prepare()
        manual.write_bytes(b"\xff\xfe\xff")
        with self.assertRaises(UnicodeError): self.run_prepare()
        manual.write_text("1.1. Атомэнергосбыт.", encoding="utf-8")
        before = self.txt()
        status, report = self.run_prepare()
        self.assertEqual(status, 2)
        self.assertNotIn("Атомэнергосбыт", json.dumps(report, ensure_ascii=False))
        self.assertEqual(self.txt(), before)

    def test_prepared_txt_only_and_no_supported_inputs(self):
        with self.assertRaisesRegex(ValueError, "no_supported_documents"): self.run_prepare()
        (self.root / "Reviewed.txt").write_text("1.1. Keep this rule.", encoding="utf-8")
        before = self.txt()
        self.assertEqual(self.run_prepare()[0], 0)
        self.assertEqual(self.txt(), before)

    def test_reserved_names_and_ambiguous_aliases_do_not_change_files(self):
        from src.rag.loader import document_name_key
        for name in ("CON.txt", "NUL.docx", "../Rule.txt", "Rule?.txt", "Rule.txt "):
            with self.assertRaises(ValueError):
                document_name_key(name)
        docx(self.root / "First.docx")
        docx(self.root / "Second.docx")
        # Two distinct sources may legitimately contain equal text, but an old
        # alias cannot be assigned arbitrarily to either of them.
        self.run_prepare()
        (self.root / "Alias.txt").write_bytes((self.root / "First.txt").read_bytes())
        before = self.txt()
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.run_prepare()
        self.assertEqual(self.txt(), before)


if __name__ == "__main__":
    unittest.main()
