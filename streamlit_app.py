from pathlib import Path
from time import monotonic

import streamlit as st
import pandas as pd
from dotenv import load_dotenv
import ui_access as access

from src.adapters.planr.adapter import SCHEDULE_NAMES, load_schedule_names, load_project_schedule
from src.adapters.project_server.adapter import (
    load_schedule_names as load_project_server_names,
    load_project_schedule as load_project_server_schedule,
)
from src.agent.letters import generate_letters, regenerate_letters, load_letters
from src.agent.result import replace_version_ids
from src.agent.trace import list_runs, delete_runs
from src.agent.settings import load_settings
from src.agent.scheduler import save_job, delete_job, load_state, run_due, daily_usage, DAILY_RUN_LIMIT
from src.mail.actions import load_actions, record_decision, approve_and_send, is_editable, check_replaceable
from src.mail.recipients import load_recipients, save_recipient
from src.mail.smtp import smtp_settings
from ui_localization import tr, language, display_time as format_moscow_time
from ui_navigation import APP_VERSION, restore_navigation, remember_navigation, navigation_tabs, select_reports
from ui_rag_history import (bind_rag_state, remember_rag_query, remember_rag_top_k,
                            record_rag_search, render_rag_history)


def render_knowledge_base(project_root: Path) -> None:
    bind_rag_state(project_root)
    with st.expander(tr("База знаний (RAG)")):
        if not access.can_modify():
            # PersistentClient may write even during a stats request. Do not open it.
            present = (project_root / "data/chroma_db/active.json").is_file()
            st.caption(tr("Сохранённый индекс: {availability}", availability=tr("найден" if present else "не найден")))
            st.info(tr("Поиск и обновление базы знаний недоступны в режиме просмотра. Сохранённые нормативные выводы доступны в отчётах."))
            st.button(tr("Построить индекс"), key="rag_build", disabled=True)
            st.text_area(tr("Запрос к нормативным документам"), key="rag_query", height=130, max_chars=2000, disabled=True)
            st.button(tr("Найти в документах"), key="rag_search", disabled=True)
            render_rag_history()
            return
        try:
            from src.rag.index import VectorIndex
            from src.rag.search import search

            index = VectorIndex(project_root / "data/chroma_db")
            stats = index.stats()
        except Exception:
            st.error(tr("Не удалось открыть базу знаний. Проверьте зависимости и локальный индекс."))
            return
        if st.button(tr("Построить индекс"), key="rag_build"):
            try:
                access.require_modify()
                with st.spinner(tr("Индексируются нормативные документы...")):
                    stats = index.build(project_root / "data/documents")
                st.success(
                    tr("Индекс построен. Документов: {documents}, фрагментов: {chunks}.",
                       documents=stats["documents"], chunks=stats["chunks"])
                )
            except Exception:
                st.error(tr("Индексация не выполнена. Проверьте TXT, зависимости и доступ к OpenAI."))
        st.caption(
            tr("Индекс: {availability}. Фрагментов: {chunks}.",
               availability=tr("доступен" if stats["available"] else "отсутствует или пуст"), chunks=stats["chunks"])
        )
        query = st.text_area(tr("Запрос к нормативным документам"), key="rag_query", height=130, max_chars=2000,
                             on_change=remember_rag_query)
        top_k = st.selectbox(tr("Число нормативных фрагментов"), (3, 5, 10), key="rag_top_k", on_change=remember_rag_top_k)
        if st.button(tr("Найти в документах"), key="rag_search"):
            try:
                access.require_modify()
                with st.spinner(tr("Поиск нормативных фрагментов...")):
                    results = search(index, query, top_k=top_k)
                try:
                    record_rag_search(project_root, query, top_k)
                except (OSError, ValueError, RuntimeError):
                    st.warning(tr("Поиск выполнен, но историю сохранить не удалось. Проверьте доступность хранилища."))
                if not results:
                    st.info(tr("Фрагменты не найдены."))
                for number, result in enumerate(results, 1):
                    label = f"{number}. {result['source']}"
                    if result.get("clause"):
                        label += " · " + tr("Нормативный пункт: {clause}", clause=result["clause"])
                    with st.expander(label, expanded=False):
                        st.text(result["text"])
            except ValueError as error:
                st.info(tr(str(error)))
            except Exception:
                st.error(tr("Поиск недоступен. Проверьте локальный индекс и доступ к OpenAI."))
        render_rag_history()


def render_control_results(schedules, findings) -> None:
    left, right = st.columns(2)
    left.metric(tr("Элементов графика"), sum(len(schedule.own_items) for schedule in schedules))
    right.metric(tr("Найдено контрольных отклонений"), sum(map(len, findings.values())))

    st.header(tr("Контрольные проверки"))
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
                column_config={"График": None, **{key: tr(key) for key in
                               ("Код", "Название", "Окончание (UTC)", "Прогресс, %", "Статус", "Правило", "Дней просрочки")}},
            )
    else:
        st.info(tr("Контрольные отклонения не выявлены."))


