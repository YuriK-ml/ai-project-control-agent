import json
import logging
import os
import re
import math
from contextlib import ExitStack
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4, UUID
from dataclasses import asdict
from dataclasses import fields

from src.agent.result import check_utc, validate_saved_result
from src.workflows.model import ControlFinding


def safe_text(value: str, limit: Optional[int] = 400) -> str:
    """Redact credentials before truncating untrusted public output."""
    text = value
    for name, secret in os.environ.items():
        if len(secret) >= 8 and any(part in name.upper() for part in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(
        r"sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{20,}|Bearer\s+[^\s\"']+",
        "[REDACTED]", text,
    )
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text)
    if limit is not None and len(text) > limit:
        return text[:limit] + "…"
    return text


def _safe_value(value):
    if isinstance(value, str):
        return safe_text(value, None)
    if isinstance(value, list):
        return [_safe_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _safe_value(item) for key, item in value.items()}
    return value


def new_run(mode, schedules, findings, as_of_date, model, *, analysis_request=None, rag_mode=None,
            output_language="ru", job_name=None):
    if output_language not in ("ru", "en"):
        raise ValueError("Invalid output language")
    if job_name is not None and (not isinstance(job_name, str) or not job_name.strip() or len(job_name) > 200):
        raise ValueError("Invalid job name")
    return {
        "run_id": str(uuid4()), "mode": mode, "analysis_date": as_of_date.isoformat(),
        "analysis_request": analysis_request if analysis_request is not None else "",
        "output_language": output_language,
        **({"job_name": job_name} if job_name is not None else {}),
        "rag_mode": rag_mode if rag_mode is not None else ("auto" if mode == "agent" else "disabled"),
        "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None,
        "status": "running", "projects": [
            {"version_id": s.version_id, "name": s.name, "source_system": s.source_system, "metadata": s.metadata}
            for s in schedules
        ],
        "management_result": None,
        "control_findings": {s.version_id: [asdict(f) for f in findings.get(s.version_id, [])] for s in schedules},
        "metrics": {"llm_calls": 0, "rag_calls": 0, "input_tokens": None, "output_tokens": None,
                    "total_tokens": None, "model": model, "duration_seconds": None,
                    "token_scope": "LLM responses only; embedding tokens are not included"},
        "technical_events": [], "semantic_events": [],
    }


def record_usage(metrics, response, *, first_call=True):
    usage = getattr(response, "usage", None)
    for key in ("input_tokens", "output_tokens", "total_tokens"):
        value = getattr(usage, key, None)
        if type(value) is not int or value < 0:
            metrics[key] = None
        elif first_call or metrics[key] is not None:
            metrics[key] = (metrics[key] or 0) + value


def save_run(data, directory):
    data["finished_at"] = datetime.now(timezone.utc).isoformat()
    data["metrics"]["duration_seconds"] = (
        datetime.fromisoformat(data["finished_at"]) - datetime.fromisoformat(data["started_at"])
    ).total_seconds()
    # ISO serialization also preserves all deterministic finding fields without recalculation.
    data = json.loads(json.dumps(_safe_value(data), ensure_ascii=False,
                                 default=lambda value: value.isoformat()))
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (data["run_id"] + ".json")
    temporary = path.with_suffix(".json.tmp")
    from src.mail.storage import file_lock
    with file_lock(path):
        try:
            with temporary.open("w", encoding="utf-8") as file:
                file.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return data


