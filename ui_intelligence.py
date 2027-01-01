"""Project Intelligence presentation; existing agent workflows remain independent."""

from datetime import date, datetime, timezone
import logging

import streamlit as st

import ui_access as access
from ui_localization import language, tr, display_time, regulatory_result_title
from ui_navigation import navigation_tabs
from src.intelligence.archive import (archive_rows, search_archive, select_rows, summarize,
                                      archive_page, group_archive_matches)
from src.intelligence.assistant import (MAX_SESSION_REQUESTS, MAX_MATERIAL, MAX_MATERIALS, MAX_CONTEXT, answer, bounded_evidence,
                                        MAX_REQUEST, retrieve_regulations, ConsultationError, selected_evidence)
from src.intelligence.history import load_history, remember_search, remember_consultation


logger = logging.getLogger(__name__)
MAX_SESSION_SEARCHES = 10


def _search_key(root, question, scope, top_k=10, hybrid=True):
    """The active collection changes on rebuild; archive edits invalidate the cache."""
    manifest = root / "data/chroma_db/active.json"
    index = manifest.read_bytes() if scope != "archive" and manifest.is_file() else None
    archive = ()
    if scope != "regulations":
        archive = tuple(sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                               for p in (root / "data/analysis_runs").glob("*.json")))
    return (str(root.resolve()), question, scope, top_k if scope != "archive" else None,
            hybrid if scope != "archive" else None, index, archive)


def _find_sources(root, rows, question, scope, top_k=10, hybrid=True):
    if not question.strip() or scope not in ("both", "archive", "regulations"):
        raise ConsultationError("preparation", "invalid_request")
    key = _search_key(root, question, scope, top_k, hybrid)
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
            evidence.extend(retrieve_regulations(root, question, top_k=top_k, hybrid=hybrid))
        except Exception:
            raise ConsultationError("rag", "search_failed") from None
    if scope != "regulations":
        try:
            evidence.extend(search_archive(rows, question))
        except Exception:
            raise ConsultationError("archive", "search_failed") from None
    _invalidate_sources()
    st.session_state["intelligence_search_results"] = {"key": key, "evidence": evidence}
    return evidence


def _invalidate_sources():
    # Streamlit has already queued callbacks for every changed widget in a batch.
    # Never delete their keys here: a later checkbox callback may still need them.
    for key in ("intelligence_search_results", "intelligence_selected_materials",
                "intelligence_saved_page", "intelligence_active_answer", "intelligence_question_suggestion"):
        st.session_state.pop(key, None)
    st.session_state["intelligence_selection_generation"] = st.session_state.get("intelligence_selection_generation", 0) + 1
    st.session_state["intelligence_reset_material_widgets"] = True


def _reset_material_widgets():
    # Apply resets during rendering, before any material/page widget is created.
    if st.session_state.pop("intelligence_reset_material_widgets", False):
        for key in list(st.session_state):
            if key.startswith("intelligence_material_") and key.removeprefix("intelligence_material_").isdigit():
                st.session_state[key] = False
        st.session_state["intelligence_archive_page"] = 1
        st.session_state["intelligence_saved_page"] = 1


def _select_material(position, key, generation):
    # Reject events from an invalidated result set, including queued old widgets.
    cached = st.session_state.get("intelligence_search_results")
    if (generation != st.session_state.get("intelligence_selection_generation", 0)
            or not cached or key not in st.session_state
            or not position.isdigit() or int(position) >= len(cached["evidence"])):
        return
    st.session_state.pop("intelligence_active_answer", None)
    st.session_state.pop("intelligence_question_suggestion", None)
    selected = set(st.session_state.get("intelligence_selected_materials", set()))
    if st.session_state[key]:
        selected.add(position)
    else:
        selected.discard(position)
    st.session_state["intelligence_selected_materials"] = selected


def _material_checkbox(position):
    key = "intelligence_material_" + position
    st.session_state.setdefault(key, position in st.session_state.get("intelligence_selected_materials", set()))
    generation = st.session_state.get("intelligence_selection_generation", 0)
    st.checkbox(tr("Включить в AI-контекст"), key=key, on_change=_select_material, args=(position, key, generation),
                label_visibility="collapsed", help=tr("Включить в AI-контекст"))


