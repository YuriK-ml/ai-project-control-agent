"""Web permissions only. Nginx must overwrite the identity header after Basic Auth.

Streamlit must remain reachable only through that proxy (loopback upstreams).
CLI and scheduled processes do not use this module.
"""

import json
from pathlib import Path

import streamlit as st
from streamlit.runtime.scriptrunner import get_script_run_ctx


ROLES_PATH = Path(__file__).resolve().parent / "config/user_roles.json"
IDENTITY_HEADER = "X-Authenticated-User"
ROLE_PERMISSIONS = {"full": frozenset({"modify"}), "read_only": frozenset()}


def _valid_username(value):
    return (isinstance(value, str) and 0 < len(value) <= 200 and value.isprintable()
            and not any(char.isspace() or char in ":," for char in value))


def authenticated_user():
    """Use the current connection context, never widget/session/query state."""
    if get_script_run_ctx(suppress_warning=True) is None:
        return None
    try:
        values = st.context.headers.get_all(IDENTITY_HEADER)
    except (AttributeError, KeyError, TypeError):
        return None
    if not isinstance(values, (list, tuple)) or len(values) != 1 or not _valid_username(values[0]):
        return None
    return values[0]


def load_roles(path=None):
    """Missing or invalid configuration never grants write access. No caching/writes."""
    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate user")
            result[key] = value
        return result

    try:
        roles = json.loads(Path(path if path is not None else ROLES_PATH).read_text(encoding="utf-8"),
                           object_pairs_hook=unique_object)
        if not isinstance(roles, dict) or any(
            not _valid_username(user) or not isinstance(role, str) or role not in ROLE_PERMISSIONS
            for user, role in roles.items()
        ):
            return {}
        return roles
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def current_role():
    user = authenticated_user()
    if user is None:
        return None
    return load_roles().get(user, "read_only")


def can_modify():
    return "modify" in ROLE_PERMISSIONS.get(current_role(), frozenset())


def require_modify():
    """Recheck immediately before a web mutation, even when its widget is disabled."""
    if not can_modify():
        raise PermissionError("Изменение данных недоступно для текущего пользователя.")
