import os
from datetime import date
from pathlib import Path
from time import monotonic

import streamlit as st
from dotenv import load_dotenv

from src.adapters.planr.adapter import SCHEDULE_NAMES, load_schedule_names
from src.adapters.project_server.adapter import (
    load_schedule_names as load_project_server_names,
)
from src.agent.analyzer import analyze_project
from src.agent.letters import generate_letters, load_letters
from src.agent.result import replace_version_ids
from src.agent.trace import list_runs, load_run
from src.agent.preparation import prepare_schedule_data
from src.agent.settings import load_settings
from src.agent.scheduler import save_job, delete_job, load_state, run_due
from src.mail.actions import load_actions, record_decision, approve_and_send, is_editable
from src.mail.recipients import load_recipients, save_recipient
from src.mail.smtp import smtp_settings
from src.presentation import format_moscow_time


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
        st.caption(statuses[project["status"]] + " · Оценка: " + format_moscow_time(project.get("assessed_at")))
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
    st.text("Выполнение: " + format_moscow_time(run.get("started_at")) + " — " + format_moscow_time(run.get("finished_at")))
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
        st.caption("Подготовлены: " + format_moscow_time(saved.get("prepared_at")))
        render_letter_actions(run, saved)


def render_recipient_directory():
    try:
        recipients = load_recipients()
    except ValueError as error:
        st.error(str(error))
        return []
    with st.expander("Справочник адресатов", expanded=False):
        if recipients:
            st.dataframe([{"ФИО": r["name"], "Email": r["email"]} for r in recipients], hide_index=True)
        by_id = {r["id"]: r for r in recipients}
        selected = st.selectbox("Запись справочника", [None] + list(by_id), key="mail_directory_edit",
                                format_func=lambda key: "Новый адресат" if key is None else by_id[key]["name"])
        current = by_id.get(selected, {"name": "", "email": ""})
        suffix = selected or "new"
        name = st.text_input("ФИО", value=current["name"], key="mail_directory_name_" + suffix)
        email = st.text_input("Email", value=current["email"], key="mail_directory_email_" + suffix)
        if st.button("Сохранить адресата", key="mail_directory_save"):
            try:
                save_recipient(name, email, recipient_id=selected)
                st.rerun()
            except (ValueError, RuntimeError, OSError):
                st.error("Не удалось сохранить адресата. Проверьте ФИО, один email и доступность файла справочника.")
    return recipients


