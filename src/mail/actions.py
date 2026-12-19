"""Persist human decisions and explicitly approved SMTP attempts, without Streamlit state."""

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from src.mail.recipients import load_recipients, validate_email
from src.mail.smtp import send_email, smtp_settings, can_retry
from src.mail.storage import DATA_DIRECTORY, file_lock, read_json, run_path, write_json


ACTIONS_DIRECTORY = DATA_DIRECTORY / "letter_actions"
EDITABLE_STATES = {"draft", "deferred"}
STATES = EDITABLE_STATES | {"rejected", "sending", "sent", "send_failed", "send_unknown"}


def is_editable(letter):
    return letter["state"] in EDITABLE_STATES or (letter["state"] == "send_failed" and can_retry(letter["send_attempt"]))


def check_replaceable(actions):
    if any(letter["state"] in {"sending", "send_unknown"} or (
        letter["state"] == "send_failed" and not can_retry(letter["send_attempt"]))
        for letter in actions["letters"]):
        raise RuntimeError("Отправка выполняется или её результат неизвестен. Сначала проверьте состояние отправки.")


def _check_current_drafts(run, drafts, directory):
    # Default production storage: reject stale forms after regeneration/deletion.
    # Explicit directory callers can supply standalone drafts (existing Python API).
    if directory is None:
        from src.agent.letters import _letter_path, load_letters
        if _letter_path(run).with_suffix(".lock").exists():
            raise RuntimeError("Письма по этому анализу уже готовятся. Повторите просмотр позже.")
        if load_letters(run) != drafts:
            raise RuntimeError("Комплект писем изменился. Обновите просмотр перед новым действием.")


def _check_attempt(attempt):
    required = {"started_at", "finished_at", "result", "error_type"}
    if not isinstance(attempt, dict) or set(attempt) not in (required, required | {"stage", "retry_allowed"}):
        raise ValueError()
    _timestamp(attempt["started_at"])
    if attempt["result"] not in ("pending", "accepted", "failed", "unknown"):
        raise ValueError()
    if attempt["result"] == "pending":
        if attempt["finished_at"] is not None:
            raise ValueError()
    else:
        _timestamp(attempt["finished_at"])
    if attempt["error_type"] is not None and not isinstance(attempt["error_type"], str):
        raise ValueError()
    if "stage" in attempt:
        if attempt["stage"] not in ("connect", "authenticate", "submit") or type(attempt["retry_allowed"]) is not bool:
            raise ValueError()
        if attempt["retry_allowed"] and not can_retry(attempt):
            raise ValueError()


def _keep_previous_attempt(letter):
    if letter["send_attempt"] is not None:
        letter.setdefault("previous_attempts", []).append(deepcopy(letter["send_attempt"]))
        letter["send_attempt"] = None


def _now():
    return datetime.now(timezone.utc).isoformat()


