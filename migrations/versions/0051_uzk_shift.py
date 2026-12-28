"""УЗК: «Не вышел», номера принятых отправок и настройки партов.

uzk_absent — кто сегодня не вышел (день + человек).
uzk_sent   — номера записей, которые сервер уже принял: телефон без связи шлёт запись повторно, и второй
             раз она не запишется даже после перезапуска сервера.
Настройки — строки defect_config (Редактор → «Параметры дефектов» и окно «Настройка» в блоке партов).

Revision ID: 0051, Revises: 0050.
"""
from alembic import op

revision = '0051'
down_revision = '0050'
branch_labels = None
depends_on = None

SQL = (
    """CREATE TABLE IF NOT EXISTS uzk_absent (
            UniqueID  INTEGER PRIMARY KEY AUTOINCREMENT,
            day       TEXT    NOT NULL,
            worker_id INTEGER NOT NULL REFERENCES worker(UniqueID),
            marked_by INTEGER NOT NULL REFERENCES worker(UniqueID),
            marked_at TEXT    NOT NULL,
            UNIQUE (day, worker_id)
        )""",
    """CREATE TABLE IF NOT EXISTS uzk_sent (
            worker_id INTEGER NOT NULL REFERENCES worker(UniqueID),
            req       TEXT    NOT NULL,
            sent      TEXT    NOT NULL,
            answer    TEXT    NOT NULL,
            at        TEXT    NOT NULL,
            PRIMARY KEY (worker_id, req)
        )""",
    """INSERT OR IGNORE INTO defect_config (key, value) VALUES
            ('uzk_absent_by', 'any'), ('uzk_seniors', ''), ('uzk_split', 'auto'), ('uzk_recheck_days', '7')""",
)


def upgrade() -> None:
    for sql in SQL:
        op.execute(sql)


def downgrade() -> None:
    op.execute("DELETE FROM defect_config WHERE key IN ('uzk_absent_by', 'uzk_seniors', 'uzk_split', 'uzk_recheck_days')")
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблиц
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_uzk_absent_{op_name}"')
    op.execute('DROP TABLE IF EXISTS uzk_absent')
    op.execute('DROP TABLE IF EXISTS uzk_sent')
