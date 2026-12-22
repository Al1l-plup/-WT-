"""Шпильки: записи прошлых недель из реестра цеха (Excel) — те, которых нет на сайте.

* stud_history — строка реестра как в Excel (vin — последние цифры, category / source / station — словами реестра,
  stud — номер шпильки, у ранних недель его нет, qty — сколько шпилек), line — лист: TRIM (GA) или FL (BS), reg_no — «№».
  Загружает «Шпильки» → «Журнал» → «Загрузить из Excel» (app/stud_history.py), там же сверка с записями сайта.

Данные не меняются: таблица новая и пустая, записи сайта (stud_defect) не трогаются.
Revision ID: 0043, Revises: 0042.
"""
from alembic import op

revision = '0043'
down_revision = '0042'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS stud_history (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            line      TEXT    NOT NULL CHECK (line IN ('TRIM', 'FL')),
            reg_no    TEXT,
            day       TEXT    NOT NULL,
            time      TEXT,
            vin       TEXT,
            model     TEXT,
            category  TEXT,
            source    TEXT,
            station   TEXT,
            qty       INTEGER NOT NULL CHECK (qty > 0),
            operator  TEXT,
            stud      TEXT,
            loaded_at TEXT    NOT NULL,
            loaded_by INTEGER REFERENCES worker(UniqueID)
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_stud_history_day ON stud_history(day)')


def downgrade() -> None:
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблицы
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_stud_history_{op_name}"')
    op.execute('DROP TABLE IF EXISTS stud_history')