def _analysis_date(value):
    try:
        return date.fromisoformat(value).strftime("%d.%m.%Y")
    except (ValueError, TypeError):
        return tr("Не указано")


def _remember_sort():
    st.session_state["intelligence_saved_sort"] = st.session_state["intelligence_archive_sort"]
    st.session_state["intelligence_saved_page"] = 1
    st.session_state["intelligence_archive_page"] = 1


def _remember_page():
    st.session_state["intelligence_saved_page"] = st.session_state["intelligence_archive_page"]


def _open_saved_report(run_id):
    from streamlit_app import open_report
    open_report(run_id)


def _show_matches(evidence):
    _reset_material_widgets()
    st.caption(tr("Найденные фрагменты"))
    if not evidence:
        st.info(tr("Подтверждающие сведения не найдены."))
    indexed = [(str(index), match) for index, match in enumerate(evidence)]
    for position, match in indexed:
        if match["kind"] != "regulation":
            continue
        selection, details = st.columns([1, 12], vertical_alignment="center")
        with selection:
            _material_checkbox(position)
        with details:
            with st.expander(regulatory_result_title(int(position) + 1, match["source"], match.get("clause")), expanded=False):
                if match.get("clause"):
                    st.caption(tr("Нормативный пункт: {clause}", clause=match["clause"]))
                st.text(match["text"])
    archived = [(position, match) for position, match in indexed if match["kind"] == "archive"]
    if not archived:
        return
    st.session_state.setdefault("intelligence_archive_sort", st.session_state.get("intelligence_saved_sort", "date"))
    labels = {"date": tr("По дате анализа, новые сначала"), "relevance": tr("По релевантности")}
    sort = st.selectbox(tr("Сортировка"), ("date", "relevance"), format_func=labels.__getitem__,
                        key="intelligence_archive_sort", on_change=_remember_sort)
    pages = (len(archived) + 19) // 20
    st.caption(tr("Найдено проблем: {count}. Страниц: {pages}.", count=len(archived), pages=pages))
    st.session_state.setdefault("intelligence_archive_page", st.session_state.get("intelligence_saved_page", 1))
    page = st.number_input(tr("Страница"), min_value=1, max_value=pages, step=1,
                           key="intelligence_archive_page", on_change=_remember_page)
    grouped = group_archive_matches(archive_page(archived, sort, page))
    for project_index, runs in enumerate(grouped.values()):
        first = next(iter(runs.values()))[0][1]
        st.subheader(first["source"])
        for (day, run_id), matches in runs.items():
            st.caption(tr("Анализ от {date}", date=_analysis_date(day)),
                       help=tr("ID отчёта: {id}", id=run_id))
            st.button(tr("Открыть сохранённый отчёт"), key=f"intelligence_report_{run_id}_{project_index}",
                      on_click=_open_saved_report, args=(run_id,))
            for position, match in matches:
                selection, details = st.columns([1, 12], vertical_alignment="center")
                with selection:
                    _material_checkbox(position)
                with details:
                    with st.expander(match["title"], expanded=False):
                        st.caption(tr("Факты"))
                        for fact in match["facts"]:
                            st.text(fact)
                        st.caption(tr("Управленческая оценка"))
                        st.text(match["management_assessment"])
                        st.caption(tr("Рекомендация"))
                        st.text(match["recommended_action"])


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
    _invalidate_sources()
    st.session_state["intelligence_saved_scope"] = st.session_state["intelligence_scope"]


def _remember_question():
    _invalidate_sources()
    st.session_state["intelligence_saved_question"] = st.session_state["intelligence_question"]


def _remember_ai_question():
    st.session_state["intelligence_saved_ai_question"] = st.session_state["intelligence_ai_question"]
    st.session_state.pop("intelligence_active_answer", None)


