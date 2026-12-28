"""Неделя дня — одно правило на весь сайт: ISO, понедельник–воскресенье, «2026-W52».

На странице то же самое считает WeekStrip.weekOf (static/week-strip.js); совпадение проверяет tests/test_weeks.py."""
import datetime as dt


def week_key(day):
    """'2026-W52'. day — дата, дата со временем или строка, которая начинается с ГГГГ-ММ-ДД."""
    if isinstance(day, str):
        day = dt.date.fromisoformat(day[:10])
    year, week, _ = day.isocalendar()
    return f'{year}-W{week:02d}'


def monday(week):
    """Понедельник недели '2026-W52'; такой недели в году нет — ValueError."""
    return dt.date.fromisocalendar(int(week[:4]), int(week[6:]), 1)
