"""Настройки партов УЗК в «Редакторе» и «Журнале» правок: видят и меняют только WeldTeam и администратор."""
from flask import session

PARTS_TABLES = frozenset({'uzk_part', 'uzk_absent'})
NO_PARTS_SETTINGS = "SUBSTR({}, 1, 4) <> 'uzk_'"      # строки uzk_… в «Параметрах дефектов»


def allowed() -> bool:
    return bool(session.get('is_admin')) or session.get('dept') == 'WeldTeam'


def hidden_tables():
    """Таблицы, которых текущий пользователь не видит (для «Журнала» правок)."""
    return [] if allowed() else sorted(PARTS_TABLES)


def tables(names):
    """Таблицы Редактора, которые видит текущий пользователь."""
    hidden = hidden_tables()
    return [t for t in names if t not in hidden]


def documents(docs):
    """Документы Редактора: в «Параметрах дефектов» без строк о партах."""
    if allowed() or 'defect_config' not in docs:
        return docs
    return {**docs, 'defect_config': {**docs['defect_config'], 'where': NO_PARTS_SETTINGS.format('c.key')}}
