import json
import os
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Optional, Sequence

from src.agent.analyzer import MODEL
from src.agent.context import build_context
from src.agent.result import RESULT_SCHEMA, validate_result
from src.agent.tools import TOOLS, execute_tool
from src.agent.trace import RunTrace, safe_text, record_usage
from src.canonical.model import ProjectSchedule
from src.workflows.model import ControlFinding


MAX_LLM_CALLS = 8
MAX_RAG_CALLS = 3


def run_agent(
    schedules: Sequence[ProjectSchedule],
    findings: dict[str, list[ControlFinding]],
    as_of_date: date,
    *,
    trace_directory: Optional[Path] = None,
    terminal_output: bool = True,
    analysis_request: Optional[str] = None,
    output_language: str = "ru",
    job_name: Optional[str] = None,
) -> dict:
    if output_language not in ("ru", "en"):
        raise ValueError("Unsupported output language")
    directory = (
        Path(trace_directory) if trace_directory is not None
        else Path(__file__).resolve().parents[2] / "data/analysis_runs"
    )
    trace = RunTrace(
        as_of_date, len(schedules),
        sum(len(findings.get(schedule.version_id, [])) for schedule in schedules),
        directory, terminal_output, analysis_request=analysis_request,
        schedules=schedules, findings=findings, model=MODEL, output_language=output_language, job_name=job_name,
    )
    status, management_result = "failed", None
    step = 0
    try:
        context = build_context(schedules, findings, as_of_date, analysis_request=analysis_request)
        prompt = (Path(__file__).parent / "prompts/agent_control.txt").read_text(encoding="utf-8")
        prompt += (
            "\n\nЯЗЫК КОНЕЧНОГО РЕЗУЛЬТАТА: "
            + ("английский (English)." if output_language == "en" else "русский.")
            + " Непосредственно формируй на этом языке summary, overall_actions, оценки проектов, "
            "заголовки и описания проблем, изложение фактов, обоснования приоритетов, риски, рекомендации "
            "и управленческие действия. Сохраняй без перевода исходные названия проектов и работ "
            "(в том числе внутри фактов), идентификаторы, WBS, коды, названия нормативных документов "
            "и обозначения пунктов. Не переводи пользовательскую задачу, данные графиков и RAG-фрагменты. "
            "Не меняй JSON-поля и значения перечислений."
        )
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("OPENAI_API_KEY is not set")
        from openai import OpenAI

        # Replay all output items, including encrypted reasoning, in RAM only.
        history = [{"role": "user", "content": context}]
        seen_call_ids = set()
        retrieved_fragments = []
        with OpenAI(api_key=api_key, max_retries=0, timeout=60.0) as client:
            for step in range(1, MAX_LLM_CALLS + 1):
                trace.data["llm_calls"] = step
                trace.record("technical", step, "llm_request", status="started")
                started = perf_counter()
                try:
                    response = client.responses.create(
                        model=MODEL, instructions=prompt, input=list(history),
                        tools=TOOLS, store=False, include=["reasoning.encrypted_content"],
                        text={"format": {"type": "json_schema", "name": "agent_management_result",
                                         "strict": True, "schema": RESULT_SCHEMA}},
                        tool_choice=("none" if step == MAX_LLM_CALLS
                                     or trace.data["rag_calls"] >= MAX_RAG_CALLS else "auto"),
                    )
                except Exception as error:
                    record_usage(trace.data["token_usage"], None, first_call=step == 1)
                    trace.record(
                        "technical", step, "llm_response", status="failed",
                        error_type=type(error).__name__,
                        duration_ms=round((perf_counter() - started) * 1000, 2),
                    )
                    raise
                usage = getattr(response, "usage", None)
                tokens = {
                    key: getattr(usage, key)
                    for key in ("input_tokens", "output_tokens", "total_tokens")
                    if type(getattr(usage, key, None)) is int and getattr(usage, key) >= 0
                }
                record_usage(trace.data["token_usage"], response, first_call=step == 1)
                trace.record(
                    "technical", step, "llm_response", status=response.status,
                    usage=tokens, duration_ms=round((perf_counter() - started) * 1000, 2),
                )
                if response.status != "completed":
                    status = "failed" if response.status == "failed" else "incomplete"
                    break
                calls = [item for item in response.output if item.type == "function_call"]
                history.extend(response.output)
                if not calls:
                    if not response.output_text or not response.output_text.strip():
                        raise ValueError("No final answer")
                    management_result = validate_result(response.output_text, schedules, retrieved_fragments)
                    trace.record(
                        "semantic", step, "management_conclusion",
                        description=f"Проверен структурированный результат: проблем {sum(len(p['issues']) for p in management_result['projects'])}.",
                    )
                    for issue in (issue for project in management_result["projects"] for issue in project["issues"]):
                        trace.record(
                            "semantic", step, "issue_identified", title=issue["title"],
                            priority=issue["priority"], references=issue["references"],
                            recommended_action=safe_text(issue["recommended_action"], 300),
                        )
                    status = "completed"
                    break
                for call in calls:
                    if not isinstance(call.call_id, str) or not call.call_id or call.call_id in seen_call_ids:
                        raise ValueError("Invalid or duplicate call_id")
                    seen_call_ids.add(call.call_id)
                    trace.record(
                        "technical", step, "tool_call", tool=safe_text(call.name, 80),
                        arguments=safe_text(call.arguments, 400),
                        call_id=safe_text(call.call_id, 128), status="started",
                    )
                    started = perf_counter()
                    try:
                        if step == MAX_LLM_CALLS:
                            result = {"status": "failed", "fragments": [], "error": {
                                "type": "call_limit_reached", "message": "Нет запроса для обработки результата инструмента."
                            }}
                        elif call.name == "search_regulations" and trace.data["rag_calls"] >= MAX_RAG_CALLS:
                            result = {"status": "failed", "fragments": [], "error": {
                                "type": "rag_limit_reached", "message": "Лимит RAG исчерпан. Завершите анализ по имеющимся данным."
                            }}
                        else:
                            result = execute_tool(call.name, call.arguments)
                    except Exception as error:
                        if call.name == "search_regulations":
                            trace.data["rag_calls"] += 1
                        result = {
                            "status": "failed", "fragments": [],
                            "error": {
                                "type": "tool_error",
                                "exception_type": type(error).__name__,
                                "message": "Инструмент завершился ошибкой. Нормативные сведения не получены.",
                            },
                        }
                    if "query" in result:
                        if call.name == "search_regulations":
                            trace.data["rag_calls"] += 1
                        trace.record(
                            "semantic", step, "information_search",
                            description="Запрошен поиск корпоративных требований.",
                            query=safe_text(result["query"], 300),
                        )
                    fragments = result["fragments"]
                    if result["status"] == "completed":
                        retrieved_fragments.extend(fragments)
                    sources = list(dict.fromkeys(
                        safe_text(fragment["source"], 200) for fragment in fragments
                    ))
                    trace.record(
                        "technical", step, "tool_result", tool=safe_text(call.name, 80),
                        call_id=safe_text(call.call_id, 128), status=result["status"],
                        error_type=result.get("error", {}).get("type"),
                        exception_type=result.get("error", {}).get("exception_type"),
                        fragment_count=len(fragments), sources=sources,
                        duration_ms=round((perf_counter() - started) * 1000, 2),
                    )
                    trace.record(
                        "semantic", step, "information_received",
                        description=(
                            f"Получено нормативных фрагментов: {len(fragments)}."
                            if result["status"] == "completed"
                            else "Инструмент не предоставил нормативные сведения."
                        ),
                        sources=sources,
                    )
                    history.append({
                        "type": "function_call_output", "call_id": call.call_id,
                        "output": json.dumps(result, ensure_ascii=False),
                    })
                if step == MAX_LLM_CALLS:
                    status = "incomplete"
                    trace.record("technical", step, "call_limit_reached", status=status)
                    break
            else:
                status = "incomplete"
                trace.record("technical", step, "call_limit_reached", status=status)
    except Exception as error:
        trace.record("technical", step, "run_error", status="failed",
                     error_type=type(error).__name__)
        status = "failed"
        management_result = None
    return trace.finish(status, management_result)
