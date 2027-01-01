"""Bounded per-Basic-Auth-login history, independent of Streamlit and agent reports."""

import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

from src.agent.trace import safe_text
from src.mail.storage import file_lock, write_json


LIMIT = 30


def _path(directory, user):
    if not isinstance(user, str) or not user.strip() or len(user) > 200 or not user.isprintable():
        raise ValueError("Authenticated identity required")
    return Path(directory) / (hashlib.sha256(user.encode("utf-8")).hexdigest() + ".json")


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Invalid history timestamp")
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None or moment.utcoffset() != timezone.utc.utcoffset(moment):
        raise ValueError("Invalid history timezone")


def _string(value, maximum=2000):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("Invalid history text")


def _search(record):
    if not isinstance(record, dict) or set(record) != {"query", "scope", "top_k", "used_at"}:
        raise ValueError("Invalid search record")
    _string(record["query"])
    _timestamp(record["used_at"])
    if record["scope"] not in ("both", "regulations", "archive") or type(record["top_k"]) is not int or record["top_k"] not in (3, 5, 10, 15):
        raise ValueError("Invalid search settings")


def _consultation(record):
    if not isinstance(record, dict) or set(record) != {"id", "answered_at", "search_query", "question", "result", "evidence"}:
        raise ValueError("Invalid consultation fields")
    UUID(record["id"])
    _timestamp(record["answered_at"])
    _string(record["search_query"])
    _string(record["question"])
    result, evidence = record["result"], record["evidence"]
    if not isinstance(result, dict) or set(result) != {"answer", "citations"}:
        raise ValueError("Invalid saved answer")
    _string(result["answer"], 50000)
    if not isinstance(evidence, list) or not 1 <= len(evidence) <= 10 or len(json.dumps(evidence, ensure_ascii=False)) > 24000:
        raise ValueError("Invalid evidence size")
    allowed = {"id", "kind", "source", "text", "clause", "section_number", "section_title", "scope",
               "chunk", "part", "project_key", "issue_index", "title", "run_id", "analysis_date"}
    by_id = {}
    for item in evidence:
        if not isinstance(item, dict) or not {"id", "kind", "source", "text"} <= set(item) or set(item) - allowed:
            raise ValueError("Invalid evidence fields")
        for key, maximum in (("id", 100), ("source", 500), ("text", 4000)):
            _string(item[key], maximum)
        if item["kind"] not in ("regulation", "archive") or item["id"] in by_id:
            raise ValueError("Invalid evidence identity")
        if item["kind"] == "archive":
            for key in ("title", "run_id", "analysis_date"):
                _string(item.get(key), 2000)
            date.fromisoformat(item["analysis_date"])
        for key in ("clause", "section_number", "section_title", "scope", "title", "run_id", "analysis_date"):
            if key in item and (not isinstance(item[key], str) or len(item[key]) > 2000):
                raise ValueError("Invalid evidence metadata")
        by_id[item["id"]] = item
    if not isinstance(result["citations"], list) or len(result["citations"]) > 20:
        raise ValueError("Invalid saved references")
    for ref in result["citations"]:
        if not isinstance(ref, dict) or not {"id"} <= set(ref) or set(ref) - {"id", "quote", "clause"}:
            raise ValueError("Invalid saved reference")
        source = by_id.get(ref["id"]) if isinstance(ref["id"], str) else None
        if source is None or ("quote" in ref and ref["quote"] != source["text"]):
            raise ValueError("Unverified saved reference")
        if ref.get("clause") is not None and (not isinstance(ref["clause"], str) or not ref["clause"].strip()
                                             or source["kind"] != "regulation" or ref["clause"] not in source["text"]):
            raise ValueError("Unverified saved clause")


def _sanitize(value):
    if isinstance(value, str):
        return safe_text(value, None)
    if isinstance(value, (tuple, list)):
        return [_sanitize(v) for v in value]
    if isinstance(value, dict):
        return {k: _sanitize(v) for k, v in value.items()}
    return value


def load_history(directory, user):
    path = _path(directory, user)
    empty = {"version": 1, "searches": [], "consultations": []}
    if not path.exists():
        return empty, 0
    def unique(pairs):
        value = {}
        for key, child in pairs:
            if key in value:
                raise ValueError("Duplicate field")
            value[key] = child
        return value
    try:
        if path.is_symlink() or path.stat().st_size > 16_000_000:
            raise ValueError("Invalid history file")
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
        if not isinstance(value, dict) or set(value) != set(empty) or value["version"] != 1:
            raise ValueError("Invalid history format")
        errors = 0
        for key, validator, timestamp in (("searches", _search, "used_at"), ("consultations", _consultation, "answered_at")):
            if not isinstance(value[key], list):
                raise ValueError("Invalid history list")
            records = []
            for record in value[key]:
                try:
                    validator(record)
                    records.append(_sanitize(record))
                except (ValueError, TypeError, KeyError, AttributeError):
                    errors += 1
            empty[key] = sorted(records, key=lambda r: r[timestamp], reverse=True)[:LIMIT]
        return empty, errors
    except (OSError, ValueError, TypeError, KeyError):
        return empty, 1


def _save(directory, user, key, record, limit=LIMIT):
    if type(limit) is not int or not 1 <= limit <= LIMIT:
        raise ValueError("Invalid history limit")
    path = _path(directory, user)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    with file_lock(path):
        data, errors = load_history(directory, user)
        if errors:
            raise ValueError("History needs repair; existing file preserved")
        if key == "searches":
            data[key] = [r for r in data[key] if (r["query"], r["scope"], r["top_k"]) != (record["query"], record["scope"], record["top_k"])]
        timestamp = "used_at" if key == "searches" else "answered_at"
        data[key] = sorted([record, *data[key]], key=lambda r: r[timestamp], reverse=True)[:limit]
        write_json(path, data)
    return record


def remember_search(directory, user, query, scope, top_k, *, used_at=None, limit=LIMIT):
    record = _sanitize({"query": query, "scope": scope, "top_k": top_k,
                        "used_at": used_at or datetime.now(timezone.utc).isoformat()})
    _search(record)
    return _save(directory, user, "searches", record, limit=limit)


def remember_consultation(directory, user, message):
    record = _sanitize({"id": str(uuid4()), "answered_at": message["answered_at"],
                        "search_query": message["search_query"], "question": message["question"],
                        "result": message["result"], "evidence": message["evidence"]})
    _consultation(record)
    return _save(directory, user, "consultations", record)