def _begin_source_search():
    # A button callback runs before rendering, including on cached/repeated searches.
    # Keep search settings, selected sources and saved consultation history intact.
    st.session_state["intelligence_saved_ai_question"] = ""
    st.session_state["intelligence_ai_question"] = ""
    st.session_state.pop("intelligence_question_suggestion", None)
    st.session_state.pop("intelligence_active_answer", None)


def _restore_question(question):
    st.session_state.pop("intelligence_active_answer", None)
    if question != st.session_state.get("intelligence_saved_question", ""):
        _invalidate_sources()
    st.session_state["intelligence_saved_question"] = question
    st.session_state["intelligence_question"] = question


def _remember_top_k():
    _invalidate_sources()
    st.session_state["intelligence_saved_top_k"] = st.session_state["intelligence_top_k"]


def _remember_hybrid():
    _invalidate_sources()
    st.session_state["intelligence_saved_hybrid"] = st.session_state["intelligence_hybrid"]


def _suggest_question(query, chosen):
    kinds = {entry["kind"] for entry in chosen}
    if kinds == {"archive", "regulation"}:
        task = "Сопоставь только отмеченные управленческие проблемы из архивных отчётов с отмеченными нормативными требованиями. Отделяй подтверждённые сведения от предположений и предложи обоснованные действия."
    elif kinds == {"regulation"}:
        task = "Объясни требования только отмеченных нормативных материалов применительно к теме вопроса и укажи предусмотренные ими действия."
    elif kinds == {"archive"}:
        task = "Проанализируй только отмеченные управленческие проблемы из архивных отчётов, сопоставь изложенные факты и оценки и предложи обоснованные действия. Не считай архивные AI-оценки независимо подтверждёнными фактами."
    else:
        return ""
    return tr("Тема и цель: {query}", query=query) + "\n\n" + tr(task) + "\n" + tr(
        "Не придумывай факты, причины задержек или отсутствующие документы. Если выбранных материалов недостаточно, явно укажи ограничения.")


def _apply_suggested_question(root):
    suggestion = st.session_state.get("intelligence_question_suggestion")
    cached = st.session_state.get("intelligence_search_results")
    key = _search_key(root, st.session_state.get("intelligence_question", ""),
                      st.session_state.get("intelligence_scope", "both"),
                      st.session_state.get("intelligence_top_k", st.session_state.get("intelligence_saved_top_k", 10)),
                      st.session_state.get("intelligence_hybrid", st.session_state.get("intelligence_saved_hybrid", True)))
    if (suggestion and cached and key == cached["key"] == suggestion["key"]
            and suggestion["selected"] == st.session_state.get("intelligence_selected_materials", set())
            and 0 < len(suggestion["text"]) <= MAX_REQUEST):
        st.session_state["intelligence_saved_ai_question"] = suggestion["text"]
        st.session_state["intelligence_ai_question"] = suggestion["text"]
        st.session_state.pop("intelligence_active_answer", None)
    st.session_state.pop("intelligence_question_suggestion", None)


def _remember_recent(question):
    if question.strip():
        previous = st.session_state.get("intelligence_recent_questions", [])
        st.session_state["intelligence_recent_questions"] = [question] + [q for q in previous if q != question][:19]


def _bind_history(root):
    user = access.authenticated_user()
    owner = st.session_state.get("intelligence_history_owner")
    if owner is not None and owner != user:
        _invalidate_sources()
        for key in ("intelligence_chat", "intelligence_recent_questions", "intelligence_history_data",
                    "intelligence_opened_consultation"):
            st.session_state.pop(key, None)
        for key in ("intelligence_question", "intelligence_saved_question", "intelligence_ai_question",
                    "intelligence_saved_ai_question"):
            st.session_state[key] = ""
    st.session_state["intelligence_history_owner"] = user
    if user:
        data, errors = load_history(root / "data/intelligence_history", user)
        st.session_state["intelligence_history_data"] = data
        if errors:
            st.warning(tr("Некоторые записи истории повреждены. Доступные записи показаны; исходный файл не перезаписывается."))


