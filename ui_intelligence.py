"""Project Intelligence presentation; existing agent workflows remain independent."""

from datetime import date
import logging

import streamlit as st

import ui_access as access
from ui_localization import language, tr
from src.intelligence.archive import archive_rows, search_archive, select_rows, summarize
from src.intelligence.assistant import (MAX_SESSION_REQUESTS, answer, bounded_evidence,
                                        retrieve_regulations, ConsultationError)


logger = logging.getLogger(__name__)
MAX_SESSION_SEARCHES = 10


def _search_key(root, question, scope):
    """The active collection changes on rebuild; archive edits invalidate the cache."""
    manifest = root / "data/chroma_db/active.json"
    index = manifest.read_bytes() if scope != "archive" and manifest.is_file() else None
    archive = ()
    if scope != "regulations":
        archive = tuple(sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                               for p in (root / "data/analysis_runs").glob("*.json")))
    return str(root.resolve()), question, scope, index, archive


def _find_sources(root, rows, question, scope):
    if not question.strip() or scope not in ("both", "archive", "regulations"):
        raise ConsultationError("preparation", "invalid_request")
    key = _search_key(root, question, scope)
    cached = st.session_state.get("intelligence_search_results")
    if cached and cached["key"] == key:
        return cached["evidence"]
    evidence = []
    if scope != "archive":
        access.require_modify()
        used = st.session_state.get("intelligence_embedding_searches", 0)
        if used >= MAX_SESSION_SEARCHES:
            raise ConsultationError("rag", "embedding_session_limit")
        st.session_state["intelligence_embedding_searches"] = used + 1
        try:
            evidence.extend(retrieve_regulations(root, question))
        except Exception:
            raise ConsultationError("rag", "search_failed") from None
    if scope != "regulations":
        try:
            evidence.extend(search_archive(rows, question))
        except Exception:
            raise ConsultationError("archive", "search_failed") from None
    st.session_state["intelligence_search_results"] = {"key": key, "evidence": evidence}
    return evidence


def _show_matches(evidence):
    st.caption(tr("Найденные фрагменты"))
    if not evidence:
        st.info(tr("Подтверждающие сведения не найдены."))
    for index, match in enumerate(evidence, 1):
        kind = tr("Нормативные документы") if match["kind"] == "regulation" else tr("Архив отчётов")
        with st.expander(f'{index}. {kind} · {match["source"]}', expanded=False):
            if match["kind"] == "archive":
                st.caption(f'{match["analysis_date"]} · {match["title"]} · {match["run_id"]}')
            # Exact retrieved text, no generated summaries or filesystem links.
            st.text(match["text"])


def _check_access():
    access.require_modify()
    if st.session_state.get("intelligence_requests", 0) >= MAX_SESSION_REQUESTS:
        raise ConsultationError("access", "session_limit")


def _reserve():
    # Recheck on submission, not merely through disabled widget state.
    _check_access()
    used = st.session_state.get("intelligence_requests", 0)
    st.session_state["intelligence_requests"] = used + 1


def _diagnose(error, stage):
    if isinstance(error, ConsultationError):
        stage, code = error.stage, error.reason_code
    elif isinstance(error, PermissionError):
        stage, code = "access", "access_denied"
    else:
        code = "stage_error"
    # No exception message, traceback, identifiers, query or evidence.
    logger.warning("Project Intelligence stage=%s reason_code=%s", stage, code)
    labels = {"access": "Доступ и лимит", "archive": "Архив отчётов", "rag": "Нормативный поиск",
              "configuration": "Подключение к AI", "preparation": "Подготовка контекста",
              "llm": "Запрос к AI", "response": "Ответ AI", "validation": "Проверка ответа AI"}
    st.error(tr("Не удалось выполнить консультацию. Этап: {stage}. Код: {code}.",
                stage=tr(labels.get(stage, "Подготовка контекста")), code=code))


def _remember_scope():
    st.session_state["intelligence_saved_scope"] = st.session_state["intelligence_scope"]


def _remember_question():
    st.session_state["intelligence_saved_question"] = st.session_state["intelligence_question"]


def _restore_question(question):
    st.session_state["intelligence_saved_question"] = question
    st.session_state["intelligence_question"] = question


def _remember_recent(question):
    if question.strip():
        previous = st.session_state.get("intelligence_recent_questions", [])
        st.session_state["intelligence_recent_questions"] = [question] + [q for q in previous if q != question][:19]


