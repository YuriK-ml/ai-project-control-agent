"""Small presentation-only navigation state; URLs never contain question text."""

import streamlit as st

from ui_localization import tr


APP_VERSION = "1.0.0"
APP_RELEASE_STATUS = "Первая версия для пилотной эксплуатации"
SECTIONS = {"agent": "Агент", "additional": "Дополнительно", "intelligence": "Project Intelligence"}


def restore_navigation():
    if not st.session_state.get("navigation_restored"):
        st.session_state.setdefault("main_section", SECTIONS.get(st.query_params.get("section"), "Агент"))
        lang = st.query_params.get("lang", "RU")
        st.session_state.setdefault("ui_language", lang if lang in ("RU", "EN") else "RU")
        st.session_state["navigation_restored"] = True


def remember_navigation():
    section = st.session_state.get("main_section", "Агент")
    st.query_params["section"] = next((key for key, value in SECTIONS.items() if value == section), "agent")
    st.query_params["lang"] = st.session_state.get("ui_language", "RU")


def _remember_tab(group, key, labels):
    label = st.session_state[key]
    code = next(code for code, text in labels.items() if text == label)
    st.session_state["navigation_" + group] = code
    st.query_params[group] = code


def navigation_tabs(group, entries):
    """Keep stable URL values while tab labels follow the interface language."""
    labels = {code: tr(label) for code, label in entries.items()}
    saved = st.session_state.get("navigation_" + group, st.query_params.get(group))
    code = saved if saved in labels else next(iter(labels))
    key = "navigation_tabs_" + group
    # Reapply the durable code after widget cleanup or translated-label changes.
    st.session_state[key] = labels[code]
    return st.tabs(list(labels.values()), key=key, on_change=_remember_tab, args=(group, key, labels))


def select_reports():
    st.session_state["navigation_additional"] = "reports"
    st.query_params["additional"] = "reports"
    remember_navigation()
