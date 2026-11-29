import json
import logging
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4

from src.agent.result import render_result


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


class RunTrace:
    """One event stream for JSON and optional terminal logging."""

    def __init__(
        self, as_of_date: date, schedule_count: int, finding_count: int,
        directory: Path, terminal_output: bool,
        analysis_request: Optional[str] = None,
    ):
        self.directory = Path(directory)
        self.data = {
            "run_id": str(uuid4()), "mode": "agent",
            "analysis_date": as_of_date.isoformat(),
            "started_at": datetime.now(timezone.utc).isoformat(), "finished_at": None,
            "schedule_count": schedule_count, "finding_count": finding_count,
            "llm_calls": 0, "rag_calls": 0,
            "token_usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            "management_result": None, "technical_events": [], "semantic_events": [],
            "final_answer": "", "status": "running",
        }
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
        self.data["final_answer"] = render_result(self.data["management_result"]) if management_result else ""
        self.data["finished_at"] = datetime.now(timezone.utc).isoformat()
        step = self.data["llm_calls"]
        self.record("technical", step, "run_finished", status=status)
        self.record("semantic", step, "analysis_finished",
                    description=f"Агентный запуск завершён со статусом {status}.")
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / (self.data["run_id"] + ".json")
        temporary = path.with_suffix(".json.tmp")
        try:
            temporary.write_text(
                json.dumps(self.data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
            )
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        self.logger.info("[TRACE] Saved: %s", path.name)
        return self.data