def _counter():
    st.caption(tr("AI-консультации: использовано {used} из 10", used=st.session_state.get("intelligence_requests", 0)))


def _show_answer(result, evidence):
    st.markdown(result["answer"])
    by_id = {e["id"]: e for e in evidence}
    for citation in result["citations"]:
        source = by_id[citation["id"]]
        st.caption(tr("Нормативные документы") if source["kind"] == "regulation" else tr("Архив отчётов"))
        st.text(source["source"] + (" · " + citation["clause"] if citation["clause"] else ""))
        if source["kind"] == "archive":
            st.caption(f'{source["analysis_date"]} · {source["title"]} · {source["run_id"]}')
        st.text(source["text"])


def render_intelligence(root):
    st.header("Project Intelligence")
    # Render before the tabs so both paid actions share this visible counter.
    counter = st.empty()
    st.caption(tr("Лимит текущего сеанса, независим от запусков Project Agent"))
    st.caption(tr("Исторические AI-оценки не являются независимо подтверждёнными фактами. Сводка не заменяет управление портфелем."))
    try:
        rows, errors = archive_rows(root / "data/analysis_runs")
    except (OSError, ValueError) as error:
        _diagnose(error, "archive")
        rows, errors = [], 0
    if errors:
        st.warning(tr("Повреждённых записей пропущено: {count}", count=errors))
    knowledge, portfolio = st.tabs([tr("Ассистент знаний"), tr("Портфельная аналитика")])
    with knowledge:
        _knowledge(root, rows)
    with portfolio:
        _portfolio(rows)
    with counter:
        _counter()


def _knowledge(root, rows):
    scope_labels = {"both": tr("Корпоративные документы и отчёты"), "regulations": tr("Нормативные документы"),
                    "archive": tr("Архив отчётов")}
    saved_scope = st.session_state.get("intelligence_saved_scope", "both")
    st.session_state.setdefault("intelligence_scope", saved_scope if saved_scope in scope_labels else "both")
    scope = st.selectbox(tr("Источники информации"), ("both", "regulations", "archive"),
                         format_func=scope_labels.__getitem__, key="intelligence_scope", on_change=_remember_scope)
    st.caption(tr("Ответы формируются на основе корпоративных документов и сохранённых отчётов с указанием источников"))
    for message in st.session_state.get("intelligence_chat", []):
        with st.chat_message("user"):
            st.text(message["question"])
        with st.chat_message("assistant"):
            _show_answer(message["result"], message["evidence"])
    recent = st.session_state.get("intelligence_recent_questions", [])
    if recent:
        st.caption(tr("Недавние вопросы"))
        for index, previous in enumerate(recent):
            label = previous[:77] + "…" if len(previous) > 80 else previous
            st.button(label, key=f"intelligence_recent_{index}", help=previous,
                      on_click=_restore_question, args=(previous,), type="tertiary")
    st.session_state.setdefault("intelligence_question", st.session_state.get("intelligence_saved_question", ""))
    question = st.text_area(tr("Ваш вопрос"), max_chars=2000, key="intelligence_question", on_change=_remember_question)
    st.caption(tr("Поиск по документам может использовать платный embeddings API; до 10 попыток за сеанс. Лимит AI-консультаций относится только к генеративным ответам."))
    if scope != "archive" and not access.can_modify():
        st.caption(tr("В режиме просмотра доступен поиск только в архиве отчётов."))
    if st.button(tr("Найти в источниках"), key="intelligence_local_search",
                 disabled=not question.strip() or (scope != "archive" and not access.can_modify())):
        _remember_recent(question)
        try:
            with st.spinner(tr("Ищу информацию…")):
                _find_sources(root, rows, question, scope)
        except Exception as error:
            _diagnose(error, "preparation")
    if st.button(tr("Получить AI-ответ"), key="intelligence_answer", disabled=not access.can_modify() or not question.strip()):
        stage = "access"
        try:
            _check_access()
            _remember_recent(question)
            with st.spinner(tr("Ищу информацию и формирую ответ…")):
                stage = "preparation"
                evidence = _find_sources(root, rows, question, scope)
                if not evidence:
                    st.info(tr("Подтверждающие сведения не найдены."))
                    return
                stage = "llm"
                result, evidence = answer(question, evidence, language().lower(), before_llm=_reserve)
            history = st.session_state.get("intelligence_chat", [])
            st.session_state["intelligence_chat"] = (history + [{"question": question, "result": result, "evidence": evidence}])[-10:]
            with st.chat_message("user"):
                st.text(question)
            with st.chat_message("assistant"):
                _show_answer(result, evidence)
        except Exception as error:
            _diagnose(error, stage)
    cached = st.session_state.get("intelligence_search_results")
    if cached:
        try:
            if cached["key"] == _search_key(root, question, scope):
                _show_matches(cached["evidence"])
        except OSError as error:
            _diagnose(error, "preparation")


