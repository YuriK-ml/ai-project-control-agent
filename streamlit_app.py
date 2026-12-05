import os
from datetime import date
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from src.adapters.planr.adapter import SCHEDULE_NAMES, load_project_schedule, load_schedule_names
from src.adapters.project_server.adapter import (
    load_project_schedule as load_project_server_schedule,
    load_schedule_names as load_project_server_names,
)
from src.agent.analyzer import analyze_project
from src.agent.letters import generate_letters, load_letters
from src.agent.runner import run_agent
from src.agent.result import replace_version_ids
from src.agent.trace import list_runs
from src.workflows.schedule_actuality import check_schedule_actuality


def render_knowledge_base(project_root: Path) -> None:
    with st.expander("База знаний (RAG)"):
        try:
            from src.rag.index import VectorIndex
            from src.rag.search import search

            index = VectorIndex(project_root / "data/chroma_db")
            stats = index.stats()
        except Exception:
            st.error("Не удалось открыть базу знаний. Проверьте зависимости и локальный индекс.")
            return
        if st.button("Построить индекс", key="rag_build"):
            try:
                with st.spinner("Индексируются нормативные документы..."):
                    stats = index.build(project_root / "data/documents")
                st.success(
                    f"Индекс построен. Документов: {stats['documents']}, "
                    f"фрагментов: {stats['chunks']}."
                )
            except Exception:
                st.error("Индексация не выполнена. Проверьте DOCX, зависимости и доступ к OpenAI.")
        st.caption(
            f"Индекс: {'доступен' if stats['available'] else 'отсутствует или пуст'}. "
            f"Фрагментов: {stats['chunks']}."
        )
        query = st.text_input("Запрос к нормативным документам", key="rag_query")
        if st.button("Найти в документах", key="rag_search"):
            try:
                with st.spinner("Поиск нормативных фрагментов..."):
                    results = search(index, query)
                if not results:
                    st.info("Фрагменты не найдены.")
                for result in results:
                    st.caption(result["source"])
                    st.text(result["text"])
            except ValueError as error:
                st.info(str(error))
            except Exception:
                st.error("Поиск недоступен. Проверьте локальный индекс и доступ к OpenAI.")


def render_control_results(schedules, findings) -> None:
    left, right = st.columns(2)
    left.metric("Элементов графика", sum(len(schedule.own_items) for schedule in schedules))
    right.metric("Найдено контрольных отклонений", sum(map(len, findings.values())))

    st.header("Контрольные проверки")
    if any(findings.values()):
        for schedule in schedules:
            if not findings[schedule.version_id]:
                continue
            if len(schedules) > 1:
                st.subheader(schedule.name)
            st.dataframe(
                [
                    {
                        "График": schedule.name,
                        "Код": finding.code,
                        "Название": finding.name,
                        "Окончание (UTC)": finding.finish.date().isoformat() if finding.finish else None,
                        "Прогресс, %": finding.progress,
                        "Статус": finding.status,
                        "Правило": finding.rule_id,
                        "Дней просрочки": finding.days_overdue,
                    }
                    for finding in findings[schedule.version_id]
                ],
                hide_index=True,
                column_config={"График": None},
            )
    else:
        st.info("Контрольные отклонения не выявлены.")


def prepare_schedule_data(fixtures: Path, schedule_keys: list[str], as_of_date: date):
    schedules = [
        load_project_server_schedule(fixtures.parent / "project_server" / key.split(":", 1)[1])
        if key.startswith("project_server:") else load_project_schedule(fixtures / key)
        for key in schedule_keys
    ]
    findings = {
        schedule.version_id: check_schedule_actuality(schedule.items, as_of_date)
        for schedule in schedules
    }
    return schedules, findings