def render_management_result(result: dict) -> None:
    """Saved report presentation, including historical manual results."""
    projects = result["projects"]
    st.header(tr("Управленческий отчёт"))
    st.markdown(replace_version_ids(result["summary"], projects))
    if result["overall_actions"]:
        st.subheader(tr("Общие управленческие действия"))
        for action in result["overall_actions"]:
            st.markdown(replace_version_ids(action, projects))
    statuses = {"attention_required": tr("Требует внимания"), "no_significant_issues": tr("Значимых проблем не выявлено"),
                "insufficient_data": tr("Недостаточно данных")}
    priorities = {"high": tr("Высокий"), "medium": tr("Средний"), "low": tr("Низкий")}
    for project in projects:
        st.subheader(project["name"])
        st.caption(statuses[project["status"]] + tr(" · Оценка: ") + format_moscow_time(project.get("assessed_at")))
        st.markdown(replace_version_ids(project["assessment"], projects))
        for issue in sorted(project["issues"], key=lambda issue: list(priorities).index(issue["priority"])):
            st.subheader(issue["title"])
            st.caption(tr("Приоритет: ") + priorities[issue["priority"]])
            codes = list(dict.fromkeys(r["code"] or tr("без кода") for r in issue["references"] if r["item_id"] is not None))
            if codes:
                st.caption(tr("Работы ") + ", ".join(codes))
            st.text(tr("Подтверждённые факты"))
            for fact in issue["facts"]:
                st.markdown(replace_version_ids(fact, projects))
            for label, field in ((tr("Управленческая оценка"), "management_assessment"),
                                 (tr("Обоснование приоритета"), "priority_reason"),
                                 (tr("Неопределённость"), "uncertainty"),
                                 (tr("Рекомендуемое действие"), "recommended_action")):
                if issue[field]:
                    st.text(label)
                    st.markdown(replace_version_ids(issue[field], projects))
            for source in issue["normative_sources"]:
                st.caption(source["source"] + (tr(" — пункт ") + source["clause"] if source["clause"] else ""))


def render_analysis_run(run: dict) -> None:
    st.caption(tr("Запуск: ") + run["run_id"])
    st.text(tr("Дата анализа: ") + run["analysis_date"])
    st.text(tr("Язык отчёта: ") + ("English" if run.get("output_language", "ru") == "en" else "Русский"))
    st.text(tr("Выполнение: ") + format_moscow_time(run.get("started_at")) + " — " + format_moscow_time(run.get("finished_at")))
    st.text(tr("Графики: ") + "; ".join(p["name"] for p in run["projects"]))
    if "analysis_request" not in run:
        st.text(tr("Задача анализа не сохранена."))
    elif run["analysis_request"].strip():
        st.text(tr("Задача анализа: ") + run["analysis_request"])
    else:
        st.text(tr("Стандартный анализ"))
    rag_modes = {"enabled": tr("Включён"), "disabled": tr("Выключен"), "auto": tr("Автоматический выбор агента")}
    st.text(tr("Режим RAG: ") + rag_modes.get(run.get("rag_mode"), tr("Не сохранён")))
    st.caption(tr("Фактических обращений к RAG: {count}", count=run["metrics"]["rag_calls"]))
    if run["status"] != "completed":
        st.warning(tr("Анализ не завершён успешно. Управленческий результат отсутствует."))
        return
    render_management_result(run["management_result"])
    render_letters(run)


