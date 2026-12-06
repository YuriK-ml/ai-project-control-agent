"""Schema, evidence validation and presentation of the agent's final result."""

import json
import re
from datetime import datetime, timezone
from copy import deepcopy
from typing import Sequence

from src.canonical.model import ProjectSchedule


def _object(properties):
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


_TEXT = {"type": "string", "minLength": 1}
_NULLABLE_TEXT = {"type": ["string", "null"]}
ISSUE_SCHEMA = _object({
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
})
PROJECT_SCHEMA = _object({
    "version_id": _TEXT,
    "status": {"type": "string", "enum": ["attention_required", "no_significant_issues", "insufficient_data"]},
    "assessment": _TEXT,
    "issues": {"type": "array", "items": ISSUE_SCHEMA},
})
RESULT_SCHEMA = _object({
    "summary": _TEXT,
    "overall_actions": {"type": "array", "items": _TEXT},
    "projects": {"type": "array", "minItems": 1, "items": PROJECT_SCHEMA},
})


# Only these fixed codes may be copied to the manual technical protocol.
DIAGNOSTIC_CODES = {
    "invalid_field_type", "invalid_fields", "missing_evidence", "empty_field", "invalid_enum",
    "duplicate_json_field", "invalid_json", "schedule_coverage", "reference_schedule_mismatch",
    "schedule_reference_code", "unknown_work", "external_work", "reference_code_mismatch",
    "normative_source_not_retrieved", "normative_clause_absent",
    "model_response_incomplete", "model_response_empty",
}


def _fail(message, reason_code, stage, path=None):
    # Keep the existing exception class and message; attach data-free diagnostics only.
    error = ValueError(message)
    error.reason_code, error.stage, error.path = reason_code, stage, path
    raise error


def _validate(value, schema, path=""):
    """Validate the small JSON Schema subset used above, without dependencies."""
    kind = schema["type"]
    if isinstance(kind, list):
        if value is None and "null" in kind:
            return
        kind = "string"
    expected = {"object": dict, "array": list, "string": str}[kind]
    if not isinstance(value, expected):
        _fail("Invalid management result field type", "invalid_field_type", "schema_validation", path)
    if kind == "object":
        if set(value) != set(schema["required"]):
            _fail("Invalid management result fields", "invalid_fields", "schema_validation", path)
        for key, child in schema["properties"].items():
            _validate(value[key], child, f"{path}.{key}" if path else key)
    elif kind == "array":
        if len(value) < schema.get("minItems", 0):
            _fail("Missing management evidence", "missing_evidence", "schema_validation", path)
        for index, child in enumerate(value):
            _validate(child, schema["items"], f"{path}[{index}]")
    elif len(value.strip()) < schema.get("minLength", 0):
        _fail("Empty management result field", "empty_field", "schema_validation", path)
    if "enum" in schema and value not in schema["enum"]:
        _fail("Invalid management priority", "invalid_enum", "schema_validation", path)


def parse_result(text: str) -> dict:
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                _fail("Duplicate JSON field", "duplicate_json_field", "json_parse")
            result[key] = value
        return result
    try:
        result = json.loads(text, object_pairs_hook=unique_object)
    except json.JSONDecodeError as error:
        error.reason_code, error.stage = "invalid_json", "json_parse"
        raise
    _validate(result, RESULT_SCHEMA)
    return result


