"""Structural units from reviewed UTF-8 TXT documents."""
import os
import re
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

CHUNK_SCHEMA = "rag2-structure-v1"
MAX_CHUNK = 2200
NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)[.)]\s+(.+)", re.S)
NOTE = re.compile(r"^\[(?:Концевая сноска|Сноска) (\d+)\]")

@contextmanager
def documents_lock(directory):
    """Preparation and indexing see one complete set on Windows and Linux."""
    with (Path(directory) / ".rag_documents.lock").open("a+b") as file:
        if file.tell() == 0:
            file.write(b"0")
            file.flush()
        file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("Нормативные документы сейчас обновляются. Повторите позже.") from None
        try:
            yield
        finally:
            if os.name == "nt":
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)

@dataclass(frozen=True)
class Chunk:
    text: str
    source: str
    number: int
    section_number: str = ""
    section_title: str = ""
    clause: str = ""
    scope: str = ""
    part: int = 1
    kind: str = "provision"

    def metadata(self):
        return {"source": self.source, "chunk": self.number, "section_number": self.section_number,
                "section_title": self.section_title, "clause": self.clause, "scope": self.scope,
                "part": self.part, "kind": self.kind}

def split_text(text, chunk_size=MAX_CHUNK, chunk_overlap=0):
    """Overflow only: prefer complete sentences, then words; never lose text."""
    if chunk_size <= 0 or chunk_overlap != 0:
        raise ValueError("Некорректные параметры разбиения текста.")
    result = []
    while len(text) > chunk_size:
        candidates = [m.end() for m in re.finditer(r"[.!?](?:\s+|$)|\n", text[:chunk_size])
                      if m.end() >= chunk_size // 2]
        boundary = candidates[-1] if candidates else text.rfind(" ", chunk_size // 2, chunk_size)
        if boundary <= 0:
            boundary = chunk_size
        result.append(text[:boundary])
        text = text[boundary:]
    if text:
        result.append(text)
    return result

def document_name_key(name):
    """Validate portable basenames; compare without changing the displayed name."""
    if (not name or name.startswith(".") or name.endswith((".", " ")) or len(name) > 255
            or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in name)
            or name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}):
        raise ValueError("invalid_document_name")
    return unicodedata.normalize("NFC", name).casefold()


def txt_paths(directory):
    paths = sorted((p for p in Path(directory).iterdir() if not p.name.startswith(".") and p.suffix.lower() == ".txt"),
                   key=lambda p: document_name_key(p.name))
    seen = set()
    for path in paths:
        key = document_name_key(path.name)
        if key in seen or path.is_symlink() or not path.is_file():
            raise ValueError("conflicting_or_unsafe_txt")
        seen.add(key)
    return paths


def chunks_from_text(text, source):
    if not text.strip():
        raise ValueError("Нормативный TXT пуст.")
    headings, units, pending = {}, [], []
    pending_clause = ""
    def context():
        return list(headings.items())
    def flush():
        nonlocal pending, pending_clause
        if pending:
            units.append(("\n\n".join(pending), context(), pending_clause, "", "provision"))
        pending, pending_clause = [], ""
    for block in re.split(r"\n\s*\n", text.strip()):
        block = block.strip()
        note = NOTE.match(block)
        if note:
            flush()
            units.append((block, [("", "Сноски")], "", "Сноска " + note[1], "note"))
            continue
        matched = NUMBERED.match(block)
        is_heading = (matched and len(matched[2]) <= 160 and "\n" not in block
                      and "|" not in block and ";" not in block
                      and not matched[2].endswith((".", ":", ";", "!", "?")))
        if is_heading:
            flush()
            ident, title = matched.groups()
            headings = {n: t for n, t in headings.items() if ident.startswith(n + ".")}
            headings[ident] = title
            continue
        if " | " in block:
            flush()
            cells = block.split(" | ")
            if len(cells) == 2 and NUMBERED.match(cells[1]):
                for item in re.split(r";\s*(?=\d+(?:\.\d+)*[.)]\s)", cells[1]):
                    number = NUMBERED.match(item.strip())
                    units.append((item.strip(), context(), number[1] if number else "", cells[0], "table"))
            else:
                units.append((block, context(), "", "", "table"))
            continue
        if matched:
            flush()
            pending_clause = matched[1]
        pending.append(block)
    flush()
    chunks = []
    for body, parents, clause, scope, kind in units:
        section_number, section_title = parents[-1] if parents else ("", "")
        header = "\n".join((n + ". " if n else "") + title for n, title in parents)
        if scope:
            header += "\nКонтекст таблицы: " + scope
        if clause:
            header += "\nПункт: " + clause
        prefix = header.strip() + "\n\n" if header.strip() else ""
        if len(prefix) >= MAX_CHUNK // 2:
            raise ValueError("Слишком длинный контекст нормативного раздела.")
        for part, fragment in enumerate(split_text(body, MAX_CHUNK - len(prefix)), 1):
            if fragment.strip():
                chunks.append(Chunk(prefix + fragment.strip(), source, len(chunks) + 1,
                                    section_number, section_title, clause, scope, part, kind))
    if not chunks:
        raise ValueError("В TXT не найдены нормативные фрагменты.")
    return chunks


def load_document(path):
    path = Path(path)
    document_name_key(path.name)
    if path.suffix.lower() != ".txt" or path.is_symlink():
        raise ValueError("Индексируются только проверенные TXT.")
    return chunks_from_text(path.read_text(encoding="utf-8-sig"), path.name)

def load_directory(directory):
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError("Каталог нормативных TXT не найден.")
    with documents_lock(directory):
        if (directory / ".rag_documents.pending").exists():
            raise ValueError("Подготовка TXT не завершена. Повторите scripts/prepare_rag_documents.py.")
        paths = txt_paths(directory)
        if not paths:
            raise ValueError("Не найдены нормативные TXT.")
        chunks = []
        for path in paths:
            chunks.extend(load_document(path))
        return chunks
