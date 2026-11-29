import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional, Sequence
from uuid import uuid4

from src.agent.context import build_context
from src.canonical.model import ProjectSchedule
from src.workflows.model import ControlFinding


def run_agent(
    schedules: Sequence[ProjectSchedule],
    findings: dict[str, list[ControlFinding]],
    as_of_date: date,
    *,
    trace_directory: Optional[Path] = None,
) -> dict:
    """Run three deterministic demonstration steps on already prepared inputs."""
    result = {
        "run_id": str(uuid4()),
        "mode": "demo",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "analysis_date": as_of_date.isoformat(),
        "schedule_count": len(schedules),
        "finding_count": 0,
        "iterations": [],
        "status": "running",
    }
    steps = (
        ("prepare_context", "Подготовлен канонический контекст выбранных графиков."),
        ("summarize_findings", "Подсчитаны переданные результаты обязательных проверок."),
        ("complete_demo", "Демонстрационный цикл завершён."),
    )
    for number, (step, summary) in enumerate(steps, 1):
        try:
            if number == 1:
                context = json.loads(build_context(schedules, findings, as_of_date))
            elif number == 2:
                result["finding_count"] = sum(
                    len(schedule["findings"]) for schedule in context["schedules"]
                )
            result["iterations"].append({
                "iteration": number, "step": step, "status": "completed", "summary": summary,
            })
        except Exception:
            # Exception messages can include private input, so traces record only the step.
            result["iterations"].append({
                "iteration": number, "step": step, "status": "failed",
                "summary": "Не удалось выполнить демонстрационный шаг.",
            })
            result["status"] = "failed"
            break
    else:
        result["status"] = "completed"
    result["finished_at"] = datetime.now(timezone.utc).isoformat()

    directory = (
        Path(trace_directory) if trace_directory is not None
        else Path(__file__).resolve().parents[2] / "data/agent_runs"
    )
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (result["run_id"] + ".json")
    temporary = path.with_suffix(".json.tmp")
    try:
        temporary.write_text(
            json.dumps(result, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return result
