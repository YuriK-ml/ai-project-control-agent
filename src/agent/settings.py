"""Local agent preferences, independent of Streamlit and execution state."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from src.adapters.planr.adapter import SCHEDULE_NAMES


def _validate(settings):
    keys = settings["schedules"]
    if not isinstance(keys, list) or not keys or any(not isinstance(key, str) for key in keys):
        raise ValueError("Выберите хотя бы один график.")
    if len(set(keys)) != len(keys):
        raise ValueError("Графики не должны повторяться.")
    for key in keys:
        if key in SCHEDULE_NAMES:
            continue
        if not key.startswith("project_server:"):
            raise ValueError("Неизвестный идентификатор графика.")
        uid = key.split(":", 1)[1]
        if str(UUID(uid)) != uid.lower():
            raise ValueError("Некорректный идентификатор Project Server.")
    if type(settings["interval_hours"]) is not int or settings["interval_hours"] not in (12, 24):
        raise ValueError("Допустимая периодичность: 12 или 24 часа.")
    request = settings.get("analysis_request", "")
    if not isinstance(request, str) or len(request) > 2000:
        raise ValueError("Задача анализа должна содержать не более 2000 символов.")


def load_settings(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        return {"schedules": [], "interval_hours": 24, "analysis_request": ""}
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
        _validate(settings)
        return {"schedules": settings["schedules"], "interval_hours": settings["interval_hours"],
                "analysis_request": settings.get("analysis_request", "")}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Файл настроек агента повреждён или имеет неподдерживаемый формат.") from None


def save_settings(path: Path, schedules: list[str], interval_hours: int, analysis_request: str = "") -> None:
    settings = {"schedules": list(schedules), "interval_hours": interval_hours, "analysis_request": analysis_request}
    _validate(settings)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(settings, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
