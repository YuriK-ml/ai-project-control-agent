from copy import deepcopy
from datetime import datetime, timezone
from src.canonical.model import ProjectSchedule, ScheduleItem


def schedules(count=3):
    return [ProjectSchedule(f"v{n}", f"Project {n}", [ScheduleItem(
        id="same", code="10", name=f"Work {n}", type="work", parent_id=None, level=0,
        start=None, finish=datetime(2026, 11, 12, tzinfo=timezone.utc), progress=50,
        status="in_progress", predecessors=None, successors=None,
    )], []) for n in range(1, count + 1)]


def issue(version="v1", item="same", code="10", priority="medium"):
    return {"title": "Проверить исполнение", "references": [{"version_id": version, "item_id": item, "code": code}],
            "facts": ["В данных есть незавершённая работа с истёкшим сроком."],
            "management_assessment": "Нужно установить актуальность регистрации исполнения.",
            "priority": priority, "priority_reason": "Требуется плановая проверка достоверности.",
            "uncertainty": "Причина неизвестна.", "recommended_action": "Уточнить состояние работы.",
            "normative_sources": []}


def report(versions=("v1", "v2", "v3"), issues=None):
    issues = issues or []
    return {"summary": "Общий управленческий вывод", "overall_actions": [], "projects": [
        {"version_id": v, "status": "insufficient_data", "assessment": "Данных недостаточно для оценки общего успеха.",
         "issues": [deepcopy(i) for i in issues if i["references"][0]["version_id"] == v]} for v in versions
    ]}