def render_letter_actions(run, drafts):
    try:
        actions = load_actions(run, drafts)
    except (ValueError, RuntimeError, OSError) as error:
        st.error(str(error))
        return
    recipients = render_recipient_directory()
    by_id = {r["id"]: r for r in recipients}
    try:
        smtp_settings()
        smtp_ready = True
    except ValueError as error:
        smtp_ready = False
        st.info("Отправка недоступна. " + str(error) + " Просмотр и сохранение решений доступны.")
    sources = {p["version_id"]: p.get("source_system") for p in run["projects"]}
    names = {l["version_id"]: l["name"] for l in drafts["letters"]}
    labels = {"draft": "Черновик", "deferred": "Отложено", "rejected": "Отклонено",
              "sending": "Отправка начата; результат требует ручной проверки",
              "sent": "SMTP-сервер принял письмо; доставка получателю не подтверждена",
              "send_failed": "Отправка не выполнена. Можно исправить причину и повторить",
              "send_unknown": "Результат отправки неопределён. Требуется ручная проверка; повторная отправка заблокирована"}
    for letter in actions["letters"]:
        version = letter["version_id"]
        key = run["run_id"] + "_" + version
        st.subheader(names[version])
        st.caption("Источник: " + {"planr": "PLAN-R", "project_server": "Microsoft Project Server"}.get(sources[version], "не сохранён"))
        editable = is_editable(letter)
        status = labels[letter["state"]]
        if letter["state"] == "send_failed" and not editable:
            status = "Безопасность повторной отправки не подтверждена. Требуется ручная проверка; повтор заблокирован"
        st.text("Состояние: " + status)
        if letter["decided_at"]:
            st.caption("Решение: " + format_moscow_time(letter["decided_at"]))
        attempts = letter.get("previous_attempts", []) + ([letter["send_attempt"]] if letter["send_attempt"] else [])
        for attempt in attempts:
            st.caption("Попытка SMTP: " + format_moscow_time(attempt.get("started_at")) + " · результат: " + attempt["result"])
            if attempt["finished_at"]:
                st.caption("Результат зафиксирован: " + format_moscow_time(attempt["finished_at"]))
            if attempt["error_type"]:
                st.caption("Тип ошибки: " + attempt["error_type"])
        if not editable:
            if letter["recipient_id"]:
                st.text("Адресат: " + letter["recipient_name"] + " — " + letter["recipient_email"])
            st.code(f"Тема: {letter['subject']}\n\n{letter['body']}", language=None, wrap_lines=True)
            continue
        subject = st.text_input("Тема письма", value=letter["subject"], key="mail_subject_" + key)
        body = st.text_area("Текст письма", value=letter["body"], height=240, key="mail_body_" + key)
        options = [None] + list(by_id)
        selected = st.selectbox("Получатель", options,
                                index=options.index(letter["recipient_id"]) if letter["recipient_id"] in options else 0,
                                format_func=lambda value: "Выберите адресата" if value is None else by_id[value]["name"],
                                key="mail_recipient_" + key)
        st.caption("Email: " + by_id[selected]["email"] if selected else "Адресат не выбран")
        defer, reject, send = st.columns(3)
        with defer:
            deferred = st.button("Отложить", key="mail_defer_" + key)
        with reject:
            rejected = st.button("Отклонить", key="mail_reject_" + key)
        with send:
            approved = st.button("Повторить отправку" if attempts else "Согласовать и отправить", key="mail_send_" + key,
                                 disabled=not smtp_ready or selected is None or not subject.strip() or not body.strip())
        if deferred or rejected or approved:
            try:
                if approved:
                    approve_and_send(run, drafts, version, subject, body, selected)
                else:
                    record_decision(run, drafts, version, subject, body, selected, "deferred" if deferred else "rejected")
                st.rerun()
            except (ValueError, RuntimeError, OSError):
                st.error("Действие не завершено. Обновите просмотр и проверьте сохранённое состояние; не повторяйте отправку при неопределённом результате.")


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
        return f"{format_moscow_time(run.get('started_at'))} · {mode} · " + "; ".join(p["name"] for p in run["projects"])

    selected = st.selectbox("Сохранённый анализ", list(by_id), format_func=label)
    render_analysis_run(by_id[selected])


