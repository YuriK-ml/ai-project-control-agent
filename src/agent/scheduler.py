"""Sequential, persistent interval checks using the existing agent. No background loop."""

import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from src.agent.preparation import prepare_schedule_data
from src.agent.runner import run_agent
from src.agent.settings import load_settings, save_settings, settings_lock, _write_json, _validate_job


DAILY_RUN_LIMIT = 10


class DailyRunLimitError(ValueError):
    """The shared daily budget is exhausted; no analysis may start."""


def daily_usage(state, now=None):
    today = (now if now is not None else _now()).astimezone(ZoneInfo("Europe/Moscow")).date().isoformat()
    saved = state.get("daily_usage", {})
    used = saved.get("count", 0) if saved.get("date") == today else 0
    return {"date": today, "count": used, "remaining": DAILY_RUN_LIMIT - used}


def _pause_active_jobs(root, jobs, state):
    if any(job["enabled"] for job in jobs):
        for job in jobs:
            job["enabled"] = False
        save_settings(root / "data/agent_settings.json", jobs)
    for entry in state["jobs"].values():
        entry.update(enabled=False, next_run_at=None)
    _write_json(root / "data/agent_schedule_state.json", state)


def _refresh_daily_usage(root, jobs, state, now):
    saved = state.get("daily_usage")
    # Finish a possibly interrupted pause BEFORE rolling the budget to a new day.
    if saved and saved["count"] >= DAILY_RUN_LIMIT:
        _pause_active_jobs(root, jobs, state)
    current = daily_usage(state, now)
    if saved and saved["date"] != current["date"]:
        state["daily_usage"] = {"date": current["date"], "count": 0}
        _write_json(root / "data/agent_schedule_state.json", state)
    return current


def _reserve_daily_run(root, jobs, state, now):
    usage = _refresh_daily_usage(root, jobs, state, now)
    if usage["remaining"] == 0:
        raise DailyRunLimitError("Суточный лимит запусков исчерпан.")
    state["daily_usage"] = {"date": usage["date"], "count": usage["count"] + 1}
    # Durable reservation first. A failed/interrupted attempt never refunds it.
    _write_json(root / "data/agent_schedule_state.json", state)
    if state["daily_usage"]["count"] == DAILY_RUN_LIMIT:
        _pause_active_jobs(root, jobs, state)


@contextmanager
def direct_run_reservation(root):
    """Apply the same budget and OS lock to the standalone CLI, without a job."""
    root = Path(root)
    with settings_lock(root):
        jobs = load_settings(root / "data/agent_settings.json")["jobs"]
        state = load_state(root)
        _sync(jobs, state, _now())
        _reserve_daily_run(root, jobs, state, _now())
        yield


def _now():
    return datetime.now(timezone.utc)


def _stamp(value):
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() != timedelta(0):
        raise ValueError("Состояние расписания должно содержать время UTC.")
    return moment


def load_state(root: Path) -> dict:
    path = Path(root) / "data/agent_schedule_state.json"
    if not path.exists():
        return {"jobs": {}}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if "daily_usage" in state:
            usage = state["daily_usage"]
            if not isinstance(usage, dict) or set(usage) != {"date", "count"}:
                raise ValueError()
            if date.fromisoformat(usage["date"]).isoformat() != usage["date"]:
                raise ValueError()
            if type(usage["count"]) is not int or not 0 <= usage["count"] <= DAILY_RUN_LIMIT:
                raise ValueError()
        for key, entry in state["jobs"].items():
            if str(UUID(key)) != key or type(entry["enabled"]) is not bool:
                raise ValueError()
            if type(entry["interval_hours"]) is not int or entry["interval_hours"] not in (1, 3, 12, 24):
                raise ValueError()
            if entry["status"] not in ("never", "running", "completed", "failed", "incomplete", "interrupted"):
                raise ValueError()
            for field in ("last_started_at", "last_finished_at", "next_run_at"):
                if entry[field] is not None:
                    _stamp(entry[field])
            if entry["run_id"] is not None and str(UUID(entry["run_id"])) != entry["run_id"]:
                raise ValueError()
        return state
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Не удалось прочитать состояние расписания. Автоматический запуск остановлен.") from None


def _sync(jobs, state, now):
    state["jobs"] = {key: value for key, value in state["jobs"].items() if key in {j["id"] for j in jobs}}
    for job in jobs:
        entry = state["jobs"].get(job["id"])
        changed = entry is None or any(entry[k] != job[k] for k in ("enabled", "interval_hours"))
        if entry is None:
            entry = {"last_started_at": None, "last_finished_at": None, "status": "never", "run_id": None,
                     "error_type": None, "next_run_at": None}
            state["jobs"][job["id"]] = entry
        if entry["status"] == "running":
            # The process lock is held: a persisted running state came from an interrupted process.
            entry.update(status="interrupted", last_finished_at=now.isoformat(), error_type="InterruptedRun")
            changed = True
        entry.update(enabled=job["enabled"], interval_hours=job["interval_hours"])
        if changed:
            entry["next_run_at"] = (now + timedelta(hours=job["interval_hours"])).isoformat() if job["enabled"] else None