def load_run(path: Path) -> dict:
    """Read only the current archive format, without source data or API access."""
    def unique_object(pairs):
        value = {}
        for key, child in pairs:
            if key in value:
                raise ValueError("Duplicate archive field")
            value[key] = child
        return value

    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        expected = {"run_id", "mode", "analysis_date", "started_at", "finished_at", "status",
                    "projects", "management_result", "control_findings", "metrics",
                    "technical_events", "semantic_events"}
        if not isinstance(data, dict) or not expected <= set(data) or set(data) - expected - {"analysis_request", "rag_mode", "output_language", "job_name"}:
            raise ValueError("Unsupported archive format")
        if "job_name" in data and (not isinstance(data["job_name"], str) or not data["job_name"].strip() or len(data["job_name"]) > 200):
            raise ValueError("Invalid job name")
        if data.get("output_language", "ru") not in ("ru", "en"):
            raise ValueError("Invalid output language")
        if "analysis_request" in data and not isinstance(data["analysis_request"], str):
            raise ValueError("Invalid analysis request")
        if "rag_mode" in data and data["rag_mode"] not in (
            ("auto",) if data["mode"] == "agent" else ("enabled", "disabled")
        ):
            raise ValueError("Invalid RAG mode")
        UUID(data["run_id"])
        if Path(path).stem != data["run_id"] or data["mode"] not in ("manual", "agent"):
            raise ValueError("Invalid run identity")
        date.fromisoformat(data["analysis_date"])
        for key in ("started_at", "finished_at"):
            check_utc(data[key])
        if datetime.fromisoformat(data["finished_at"]) < datetime.fromisoformat(data["started_at"]):
            raise ValueError("Invalid run interval")
        if data["status"] not in ("completed", "failed", "incomplete"):
            raise ValueError("Invalid run status")
        if not isinstance(data["projects"], list) or not data["projects"]:
            raise ValueError("Missing projects")
        for project in data["projects"]:
            if not {"version_id", "name"} <= set(project) or set(project) - {"version_id", "name", "source_system", "metadata"}:
                raise ValueError("Invalid project metadata fields")
            if any(not isinstance(project[k], str) or not project[k].strip() for k in ("version_id", "name")):
                raise ValueError("Invalid project metadata")
            if "source_system" in project and project["source_system"] not in ("planr", "project_server"):
                raise ValueError("Invalid source system")
            if "metadata" in project and not isinstance(project["metadata"], dict):
                raise ValueError("Invalid source metadata")
        versions = [p["version_id"] for p in data["projects"]]
        if len(set(versions)) != len(versions):
            raise ValueError("Duplicate project metadata")
        if data["status"] == "completed":
            validate_saved_result(data["management_result"])
            if [{"version_id": p["version_id"], "name": p["name"]}
                for p in data["management_result"]["projects"]] != [
                    {"version_id": p["version_id"], "name": p["name"]} for p in data["projects"]
                ]:
                raise ValueError("Result does not match run projects")
        elif data["management_result"] is not None:
            raise ValueError("Unsuccessful run must not publish management conclusions")
        if not isinstance(data["control_findings"], dict) or set(data["control_findings"]) != set(versions):
            raise ValueError("Invalid findings scope")
        finding_fields = {field.name for field in fields(ControlFinding)}
        source_by_version = {p["version_id"]: p.get("source_system") for p in data["projects"]}
        for version_id, findings in data["control_findings"].items():
            if not isinstance(findings, list):
                raise ValueError("Invalid findings")
            for finding in findings:
                if not isinstance(finding, dict) or set(finding) != finding_fields:
                    raise ValueError("Invalid finding fields")
                if not all(isinstance(finding[k], str) for k in ("rule_id", "item_id", "type", "message")):
                    raise ValueError("Invalid finding identity")
                for key in ("code", "name", "status"):
                    if finding[key] is not None and not isinstance(finding[key], str):
                        raise ValueError("Invalid finding text")
                if finding["finish"] is not None:
                    if source_by_version[version_id] == "project_server":
                        datetime.fromisoformat(finding["finish"])
                    else:
                        check_utc(finding["finish"])
                if type(finding["progress"]) not in (int, float) or not math.isfinite(finding["progress"]):
                    raise ValueError("Invalid finding progress")
                if finding["days_overdue"] is not None and type(finding["days_overdue"]) is not int:
                    raise ValueError("Invalid finding delay")
        metrics = data["metrics"]
        if set(metrics) != {"llm_calls", "rag_calls", "input_tokens", "output_tokens", "total_tokens",
                            "model", "duration_seconds", "token_scope"}:
            raise ValueError("Invalid metrics")
        for key in ("llm_calls", "rag_calls", "input_tokens", "output_tokens", "total_tokens"):
            value = metrics[key]
            if value is None and key.endswith("tokens"):
                continue
            if type(value) is not int or value < 0:
                raise ValueError("Invalid count")
        if not isinstance(metrics["model"], str) or not isinstance(metrics["token_scope"], str):
            raise ValueError("Missing metric context")
        duration = metrics["duration_seconds"]
        if type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0:
            raise ValueError("Invalid duration")
        for key in ("technical_events", "semantic_events"):
            if not isinstance(data[key], list) or any(not isinstance(e, dict) for e in data[key]):
                raise ValueError("Invalid events")
        return data
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        raise ValueError("Файл анализа повреждён или имеет неподдерживаемый формат.") from None


def list_runs(directory: Path) -> tuple[list[dict], list[str]]:
    runs, errors = [], []
    try:
        paths = list(Path(directory).glob("*.json"))
    except OSError:
        return [], ["Не удалось прочитать каталог архива."]
    for path in paths:
        try:
            runs.append(load_run(path))
        except ValueError:
            errors.append(path.name)
    runs.sort(key=lambda run: datetime.fromisoformat(run["started_at"]), reverse=True)
    return runs, errors