def render_agent_settings(project_root: Path, names: dict) -> None:
    st.header("Настройки агента")
    st.caption("Расписание выполняется внешним вызовом --run-due. Сам Streamlit не запускает контроль автоматически.")
    try:
        settings = load_settings(project_root / "data/agent_settings.json")
        state = load_state(project_root)
    except (OSError, ValueError):
        st.error("Не удалось прочитать задания или состояние расписания. Проверьте локальные JSON.")
        return
    jobs = {job["id"]: job for job in settings["jobs"]}
    if "legacy" in settings:
        st.warning("Найдены прежние настройки. Они не запускаются автоматически. Проверьте их и явно создайте новое задание.")
    if "agent_job_select_next" in st.session_state:
        st.session_state["agent_job_select"] = st.session_state.pop("agent_job_select_next")
    if st.session_state.get("agent_job_select") not in jobs:
        st.session_state["agent_job_select"] = None
    selected = st.selectbox("Задание контроля", [None] + list(jobs), key="agent_job_select",
                            format_func=lambda key: "Новое задание" if key is None else jobs[key]["name"])
    current = jobs[selected] if selected else settings.get("legacy", {})
    suffix = selected or "new"
    name = st.text_input("Название задания", value=current.get("name", ""), max_chars=200, key="agent_job_name_" + suffix)
    if set(current.get("schedules", [])) - set(names):
        st.warning("Некоторые сохранённые графики недоступны. Проверьте выбор.")
    keys = st.multiselect("Графики", list(names), default=[key for key in current.get("schedules", []) if key in names],
                          format_func=names.__getitem__, key="agent_job_schedules_" + suffix)
    interval = st.selectbox("Периодичность контроля", (1, 3, 12, 24),
                            index=(1, 3, 12, 24).index(current.get("interval_hours", 24)),
                            format_func=lambda hours: f"Каждые {hours} ч", key="agent_job_interval_" + suffix)
    request = st.text_area("Задача для анализа (необязательно)", value=current.get("analysis_request", ""),
                           max_chars=2000, key="agent_job_request_" + suffix)
    enabled = st.checkbox("Включено", value=current["enabled"] if selected else False, key="agent_job_enabled_" + suffix)
    if st.button("Сохранить задание" if selected else "Создать задание", disabled=not keys or not name.strip()):
        try:
            job_id = save_job(project_root, name=name, schedules=keys, interval_hours=interval,
                              analysis_request=request, enabled=enabled, job_id=selected)
            st.session_state["agent_job_select_next"] = job_id
            st.rerun()
        except (OSError, ValueError, RuntimeError) as error:
            st.error(str(error) if isinstance(error, (ValueError, RuntimeError)) else "Не удалось сохранить задание.")
    if selected:
        entry = state["jobs"].get(selected, {})
        labels = {"never": "Ещё не запускалось", "running": "Выполняется", "completed": "Успешно", "failed": "Ошибка",
                  "incomplete": "Не завершено", "interrupted": "Прервано; немедленный повтор не выполняется"}
        st.text("Состояние: " + ("Включено" if current["enabled"] else "Приостановлено"))
        st.text("Последний запуск: " + format_moscow_time(entry.get("last_started_at")))
        st.text("Следующий запуск: " + format_moscow_time(entry.get("next_run_at")))
        st.text("Результат: " + labels.get(entry.get("status"), "Ещё не запускалось"))
        st.caption("Запуск сейчас использует сохранённые параметры задания и сегодняшнюю дату. Изменения сначала сохраните.")
        if st.button("Запустить сейчас"):
            if monotonic() - st.session_state.get("agent_settings_finished", float("-inf")) < 5:
                st.info("Повторное нажатие пропущено. Дождитесь 5 секунд.")
            else:
                try:
                    st.session_state.pop("agent_settings_error", None)
                    with st.spinner("Выполняется проверка агентом..."):
                        run_due(project_root, job_id=selected)
                except (OSError, ValueError, RuntimeError):
                    st.session_state["agent_settings_error"] = "Проверка недоступна: другой запуск уже выполняется или локальные данные недоступны."
                finally:
                    st.session_state["agent_settings_finished"] = monotonic()
                st.rerun()
        if st.button("Удалить задание"):
            try:
                delete_job(project_root, selected)
                st.session_state["agent_job_select_next"] = None
                st.rerun()
            except (OSError, ValueError, RuntimeError):
                st.error("Не удалось удалить задание. Возможно, агент сейчас выполняет анализ.")
        if entry.get("run_id") and st.button("Открыть отчёт задания"):
            st.session_state["agent_job_report"] = entry["run_id"]
    if st.session_state.get("agent_settings_error"):
        st.error(st.session_state["agent_settings_error"])
    if st.session_state.get("agent_job_report"):
        try:
            render_analysis_run(load_run(project_root / "data/analysis_runs" / (st.session_state["agent_job_report"] + ".json")))
        except ValueError:
            st.error("Отчёт задания недоступен. Проверьте архив.")
    runs, errors = list_runs(project_root / "data/analysis_runs")
    if errors:
        st.warning("Не удалось прочитать некоторые файлы архива анализов.")
    latest = next((run for run in runs if run["mode"] == "agent"), None)
    if latest is None:
        st.info("Сохранённых запусков агента пока нет.")
        return
    st.subheader("Последний запуск агента")
    st.text("Выполнение: " + format_moscow_time(latest.get("started_at")))
    st.text("Дата анализа: " + latest["analysis_date"])
    st.text("Графики: " + "; ".join(project["name"] for project in latest["projects"]))
    if latest["status"] == "completed":
        st.success("Проверка завершена успешно. Отчёт сохранён в архиве анализов.")
    else:
        st.warning("Проверка не завершена успешно. Результат запуска сохранён в архиве анализов.")
    if st.button("Открыть отчёт", key="agent_settings_open_" + latest["run_id"]):
        st.session_state["agent_settings_report"] = latest["run_id"]
    if st.session_state.get("agent_settings_report") == latest["run_id"]:
        render_analysis_run(latest)


