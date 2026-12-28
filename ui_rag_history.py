"""Knowledge-base query drafts and isolated, bounded per-login search history."""

from datetime import datetime, timezone

import streamlit as st

import ui_access as access
from ui_localization import display_time, tr
from src.intelligence.history import load_history, remember_search


LIMIT = 20


def _directory(root):
    return root / "data/intelligence_history/rag"


def bind_rag_state(root):
    user = access.authenticated_user()
    if "rag_history_owner" in st.session_state and st.session_state["rag_history_owner"] != user:
        for key in ("rag_query", "rag_saved_query", "rag_top_k", "rag_saved_top_k", "rag_history_records"):
            st.session_state.pop(key, None)
    st.session_state["rag_history_owner"] = user
    st.session_state.setdefault("rag_query", st.session_state.get("rag_saved_query", ""))
    st.session_state.setdefault("rag_top_k", st.session_state.get("rag_saved_top_k", 5))
    if user:
        data, errors = load_history(_directory(root), user)
        st.session_state["rag_history_records"] = data["searches"][:LIMIT]
        if errors:
            st.warning(tr("Некоторые записи истории повреждены. Доступные записи показаны; исходный файл не перезаписывается."))


def remember_rag_query():
    st.session_state["rag_saved_query"] = st.session_state["rag_query"]


def remember_rag_top_k():
    st.session_state["rag_saved_top_k"] = st.session_state["rag_top_k"]


def record_rag_search(root, query, top_k):
    user = access.authenticated_user()
    if user:
        remember_search(_directory(root), user, query, "regulations", top_k, limit=LIMIT)
        st.session_state["rag_history_records"] = load_history(_directory(root), user)[0]["searches"][:LIMIT]
    else:
        # Standalone local UI without a trusted login keeps history in memory only.
        record = {"query": query, "scope": "regulations", "top_k": top_k,
                  "used_at": datetime.now(timezone.utc).isoformat()}
        previous = st.session_state.get("rag_history_records", [])
        st.session_state["rag_history_records"] = [record, *[r for r in previous if (r["query"], r["top_k"]) != (query, top_k)]][:LIMIT]


def _open_query(record):
    st.session_state["rag_saved_query"] = st.session_state["rag_query"] = record["query"]
    st.session_state["rag_saved_top_k"] = st.session_state["rag_top_k"] = record["top_k"]


def render_rag_history():
    with st.expander(tr("История нормативного поиска"), expanded=False):
        for index, record in enumerate(st.session_state.get("rag_history_records", [])):
            st.caption(display_time(record["used_at"]) + " · " + tr("Фрагментов: {count}", count=record["top_k"]))
            text, action = st.columns([5, 1])
            text.caption(record["query"][:120])
            action.button(tr("Открыть"), key=f"rag_history_open_{index}", help=record["query"],
                          on_click=_open_query, args=(record,))