def _record_search(root, query, scope, top_k):
    user = access.authenticated_user()
    if user:
        remember_search(root / "data/intelligence_history", user, query, scope, top_k)
        st.session_state["intelligence_history_data"] = load_history(root / "data/intelligence_history", user)[0]
    else:
        # Standalone presentation/testing has no server-confirmed user: session only.
        data = st.session_state.setdefault("intelligence_history_data", {"searches": [], "consultations": []})
        record = {"query": query, "scope": scope, "top_k": top_k, "used_at": datetime.now(timezone.utc).isoformat()}
        data["searches"] = [record, *[r for r in data["searches"] if (r["query"], r["scope"], r["top_k"]) != (query, scope, top_k)]][:30]


def _record_consultation(root, message):
    user = access.authenticated_user()
    if user:
        saved = remember_consultation(root / "data/intelligence_history", user, message)
        st.session_state["intelligence_history_data"] = load_history(root / "data/intelligence_history", user)[0]
    else:
        saved = {k: message[k] for k in ("answered_at", "search_query", "question", "result", "evidence")}
        saved["id"] = message["answered_at"]
        data = st.session_state.setdefault("intelligence_history_data", {"searches": [], "consultations": []})
        data["consultations"] = [saved, *data["consultations"]][:30]
    return saved


def _open_search(record):
    changed = (st.session_state.get("intelligence_saved_question", ""),
               st.session_state.get("intelligence_saved_scope", "both"),
               st.session_state.get("intelligence_saved_top_k", 10)) != (record["query"], record["scope"], record["top_k"])
    if changed:
        _invalidate_sources()
    st.session_state.pop("intelligence_active_answer", None)
    st.session_state["intelligence_saved_question"] = st.session_state["intelligence_question"] = record["query"]
    st.session_state["intelligence_saved_scope"] = st.session_state["intelligence_scope"] = record["scope"]
    st.session_state["intelligence_saved_top_k"] = st.session_state["intelligence_top_k"] = record["top_k"]


def _open_consultation(record):
    st.session_state["intelligence_opened_consultation"] = record


def _close_consultation():
    st.session_state.pop("intelligence_opened_consultation", None)


def _counter():
    st.caption(tr("AI-консультации: использовано {used} из 10", used=st.session_state.get("intelligence_requests", 0)))


def _show_answer(result, evidence):
    st.markdown(result["answer"])
    by_id = {e["id"]: e for e in evidence}
    st.caption(tr("Использованные источники"))
    seen = set()
    for citation in result["citations"]:
        if citation["id"] in seen:
            continue
        seen.add(citation["id"])
        source = by_id[citation["id"]]
        label = f'[{citation["id"]}] {source["source"]}'
        if source["kind"] == "archive":
            label += f' · {source["title"]} · {_analysis_date(source["analysis_date"])}'
        with st.expander(label, expanded=False):
            if source.get("clause"):
                st.caption(tr("Нормативный пункт: {clause}", clause=source["clause"]))
            if source["kind"] == "archive":
                st.caption(tr("ID отчёта: {id}", id=source["run_id"]))
            st.text(source["text"])


def _show_consultation_history(active):
    data = st.session_state.get("intelligence_history_data", {"searches": [], "consultations": []})
    with st.expander(tr("История"), expanded=False):
        st.caption(tr("История доступна только текущему Basic Auth-логину. При общих реквизитах она общая для использующих их людей."))
        with st.expander(tr("Поисковые запросы"), expanded=False):
            for index, record in enumerate(data["searches"]):
                st.caption(display_time(record["used_at"]) + " · " + record["query"][:80])
                st.button(tr("Открыть"), key=f"intelligence_recent_{index}", help=record["query"], on_click=_open_search, args=(record,))
        with st.expander(tr("AI-консультации"), expanded=False):
            for record in data["consultations"]:
                st.caption(display_time(record["answered_at"]) + " · " + record["question"][:80])
                st.button(tr("Открыть"), key="intelligence_consultation_" + record["id"], help=record["question"], on_click=_open_consultation, args=(record,))
            opened = st.session_state.get("intelligence_opened_consultation")
            if opened:
                st.caption(tr("Сохранённая консультация") + " · " + display_time(opened["answered_at"]))
                st.button(tr("Закрыть просмотр"), key="intelligence_close_consultation", on_click=_close_consultation)
                st.text(opened["question"])
                st.caption(tr("Поисковый запрос") + ": " + opened["search_query"])
                _show_answer(opened["result"], opened["evidence"])


