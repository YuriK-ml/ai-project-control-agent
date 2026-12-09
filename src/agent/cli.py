"""One independent agent run, or a read-only input check. No Streamlit dependency."""

import argparse
import re
import sys
from contextlib import nullcontext
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from src.agent.preparation import prepare_schedule_data
from src.agent.runner import run_agent
from src.agent.scheduler import run_due, direct_run_reservation


def _analysis_date(value):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError()
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("Дата анализа должна быть корректной датой YYYY-MM-DD.") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description="AI Project Control Agent: один запуск без Streamlit.")
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--schedule", nargs="+", help="schedule_01/02/03 или project_server:<GUID>")
    selection.add_argument("--run-due", action="store_true", help="Выполнить наступившие задания из локальных настроек")
    parser.add_argument("--date", type=_analysis_date, default=None, help="Дата YYYY-MM-DD; по умолчанию локальная текущая дата")
    parser.add_argument("--request", default=None, help="Необязательная задача анализа")
    parser.add_argument("--check", action="store_true", help="Проверить графики без LLM и без сохранения запуска")
    args = parser.parse_args(argv)
    if args.run_due and (args.date is not None or args.request is not None or args.check):
        parser.error("--run-due использует только сохранённые параметры заданий.")
    if args.request is not None and len(args.request) > 2000:
        parser.error("Задача анализа должна содержать не более 2000 символов.")
    project_root = Path(__file__).resolve().parents[2]
    if args.run_due:
        try:
            load_dotenv(project_root / ".env")
            results = run_due(project_root)
            print(f"Выполнено заданий: {len(results)}")
            for result in results:
                print(f"{result['name']}: {result['status']}; запуск: {result['run_id'] or 'не создан'}")
            return 1 if any(result["status"] != "completed" for result in results) else 0
        except RuntimeError:
            print("Другой процесс уже обрабатывает задания. Повторный запуск пропущен.", file=sys.stderr)
            return 0
        except Exception as error:
            print(f"Не удалось проверить расписание ({type(error).__name__}).", file=sys.stderr)
            return 2
    args.date = args.date or date.today()
    try:
        with nullcontext() if args.check else direct_run_reservation(project_root):
            try:
                load_dotenv(project_root / ".env")
                schedules, findings = prepare_schedule_data(project_root / "data/fixtures/planr", args.schedule, args.date)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                print(f"Ошибка подготовки графиков ({type(error).__name__}). Проверьте идентификаторы, наличие и структуру локальных JSON.", file=sys.stderr)
                return 2
            if args.check:
                print("Статус: check_ok (без LLM)")
                print("Дата анализа: " + args.date.isoformat())
                for schedule in schedules:
                    print(f"{schedule.name}: элементов {len(schedule.items)}, собственных {len(schedule.own_items)}, "
                          f"отклонений {len(findings[schedule.version_id])}")
                return 0
            try:
                directory = project_root / "data/analysis_runs"
                result = run_agent(schedules, findings, args.date, analysis_request=args.request,
                                   trace_directory=directory, terminal_output=False)
                path = directory / (result["run_id"] + ".json")
                if not path.is_file():
                    raise OSError("Missing run JSON")
                status = result["status"]
                management = result.get("management_result")
                issues = sum(len(p["issues"]) for p in management["projects"]) if management is not None else "не определено"
                print("Статус: " + status)
                print("Графики: " + "; ".join(s.name for s in schedules))
                print("Дата анализа: " + args.date.isoformat())
                print(f"Управленческих проблем: {issues}")
                print(f"LLM-вызовов: {result['metrics']['llm_calls']}; RAG-вызовов: {result['metrics']['rag_calls']}")
                print("Идентификатор запуска: " + result["run_id"])
                print("JSON: " + str(path))
                return 0 if status == "completed" else 1
            except Exception as error:
                print(f"Не удалось выполнить Agent Loop или сохранить JSON ({type(error).__name__}).", file=sys.stderr)
                return 1
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Запуск недоступен ({type(error).__name__}). Проверьте суточный лимит и состояние заданий.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
