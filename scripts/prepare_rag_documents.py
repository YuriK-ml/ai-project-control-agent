"""Prepare local UTF-8 review copies from DOCX and text PDFs; never index, upload or stage them.

Run from any directory: python scripts/prepare_rag_documents.py
Only document bodies and referenced notes are read as content. Word properties,
comments, headers, footers, deleted revisions and image/textbox payloads are not
copied. Inserted revision text is treated as current text, without author data.
Approved anonymization is applied after extraction/coverage checks. Detection of
other names/organizations remains heuristic, not a publication clearance.
"""

import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
AUDIT_PATTERNS = {
    "specified_organization": re.compile(r"росатом|rosatom|гринатом|атомэнерг[а-яё]*", re.I),
    "organization_name": re.compile(
        r"\b(?:ПАО|ОАО|ЗАО|АО|ООО|ФГУП|ФГБУ|ГК|Госкорпораци[а-яё]*|Концерн)"
        r"\s*[«\"“][^»\"”\n]{2,120}[»\"”]", re.I),
    "person_initials": re.compile(
        r"\b[А-ЯЁ][а-яё-]{2,}\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.|"
        r"\b[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]{2,}"),
    "person_full_name": re.compile(
        r"\b[А-ЯЁ][а-яё-]{2,}\s+[А-ЯЁ][а-яё-]{2,}\s+"
        r"[А-ЯЁ][а-яё-]*(?:ович|евич|овна|евна|ична|ич)\b"),
    "contact_or_identifier": re.compile(
        r"https?://[^\s<>]+|\b[\w.+-]+@[\w.-]+\.[A-Za-zА-Яа-я]{2,}|"
        r"\b(?:ИНН|ОГРН|КПП)\s*[:№]?\s*\d{9,15}\b", re.I),
}


def neutral_placeholder(category, text):
    if category == "person_initials":
        return bool(re.fullmatch(r"Фамилия\s+И\.\s*О\.", text, re.I))
    if category == "organization_name":
        name = re.search(r'[«"“]([^»"”]+)[»"”]', text)
        return bool(name and name.group(1).casefold() in {
            "корпорация", "корпорация и ее организаций", "корпорация и её организаций",
            "организация", "ит-организация", "профильная организация", "наименование организации"})
    return False


def anonymize(text):
    """Approved, reproducible substitutions; never remove a normative paragraph."""
    changes = Counter()

    def replace(pattern, replacement, category):
        nonlocal text
        text, count = re.subn(pattern, replacement, text, flags=re.I)
        changes[category] += count

    # Remove the address, keeping the information-system and folder description.
    internal_url = r'https?://[^\s<>"»]*?(?:\.local|\.internal)(?:[/:][^\s<>"»]*)?'
    replace(r"\bпо адресу\s+" + internal_url, ",", "internal_addresses_removed")
    replace(internal_url, "[внутренний адрес удалён]", "internal_addresses_removed")

    # Preserve the organizational role/grammatical case in the actual passages.
    replace(r'\bАО\s*[«"“]Гринатом[»"”]', "уполномоченной ИТ-организации", "organization_names_replaced")
    replace(r'\bАО\s*[«"“]Атомэнергопром[»"”]', "профильной организации", "organization_names_replaced")
    forms = {
        "росатом": ("Корпорация", "Корпорации", "Корпорации", "Корпорацией", "Корпорации"),
        "гринатом": ("ИТ-организация", "ИТ-организации", "ИТ-организации", "ИТ-организацией", "ИТ-организации"),
        "атомэнергопром": ("отраслевая организация", "отраслевой организации", "отраслевой организации", "отраслевой организацией", "отраслевой организации"),
    }
    for name, replacements in forms.items():
        endings = {"": 0, "а": 1, "у": 2, "ом": 3, "е": 4}
        replace(r"\b" + name + r"(а|у|ом|е)?\b",
                lambda m, values=replacements: values[endings[(m.group(1) or "").casefold()]],
                "organization_names_replaced")
    replace(r"\bRosatom\b", "Corporation", "organization_names_replaced")

    # Other explicitly named legal entities retain their legal form, not identity.
    def organization(match):
        if neutral_placeholder("organization_name", match.group()):
            return match.group()
        changes["other_organization_names_replaced"] += 1
        prefix = re.split(r'[«"“]', match.group(), maxsplit=1)[0].strip()
        return prefix + " «Организация»"
    text = AUDIT_PATTERNS["organization_name"].sub(organization, text)

    for category in ("person_initials", "person_full_name"):
        def person(match, category=category):
            if neutral_placeholder(category, match.group()):
                return match.group()
            changes["personal_names_removed"] += 1
            return ""
        text = AUDIT_PATTERNS[category].sub(person, text)
    replace(r"\b[\w.+-]+@[\w.-]+\.[A-Za-zА-Яа-я]{2,}", "[контакт удалён]", "contacts_removed")

    # Keep every other note number and its reference unchanged: no renumbering.
    empty = re.findall(r"(?m)^\[(Сноска|Концевая сноска) (\d+)\][ \t]*$", text)
    for label, ident in empty:
        text = re.sub(r"\[" + re.escape(label + " " + ident) + r"\]", "", text)
    changes["empty_notes_removed"] = len(empty)
    # Only failed Word field messages, never their surrounding normative text.
    replace(r"\[Ошибка! (?:Источник ссылки не найден|Закладка не определена)\.?\]", "", "broken_field_messages_removed")
    text = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
    text = "\n".join(re.sub(r"[ \t]{2,}", " ", line).strip() for line in text.splitlines())
    text = re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"
    changes["nonempty_notes_retained"] = len(re.findall(r"(?m)^\[(?:Сноска|Концевая сноска) \d+\] .+", text))
    return text, dict(changes)