def main() -> None:
    project_root = Path(__file__).resolve().parent
    load_dotenv(project_root / ".env")
    fixtures = project_root / "data/fixtures/planr"
    st.set_page_config(page_title="AI Project Control Agent")
    st.title("AI Project Control Agent")
    st.caption("Интеллектуальный контроль исполнения проекта")
    st.image(str(project_root / "assets/project_control_hero.png"), width="stretch")
    view = st.radio("Просмотр", ("Новый анализ", "Архив анализов", "Настройки агента"), horizontal=True)
    if view == "Архив анализов":
        render_archive(project_root / "data/analysis_runs")
        return
    if view == "Новый анализ":
        render_knowledge_base(project_root)
    try:
        server_names = load_project_server_names(fixtures.parent / "project_server")
    except (OSError, ValueError, KeyError, TypeError):
        st.error("Не удалось прочитать локальный каталог Project Server.")
        server_names = {}
    if view != "Настройки агента" and not any((fixtures / key).is_dir() for key in SCHEDULE_NAMES) and not server_names:
        st.info("Графики в data/fixtures/planr не найдены.")
        return
    if "schedule_names" not in st.session_state:
        st.session_state["schedule_names"] = load_schedule_names(fixtures)
    names = {key: name for key, name in st.session_state["schedule_names"].items() if (fixtures / key).is_dir()}
    names.update({"project_server:" + uid: name for uid, name in server_names.items()})
    if view == "Настройки агента":
        render_agent_settings(project_root, names)
        return
    keys = st.multiselect("Графики", list(names), default=["schedule_01"] if (fixtures / "schedule_01").is_dir() else [], format_func=names.__getitem__)
    day = st.date_input("Дата анализа", value=date.today())
    request = st.text_area("Задача для анализа (необязательно)", value=st.session_state.get("manual_analysis_request", ""),
                           max_chars=2000, key="manual_analysis_request_input")
    st.session_state["manual_analysis_request"] = request
    st.subheader("Ручной анализ")
    use_rag = st.checkbox("Использовать RAG (корпоративные регламенты)", value=True)
    start_manual = st.button("Провести анализ", type="primary", disabled=not keys)
    selection = (tuple(sorted(keys)), day, use_rag, request)
    saved = st.session_state.get("project_analysis")
    if saved is not None and saved["selection"] != selection:
        st.session_state.pop("project_analysis", None)
    if not keys:
        return
    if start_manual:
        st.session_state.pop("project_analysis", None)
        try:
            with st.spinner("Выполняется анализ..."):
                schedules, findings = prepare_schedule_data(fixtures, keys, day)
                run = analyze_project(schedules, findings, day, use_rag=use_rag, analysis_request=request)
            st.session_state["project_analysis"] = {"selection": selection, "result": run}
        except Exception as error:
            st.error(str(error) if isinstance(error, (ValueError, RuntimeError)) else "Анализ или сохранение не выполнены.")
            return
    saved = st.session_state.get("project_analysis")
    if saved is None:
        return
    render_analysis_run(saved["result"])


if __name__ == "__main__":
    main()