def _timestamp(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None or stamp.utcoffset().total_seconds() != 0:
        raise ValueError("Некорректная временная отметка решения.")


def _initial(run, drafts):
    if run["status"] != "completed" or drafts["run_id"] != run["run_id"]:
        raise ValueError("Письма не соответствуют завершённому анализу.")
    expected = {p["version_id"]: p["name"] for p in run["projects"]}
    letters, ids = [], set()
    for draft in drafts["letters"]:
        version = draft["version_id"]
        if version not in expected or draft["name"] != expected[version] or version in ids:
            raise ValueError("Некорректная принадлежность черновика графику.")
        if not isinstance(draft["subject"], str) or not isinstance(draft["body"], str):
            raise ValueError("Некорректный черновик.")
        ids.add(version)
        letters.append({"version_id": version, "subject": draft["subject"], "body": draft["body"],
                        "recipient_id": None, "recipient_name": None, "recipient_email": None,
                        "state": "draft", "decided_at": None, "send_attempt": None, "previous_attempts": []})
    if ids != set(expected):
        raise ValueError("Нужен один черновик для каждого графика анализа.")
    return {"run_id": run["run_id"], "letters": letters}


def load_actions(run, drafts, *, directory=None):
    initial = _initial(run, drafts)
    path = run_path(run["run_id"], directory if directory is not None else ACTIONS_DIRECTORY)
    if not path.exists():
        return initial
    try:
        value = read_json(path)
        if set(value) != {"run_id", "letters"} or value["run_id"] != run["run_id"]:
            raise ValueError()
        versions = set()
        if not isinstance(value["letters"], list) or len(value["letters"]) != len(initial["letters"]):
            raise ValueError()
        for letter in value["letters"]:
            required = set(initial["letters"][0]) - {"previous_attempts"}
            if set(letter) not in (required, required | {"previous_attempts"}) or letter["state"] not in STATES:
                raise ValueError()
            previous = letter.get("previous_attempts", [])
            if not isinstance(previous, list):
                raise ValueError()
            for attempt in previous:
                _check_attempt(attempt)
                if not can_retry(attempt):
                    raise ValueError()
            if not isinstance(letter["subject"], str) or not isinstance(letter["body"], str):
                raise ValueError()
            if letter["version_id"] in versions:
                raise ValueError()
            versions.add(letter["version_id"])
            if letter["decided_at"] is not None:
                _timestamp(letter["decided_at"])
            elif letter["state"] != "draft":
                raise ValueError()
            if letter["recipient_id"] is not None:
                if not all(isinstance(letter[k], str) and letter[k].strip() for k in (
                    "recipient_id", "recipient_name", "recipient_email"
                )):
                    raise ValueError()
                validate_email(letter["recipient_email"])
            elif letter["recipient_name"] is not None or letter["recipient_email"] is not None:
                raise ValueError()
            attempt = letter["send_attempt"]
            result = {"sending": "pending", "sent": "accepted", "send_failed": "failed", "send_unknown": "unknown"}.get(letter["state"])
            if result is None:
                if attempt is not None:
                    raise ValueError()
            else:
                _check_attempt(attempt)
                if attempt["result"] != result or letter["recipient_id"] is None:
                    raise ValueError()
        if versions != {l["version_id"] for l in initial["letters"]}:
            raise ValueError()
        return value
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Файл решений повреждён или не соответствует письмам. Отправка заблокирована.") from None


def _edit(value, version_id, subject, body, recipient_id, recipients_path):
    letter = next((l for l in value["letters"] if l["version_id"] == version_id), None)
    if letter is None:
        raise ValueError("Письмо не найдено в данном анализе.")
    if not is_editable(letter):
        raise ValueError("Это письмо уже обработано. Повторная отправка и изменение решения недоступны.")
    if not isinstance(subject, str) or any(c in subject for c in "\r\n") or not isinstance(body, str):
        raise ValueError("Тема должна быть одной строкой, текст письма — строкой.")
    recipient = None
    if recipient_id is not None:
        recipient = next((r for r in load_recipients(recipients_path) if r["id"] == recipient_id), None)
        if recipient is None:
            raise ValueError("Выбранный адресат не найден в справочнике.")
    letter.update(subject=subject, body=body, recipient_id=recipient_id,
                  recipient_name=recipient["name"] if recipient else None,
                  recipient_email=recipient["email"] if recipient else None, decided_at=_now())
    return letter


def record_decision(run, drafts, version_id, subject, body, recipient_id, decision, *, directory=None, recipients_path=None):
    if decision not in ("deferred", "rejected"):
        raise ValueError("Используйте явное согласование для отправки.")
    path = run_path(run["run_id"], directory if directory is not None else ACTIONS_DIRECTORY)
    with file_lock(path):
        _check_current_drafts(run, drafts, directory)
        value = load_actions(run, drafts, directory=path.parent)
        letter = _edit(value, version_id, subject, body, recipient_id, recipients_path)
        _keep_previous_attempt(letter)
        letter["state"] = decision
        write_json(path, value)
        return deepcopy(letter)


def approve_and_send(run, drafts, version_id, subject, body, recipient_id, *, directory=None, recipients_path=None, env=None):
    """The caller must invoke this only for an explicit human 'approve and send' action."""
    path = run_path(run["run_id"], directory if directory is not None else ACTIONS_DIRECTORY)
    with file_lock(path):
        _check_current_drafts(run, drafts, directory)
        value = load_actions(run, drafts, directory=path.parent)
        existing = next((l for l in value["letters"] if l["version_id"] == version_id), None)
        if existing is not None and existing["state"] == "sent":
            return deepcopy(existing)
        letter = _edit(value, version_id, subject, body, recipient_id, recipients_path)
        if recipient_id is None or not subject.strip() or not body.strip():
            raise ValueError("Для отправки выберите адресата, заполните тему и текст.")
        settings = smtp_settings(env)
        _keep_previous_attempt(letter)
        letter["state"] = "sending"
        letter["send_attempt"] = {"started_at": _now(), "finished_at": None, "result": "pending", "error_type": None}
        # Reserve the one-shot action durably before any network side effect.
        write_json(path, value)
        try:
            result = send_email(settings, letter["recipient_email"], subject, body)
        except Exception as error:
            result = {"result": "unknown", "error_type": type(error).__name__}
        letter["send_attempt"].update(result, finished_at=_now())
        letter["state"] = {"accepted": "sent", "failed": "send_failed", "unknown": "send_unknown"}[result["result"]]
        # If this write fails after SMTP acceptance, persisted 'sending' prevents another send.
        write_json(path, value)
        return deepcopy(letter)
