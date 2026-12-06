import unittest
from datetime import datetime

from src.presentation import format_moscow_time


class MoscowTimeTest(unittest.TestCase):
    def test_timezone_conversion_and_midnight_crossing(self):
        cases = {
            "2026-12-05T22:54:25.725898+00:00": "06.12.2026, 01:54 МСК",
            "2026-12-31T23:59:00Z": "01.01.2027, 02:59 МСК",
            "2026-06-05T12:00:00+00:00": "05.06.2026, 15:00 МСК",
            "2026-12-06T01:54:25+03:00": "06.12.2026, 01:54 МСК",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(format_moscow_time(value), expected)
                self.assertEqual(format_moscow_time(datetime.fromisoformat(value)), expected)

    def test_missing_invalid_and_naive_values_are_safe(self):
        for value in (None, ""):
            self.assertEqual(format_moscow_time(value), "Не указано")
        for value in ("invalid", "2026-12-05", "2026-12-05T22:54:00", 42, {}, []):
            with self.subTest(value=value):
                self.assertEqual(format_moscow_time(value), "Время недоступно")