def delete_runs(run_ids, directory, *, letters_directory=None, actions_directory=None):
    """Explicit archive deletion; acquire every lock before removing any file."""
    from src.agent.letters import _draft_lock
    from src.mail.storage import file_lock, run_path

    directory = Path(directory)
    run_ids = sorted(set(run_ids))
    letters_directory = Path(letters_directory) if letters_directory is not None else directory.parent / "analysis_letters"
    actions_directory = Path(actions_directory) if actions_directory is not None else directory.parent / "letter_actions"
    targets = []
    with ExitStack() as locks:
        for run_id in run_ids:
            path = run_path(run_id, directory)
            letters_path = run_path(run_id, letters_directory)
            actions_path = run_path(run_id, actions_directory)
            locks.enter_context(file_lock(path))
            locks.enter_context(_draft_lock(letters_path))
            locks.enter_context(file_lock(actions_path))
            for candidate in (path, letters_path, actions_path):
                if candidate.is_symlink() or candidate.with_suffix(".json.tmp").exists():
                    raise RuntimeError("Файлы отчёта сейчас недоступны для удаления. Повторите просмотр позже.")
            load_run(path)
            targets.extend((letters_path, actions_path, path))
        for path in targets:
            path.unlink(missing_ok=True)
    return len(run_ids)


class RunTrace:
    """One event stream for JSON and optional terminal logging."""

    def __init__(
        self, as_of_date: date, schedule_count: int, finding_count: int,
        directory: Path, terminal_output: bool,
        analysis_request: Optional[str] = None,
        schedules=(), findings=None, model=None, output_language="ru", job_name=None,
    ):
        self.directory = Path(directory)
        self.data = {
            "run_id": str(uuid4()), "mode": "agent",
            "analysis_date": as_of_date.isoformat(),
            "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None,
            "schedule_count": schedule_count, "finding_count": finding_count,
            "llm_calls": 0, "rag_calls": 0,
            "token_usage": {"input_tokens": None, "output_tokens": None, "total_tokens": None},
            "management_result": None, "technical_events": [], "semantic_events": [],
            "status": "running",
        }
        self.inputs = new_run("agent", schedules, findings or {}, as_of_date, model,
                              analysis_request=analysis_request, rag_mode="auto", output_language=output_language,
                              job_name=job_name)
        self.inputs.update({key: self.data[key] for key in ("run_id", "started_at")})
        self.logger = logging.Logger("project_agent_run", level=logging.INFO)
        self.logger.propagate = False
        if terminal_output:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(message)s"))
            self.logger.addHandler(handler)
        else:
            self.logger.addHandler(logging.NullHandler())
        self.record("technical", 0, "run_started", status="running",
                    run_id=self.data["run_id"], schedules=schedule_count, findings=finding_count)
        self.record(
            "semantic", 0, "task_started",
            description=(
                f"Начат совместный контроль {schedule_count} графиков на {as_of_date.isoformat()}. "
                f"Получено обязательных отклонений: {finding_count}."
            ),
            **({
                "analysis_request_present": True,
                "analysis_request": safe_text(analysis_request, 300),
            } if isinstance(analysis_request, str) and analysis_request.strip() else {}),
        )

    def record(self, channel: str, step: int, event: str, **details) -> None:
        record = _safe_value({
            "step": step, "event": event,
            "timestamp": datetime.now(timezone.utc).isoformat(), **details,
        })
        self.data[channel + "_events"].append(record)
        preview = {
            key: safe_text(str(value), 240)
            for key, value in record.items() if key not in ("step", "event", "timestamp")
        }
        prefix = "[AGENT]" if step == 0 else f"[STEP {step}]"
        self.logger.info("%s %s %s", prefix, event, json.dumps(preview, ensure_ascii=False))

    def finish(self, status: str, management_result: Optional[dict] = None) -> dict:
        self.data["status"] = status
        self.data["management_result"] = _safe_value(management_result)
        self.data["finished_at"] = datetime.now(timezone.utc).isoformat()
        step = self.data["llm_calls"]
        self.record("technical", step, "run_finished", status=status)
        self.record("semantic", step, "analysis_finished",
                    description=f"Агентный запуск завершён со статусом {status}.")
        saved = self.inputs
        saved.update({key: self.data[key] for key in (
            "status", "management_result", "technical_events", "semantic_events"
        )})
        saved["metrics"].update(llm_calls=self.data["llm_calls"], rag_calls=self.data["rag_calls"],
                                **self.data["token_usage"])
        result = save_run(saved, self.directory)
        self.logger.info("[TRACE] Saved: %s.json", result["run_id"])
        return result