def render_letters(run: dict) -> None:
    st.header(tr("Письма по проектам"))
    st.caption(tr("Черновики для проверки, копирования и ручной отправки."))
    try:
        saved = load_letters(run)
    except Exception:
        st.error(tr("Не удалось прочитать сохранённые письма. Файл писем и исходный анализ не изменены."))
        return
    if saved is None and st.button(tr("Подготовить письма"), key="letters_" + run["run_id"], disabled=not access.can_modify()):
        try:
            access.require_modify()
            with st.spinner(tr("Подготавливаются черновики писем...")):
                saved = generate_letters(run)
            st.rerun()
        except Exception:
            st.error(tr("Не удалось подготовить письма. Результаты анализа сохранены. Повторите попытку."))
            return
    if saved is not None:
        confirm_key = "letters_regenerate_confirm_" + run["run_id"]
        try:
            check_replaceable(load_actions(run, saved))
            replace_allowed = True
        except (ValueError, RuntimeError, OSError):
            replace_allowed = False
        if st.button(tr("Сгенерировать письма заново"), key="letters_regenerate_" + run["run_id"],
                     disabled=not replace_allowed or not access.can_modify()):
            st.session_state[confirm_key] = saved["prepared_at"]
        if not replace_allowed:
            st.caption(tr("Повторная генерация недоступна: проверьте сохранённое состояние отправки."))
        if confirm_key in st.session_state:
            if st.session_state[confirm_key] != saved["prepared_at"]:
                st.session_state.pop(confirm_key)
            else:
                st.warning(tr("Предыдущие черновики и сохранённые решения будут удалены. Новые письма не будут отправлены автоматически."))
                if st.button(tr("Подтвердить повторную генерацию"), key="letters_regenerate_apply_" + run["run_id"],
                             disabled=not replace_allowed or not access.can_modify()):
                    try:
                        access.require_modify()
                        with st.spinner(tr("Подготавливаются черновики писем...")):
                            regenerate_letters(run, expected_prepared_at=saved["prepared_at"])
                        for key in list(st.session_state):
                            if key.startswith(("mail_subject_", "mail_body_", "mail_recipient_")) and run["run_id"] in key:
                                del st.session_state[key]
                        st.session_state.pop(confirm_key, None)
                        st.rerun()
                    except Exception:
                        st.error(tr("Повторная генерация не выполнена. Прежние письма и решения сохранены."))
                if st.button(tr("Отмена"), key="letters_regenerate_cancel_" + run["run_id"]):
                    st.session_state.pop(confirm_key, None)
                    st.rerun()
        st.caption(tr("Подготовлены: ") + format_moscow_time(saved.get("prepared_at")))
        render_letter_actions(run, saved)


def render_recipient_directory():
    try:
        recipients = load_recipients()
    except ValueError as error:
        st.error(tr(str(error)))
        return []
    with st.expander(tr("Справочник адресатов"), expanded=False):
        if recipients:
            st.dataframe([{"ФИО": r["name"], "Email": r["email"]} for r in recipients], hide_index=True, column_config={"ФИО": tr("ФИО")})
        if not access.can_modify():
            return recipients
        by_id = {r["id"]: r for r in recipients}
        selected = st.selectbox(tr("Запись справочника"), [None] + list(by_id), key="mail_directory_edit",
                                format_func=lambda key, empty=tr("Новый адресат"): empty if key is None else by_id[key]["name"])
        current = by_id.get(selected, {"name": "", "email": ""})
        suffix = selected or "new"
        name = st.text_input(tr("ФИО"), value=current["name"], key="mail_directory_name_" + suffix)
        email = st.text_input("Email", value=current["email"], key="mail_directory_email_" + suffix)
        if st.button(tr("Сохранить адресата"), key="mail_directory_save"):
            try:
                access.require_modify()
                save_recipient(name, email, recipient_id=selected)
                st.rerun()
            except (ValueError, RuntimeError, OSError):
                st.error(tr("Не удалось сохранить адресата. Проверьте ФИО, один email и доступность файла справочника."))
    return recipients