def render_intelligence(root):
    st.header(tr("Project Intelligence"))
    _bind_history(root)
    # Render before the tabs so both paid actions share this visible counter.
    counter = st.empty()
    st.caption(tr("Лимит текущего сеанса, независим от запусков Project Agent"))
    try:
        rows, errors = archive_rows(root / "data/analysis_runs")
    except (OSError, ValueError) as error:
        _diagnose(error, "archive")
        rows, errors = [], 0
    if errors:
        st.warning(tr("Повреждённых записей пропущено: {count}", count=errors))
    knowledge, portfolio = navigation_tabs("intelligence", {
        "consultations": "Поиск и AI-консультации", "portfolio": "Портфельная аналитика"})
    with knowledge:
        _knowledge(root, rows)
    with portfolio:
        st.info(tr("Будущий функционал. Портфельная аналитика находится в разработке"))
    with counter:
        _counter()


def _knowledge(root, rows):
    scope_labels = {"both": tr("Все источники"), "regulations": tr("Корпоративные нормативные документы"),
                    "archive": tr("Архив отчётов по проектам")}
    saved_scope = st.session_state.get("intelligence_saved_scope", "both")
    st.session_state.setdefault("intelligence_scope", saved_scope if saved_scope in scope_labels else "both")
    scope = st.selectbox(tr("Источники информации"), ("both", "regulations", "archive"),
                         format_func=scope_labels.__getitem__, key="intelligence_scope", on_change=_remember_scope)
    st.caption(tr("Ответы формируются на основе корпоративных документов и сохранённых отчётов с указанием источников"))
    st.session_state.setdefault("intelligence_question", st.session_state.get("intelligence_saved_question", ""))
    question = st.text_area(tr("Поисковый запрос"), max_chars=2000, key="intelligence_question", on_change=_remember_question)
    top_k = st.session_state.get("intelligence_saved_top_k", 10)
    hybrid = st.session_state.get("intelligence_saved_hybrid", True)
    if scope != "archive":
        st.session_state.setdefault("intelligence_top_k", top_k)
        top_k = st.selectbox(tr("Число нормативных фрагментов"), (3, 5, 10, 15), key="intelligence_top_k", on_change=_remember_top_k)
        st.session_state.setdefault("intelligence_hybrid", hybrid)
        hybrid = st.checkbox(tr("Гибридный поиск по нормативной базе"), key="intelligence_hybrid", on_change=_remember_hybrid,
                             help=tr("Ищет по смыслу и ключевым словам. Результаты объединяются в один список. Отключите для обычного семантического поиска"))
    if scope != "archive" and not access.can_modify():
        st.caption(tr("В режиме просмотра доступен поиск только в архиве отчётов."))
    if st.button(tr("Найти в источниках"), key="intelligence_local_search",
                 on_click=_begin_source_search,
                 disabled=not question.strip() or (scope != "archive" and not access.can_modify()),
                 help=tr("Поиск по документам может использовать платный embeddings API; до 10 попыток за сеанс. Лимит AI-консультаций относится только к генеративным ответам.")):
        _remember_recent(question)
        try:
            with st.spinner(tr("Ищу информацию…")):
                _find_sources(root, rows, question, scope, top_k, hybrid)
            try:
                _record_search(root, question, scope, top_k)
            except (OSError, ValueError, RuntimeError):
                st.warning(tr("Поиск выполнен, но историю сохранить не удалось. Проверьте доступность хранилища."))
        except Exception as error:
            _diagnose(error, "preparation")
    cached = st.session_state.get("intelligence_search_results")
    current = False
    if cached:
        try:
            current = cached["key"] == _search_key(root, question, scope, top_k, hybrid)
        except OSError as error:
            _diagnose(error, "preparation")
    chosen = []
    if current:
        _show_matches(cached["evidence"])
        selected = st.session_state.get("intelligence_selected_materials", set())
        chosen = [{key: value for key, value in match.items() if key not in (
                    "score", "facts", "management_assessment", "recommended_action")}
                  for index, match in enumerate(cached["evidence"]) if str(index) in selected]
    st.caption(tr("Выбрано материалов: {count}", count=len(chosen)))
    st.session_state.setdefault("intelligence_ai_question", st.session_state.get("intelligence_saved_ai_question", ""))
    ai_question = st.text_area(tr("Вопрос к AI"), max_chars=MAX_REQUEST, key="intelligence_ai_question", on_change=_remember_ai_question)
    st.caption(tr("AI ответит на этот вопрос, используя только отмеченные вами материалы. Перед отправкой вопрос можно изменить"))
    if st.button(tr("Предложить вопрос по выбранным материалам"), key="intelligence_suggest_question", disabled=not chosen):
        st.session_state["intelligence_question_suggestion"] = {
            "text": _suggest_question(question, chosen), "key": cached["key"], "selected": set(selected)}
    suggestion = st.session_state.get("intelligence_question_suggestion")
    if suggestion:
        st.caption(tr("Предложенный вопрос"))
        st.text(suggestion["text"])
        too_long = len(suggestion["text"]) > MAX_REQUEST
        if too_long:
            st.warning(tr("Предложенный вопрос: {size} символов, максимум {limit}. Сократите поисковый запрос или задайте вопрос вручную.",
                          size=len(suggestion["text"]), limit=MAX_REQUEST))
        st.button(tr("Заменить вопрос предложенным"), key="intelligence_apply_question", disabled=too_long,
                  on_click=_apply_suggested_question, args=(root,))
    if st.button(tr("Сформировать AI-ответ"), key="intelligence_answer", disabled=not access.can_modify() or not chosen or not ai_question.strip()):
        stage = "access"
        try:
            _check_access()
            with st.spinner(tr("Ищу информацию и формирую ответ…")):
                stage = "preparation"
                if not current or cached["key"] != _search_key(root, question, scope, top_k, hybrid):
                    raise ConsultationError("preparation", "stale_selection")
                selected_evidence(chosen)
                stage = "llm"
                result, evidence = answer(ai_question, chosen, language().lower(), before_llm=_reserve)
            history = st.session_state.get("intelligence_chat", [])
            message = {"question": ai_question, "search_query": question, "result": result, "evidence": evidence,
                       "answered_at": datetime.now(timezone.utc).isoformat(),
                       "context_key": cached["key"], "selected": set(selected)}
            st.session_state["intelligence_chat"] = (history + [message])[-10:]
            st.session_state["intelligence_active_answer"] = message
            try:
                _record_consultation(root, message)
            except (OSError, ValueError, RuntimeError):
                st.warning(tr("Ответ получен, но историю сохранить не удалось. Скопируйте ответ и проверьте хранилище."))
        except Exception as error:
            if isinstance(error, ConsultationError) and error.reason_code == "context_limit":
                if error.material_size is not None:
                    st.warning(tr("Материал {number}: {size} символов, максимум {limit}. Исключите его из выбора; автоматическая обрезка не выполняется.",
                                  number=error.material_index, size=error.material_size, limit=MAX_MATERIAL))
                else:
                    st.warning(tr("Выбрано материалов: {count} из {limit}; объём с метаданными: {size} из {total} символов. Снимите часть отметок.",
                                  count=len(chosen), limit=MAX_MATERIALS, size=error.context_size, total=MAX_CONTEXT))
            else:
                _diagnose(error, stage)
    active = st.session_state.get("intelligence_active_answer")
    if not (active and current and active.get("context_key") == cached["key"]
            and active["question"] == ai_question
            and active.get("selected") == st.session_state.get("intelligence_selected_materials", set())):
        active = None
    if active:
        st.caption(display_time(active.get("answered_at")))
        _show_answer(active["result"], active["evidence"])
    _show_consultation_history(active)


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
