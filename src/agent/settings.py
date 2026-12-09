"""Local agent preferences, independent of Streamlit and execution state."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID
from contextlib import contextmanager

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
    if type(settings["interval_hours"]) is not int or settings["interval_hours"] not in (1, 3, 12, 24):
        raise ValueError("Допустимая периодичность: 1, 3, 12 или 24 часа.")
    request = settings.get("analysis_request", "")
    if settings.get("output_language", "ru") not in ("ru", "en"):
        raise ValueError("Допустимый язык отчёта: ru или en.")
    if not isinstance(request, str) or len(request) > 2000:
        raise ValueError("Задача анализа должна содержать не более 2000 символов.")


def _validate_job(job):
    if "analysis_request" not in job:
        raise ValueError("В задании отсутствует текст задачи анализа.")
    if str(UUID(job["id"])) != job["id"]:
        raise ValueError("Некорректный идентификатор задания.")
    if not isinstance(job["name"], str) or not job["name"].strip() or len(job["name"]) > 200:
        raise ValueError("Укажите название задания длиной до 200 символов.")
    if type(job["enabled"]) is not bool:
        raise ValueError("Некорректное состояние задания.")
    _validate(job)


def load_settings(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        return {"jobs": []}
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
        if "jobs" not in settings:
            _validate(settings)
            # Never silently enable or rewrite a legacy single-job configuration.
            return {"jobs": [], "legacy": settings}
        jobs = settings["jobs"]
        if not isinstance(jobs, list):
            raise ValueError()
        for job in jobs:
            _validate_job(job)
        if len({job["id"] for job in jobs}) != len(jobs):
            raise ValueError()
        return {"jobs": jobs}
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Файл настроек агента повреждён или имеет неподдерживаемый формат.") from None


def save_settings(path: Path, jobs: list[dict]) -> None:
    for job in jobs:
        _validate_job(job)
    if len({job["id"] for job in jobs}) != len(jobs):
        raise ValueError("Повторяющиеся задания.")
    _write_json(path, {"jobs": jobs})


def _write_json(path, settings):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=path.stem + ".", suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            json.dump(settings, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@contextmanager
def settings_lock(root: Path):
    """One OS lock for settings edits and sequential runs; released on process exit."""
    path = Path(root) / "data/agent_settings.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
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
            raise RuntimeError("Агент или настройки уже обрабатываются другим процессом. Повторите позже.") from None
        try:
            yield
        finally:
            file.seek(0)
            if os.name == "nt":
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file.fileno(), fcntl.LOCK_UN)
