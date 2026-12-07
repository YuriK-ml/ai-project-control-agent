"""Read saved Project Server exports; never connects to a server."""

import json
import math
from datetime import datetime
from pathlib import Path
from uuid import UUID

from src.canonical.model import DependencyType, ProjectSchedule, ScheduleDependency, ScheduleItem


LINK_TYPES = {0: DependencyType.FINISH_TO_FINISH, 1: DependencyType.FINISH_TO_START,
              2: DependencyType.START_TO_FINISH, 3: DependencyType.START_TO_START}


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _uid(value):
    if not isinstance(value, str) or str(UUID(value)) != value.lower():
        raise ValueError("Project Server: invalid identifier")
    return value


def _external_uid(value):
    if value in (None, "", "00000000-0000-0000-0000-000000000000"):
        return None
    return _uid(value)


def _date(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str):
        raise ValueError("Project Server: invalid date")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return None if parsed.year == 1 else parsed


def _progress(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 100:
        return None, None
    return value, "not_started" if value == 0 else "completed" if value == 100 else "in_progress"


def _flag(row, name):
    value = row.get(name, False)
    if type(value) is not bool:
        raise ValueError("Project Server: invalid task flag")
    return value


def load_schedule_names(fixtures: Path) -> dict[str, str]:
    """Offer only projects with local task exports, rather than the whole catalog."""
    path = fixtures / "projects.json"
    if not path.exists():
        return {}
    projects = _read(path)
    if not isinstance(projects, list):
        raise ValueError("Project Server: invalid project catalog")
    names = {}
    for project in projects:
        uid = _uid(project["Id"])
        if uid in names:
            raise ValueError("Project Server: duplicate project identifier")
        if (fixtures / uid / "tasks.json").is_file():
            if not isinstance(project["Name"], str) or not project["Name"].strip():
                raise ValueError("Project Server: missing project name")
            names[uid] = project["Name"]
    return names


def load_project_schedule(project_dir: Path) -> ProjectSchedule:
    project_dir = Path(project_dir)
    version_id = _uid(project_dir.name)
    names = load_schedule_names(project_dir.parent)
    if version_id not in names:
        raise ValueError("Project Server: selected project not found in catalog")
    tasks, links, manifest = (_read(project_dir / name) for name in (
        "tasks.json", "task_links.json", "export_manifest.json"
    ))
    if not isinstance(tasks, list) or not tasks or not isinstance(links, list) or not isinstance(manifest, dict):
        raise ValueError("Project Server: missing or invalid export data")
    if manifest.get("project_uid") != version_id or manifest.get("source_system") != "project_server":
        raise ValueError("Project Server: inconsistent manifest identity")
    if manifest.get("task_count") != len(tasks) or manifest.get("link_count") != len(links):
        raise ValueError("Project Server: manifest counts do not match data")
    for key in ("tasks_complete", "links_complete"):
        if manifest.get(key) is not None and type(manifest[key]) is not bool:
            raise ValueError("Project Server: invalid completeness flag")
    positions, ids = {}, set()
    for task in tasks:
        task_id = _uid(task["Id"])
        if task.get("ProjectUid") != version_id or task_id in ids:
            raise ValueError("Project Server: inconsistent or duplicate task identity")
        ids.add(task_id)
        position, level = task["OutlinePosition"], task["OutlineLevel"]
        if not isinstance(position, str) or not all(p.isdigit() for p in position.split(".")):
            raise ValueError("Project Server: invalid outline position")
        if type(level) is not int or level != len(position.split(".")) or position in positions:
            raise ValueError("Project Server: inconsistent outline hierarchy")
        positions[position] = task_id
    items, invalid_progress = [], 0
    for task in tasks:
        position = task["OutlinePosition"]
        parent_position = position.rpartition(".")[0]
        if parent_position and parent_position not in positions:
            raise ValueError("Project Server: missing outline parent")
        progress, status = _progress(task.get("PercentComplete"))
        invalid_progress += int(progress is None)
        external = _flag(task, "IsExternalTask")
        name, code = task.get("Name"), task.get("WorkBreakdownStructure")
        if name is not None and not isinstance(name, str) or code is not None and not isinstance(code, str):
            raise ValueError("Project Server: invalid task name or code")
        items.append(ScheduleItem(
            id=task["Id"], code=code, name=name,
            type="milestone" if _flag(task, "IsMilestone") else "summary" if _flag(task, "IsSummary") else "work",
            parent_id=positions.get(parent_position), level=task["OutlineLevel"],
            start=_date(task.get("Start")), finish=_date(task.get("Finish")),
            target_start=_date(task.get("BaselineStart")), target_finish=_date(task.get("BaselineFinish")),
            progress=progress, status=status, predecessors=None, successors=None,
            is_external=external,
            source_version_id=_external_uid(task.get("ExternalProjectUid")) if external else version_id,
            external_item_id=_external_uid(task.get("ExternalTaskUid")) if external else None,
        ))
    by_id = {item.id: item for item in items}
    dependencies, external_link_count, link_ids = [], 0, set()
    for link in links:
        uid = _uid(link["Id"])
        if uid in link_ids or link.get("ProjUid") != version_id:
            raise ValueError("Project Server: inconsistent or duplicate link identity")
        link_ids.add(uid)
        first, second = link["TaskStartId"], link["TaskEndId"]
        if first not in by_id or second not in by_id:
            raise ValueError("Project Server: missing dependency endpoint")
        kind, lag = link["DependencyType"], link.get("LinkLag")
        if type(kind) is not int or kind not in LINK_TYPES:
            raise ValueError("Project Server: unsupported dependency type")
        if lag is not None and (type(lag) not in (int, float) or not math.isfinite(lag)):
            raise ValueError("Project Server: invalid dependency lag")
        endpoints = []
        external_link_count += int(by_id[first].is_external or by_id[second].is_external)
        for item_id in (first, second):
            item = by_id[item_id]
            if item.is_external:
                if item.source_version_id is None or item.external_item_id is None:
                    raise ValueError("Project Server: external dependency endpoint has no source identity")
                endpoints.append((item.source_version_id, item.external_item_id))
            else:
                endpoints.append((version_id, item.id))
        dependencies.append(ScheduleDependency(endpoints[0][1], endpoints[1][1], LINK_TYPES[kind], lag,
                                               version_id, True, endpoints[0][0], endpoints[1][0]))
    return ProjectSchedule(version_id, names[version_id], items, dependencies,
        source_system="project_server", metadata={
            "tasks_complete": manifest.get("tasks_complete"), "links_complete": manifest.get("links_complete"),
            "date_timezone": "unspecified",
            "status_origin": "computed_from_progress", "target_date_kind": "baseline_not_necessarily_approved",
            "invalid_progress_count": invalid_progress, "own_item_count": sum(not i.is_external for i in items),
            "external_task_count": sum(i.is_external for i in items), "exported_link_count": len(links),
            "external_link_count": external_link_count,
        })