def validate_result(text: str, schedules: Sequence[ProjectSchedule], fragments: list[dict]) -> dict:
    result = parse_result(text)
    schedules_by_id = {s.version_id: s for s in schedules}
    versions = [p["version_id"] for p in result["projects"]]
    if len(versions) != len(schedules) or set(versions) != set(schedules_by_id):
        _fail("Result must cover every selected schedule exactly once", "schedule_coverage", "result_validation", "projects")
    timestamp = datetime.now(timezone.utc).isoformat()
    positions = {p["version_id"]: index for index, p in enumerate(result["projects"])}
    by_version = {p["version_id"]: p for p in result["projects"]}
    result["projects"] = [by_version[s.version_id] for s in schedules]
    for project in result["projects"]:
        schedule = schedules_by_id[project["version_id"]]
        items = {item.id: item.code for item in schedule.own_items}
        project.update(name=schedule.name, assessed_at=timestamp)
        for issue_index, issue in enumerate(project["issues"]):
            issue_path = f"projects[{positions[project['version_id']]}].issues[{issue_index}]"
            for ref_index, reference in enumerate(issue["references"]):
                path = f"{issue_path}.references[{ref_index}]"
                version, item, code = (reference[k] for k in ("version_id", "item_id", "code"))
                if version != project["version_id"]:
                    _fail("Issue must belong to its own schedule", "reference_schedule_mismatch", "result_validation", path)
                if item is None:
                    if code is not None:
                        _fail("Schedule reference must have null code", "schedule_reference_code", "result_validation", path)
                elif item not in items or items[item] != code:
                    reason = ("external_work" if any(i.id == item and i.is_external for i in schedule.items)
                              else "unknown_work") if item not in items else "reference_code_mismatch"
                    _fail("Unknown work or mismatched code", reason, "result_validation", path)
            for source_index, source in enumerate(issue["normative_sources"]):
                path = f"{issue_path}.normative_sources[{source_index}]"
                excerpts = [f["text"] for f in fragments if f["source"] == source["source"]]
                if not excerpts:
                    _fail("Normative source was not retrieved", "normative_source_not_retrieved", "result_validation", path)
                clause = source["clause"]
                # Textual presence only, not proof of semantic applicability.
                if clause is not None and (not clause.strip() or not any(
                    re.search(r"(?<![\w.])" + re.escape(clause) + r"(?!\w|\.\d)", text)
                    for text in excerpts
                )):
                    _fail("Normative clause absent from retrieved excerpts", "normative_clause_absent", "result_validation", path)
            issue["observed_at"] = timestamp
    return result


def validate_saved_result(result: dict) -> None:
    """Check archive structure and scope without reopening source schedules or RAG."""
    value = deepcopy(result)
    for project in value["projects"]:
        if set(project) != set(PROJECT_SCHEMA["required"]) | {"name", "assessed_at"}:
            raise ValueError("Invalid saved project")
        if not isinstance(project.pop("name"), str):
            raise ValueError("Invalid saved name")
        check_utc(project.pop("assessed_at"))
        for issue in project["issues"]:
            check_utc(issue.pop("observed_at"))
            for ref in issue["references"]:
                if ref["version_id"] != project["version_id"] or (ref["item_id"] is None and ref["code"] is not None):
                    raise ValueError("Invalid saved issue scope")
    _validate(value, RESULT_SCHEMA)
    versions = [p["version_id"] for p in value["projects"]]
    if len(set(versions)) != len(versions):
        raise ValueError("Duplicate saved project")


def check_utc(value: str) -> None:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
        raise ValueError("Expected UTC timestamp")


def replace_version_ids(text: str, projects: list[dict]) -> str:
    """Replace only complete known identifiers, in one pass without changing data."""
    names = {p["version_id"]: p["name"] for p in projects if p["version_id"]}
    if not names:
        return text
    pattern = r"(?<![\w-])(?:" + "|".join(re.escape(key) for key in sorted(names, key=len, reverse=True)) + r")(?![\w-])"
    return re.sub(pattern, lambda match: names[match.group()], text)


def render_result(result: dict) -> str:
    """Text presentation for the CLI; never persisted as a second result."""
    lines = [result["summary"], *result["overall_actions"]]
    for project in result["projects"]:
        lines.extend(["", project["name"], project["status"], project["assessment"]])
        for issue in project["issues"]:
            lines.extend([issue["title"], "Приоритет: " + issue["priority"]])
            lines.extend(r["code"] or "" for r in issue["references"])
            lines.extend(issue["facts"])
            lines.extend(issue[key] for key in (
                "management_assessment", "priority_reason", "uncertainty", "recommended_action"
            ) if issue[key])
            lines.extend(s["source"] + (" — " + s["clause"] if s["clause"] else "")
                         for s in issue["normative_sources"])
    return replace_version_ids("\n".join(lines), result["projects"])