def render_letter_actions(run, drafts):
    try:
        actions = load_actions(run, drafts)
    except (ValueError, RuntimeError, OSError) as error:
        st.error(tr(str(error)))
        return
    writable = access.can_modify()
    recipients = render_recipient_directory() if writable else []
    by_id = {r["id"]: r for r in recipients}
    try:
        if writable:
            smtp_settings()
        smtp_ready = writable
    except ValueError as error:
        smtp_ready = False
        st.info(tr("Отправка недоступна. ") + tr(str(error)) + tr(" Просмотр и сохранение решений доступны."))
    sources = {p["version_id"]: p.get("source_system") for p in run["projects"]}
    names = {l["version_id"]: l["name"] for l in drafts["letters"]}
    labels = {"draft": tr("Черновик"), "deferred": tr("Отложено"), "rejected": tr("Отклонено"),
              "sending": tr("Отправка начата; результат требует ручной проверки"),
              "sent": tr("SMTP-сервер принял письмо; доставка получателю не подтверждена"),
              "send_failed": tr("Отправка не выполнена. Можно исправить причину и повторить"),
              "send_unknown": tr("Результат отправки неопределён. Требуется ручная проверка; повторная отправка заблокирована")}
    for letter in actions["letters"]:
        version = letter["version_id"]
        key = run["run_id"] + "_" + drafts["prepared_at"] + "_" + version
        st.subheader(names[version])
        st.caption(tr("Источник: ") + {"planr": "PLAN-R", "project_server": "Microsoft Project Server"}.get(sources[version], tr("не сохранён")))
        editable = is_editable(letter)
        status = labels[letter["state"]]
        if letter["state"] == "send_failed" and not editable:
            status = tr("Безопасность повторной отправки не подтверждена. Требуется ручная проверка; повтор заблокирован")
        st.text(tr("Состояние: ") + status)
        if letter["decided_at"]:
            st.caption(tr("Решение: ") + format_moscow_time(letter["decided_at"]))
        attempts = letter.get("previous_attempts", []) + ([letter["send_attempt"]] if letter["send_attempt"] else [])
        for attempt in attempts:
            st.caption(tr("Попытка SMTP: ") + format_moscow_time(attempt.get("started_at")) + tr(" · результат: ") + tr({"pending": "Выполняется", "accepted": "Принято сервером", "failed": "Ошибка", "unknown": "Результат неизвестен"}.get(attempt["result"], attempt["result"])))
            if attempt["finished_at"]:
                st.caption(tr("Результат зафиксирован: ") + format_moscow_time(attempt["finished_at"]))
            if attempt["error_type"]:
                st.caption(tr("Тип ошибки: ") + attempt["error_type"])
        if not editable or not writable:
            if letter["recipient_id"]:
                st.text(tr("Адресат: ") + letter["recipient_name"] + " — " + letter["recipient_email"])
            st.code(tr("Тема: {subject}\n\n{body}", subject=letter["subject"], body=letter["body"]), language=None, wrap_lines=True)
            continue
        subject = st.text_input(tr("Тема письма"), value=letter["subject"], key="mail_subject_" + key)
        body = st.text_area(tr("Текст письма"), value=letter["body"], height=240, key="mail_body_" + key)
        options = [None] + list(by_id)
        selected = st.selectbox(tr("Получатель"), options,
                                index=options.index(letter["recipient_id"]) if letter["recipient_id"] in options else 0,
                                format_func=lambda value, empty=tr("Выберите адресата"): empty if value is None else by_id[value]["name"],
                                key="mail_recipient_" + key)
        st.caption("Email: " + by_id[selected]["email"] if selected else tr("Адресат не выбран"))
        defer, reject, send = st.columns(3)
        with defer:
            deferred = st.button(tr("Отложить"), key="mail_defer_" + key)
        with reject:
            rejected = st.button(tr("Отклонить"), key="mail_reject_" + key)
        with send:
            approved = st.button(tr("Повторить отправку") if attempts else tr("Согласовать и отправить"), key="mail_send_" + key,
                                 disabled=not smtp_ready or selected is None or not subject.strip() or not body.strip())
        if deferred or rejected or approved:
            try:
                access.require_modify()
                if approved:
                    approve_and_send(run, drafts, version, subject, body, selected)
                else:
                    record_decision(run, drafts, version, subject, body, selected, "deferred" if deferred else "rejected")
                st.rerun()
            except (ValueError, RuntimeError, OSError):
                st.error(tr("Действие не завершено. Обновите просмотр и проверьте сохранённое состояние; не повторяйте отправку при неопределённом результате."))


def render_report_management(directory, labels):
    writable = access.can_modify()
    with st.expander(tr("Управление отчётами"), expanded=False):
        if st.button(tr("Выбрать все"), key="reports_select_all", disabled=not writable):
            for run_id in labels:
                st.session_state["report_delete_" + run_id] = True
        if st.button(tr("Снять выделение"), key="reports_select_none", disabled=not writable):
            for run_id in labels:
                st.session_state["report_delete_" + run_id] = False
        selected = [run_id for run_id, label in labels.items()
                    if st.checkbox(label, key="report_delete_" + run_id, disabled=not writable)]
        pending = st.session_state.get("reports_delete_pending")
        if pending is not None and pending != selected:
            st.session_state.pop("reports_delete_pending", None)
        if st.button(tr("Удалить выбранные ({count})", count=len(selected)), key="reports_delete",
                     disabled=not selected or not writable):
            st.session_state["reports_delete_pending"] = selected
        if st.session_state.get("reports_delete_pending"):
            st.warning(tr("Отчётов к удалению: {count}. Отчёты, письма и решения будут удалены окончательно.", count=len(selected)))
            if st.button(tr("Подтвердить удаление"), key="reports_delete_confirm", disabled=not writable):
                try:
                    access.require_modify()
                    delete_runs(selected, directory)
                    st.session_state.pop("reports_delete_pending", None)
                    st.session_state.pop("report_run_id", None)
                    for run_id in selected:
                        st.session_state.pop("report_delete_" + run_id, None)
                    st.rerun()
                except (ValueError, RuntimeError, OSError):
                    st.error(tr("Не удалось удалить отчёты. Обновите список и проверьте доступность файлов и состояние отправки."))
            if st.button(tr("Отмена"), key="reports_delete_cancel"):
                st.session_state.pop("reports_delete_pending", None)
                st.rerun()