def render_management_result(result: dict) -> None:
    """The same presentation for current manual/agent results and saved reports."""
    projects = result["projects"]
    st.header("Управленческий отчёт")
    st.markdown(replace_version_ids(result["summary"], projects))
    if result["overall_actions"]:
        st.subheader("Общие управленческие действия")
        for action in result["overall_actions"]:
            st.markdown(replace_version_ids(action, projects))
    statuses = {"attention_required": "Требует внимания", "no_significant_issues": "Значимых проблем не выявлено",
                "insufficient_data": "Недостаточно данных"}
    priorities = {"high": "Высокий", "medium": "Средний", "low": "Низкий"}
    for project in projects:
        st.subheader(project["name"])
        st.caption(statuses[project["status"]] + " · Оценка UTC: " + project["assessed_at"])
        st.markdown(replace_version_ids(project["assessment"], projects))
        for issue in sorted(project["issues"], key=lambda issue: list(priorities).index(issue["priority"])):
            st.subheader(issue["title"])
            st.caption("Приоритет: " + priorities[issue["priority"]])
            codes = list(dict.fromkeys(r["code"] or "без кода" for r in issue["references"] if r["item_id"] is not None))
            if codes:
                st.caption("Работы " + ", ".join(codes))
            st.text("Подтверждённые факты")
            for fact in issue["facts"]:
                st.markdown(replace_version_ids(fact, projects))
            for label, field in (("Управленческая оценка", "management_assessment"),
                                 ("Обоснование приоритета", "priority_reason"),
                                 ("Неопределённость", "uncertainty"),
                                 ("Рекомендуемое действие", "recommended_action")):
                if issue[field]:
                    st.text(label)
                    st.markdown(replace_version_ids(issue[field], projects))
            for source in issue["normative_sources"]:
                st.caption(source["source"] + (" — пункт " + source["clause"] if source["clause"] else ""))


def render_analysis_run(run: dict) -> None:
    st.caption("Запуск: " + run["run_id"])
    st.text("Дата анализа: " + run["analysis_date"])
    st.text("Выполнение UTC: " + run["started_at"] + " — " + str(run["finished_at"]))
    st.text("Режим: " + ("Ручной" if run["mode"] == "manual" else "Агентный"))
    st.text("Графики: " + "; ".join(p["name"] for p in run["projects"]))
    if "analysis_request" not in run:
        st.text("Задача анализа не сохранена.")
    elif run["analysis_request"].strip():
        st.text("Задача анализа: " + run["analysis_request"])
    else:
        st.text("Стандартный анализ")
    rag_modes = {"enabled": "Включён", "disabled": "Выключен", "auto": "Автоматический выбор агента"}
    st.text("Режим RAG: " + rag_modes.get(run.get("rag_mode"), "Не сохранён"))
    st.caption(f"Фактических обращений к RAG: {run['metrics']['rag_calls']}")
    if run["status"] != "completed":
        st.warning("Анализ не завершён успешно. Управленческий результат отсутствует.")
        return
    render_management_result(run["management_result"])
    render_letters(run)


def render_letters(run: dict) -> None:
    st.header("Письма по проектам")
    st.caption("Черновики для проверки, копирования и ручной отправки.")
    try:
        saved = load_letters(run)
    except Exception:
        st.error("Не удалось прочитать сохранённые письма. Файл писем и исходный анализ не изменены.")
        return
    if saved is None and st.button("Подготовить письма", key="letters_" + run["run_id"]):
        try:
            with st.spinner("Подготавливаются черновики писем..."):
                saved = generate_letters(run)
            st.rerun()
        except Exception:
            st.error("Не удалось подготовить письма. Результаты анализа сохранены. Повторите попытку.")
            return
    if saved is not None:
        st.caption("Подготовлены UTC: " + saved["prepared_at"])
        for letter in saved["letters"]:
            st.subheader(letter["name"])
            st.code(f"Тема: {letter['subject']}\n\n{letter['body']}", language=None, wrap_lines=True)


