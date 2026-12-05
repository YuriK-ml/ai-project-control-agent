"""Recipient directory, with no PMIS/project/role association."""

import re
from pathlib import Path
from uuid import uuid4

from src.mail.storage import DATA_DIRECTORY, file_lock, read_json, write_json


RECIPIENTS_PATH = DATA_DIRECTORY / "mail_recipients.json"


def validate_email(email):
    if not isinstance(email, str) or not re.fullmatch(
        r"[^@\s<>,;:\x00-\x1f]+@(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?", email
    ):
        raise ValueError("Укажите один корректный email без имени, CC или BCC.")


def load_recipients(path=None):
    path = Path(path) if path is not None else RECIPIENTS_PATH
    if not path.exists():
        return []
    rows = read_json(path)
    if not isinstance(rows, list):
        raise ValueError("Некорректный справочник адресатов.")
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", "name", "email"}:
            raise ValueError("Некорректная запись справочника.")
        if not isinstance(row["id"], str) or not row["id"] or row["id"] in ids:
            raise ValueError("Некорректный или повторяющийся ID адресата.")
        if not isinstance(row["name"], str) or not row["name"].strip() or any(c in row["name"] for c in "\r\n"):
            raise ValueError("Заполните ФИО адресата одной строкой.")
        validate_email(row["email"])
        ids.add(row["id"])
    return rows


def save_recipient(name, email, *, recipient_id=None, path=None):
    if not isinstance(name, str) or not name.strip() or any(c in name for c in "\r\n"):
        raise ValueError("Заполните ФИО адресата одной строкой.")
    if not isinstance(email, str):
        raise ValueError("Заполните email адресата.")
    name, email = name.strip(), email.strip()
    validate_email(email)
    path = Path(path) if path is not None else RECIPIENTS_PATH
    with file_lock(path):
        rows = load_recipients(path)
        if recipient_id is not None and not any(r["id"] == recipient_id for r in rows):
            raise ValueError("Адресат не найден.")
        row = {"id": recipient_id or str(uuid4()), "name": name, "email": email}
        rows = [row if r["id"] == recipient_id else r for r in rows] if recipient_id else rows + [row]
        write_json(path, rows)
        return row