def render_archive(directory: Path) -> None:
    scroll_to_start = st.session_state.pop("scroll_to_job_report", False)
    st.header(tr("Отчёты"), anchor="job-report-start")
    runs, errors = list_runs(directory)
    for error in errors:
        st.warning(tr("Не удалось открыть файл архива: ") + error)
    if not runs:
        st.info(tr("Сохранённых анализов пока нет."))
        return
    by_id = {run["run_id"]: run for run in runs}

    def label(run_id):
        run = by_id[run_id]
        return f"{format_moscow_time(run.get('started_at'))} · " + run.get("job_name", tr("Архивный анализ"))

    if st.session_state.get("report_run_id") not in by_id:
        st.session_state.pop("report_run_id", None)
    labels = {run_id: label(run_id) for run_id in by_id}
    render_report_management(directory, labels)
    selected = st.selectbox(tr("Отчёт"), list(by_id), format_func=labels.__getitem__, key="report_run_id")
    render_analysis_run(by_id[selected])
    if scroll_to_start:
        st.html("""<script>
            requestAnimationFrame(() => document.getElementById('job-report-start')
                ?.scrollIntoView({block: 'start', behavior: 'instant'}));
        </script>""", unsafe_allow_javascript=True)


def open_report(run_id):
    # Button callbacks run before the next render, so widget navigation stays valid.
    st.session_state["main_section"] = "Дополнительно"
    st.session_state["additional_section"] = "Отчёты"
    st.session_state["report_run_id"] = run_id
    st.session_state["scroll_to_job_report"] = True
    select_reports()


def interval_label(hours):
    return {1: tr("Каждый час"), 3: tr("Каждые 3 часа"), 12: tr("Каждые 12 часов"), 24: tr("Каждые 24 часа")}[hours]


def remember_job_draft(job_id):
    if job_id is None:
        return
    fields = {"name": "name", "schedules": "schedules", "interval_hours": "interval",
              "analysis_request": "request", "enabled": "enabled", "output_language": "output_language"}
    st.session_state.setdefault("agent_job_drafts", {})[job_id] = {
        field: st.session_state["agent_job_" + widget + "_" + job_id]
        for field, widget in fields.items() if "agent_job_" + widget + "_" + job_id in st.session_state}