def render_archive(directory: Path) -> None:
    st.header("Архив анализов")
    runs, errors = list_runs(directory)
    for error in errors:
        st.warning("Не удалось открыть файл архива: " + error)
    if not runs:
        st.info("Сохранённых анализов пока нет.")
        return
    by_id = {run["run_id"]: run for run in runs}

    def label(run_id):
        run = by_id[run_id]
        mode = "Ручной" if run["mode"] == "manual" else "Агентный"
        return f"{run['started_at']} · {mode} · " + "; ".join(p["name"] for p in run["projects"])

    selected = st.selectbox("Сохранённый анализ", list(by_id), format_func=label)
    render_analysis_run(by_id[selected])


def main() -> None:
    project_root = Path(__file__).resolve().parent
    load_dotenv(project_root / ".env")
    fixtures = project_root / "data/fixtures/planr"
    st.set_page_config(page_title="AI Project Control Agent")
    st.title("AI Project Control Agent")
    st.caption("Интеллектуальный контроль исполнения проекта")
    st.image(str(project_root / "assets/project_control_hero.png"), width="stretch")
    view = st.radio("Просмотр", ("Новый анализ", "Архив анализов"), horizontal=True)
    if view == "Архив анализов":
        render_archive(project_root / "data/analysis_runs")
        return
    render_knowledge_base(project_root)
    try:
        server_names = load_project_server_names(fixtures.parent / "project_server")
    except (OSError, ValueError, KeyError, TypeError):
        st.error("Не удалось прочитать локальный каталог Project Server.")
        server_names = {}
    if not any((fixtures / key).is_dir() for key in SCHEDULE_NAMES) and not server_names:
        st.info("Графики в data/fixtures/planr не найдены.")
        return
    if "schedule_names" not in st.session_state:
        st.session_state["schedule_names"] = load_schedule_names(fixtures)
    names = {key: name for key, name in st.session_state["schedule_names"].items() if (fixtures / key).is_dir()}
    names.update({"project_server:" + uid: name for uid, name in server_names.items()})
    keys = st.multiselect("Графики", list(names), default=["schedule_01"] if (fixtures / "schedule_01").is_dir() else [], format_func=names.__getitem__)
    day = st.date_input("Дата анализа", value=date.today())
    request = st.text_area("Задача для анализа (необязательно)", value="", max_chars=2000)
    manual, agent = st.columns(2)
    with manual:
        st.subheader("Ручной анализ")
        use_rag = st.checkbox("Использовать RAG (корпоративные регламенты)", value=True)
        start_manual = st.button("Провести анализ", type="primary", disabled=not keys)
    with agent:
        st.subheader("Агентный контроль")
        st.caption("LLM самостоятельно выбирает инструменты. Максимум 8 обращений к LLM.")
        terminal = st.checkbox("Выводить трассу в терминал", value=True)
        start_agent = st.button("Агентный контроль (экспериментальный)", disabled=not keys)
    selection = (tuple(sorted(keys)), day, use_rag, request)
    agent_selection = (tuple(sorted(keys)), day, request)
    for state, current in (("project_analysis", selection), ("agent_run", agent_selection)):
        saved = st.session_state.get(state)
        if saved is not None and saved["selection"] != current:
            st.session_state.pop(state, None)
    if not keys:
        return
    if start_manual or start_agent:
        mode = "manual" if start_manual else "agent"
        st.session_state["active_mode"] = mode
        state = "project_analysis" if start_manual else "agent_run"
        st.session_state.pop(state, None)
        try:
            with st.spinner("Выполняется анализ..."):
                schedules, findings = prepare_schedule_data(fixtures, keys, day)
                if start_manual:
                    run = analyze_project(schedules, findings, day, use_rag=use_rag, analysis_request=request)
                else:
                    run = run_agent(schedules, findings, day, terminal_output=terminal, analysis_request=request)
            st.session_state[state] = {"selection": selection if start_manual else agent_selection,
                                       "result": run}
        except Exception as error:
            st.error(str(error) if isinstance(error, (ValueError, RuntimeError)) else "Анализ или сохранение не выполнены.")
            return
    mode = st.session_state.get("active_mode", "manual")
    saved = st.session_state.get("project_analysis" if mode == "manual" else "agent_run")
    if saved is None:
        return
    render_analysis_run(saved["result"])


if __name__ == "__main__":
    main()
