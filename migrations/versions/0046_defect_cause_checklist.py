"""Чек-лист причин дефекта по 4M: отдел отмечает найденные причины, куда дефект пойдёт — решает сайт.

* defect_cause — справочник причин по матрице «Причина × код» (галочки ✔, 2026-12-15): у кода
  дефекта отдел видит только причины, которые по физике дают этот дефект (Q = I²·R·t).
  - UniqueID — № причины в Excel цеха: по нему правки из Excel находят свою строку;
  - dept — чей это пункт (кто отмечает на своём этапе): Производство / WeldTeam / ИТО;
  - codes — коды с галочкой через запятую, '*' — любой код («Другое»);
  - fix — кто устраняет: here — на месте; try — сначала на месте, не вышло → to_dept;
    pass — сразу to_dept (у try без to_dept «не исправили» = дальше по маршруту);
  - why — объяснение простыми словами (мелким текстом под причиной); hint — что сделать на месте;
    other = 1 — «Другое» с текстом.
  Данные — migrations/data/0046_defect_causes.json, собирает scripts/causes_from_excel.py из Excel
  цеха. Дальше правится в «Редакторе» → «Чек-лист причин (4M)»; active = 0 — пункт скрыт, данные
  ответы с ним остаются.
* defect_stage_cause — ответы: на каком этапе какую причину нашли и что с ней — fixed
  (исправили), handover (передали to_dept; пусто — дальше по маршруту). Текст пункта копируется: переименование в справочнике прошлые ответы не меняет.
* defect_config.require_cause_checklist = '1' — «Закрыть / Дальше / В ОТО / контрмера ОТО» только
  через чек-лист; '0' — как раньше, текстом.

Данные дефектов не меняются: прошлые этапы остаются с текстом «Причина / Контрмера».
Revision ID: 0046, Revises: 0045.
"""
import json
import os

from alembic import op

revision = '0046'
down_revision = '0045'
branch_labels = None
depends_on = None

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', '0046_defect_causes.json')
CONFIG = (('require_cause_checklist', '1'),)
CAUSE_COLUMNS = ('dept', 'grp', 'position', 'text', 'codes', 'fix', 'to_dept', 'hint', 'why', 'other')


def load_causes(path=DATA):
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    return [dict(zip(data['fields'], row, strict=True)) for row in data['causes']]


def insert_cause(conn, c):
    conn.exec_driver_sql(f"INSERT INTO defect_cause (UniqueID, {', '.join(CAUSE_COLUMNS)}) "
                         f"VALUES (?{',?' * len(CAUSE_COLUMNS)})", (c['no'], *(c[k] for k in CAUSE_COLUMNS)))


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS defect_cause (
            UniqueID  INTEGER PRIMARY KEY AUTOINCREMENT,
            dept      TEXT NOT NULL,
            grp       TEXT NOT NULL CHECK (grp IN ('Man', 'Machine', 'Method', 'Material')),
            position  INTEGER NOT NULL DEFAULT 0,
            text      TEXT NOT NULL,
            codes     TEXT NOT NULL DEFAULT '',
            fix       TEXT NOT NULL DEFAULT 'here' CHECK (fix IN ('here', 'try', 'pass')),
            to_dept   TEXT,
            hint      TEXT,
            why       TEXT,
            other     INTEGER NOT NULL DEFAULT 0 CHECK (other IN (0, 1)),
            active    INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
            CHECK (fix <> 'pass' OR COALESCE(to_dept, '') <> '')
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_defect_cause_dept ON defect_cause (dept, position)')
    op.execute("""
        CREATE TABLE IF NOT EXISTS defect_stage_cause (
            UniqueID    INTEGER PRIMARY KEY AUTOINCREMENT,
            defect_id   INTEGER NOT NULL REFERENCES defects(UniqueID),
            stage_id    INTEGER NOT NULL REFERENCES defect_stage(UniqueID),
            cause_id    INTEGER REFERENCES defect_cause(UniqueID),
            dept        TEXT NOT NULL,
            grp         TEXT,
            text        TEXT NOT NULL,
            other_text  TEXT,
            result      TEXT NOT NULL CHECK (result IN ('fixed', 'handover')),
            to_dept     TEXT,
            worker_id   INTEGER REFERENCES worker(UniqueID),
            created_at  TEXT NOT NULL
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_defect_stage_cause_defect ON defect_stage_cause (defect_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_defect_stage_cause_stage ON defect_stage_cause (stage_id)')
    conn = op.get_bind()
    if not conn.exec_driver_sql('SELECT 1 FROM defect_cause LIMIT 1').fetchone():   # повторный запуск — не дублировать
        for c in load_causes():
            insert_cause(conn, c)
    for key, value in CONFIG:
        conn.exec_driver_sql('INSERT OR IGNORE INTO defect_config (key, value) VALUES (?, ?)', (key, value))


def downgrade() -> None:
    conn = op.get_bind()
    for key, _value in CONFIG:
        conn.exec_driver_sql('DELETE FROM defect_config WHERE key=?', (key,))
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблиц
    for table in ('defect_stage_cause', 'defect_cause'):
        for op_name in ('ins', 'upd', 'del'):
            op.execute(f'DROP TRIGGER IF EXISTS "audit_{table}_{op_name}"')
    op.execute('DROP INDEX IF EXISTS ix_defect_stage_cause_stage')
    op.execute('DROP INDEX IF EXISTS ix_defect_stage_cause_defect')
    op.execute('DROP TABLE IF EXISTS defect_stage_cause')
    op.execute('DROP INDEX IF EXISTS ix_defect_cause_dept')
    op.execute('DROP TABLE IF EXISTS defect_cause')