def _portfolio(rows):
    if not rows:
        st.info(tr("Успешных архивных анализов пока нет."))
        return
    names = {r["project_key"]: r["name"] for r in rows}
    # Identical names remain distinct choices; UID is not used as the display name.
    options = list(names)
    labels = {key: names[key] + (f" ({key[0]}, {options.index(key) + 1})"
                                if list(names.values()).count(names[key]) > 1 else "") for key in options}
    selected = st.multiselect(tr("Проекты для сводки"), options, default=options,
                             format_func=labels.__getitem__, key="intelligence_projects")
    start = st.date_input(tr("С даты анализа"), min(date.fromisoformat(r["analysis_date"]) for r in rows), key="intelligence_start")
    end = st.date_input(tr("По дату анализа"), date.today(), key="intelligence_end")
    if start > end:
        st.warning(tr("Начало периода должно быть не позже окончания."))
        return
    chosen = select_rows(rows, selected, start, end)
    summary = summarize(chosen)
    st.write(tr("Проектов: {projects}; запусков: {runs}; упоминаний проблем: {issues}; различных точных формулировок: {distinct}.",
                projects=summary["projects"], runs=summary["runs"], issues=summary["issue_occurrences"], distinct=summary["distinct_formulations"]))
    st.caption(tr("Повторы — одинаковые формулировки и ссылки в разных отчётах, не уникальные непрерывные инциденты. Изменение числа AI-замечаний не доказывает изменение состояния проектов."))
    st.write({tr({"high": "Высокий", "medium": "Средний", "low": "Низкий"}[key]): value
              for key, value in summary["priorities"].items()})
    if summary["issues"]:
        st.dataframe([{tr("Проект"): e["project"], tr("Дата анализа"): e["analysis_date"],
                       tr("Проблема"): e["title"], tr("Рекомендация"): e["action"],
                       tr("Отчёт"): e["run_id"]} for e in summary["issues"]], hide_index=True, width="stretch")
    st.subheader(tr("Повторяющиеся формулировки"))
    for entries in summary["repeated"]:
        st.text(entries[0]["project"] + " · " + entries[0]["title"])
        for entry in entries:
            st.caption(entry["analysis_date"] + " · " + entry["run_id"])
    st.info(tr("Архивных AI-оценок недостаточно для вывода о фактической динамике сроков, прогресса или устранении рисков."))
    st.caption(tr("Сводное заключение использует ограниченную выборку; полный состав показан в таблице. До 10 платных запросов за сеанс совместно с ассистентом."))
    if st.button(tr("Сформировать сводное заключение"), key="intelligence_summary", disabled=not access.can_modify() or not chosen):
        stage = "access"
        try:
            _check_access()
            stage = "preparation"
            evidence = []
            for row in chosen:
                evidence.append({"kind": "archive", "source": row["name"], "run_id": row["run_id"],
                                 "analysis_date": row["analysis_date"], "title": tr("Оценка проекта"),
                                 "text": row["assessment"] + "\n" + "\n".join(
                                     i["title"] + ": " + i["recommended_action"] for i in row["issues"])})
            evidence = bounded_evidence(evidence)
            stage = "llm"
            with st.spinner(tr("Формирую портфельное заключение…")):
                st.session_state["intelligence_portfolio_answer"] = {
                    "selection": [(r["run_id"], r["project_key"]) for r in chosen],
                    "response": answer("Summarize the selected historical project assessments, priorities and actions. "
                                       "State the evidence coverage and limitations; do not infer factual trends.", evidence, language().lower(), before_llm=_reserve)}
        except Exception as error:
            _diagnose(error, stage)
    saved = st.session_state.get("intelligence_portfolio_answer")
    if saved and saved["selection"] == [(r["run_id"], r["project_key"]) for r in chosen]:
        st.caption(tr("Источников в контексте заключения: {count}", count=len(saved["response"][1])))
        _show_answer(*saved["response"])