def save_job(root: Path, *, name, schedules, interval_hours, analysis_request="", enabled=False, job_id=None,
             output_language="ru"):
    root = Path(root)
    with settings_lock(root):
        settings = load_settings(root / "data/agent_settings.json")
        jobs = settings["jobs"]
        if job_id is not None and job_id not in {job["id"] for job in jobs}:
            raise ValueError("Задание не найдено.")
        job = {"id": job_id or str(uuid4()), "name": name, "schedules": list(schedules),
               "interval_hours": interval_hours, "analysis_request": analysis_request, "enabled": enabled,
               "output_language": output_language}
        updated = [job if old["id"] == job["id"] else old for old in jobs] if job_id else jobs + [job]
        state = load_state(root)
        # Validate before touching state or configuration.
        _validate_job(job)
        usage = _refresh_daily_usage(root, jobs, state, _now())
        if enabled and usage["remaining"] == 0:
            raise DailyRunLimitError("Суточный лимит запусков исчерпан.")
        _sync(updated, state, _now())
        save_settings(root / "data/agent_settings.json", updated)
        _write_json(root / "data/agent_schedule_state.json", state)
        return job["id"]


def delete_job(root: Path, job_id: str):
    root = Path(root)
    with settings_lock(root):
        jobs = load_settings(root / "data/agent_settings.json")["jobs"]
        if job_id not in {job["id"] for job in jobs}:
            raise ValueError("Задание не найдено.")
        jobs = [job for job in jobs if job["id"] != job_id]
        state = load_state(root)
        _sync(jobs, state, _now())
        save_settings(root / "data/agent_settings.json", jobs)
        _write_json(root / "data/agent_schedule_state.json", state)


def run_due(root: Path, *, job_id=None) -> list[dict]:
    """One pass. job_id is an explicit manual run, including a paused job."""
    root = Path(root)
    with settings_lock(root):
        jobs = load_settings(root / "data/agent_settings.json")["jobs"]
        if job_id is not None and job_id not in {job["id"] for job in jobs}:
            raise ValueError("Задание не найдено.")
        if not jobs:
            return []
        state = load_state(root)
        usage = _refresh_daily_usage(root, jobs, state, _now())
        if usage["remaining"] == 0:
            if job_id is not None:
                raise DailyRunLimitError("Суточный лимит запусков исчерпан.")
            return []
        _sync(jobs, state, _now())
        state_path = root / "data/agent_schedule_state.json"
        _write_json(state_path, state)
        results = []
        for job in jobs:
            entry = state["jobs"][job["id"]]
            now = _now()
            if job_id is not None:
                if job["id"] != job_id:
                    continue
            elif not job["enabled"] or entry["next_run_at"] is None or _stamp(entry["next_run_at"]) > now:
                continue
            entry.update(status="running", last_started_at=now.isoformat(), last_finished_at=None,
                         run_id=None, error_type=None)
            entry["next_run_at"] = (now + timedelta(hours=job["interval_hours"])).isoformat() if job["enabled"] else None
            _reserve_daily_run(root, jobs, state, now)
            try:
                day = date.today()
                schedules, findings = prepare_schedule_data(root / "data/fixtures/planr", job["schedules"], day)
                result = run_agent(schedules, findings, day, analysis_request=job["analysis_request"],
                                   job_name=job["name"],
                                   output_language=job.get("output_language", "ru"),
                                   trace_directory=root / "data/analysis_runs", terminal_output=False)
                run_id = result["run_id"]
                if str(UUID(run_id)) != run_id or not (root / "data/analysis_runs" / (run_id + ".json")).is_file():
                    raise ValueError("Результат не сохранён.")
                status = result["status"]
                if status not in ("completed", "failed", "incomplete"):
                    raise ValueError("Незавершённый результат.")
                entry.update(status=status, run_id=run_id)
            except Exception as error:
                entry.update(status="failed", error_type=type(error).__name__)
            finished = _now()
            entry["last_finished_at"] = finished.isoformat()
            entry["next_run_at"] = (finished + timedelta(hours=job["interval_hours"])).isoformat() if job["enabled"] else None
            _write_json(state_path, state)
            results.append({"job_id": job["id"], "name": job["name"], "status": entry["status"], "run_id": entry["run_id"]})
        return results