def render_agent_settings(project_root: Path, names: dict) -> None:
    st.header(tr("Настройка и запуск агента"))
    writable = access.can_modify()
    try:
        settings = load_settings(project_root / "data/agent_settings.json")
        state = load_state(project_root)
    except (OSError, ValueError):
        st.error(tr("Не удалось прочитать задания. Обратитесь к администратору."))
        return
    jobs = {job["id"]: job for job in settings["jobs"]}
    if not writable and not jobs:
        st.info(tr("Сохранённых заданий пока нет."))
        return
    usage = daily_usage(state)
    st.caption(tr("Использовано {used} из {limit} запусков. Осталось {remaining}",
                  used=usage["count"], limit=DAILY_RUN_LIMIT, remaining=usage["remaining"]))
    if usage["remaining"] == 0:
        st.warning(tr("Суточный лимит исчерпан. Задания приостановлены; после смены суток включите их вручную."))
    if "legacy" in settings:
        st.warning(tr("Найдены прежние настройки. Они не запускаются автоматически. Проверьте их и создайте задание."))
    if "agent_job_select_next" in st.session_state:
        st.session_state["agent_job_select"] = st.session_state.pop("agent_job_select_next")
    if "agent_job_select" not in st.session_state:
        st.session_state["agent_job_select"] = st.session_state.get("selected_agent_job_id", next(iter(jobs), None))
    if st.session_state["agent_job_select"] not in jobs:
        st.session_state["agent_job_select"] = None
    if not writable and st.session_state["agent_job_select"] is None:
        st.session_state["agent_job_select"] = next(iter(jobs))
    job_labels = {key: f"{job['name']} · {interval_label(job['interval_hours'])} · "
                  + (tr("Включено") if job["enabled"] else tr("Выключено")) for key, job in jobs.items()}
    job_labels[None] = tr("Новое задание")
    selected = st.selectbox(tr("Задание контроля"), ([None] if writable else []) + list(jobs), key="agent_job_select",
                            format_func=job_labels.__getitem__)
    if st.session_state.get("agent_job_delete_pending") != selected or not writable:
        st.session_state.pop("agent_job_delete_pending", None)
    # This non-widget value survives Streamlit's cleanup when Agent is hidden.
    st.session_state["selected_agent_job_id"] = selected
    st.divider()
    st.markdown(tr("**Параметры задания**"))
    current = jobs[selected] if selected else settings.get("legacy", {})
    draft = st.session_state.get("agent_job_drafts", {}).get(selected, {}) if writable else {}
    defaults = {**current, **draft}
    suffix = selected or "new"
    if not writable:
        suffix += "_read_only"
    title, timing = st.columns([2, 1])
    with title:
        name = st.text_input(tr("Название задания"), value=defaults.get("name", ""), max_chars=200, key="agent_job_name_" + suffix,
                             disabled=not writable, on_change=remember_job_draft, args=(selected,))
    with timing:
        interval_key = "agent_job_interval_" + suffix
        interval = st.selectbox(tr("Периодичность контроля"), (1, 3, 12, 24),
                                index=0 if interval_key in st.session_state else
                                (1, 3, 12, 24).index(defaults.get("interval_hours", 24)),
                                format_func={hours: interval_label(hours) for hours in (1, 3, 12, 24)}.__getitem__,
                                key=interval_key, disabled=not writable, on_change=remember_job_draft, args=(selected,))
    if set(current.get("schedules", [])) - set(names):
        st.warning(tr("Некоторые сохранённые графики недоступны. Проверьте выбор."))
    keys = st.multiselect(tr("Графики"), list(names), default=[key for key in defaults.get("schedules", []) if key in names],
                          format_func=names.__getitem__, key="agent_job_schedules_" + suffix, disabled=not writable,
                          on_change=remember_job_draft, args=(selected,))
    request = st.text_area(tr("Задача для анализа (необязательно)"), value=defaults.get("analysis_request", ""),
                           max_chars=2000, height=100, key="agent_job_request_" + suffix, disabled=not writable,
                           on_change=remember_job_draft, args=(selected,))
    output_language = st.selectbox(tr("Язык отчёта"), ("ru", "en"),
                                   index=("ru", "en").index(defaults.get("output_language", "ru") if selected
                                                            else language().lower()),
                                   format_func={"ru": "Русский", "en": "English"}.__getitem__,
                                   key="agent_job_output_language_" + suffix, disabled=not writable,
                                   on_change=remember_job_draft, args=(selected,))
    if usage["remaining"] == 0:
        st.session_state["agent_job_enabled_" + suffix] = False
    enabled = st.checkbox(tr("Включено"), value=defaults["enabled"] if selected else False, key="agent_job_enabled_" + suffix,
                          disabled=usage["remaining"] == 0 or not writable,
                          on_change=remember_job_draft, args=(selected,),
                          help=tr("После сохранения включает контроль по расписанию. Снимите флажок и сохраните, чтобы приостановить."))
    st.caption(tr("Для контроля по расписанию включите задание и сохраните. Запуск сейчас использует сохранённые параметры и сегодняшнюю дату."))
    form = {"name": name, "schedules": keys, "interval_hours": interval,
            "analysis_request": request, "enabled": enabled, "output_language": output_language}
    dirty = selected is not None and form != {key: current.get(key, "ru" if key == "output_language" else "") for key in form}
    if dirty and writable:
        st.info(tr("Задание изменено. Перед запуском сохраните изменения"))
    save, start, remove = st.columns(3)
    with save:
        if st.button(tr("Сохранить задание") if selected else tr("Создать задание"), key="agent_job_save", disabled=not keys or not name.strip() or not writable,
                     help=tr("Сохраняет выбранные графики, периодичность, задачу и состояние контроля. Анализ не запускается.")):
            try:
                access.require_modify()
                job_id = save_job(project_root, name=name, schedules=keys, interval_hours=interval,
                                  analysis_request=request, enabled=enabled, job_id=selected,
                                  output_language=output_language)
                st.session_state["agent_job_select_next"] = job_id
                st.session_state.get("agent_job_drafts", {}).pop(job_id, None)
                st.rerun()
            except (OSError, ValueError, RuntimeError):
                st.error(tr("Не удалось сохранить задание. Проверьте поля или повторите после завершения проверки."))
    with start:
        if st.button(tr("Запустить сейчас"), key="agent_job_run", type="primary", disabled=selected is None or dirty or usage["remaining"] == 0 or not writable,
                     help=tr("Однократно запускает агента с сохранёнными параметрами, даже для приостановленного задания. Изменения сначала сохраните.")) and selected is not None and not dirty:
            if monotonic() - st.session_state.get("agent_settings_finished", float("-inf")) < 5:
                st.info(tr("Повторное нажатие пропущено. Дождитесь 5 секунд."))
            else:
                try:
                    access.require_modify()
                    st.session_state.pop("agent_settings_error", None)
                    with st.spinner(tr("Агент проверяет проекты...")):
                        run_due(project_root, job_id=selected)
                except (OSError, ValueError, RuntimeError):
                    st.session_state["agent_settings_error"] = "Проверка недоступна: другая проверка уже выполняется или данные недоступны."
                finally:
                    st.session_state["agent_settings_finished"] = monotonic()
                st.rerun()
    with remove:
        if st.button(tr("Удалить задание"), key="agent_job_delete", disabled=selected is None or not writable,
                     help=tr("Удаляет задание и его расписание. Сохранённые отчёты и письма остаются.")):
            try:
                access.require_modify()
                st.session_state["agent_job_delete_pending"] = selected
            except PermissionError:
                st.error(tr("Не удалось удалить задание. Возможно, агент сейчас выполняет анализ."))
    if selected and st.session_state.get("agent_job_delete_pending") == selected and writable:
        st.warning(tr("Удалить задание „{name}“? Сохранённые отчёты останутся в архиве", name=current["name"]))
        cancel, confirm = st.columns(2)
        if cancel.button(tr("Отмена"), key="agent_job_delete_cancel"):
            st.session_state.pop("agent_job_delete_pending", None)
            st.rerun()
        if confirm.button(tr("Удалить"), key="agent_job_delete_confirm"):
            try:
                access.require_modify()
                delete_job(project_root, selected)
                st.session_state.get("agent_job_drafts", {}).pop(selected, None)
                st.session_state.pop("agent_job_delete_pending", None)
                st.session_state["agent_job_select_next"] = None
                st.rerun()
            except (OSError, ValueError, RuntimeError):
                st.error(tr("Не удалось удалить задание. Возможно, агент сейчас выполняет анализ."))
    if st.session_state.get("agent_settings_error"):
        st.error(tr(st.session_state["agent_settings_error"]))
    if selected:
        entry = state["jobs"].get(selected, {})
        labels = {"never": tr("Ещё не запускалось"), "running": tr("Выполняется"), "completed": tr("Успешно"), "failed": tr("Ошибка"),
                  "incomplete": tr("Не завершено"), "interrupted": tr("Прервано")}
        st.caption(tr("Контроль: ") + (tr("Включён") if current["enabled"] else tr("Приостановлен")))
        last, following = st.columns(2)
        last.caption(tr("Последний запуск: ") + format_moscow_time(entry.get("last_started_at")))
        following.caption(tr("Следующий запуск: ") + format_moscow_time(entry.get("next_run_at")))
        st.text(tr("Результат: ") + labels.get(entry.get("status"), tr("Ещё не запускалось")))
        if entry.get("status") in ("failed", "incomplete", "interrupted"):
            st.warning(tr("Проверка не завершена успешно. Подробности доступны в отчёте, если он сохранён."))
        if entry.get("run_id"):
            st.button(tr("Открыть отчёт задания"), key="agent_job_report", on_click=open_report, args=(entry["run_id"],))


