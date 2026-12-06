"""Small display helpers; stored values remain unchanged."""

from datetime import datetime
from zoneinfo import ZoneInfo


def format_moscow_time(value) -> str:
    """Display an aware ISO timestamp in Europe/Moscow; never infer a missing zone."""
    if value is None or value == "":
        return "Не указано"
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else value
        if not isinstance(moment, datetime) or moment.tzinfo is None or moment.utcoffset() is None:
            return "Время недоступно"
        return moment.astimezone(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y, %H:%M МСК")
    except (ValueError, TypeError, OverflowError):
        return "Время недоступно"
