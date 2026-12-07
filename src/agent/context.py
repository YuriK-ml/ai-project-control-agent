import json
from datetime import date
from typing import Optional, Sequence

from src.canonical.model import ProjectSchedule, dependency_key
from src.workflows.model import ControlFinding


def _schedule_context(schedule: ProjectSchedule, findings: list[ControlFinding]) -> dict:
    codes_by_id = {item.id: item.code for item in schedule.own_items}
    context = {
        "version_id": schedule.version_id,
        "name": schedule.name,
        "source_system": schedule.source_system,
        "metadata": schedule.metadata,
        "schedule": [
            {
                "code": item.code,
                "name": item.name,
                "type": item.type,
                "parent_code": codes_by_id.get(item.parent_id),
                "level": item.level,
                "start": item.start.isoformat() if item.start is not None else None,
                "finish": item.finish.isoformat() if item.finish is not None else None,
                "target_start": item.target_start.isoformat() if item.target_start is not None else None,
                "target_finish": item.target_finish.isoformat() if item.target_finish is not None else None,
                "progress": item.progress,
                "status": item.status,
                "predecessors": item.predecessors,
                "successors": item.successors,
                "id": item.id,
                "parent_id": item.parent_id,
            }
            for item in schedule.own_items
        ],
        "findings": [
            {
                "item_id": finding.item_id,
                "rule_id": finding.rule_id,
                "code": finding.code,
                "name": finding.name,
                "finish": finding.finish.isoformat() if finding.finish is not None else None,
                "progress": finding.progress,
                "status": finding.status,
                "days_overdue": finding.days_overdue,
                "message": finding.message,
            }
            for finding in findings
        ],
    }
    return context


def _endpoint_context(schedule_id, item_id, available, selected):
    schedule = available.get(schedule_id)
    item = next((item for item in schedule.own_items if item.id == item_id), None) if schedule else None
    result = {
        "resolved": item is not None,
        "resolution": "resolved" if item else "item_unavailable" if schedule else "schedule_unavailable",
        "selected": schedule_id in selected,
        "schedule_name": schedule.name if schedule else None,
        "schedule_metadata": {key: schedule.metadata[key] for key in (
            "date_timezone", "status_origin", "target_date_kind", "links_complete"
        ) if key in schedule.metadata} if schedule else {},
        "code": item.code if item else None,
        "name": item.name if item else None,
        "type": item.type if item else None,
        "progress": item.progress if item else None,
        "status": item.status if item else None,
    }
    for key in ("start", "finish", "target_start", "target_finish"):
        value = getattr(item, key) if item else None
        result[key] = value.isoformat() if value is not None else None
    return result


def _dependencies_context(schedules):
    selected = {schedule.version_id: schedule for schedule in schedules}
    available = {}
    for schedule in schedules:
        available.update(schedule.related_schedules)
    available.update(selected)
    seen, result = set(), []
    for schedule in schedules:
        for dependency in schedule.dependencies:
            key = dependency_key(dependency)
            if key in seen:
                continue
            seen.add(key)
            result.append({
                "first_schedule_id": dependency.first_schedule_id,
                "first_item_id": dependency.first_item_id,
                "second_schedule_id": dependency.second_schedule_id,
                "second_item_id": dependency.second_item_id,
                "type": dependency.type.value, "lag": dependency.lag,
                "direction_confirmed": dependency.direction_confirmed,
                "first_item": _endpoint_context(dependency.first_schedule_id, dependency.first_item_id, available, selected),
                "second_item": _endpoint_context(dependency.second_schedule_id, dependency.second_item_id, available, selected),
            })
    return result


def build_context(
    schedules: Sequence[ProjectSchedule],
    findings: dict[str, list[ControlFinding]],
    as_of_date: date,
    *,
    analysis_request: Optional[str] = None,
) -> str:
    if analysis_request is not None and (
        not isinstance(analysis_request, str) or len(analysis_request) > 2000
    ):
        raise ValueError("Задача для анализа должна быть текстом длиной до 2000 символов.")
    if not schedules:
        raise ValueError("Выберите хотя бы один график.")
    versions = [schedule.version_id for schedule in schedules]
    if len(set(versions)) != len(versions):
        raise ValueError("Одна версия графика выбрана несколько раз.")
    context = {
        "as_of_date": as_of_date.isoformat(),
        "dependencies": _dependencies_context(schedules),
        "schedules": [
            _schedule_context(schedule, findings[schedule.version_id])
            for schedule in schedules
        ],
    }
    if analysis_request and analysis_request.strip():
        context["analysis_request"] = analysis_request
    return json.dumps(context, ensure_ascii=False, separators=(",", ":"))