def val(node, path, default=None):
    child = node.find(path) if node is not None else None
    return child.get(W + "val", default) if child is not None else default


def clean(text):
    text = text.replace("\u00ad", "").replace("\u200b", "").replace("\ufeff", "")
    text = text.replace("\u00a0", " ").replace("\u202f", " ")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()).strip()


def visible_text(node):
    """Independent coverage input: body text, without graphics/properties/revisions."""
    if node.tag in {W + name for name in ("pPr", "drawing", "pict", "object", "del", "moveFrom")}:
        return ""
    if node.tag == W + "t":
        return node.text or ""
    return "".join(visible_text(child) for child in node)


def coverage_form(text):
    # Only for verification, never applied to the saved normative text.
    text = re.sub(r"\[(?:Концевая сноска|Сноска) \d+\]", "", clean(text))
    return re.sub(r"[-\u2011\s]", "", text)


def number(value, kind):
    if kind in ("decimal", "decimalZero"):
        return str(value).zfill(2 if kind == "decimalZero" else 1)
    if kind in ("lowerLetter", "upperLetter"):
        letters = ""
        while value > 0:
            value, digit = divmod(value - 1, 26)
            letters = chr(65 + digit) + letters
        return letters.lower() if kind == "lowerLetter" else letters
    if kind in ("lowerRoman", "upperRoman"):
        result = ""
        for amount, roman in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
                              (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
                              (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
            repeats, value = divmod(value, amount)
            result += roman * repeats
        return result.lower() if kind == "lowerRoman" else result
    raise ValueError("Unsupported Word numbering format: " + kind)


class Extractor:
    def __init__(self, package):
        self.package = package
        self.stats = Counter()
        self.coverage = []
        self.styles = {s.get(W + "styleId"): s for s in self.xml("word/styles.xml")}
        numbering = self.xml("word/numbering.xml")
        abstracts = {n.get(W + "abstractNumId"): n for n in numbering.findall(W + "abstractNum")}
        self.levels = {}
        for instance in numbering.findall(W + "num"):
            abstract = abstracts[val(instance, W + "abstractNumId")]
            levels = {int(n.get(W + "ilvl")): n for n in abstract.findall(W + "lvl")}
            starts = {}
            for override in instance.findall(W + "lvlOverride"):
                level = int(override.get(W + "ilvl"))
                if override.find(W + "lvl") is not None:
                    levels[level] = override.find(W + "lvl")
                if val(override, W + "startOverride") is not None:
                    starts[level] = int(val(override, W + "startOverride"))
            self.levels[instance.get(W + "numId")] = (levels, starts)
        self.counts = {}
        self.fields = []
        self.notes = {"footnote": {}, "endnote": {}}
        self.note_refs = {"footnote": {}, "endnote": {}}
        settings = self.xml("word/settings.xml")
        for kind in self.notes:
            self.notes[kind] = {n.get(W + "id"): n for n in self.xml("word/" + kind + "s.xml")
                                if n.get(W + "type", "normal") == "normal"}
            properties = settings.find(W + kind + "Pr")
            if val(properties, W + "numRestart", "continuous") != "continuous":
                raise ValueError("Non-continuous note numbering requires manual review")
        self.stats["images_ignored"] = sum(n.startswith("word/media/") for n in package.namelist())
        self.stats["metadata_parts_not_copied"] = sum(
            n.startswith(("docProps/", "word/comments", "word/people")) for n in package.namelist())

    def xml(self, name):
        return ET.fromstring(self.package.read(name)) if name in self.package.namelist() else ET.Element("empty")

    def style_chain(self, style_id):
        seen = set()
        while style_id in self.styles and style_id not in seen:
            seen.add(style_id)
            style = self.styles[style_id]
            yield style
            style_id = val(style, W + "basedOn")

    def paragraph_style(self, p):
        return list(self.style_chain(val(p, W + "pPr/" + W + "pStyle")))

    def prefix(self, p):
        settings = {}
        # Base style first, then derived style and direct paragraph overrides.
        for node in [*reversed(self.paragraph_style(p)), p]:
            num_pr = node.find(W + "pPr/" + W + "numPr")
            if num_pr is not None:
                for key in ("numId", "ilvl"):
                    value = val(num_pr, W + key)
                    if value is not None:
                        settings[key] = value
        ident = settings.get("numId", "0")
        if ident == "0":
            return ""
        level = int(settings.get("ilvl", "0"))
        levels, starts = self.levels[ident]
        definition = levels[level]
        values = self.counts.setdefault(ident, {})
        values[level] = values[level] + 1 if level in values else starts.get(level, int(val(definition, W + "start", "1")))
        for deeper, rule in levels.items():
            restart = int(val(rule, W + "lvlRestart", str(deeper)))
            if deeper > level and restart and level < restart:
                values.pop(deeper, None)
        kind = val(definition, W + "numFmt", "decimal")
        template = val(definition, W + "lvlText", "")
        self.stats["automatic_numbers_restored"] += 1
        if kind == "bullet":
            return "-"
        if kind == "none":
            return ""
        def substitute(match):
            index = int(match.group(1)) - 1
            rule = levels[index]
            style = "decimal" if definition.find(W + "isLgl") is not None else val(rule, W + "numFmt", "decimal")
            return number(values.get(index, starts.get(index, int(val(rule, W + "start", "1")))), style)
        return re.sub(r"%([1-9])", substitute, template)

    def inline(self, node):
        tag = node.tag.removeprefix(W)
        if tag in ("del", "moveFrom", "drawing", "pict", "object"):
            self.stats["excluded_revision_or_graphic_blocks"] += 1
            return ""
        if tag == "fldChar":
            kind = node.get(W + "fldCharType")
            if kind == "begin":
                self.fields.append({"code": "", "result": False})
            elif kind == "separate" and self.fields:
                self.fields[-1]["result"] = True
            elif kind == "end" and self.fields:
                self.fields.pop()
            return ""
        if tag == "instrText":
            if self.fields:
                self.fields[-1]["code"] += node.text or ""
            return ""
        if tag == "fldSimple":
            if re.match(r"\s*(?:TOC|PAGE|PAGEREF|NUMPAGES)\b", node.get(W + "instr", ""), re.I):
                self.stats["page_or_toc_fields_removed"] += 1
                return ""
        if tag in ("t", "tab", "br", "cr", "footnoteReference", "endnoteReference", "noBreakHyphen", "softHyphen"):
            if any(not field["result"] or re.match(r"\s*(?:TOC|PAGE|PAGEREF|NUMPAGES)\b", field["code"], re.I)
                   for field in self.fields):
                return ""
        if tag in ("footnoteReference", "endnoteReference"):
            kind = tag.removesuffix("Reference")
            ident = node.get(W + "id")
            references = self.note_refs[kind]
            if ident not in references:
                references[ident] = len(references) + 1
            label = "Сноска" if kind == "footnote" else "Концевая сноска"
            return f" [{label} {references[ident]}] "
        if tag == "t":
            return node.text or ""
        if tag == "tab":
            return " "
        if tag in ("br", "cr"):
            return "\n" if node.get(W + "type") != "page" else ""
        if tag in ("noBreakHyphen", "softHyphen"):
            return "-" if tag == "noBreakHyphen" else ""
        return "".join(self.inline(child) for child in node)

    def paragraph(self, p):
        names = [val(s, W + "name", "") for s in self.paragraph_style(p)]
        if any(re.match(r"(?:toc(?:\s|$)|оглавление|содержание|header|footer|колонтитул|page number)", name, re.I) for name in names):
            self.stats["toc_or_running_paragraphs_removed"] += 1
            return ""
        raw = coverage_form(visible_text(p))
        if len(raw) > 4:
            self.coverage.append(raw)
        # pPr can contain historical/formatting text; it is never body content.
        text = clean("".join(self.inline(child) for child in p if child.tag != W + "pPr"))
        if not text:
            return ""
        prefix = self.prefix(p)
        self.stats["paragraphs_kept"] += 1
        return (prefix + " " + text).strip()

    def blocks(self, container):
        result = []
        for node in container:
            tag = node.tag.removeprefix(W)
            if tag == "p":
                text = self.paragraph(node)
                if text:
                    result.append(text)
            elif tag == "tbl":
                self.stats["tables_kept"] += 1
                for row in node.findall(W + "tr"):
                    cells = [" ; ".join(self.blocks(cell)) for cell in row.findall(W + "tc")]
                    if any(cells):
                        result.append(" | ".join(cells))
                        self.stats["table_rows_kept"] += 1
            elif tag == "sdt":
                codes = " ".join(n.text or "" for n in node.iter(W + "instrText"))
                if re.search(r"\bTOC\b", codes, re.I):
                    self.stats["toc_blocks_removed"] += 1
                else:
                    content = node.find(W + "sdtContent")
                    if content is not None:
                        result.extend(self.blocks(content))
            elif tag in ("ins", "moveTo", "customXml"):
                result.extend(self.blocks(node))
        return result

    def extract(self):
        body = self.xml("word/document.xml").find(W + "body")
        if body is None:
            raise ValueError("No document body")
        paragraphs = self.blocks(body)
        if self.fields:
            raise ValueError("Unclosed Word field; output needs manual review")
        for kind, references in self.note_refs.items():
            for ident, display in list(references.items()):
                note = self.notes[kind].get(ident)
                if note is None:
                    raise ValueError("Missing referenced note")
                content = "\n".join(self.blocks(note))
                label = "Сноска" if kind == "footnote" else "Концевая сноска"
                paragraphs.append(f"[{label} {display}] " + content)
                if not content.strip():
                    self.stats["empty_referenced_notes_for_review"] += 1
                self.stats["notes_kept"] += 1
        text = "\n\n".join(paragraphs).strip() + "\n"
        if not text.strip():
            raise ValueError("No extracted content")
        if self.fields:
            raise ValueError("Unclosed Word field in notes")
        flattened = coverage_form(text)
        missing = sum(raw not in flattened for raw in self.coverage)
        if missing:
            raise ValueError(f"Visible text coverage failed for {missing} paragraphs; no output should be published")
        self.stats["visible_paragraphs_verified"] = len(self.coverage)
        return text


def audit(text):
    findings = []
    for category, pattern in AUDIT_PATTERNS.items():
        matches = {}
        for found in pattern.finditer(text):
            if neutral_placeholder(category, found.group()):
                continue
            item = matches.setdefault(found.group(), {"count": 0, "lines": []})
            item["count"] += 1
            line = text.count("\n", 0, found.start()) + 1
            if len(item["lines"]) < 5:
                item["lines"].append(line)
        if matches:
            findings.append({"category": category, "occurrences": sum(m["count"] for m in matches.values()),
                             "unique_candidates": len(matches), "examples": dict(list(matches.items())[:12])})
    return findings


def _atomic_bytes(path, content):
    temporary = path.with_name(path.name + ".tmp")
    if path.is_symlink() or temporary.is_symlink():
        raise ValueError("unsafe_temporary_path")
    try:
        with temporary.open("wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _checked_outputs(names):
    from src.rag.loader import document_name_key
    seen = set()
    for name in names:
        key = document_name_key(name)
        if Path(name).suffix.lower() != ".txt" or key in seen:
            raise ValueError("conflicting_output_names")
        seen.add(key)


def recover_documents(directory):
    """Restore the whole interrupted set, including legacy boolean-map markers."""
    marker = directory / ".rag_documents.pending"
    if not marker.exists():
        return
    present = json.loads(marker.read_text(encoding="utf-8"))
    if not isinstance(present, dict) or not present or any(type(v) is not bool for v in present.values()):
        raise ValueError("invalid_recovery_marker")
    _checked_outputs(present)
    if any(was_present and (not (directory / ("." + name + ".previous")).is_file()
                           or (directory / ("." + name + ".previous")).is_symlink())
           for name, was_present in present.items()):
        raise ValueError("preparation_backup_missing")
    for name, was_present in present.items():
        path = directory / name
        if path.is_symlink():
            raise ValueError("unsafe_output_path")
        if was_present:
            _atomic_bytes(path, (directory / ("." + name + ".previous")).read_bytes())
        else:
            path.unlink(missing_ok=True)
    marker.unlink()
    for name in present:
        (directory / ("." + name + ".previous")).unlink(missing_ok=True)
        (directory / ("." + name + ".pending")).unlink(missing_ok=True)


def _publish_documents(directory, prepared, retire):
    from src.rag.loader import chunks_from_text
    outputs = [name for name, _, _ in prepared]
    affected = outputs + list(retire)
    _checked_outputs(affected)
    for name, text, _ in prepared:
        chunks_from_text(text, name)
    marker = directory / ".rag_documents.pending"
    present = {name: (directory / name).is_file() for name in affected}
    if any((directory / name).is_symlink() for name in affected):
        raise ValueError("unsafe_output_path")
    try:
        # Stage every output and backup before changing any visible TXT.
        for name in affected:
            if present[name]:
                _atomic_bytes(directory / ("." + name + ".previous"), (directory / name).read_bytes())
        for name, text, _ in prepared:
            _atomic_bytes(directory / ("." + name + ".pending"), text.encode("utf-8"))
        if not affected:
            return
        _atomic_bytes(marker, json.dumps(present).encode("utf-8"))
        for name in outputs:
            os.replace(directory / ("." + name + ".pending"), directory / name)
        for name in retire:
            (directory / name).unlink()
        marker.unlink()
    except Exception:
        if marker.exists():
            recover_documents(directory)
        raise
    finally:
        if not marker.exists():
            for name in affected:
                (directory / ("." + name + ".previous")).unlink(missing_ok=True)
                (directory / ("." + name + ".pending")).unlink(missing_ok=True)


def publish_documents(directory, prepared, retire=()):
    from src.rag.loader import documents_lock
    with documents_lock(directory):
        recover_documents(directory)
        _publish_documents(directory, prepared, retire)


def discover_sources(directory, excluded):
    from src.rag.loader import document_name_key
    excluded = set(excluded)
    paths = sorted((p for p in directory.iterdir() if not p.name.startswith(".")
                    and p.suffix.lower() in (".docx", ".pdf")), key=lambda p: document_name_key(p.name))
    if not excluded.issubset({p.name for p in paths}):
        raise ValueError("excluded_source_not_found")
    paths = [p for p in paths if p.name not in excluded]
    if any(p.is_symlink() or not p.is_file() for p in paths):
        raise ValueError("unsafe_source_path")
    _checked_outputs([p.stem + ".txt" for p in paths])
    return paths


def retirements(existing, prepared, replacements):
    """Only exact duplicate aliases or explicitly approved old->new mappings."""
    new = {name: text for name, text, _ in prepared}
    retired = dict(replacements)
    if any(old not in existing or old in new or target not in new or old == target
           for old, target in retired.items()):
        raise ValueError("invalid_txt_replacement")
    for name, text in existing.items():
        if name in new or name in retired:
            continue
        matches = [target for target, content in new.items() if text.strip() == content.strip()]
        if len(matches) > 1:
            raise ValueError("ambiguous_duplicate_txt")
        if matches:
            retired[name] = matches[0]
    return retired


def main(directory=None, *, exclude_sources=(), replacements=()):
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from src.rag.loader import documents_lock, txt_paths, chunks_from_text
    directory = Path(directory) if directory is not None else root / "data/documents"
    with documents_lock(directory):
        recover_documents(directory)
        sources = discover_sources(directory, exclude_sources)
        existing = {p.name: p.read_text(encoding="utf-8-sig") for p in txt_paths(directory)}
        outputs = {p.stem + ".txt" for p in sources}
        _checked_outputs(list(outputs) + [name for name in existing if name not in outputs])
        if not sources and not existing:
            raise ValueError("no_supported_documents")
        prepared = []
        for source in sources:
            if source.suffix.lower() == ".docx":
                with ZipFile(source) as package:
                    extractor = Extractor(package)
                    text = extractor.extract()
                structure = dict(extractor.stats)
            else:
                from scripts.pdf_to_text import extract_pdf
                text, structure = extract_pdf(source)
            text, cleaning = anonymize(text)
            output = source.stem + ".txt"
            chunks_from_text(text, output)
            prepared.append((output, text, {"source": source.name, "output": output,
                             "characters": len(text), "lines": len(text.splitlines()),
                             "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                             "structure": structure, "anonymization": cleaning, "findings": audit(text)}))
        retired = retirements(existing, prepared, replacements)
        reports = [r[2] for r in prepared]
        for name, text in existing.items():
            if name not in outputs and name not in retired:
                chunks_from_text(text, name)
                reports.append({"source": name, "output": name, "already_prepared": True,
                                "lines": len(text.splitlines()), "findings": audit(text)})
        suspicious = any(r["findings"] or r.get("structure", {}).get("pages_without_text", 0) for r in reports)
        for report in reports:
            report["findings"] = [{"category": f["category"], "occurrences": f["occurrences"],
                                   "unique_candidates": f["unique_candidates"],
                                   "lines": sorted({line for v in f["examples"].values() for line in v["lines"]})[:10]}
                                  for f in report["findings"]]
        if not suspicious:
            _publish_documents(directory, prepared, retired)
    print(json.dumps({"local_review_only": True, "review_required": bool(suspicious), "updated": not suspicious,
                      "excluded_sources": list(exclude_sources), "retired_txt": retired if not suspicious else {},
                      "note": "Heuristic checks do not prove anonymity. Nothing was indexed, staged or uploaded.",
                      "documents": reports}, ensure_ascii=False, indent=2))
    return 2 if suspicious else 0


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Prepare reviewed UTF-8 TXT from local DOCX/text PDF; never index or upload.")
    parser.add_argument("--directory", type=Path, help="Default: data/documents in the project root")
    parser.add_argument("--exclude-source", action="append", default=[], help="Exact source basename to leave unprocessed; repeatable")
    parser.add_argument("--replace-txt", action="append", default=[], metavar="OLD=NEW", help="Explicitly retire an old TXT only after NEW has been prepared; repeatable")
    args = parser.parse_args()
    try:
        replacements = []
        for item in args.replace_txt:
            old, separator, new = item.partition("=")
            if not separator or not old or not new or any(name == old for name, _ in replacements):
                raise ValueError("invalid_txt_replacement")
            replacements.append((old, new))
        raise SystemExit(main(args.directory, exclude_sources=args.exclude_source, replacements=replacements))
    except Exception:
        print("Preparation failed. No partial set should be indexed. Rerun preparation to recover an interrupted update; check names, formats, and source inventory.", file=sys.stderr)
        raise SystemExit(1)
