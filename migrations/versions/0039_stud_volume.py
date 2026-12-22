"""Шпильки: объём производства за неделю — для процента дефектности в выгрузке журнала.

* stud_volume — сколько кузовов сделали за неделю на участке: line ('TRIM' | 'FL'), week ('2026-W50',
  ISO), bodies, кто и когда ввёл. Вводят в «Шпильки» → «Журнал» → «Объём производства»; «Выгрузка
  в Excel» ставит число в WEEKLY ANALYSIS и считает по нему дефектность (app/stud_export.py).

Данные не меняются: таблица новая и пустая.
Revision ID: 0039, Revises: 0038.
"""
from alembic import op

revision = '0039'
down_revision = '0038'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS stud_volume (
            UniqueID   INTEGER PRIMARY KEY AUTOINCREMENT,
            line       TEXT    NOT NULL CHECK (line IN ('TRIM', 'FL')),
            week       TEXT    NOT NULL,
            bodies     INTEGER NOT NULL CHECK (bodies > 0),
            updated_at TEXT    NOT NULL,
            updated_by INTEGER REFERENCES worker(UniqueID),
            UNIQUE (line, week)
        )""")


def downgrade() -> None:
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблицы
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_stud_volume_{op_name}"')
    op.execute('DROP TABLE IF EXISTS stud_volume')
