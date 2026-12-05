"""Shared local schedule loading and existing deterministic checks, without UI."""

from datetime import date
from pathlib import Path
from uuid import UUID

from src.adapters.planr.adapter import SCHEDULE_NAMES, load_project_schedule
from src.adapters.project_server.adapter import load_project_schedule as load_project_server_schedule
from src.workflows.schedule_actuality import check_schedule_actuality


def _validate_schedule(schedule):
    ids = {item.id for item in schedule.items}
    if not schedule.items or len(ids) != len(schedule.items):
        raise ValueError("График пуст или содержит повторяющиеся идентификаторы работ.")
    parents = {item.id: item.parent_id for item in schedule.items}
    for item in schedule.items:
        if item.parent_id is not None and item.parent_id not in ids and not (
            schedule.source_system == "planr" and item.parent_id == schedule.version_id
        ):
            raise ValueError("Не найден родитель элемента графика.")
        seen, current = set(), item.id
        while current in parents:
            if current in seen:
                raise ValueError("Цикл в иерархии работ.")
            seen.add(current)
            current = parents[current]
    own_ids = {item.id for item in schedule.own_items}
    for dependency in schedule.dependencies:
        if (dependency.version_id != schedule.version_id or dependency.first_item_id not in own_ids
                or dependency.second_item_id not in own_ids):
            raise ValueError("Внутренняя зависимость ссылается на отсутствующую или чужую работу.")


def prepare_schedule_data(fixtures: Path, schedule_keys: list[str], as_of_date: date):
    """`fixtures` is the existing PLAN-R directory; Project Server is its sibling."""
    if not schedule_keys or len(set(schedule_keys)) != len(schedule_keys):
        raise ValueError("Выберите непустой набор неповторяющихся графиков.")
    locations = []
    for key in schedule_keys:
        if key in SCHEDULE_NAMES:
            locations.append((load_project_schedule, Path(fixtures) / key))
        elif key.startswith("project_server:"):
            uid = key.split(":", 1)[1]
            if str(UUID(uid)) != uid.lower():
                raise ValueError("Некорректный идентификатор графика Project Server.")
            locations.append((load_project_server_schedule, Path(fixtures).parent / "project_server" / str(UUID(uid))))
        else:
            raise ValueError("Неподдерживаемый идентификатор графика.")
    schedules = [loader(path) for loader, path in locations]
    if len({schedule.version_id for schedule in schedules}) != len(schedules):
        raise ValueError("Один график выбран несколько раз.")
    for schedule in schedules:
        _validate_schedule(schedule)
    findings = {
        schedule.version_id: check_schedule_actuality(schedule.items, as_of_date)
        for schedule in schedules
    }
    return schedules, findings