def ordered_schedule_items(schedule):
    """Presentation ordering only; keep source levels and values, including external rows."""
    items = {item.id: item for item in schedule.items}
    children = {}
    for item in schedule.items:
        parent = item.parent_id if item.parent_id in items else None
        children.setdefault(parent, []).append(item)
    ordered, seen = [], set()
    def visit(item):
        if item.id in seen:
            return
        seen.add(item.id)
        ordered.append(item)
        for child in children.get(item.id, []):
            visit(child)
    for item in children.get(None, []):
        visit(item)
    for item in schedule.items:
        visit(item)
    return ordered


def schedule_rows(schedule):
    ordered = ordered_schedule_items(schedule)
    base_level = min((item.level for item in ordered), default=0)
    statuses = {"not_started": tr("Не начато"), "in_progress": tr("В работе"), "completed": tr("Завершено")}
    return [{
        "WBS": item.code,
        "Уровень": item.level,
        "Наименование": "\u00a0" * (4 * max(0, item.level - base_level)) + (item.name or ""),
        "Начало": item.start.date().isoformat() if item.start else "—",
        "Окончание": item.finish.date().isoformat() if item.finish else "—",
        "Прогресс, %": item.progress,
        "Статус": statuses.get(item.status, item.status),
        "Внешняя работа": item.is_external,
    } for item in ordered]


def schedule_table(schedule):
    rows = schedule_rows(schedule)
    table = pd.DataFrame(rows)
    parents = {item.parent_id for item in schedule.items}
    summaries = {index for index, item in enumerate(ordered_schedule_items(schedule))
                 if item.type == "summary" or item.id in parents}
    return table.style.set_uuid("schedule_viewer").apply(
        lambda column: ["font-weight: bold" if index in summaries else "" for index in column.index],
        subset=["Наименование"],
    )


def schedule_options(fixtures):
    try:
        server_names = load_project_server_names(fixtures.parent / "project_server")
    except (OSError, ValueError, KeyError, TypeError):
        st.error(tr("Не удалось прочитать список графиков Project Server."))
        server_names = {}
    names = {key: name for key, name in load_schedule_names(fixtures).items() if (fixtures / key).is_dir()}
    names.update({"project_server:" + uid: name for uid, name in server_names.items()})
    return names


