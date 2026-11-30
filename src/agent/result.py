"""Schema, evidence validation and presentation of the agent's final result."""

import json
import re
from typing import Sequence

from src.canonical.model import ProjectSchedule


def _object(properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


_TEXT = {"type": "string", "minLength": 1}
_NULLABLE_TEXT = {"type": ["string", "null"]}
RESULT_SCHEMA = _object({
    "summary": _TEXT,
    "issues": {"type": "array", "items": _object({
        "title": _TEXT,
        "references": {"type": "array", "minItems": 1, "items": _object({
            "version_id": _TEXT, "item_id": _NULLABLE_TEXT, "code": _NULLABLE_TEXT,
        })},
        "facts": {"type": "array", "minItems": 1, "items": _TEXT},
        "management_assessment": _TEXT,
        "priority": {"type": "string", "enum": ["high", "medium", "low"]},
        "priority_reason": _TEXT,
        "uncertainty": {"type": "string"},
        "recommended_action": _TEXT,
        "normative_sources": {"type": "array", "items": _object({
            "source": _TEXT, "clause": _NULLABLE_TEXT,
        })},
    })},
})


def _validate(value, schema):
    """Validate the small JSON Schema subset used above, without dependencies."""
    kind = schema["type"]
    if isinstance(kind, list):
        if value is None and "null" in kind:
            return
        kind = "string"
    expected = {"object": dict, "array": list, "string": str}[kind]
    if not isinstance(value, expected):
        raise ValueError("Invalid management result field type")
    if kind == "object":
        if set(value) != set(schema["required"]):
            raise ValueError("Invalid management result fields")
        for key, child in schema["properties"].items():
            _validate(value[key], child)
    elif kind == "array":
        if len(value) < schema.get("minItems", 0):
            raise ValueError("Missing management evidence")
        for child in value:
            _validate(child, schema["items"])
    elif len(value.strip()) < schema.get("minLength", 0):
        raise ValueError("Empty management result field")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError("Invalid management priority")


def validate_result(text: str, schedules: Sequence[ProjectSchedule], fragments: list[dict]) -> dict:
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON field")
            result[key] = value
        return result

    result = json.loads(text, object_pairs_hook=unique_object)
    _validate(result, RESULT_SCHEMA)
    items = {s.version_id: {item.id: item.code for item in s.items} for s in schedules}
    for issue in result["issues"]:
        for reference in issue["references"]:
            version, item, code = (reference[k] for k in ("version_id", "item_id", "code"))
            if version not in items:
                raise ValueError("Unknown schedule reference")
            if item is None:
                if code is not None:
                    raise ValueError("Schedule reference must have null code")
            elif item not in items[version] or items[version][item] != code:
                raise ValueError("Unknown work or mismatched code")
        for source in issue["normative_sources"]:
            excerpts = [f["text"] for f in fragments if f["source"] == source["source"]]
            if not excerpts:
                raise ValueError("Normative source was not retrieved")
            clause = source["clause"]
            # Textual presence only; this cannot establish semantic applicability.
            if clause is not None and (not clause.strip() or not any(
                re.search(r"(?<![\w.])" + re.escape(clause) + r"(?!\w|\.\d)", text)
                for text in excerpts
            )):
                raise ValueError("Normative clause absent from retrieved excerpts")
    return {"projects": [{"version_id": s.version_id, "name": s.name} for s in schedules], **result}


def replace_version_ids(text: str, projects: list[dict]) -> str:
    """Replace only complete known identifiers, in one pass without changing data."""
    names = {p["version_id"]: p["name"] for p in projects if p["version_id"]}
    if not names:
        return text
    pattern = r"(?<![\w-])(?:" + "|".join(re.escape(key) for key in sorted(names, key=len, reverse=True)) + r")(?![\w-])"
    return re.sub(pattern, lambda match: names[match.group()], text)


def render_result(result: dict) -> str:
    """Compatibility text derived solely from the validated structured result."""
    names = {p["version_id"]: p["name"] for p in result["projects"]}
    lines = [result["summary"]]
    for issue in result["issues"]:
        lines.extend(["", issue["title"], "Приоритет: " + issue["priority"]])
        lines.extend(names[r["version_id"]] + (" — " + r["code"] if r["code"] else "")
                     for r in issue["references"])
        lines.extend(issue["facts"])
        lines.extend(issue[key] for key in (
            "management_assessment", "priority_reason", "uncertainty", "recommended_action"
        ) if issue[key])
        lines.extend(s["source"] + (" — " + s["clause"] if s["clause"] else "")
                     for s in issue["normative_sources"])
    return replace_version_ids("\n".join(lines), result["projects"])