def render_project_schedules(fixtures):
    st.header(tr("Графики проектов"))
    st.caption(tr("Данные последней загруженной выгрузки могут отличаться от данных сохранённого отчёта"))
    names = schedule_options(fixtures)
    if not names:
        st.info(tr("Нет доступных графиков."))
        return
    if "schedule_viewer_project" not in st.session_state:
        st.session_state["schedule_viewer_project"] = st.session_state.get("selected_schedule_viewer_id", next(iter(names)))
    if st.session_state["schedule_viewer_project"] not in names:
        st.session_state["schedule_viewer_project"] = next(iter(names))
    key = st.selectbox(tr("Проект"), list(names), format_func=names.__getitem__, key="schedule_viewer_project")
    st.session_state["selected_schedule_viewer_id"] = key
    try:
        schedule = (load_project_server_schedule(fixtures.parent / "project_server" / key.split(":", 1)[1])
                    if key.startswith("project_server:") else load_project_schedule(fixtures / key))
        st.dataframe(schedule_table(schedule), height=520, hide_index=True, width="stretch",
                     key="schedule_viewer_table_" + key,
                     column_config={
                         "WBS": st.column_config.TextColumn(width=75),
                         "Уровень": None,
                         "Наименование": st.column_config.TextColumn(label=tr("Наименование"), width=420),
                         "Начало": st.column_config.TextColumn(label=tr("Начало"), width=110),
                         "Окончание": st.column_config.TextColumn(label=tr("Окончание"), width=110),
                         "Прогресс, %": st.column_config.NumberColumn(label=tr("Прогресс, %"), width=110, format="%.0f"),
                         "Статус": st.column_config.TextColumn(label=tr("Статус"), width=120),
                         "Внешняя работа": st.column_config.CheckboxColumn(label=tr("Внешняя работа"), width=120),
                     })
    except (OSError, ValueError, KeyError, TypeError):
        st.error(tr("Не удалось открыть график. Проверьте загруженную выгрузку."))


def update_new_report_language():
    remember_navigation()
    # Resend selected values when format_func changes their translated labels.
    # Otherwise the browser can retain labels no longer present in the options.
    st.session_state["main_section"] = st.session_state.get("main_section", "Агент")
    selected_job = st.session_state.get("agent_job_select")
    for key in ("agent_job_select", "agent_job_interval_" + (selected_job or "new"), "intelligence_scope"):
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
    # A new, unsaved job starts in the UI language; saved jobs remain independent.
    if st.session_state.get("agent_job_select") is None:
        st.session_state.pop("agent_job_output_language_new", None)


def main() -> None:
    project_root = Path(__file__).resolve().parent
    load_dotenv(project_root / ".env")
    fixtures = project_root / "data/fixtures/planr"
    st.set_page_config(page_title="AI Project Control Agent", layout="wide")
    # Native fixed-width container shrinks with the viewport; no page-level CSS.
    with st.container(horizontal=True, horizontal_alignment="center"):
        with st.container(width=900, gap="small"):
            role = access.current_role()
            if role is None:
                st.error(tr("Доступ запрещён: имя авторизованного пользователя не подтверждено сервером."))
                st.stop()
                return
            restore_navigation()
            st.title("AI Project Control Agent")
            st.caption(tr("Интеллектуальный контроль исполнения проектов"))
            st.caption(tr("Версия {version}", version=APP_VERSION))
            if role == "read_only":
                st.info(tr("Режим просмотра — изменение данных недоступно"))
            banner = "project_control_hero_en.png" if language() == "EN" else "project_control_hero.png"
            st.image(str(project_root / "assets" / banner), width="stretch")
            navigation, locale = st.columns([5, 4], gap="small", vertical_alignment="center")
            with navigation:
                section = st.radio(tr("Раздел"), ("Агент", "Дополнительно", "Project Intelligence"), horizontal=True,
                                   label_visibility="collapsed", key="main_section", on_change=remember_navigation,
                                   format_func={key: tr(key) for key in ("Агент", "Дополнительно", "Project Intelligence")}.__getitem__)
            with locale:
                with st.container(horizontal=True, horizontal_alignment="right"):
                    guide_language = "en" if language() == "EN" else "ru"
                    st.link_button(tr("Руководство пользователя"), f"app/static/user_guide_{guide_language}.html")
                    st.selectbox("RU / EN", ("RU", "EN"), key="ui_language", width=80,
                                 label_visibility="collapsed", on_change=update_new_report_language)
            explanations = {"Агент": "Создание и сохранение заданий, ручной или автоматический запуск анализа графиков проектов. Формирование управленческих отчётов и рекомендаций.",
                            "Дополнительно": "Просмотр сохранённых отчётов и графиков проектов, контрольных отклонений и нормативной базы RAG.",
                            "Project Intelligence": "Поиск управленческих проблем в архивных отчётах и положений нормативных документов. AI-консультации по выбранным материалам."}
            st.caption(tr(explanations[section]))
            if section == "Агент":
                render_agent_settings(project_root, schedule_options(fixtures))
                return
            if section == "Project Intelligence":
                from ui_intelligence import render_intelligence
                render_intelligence(project_root)
                return
            # Keep every panel mounted, including the schedule table, on tab changes.
            reports, schedules, knowledge = navigation_tabs("additional", {
                "reports": "Отчёты", "schedules": "Графики проектов", "knowledge": "База знаний (RAG)"})
            with reports:
                render_archive(project_root / "data/analysis_runs")
            with schedules:
                render_project_schedules(fixtures)
            with knowledge:
                render_knowledge_base(project_root)


if __name__ == "__main__":
    main()
