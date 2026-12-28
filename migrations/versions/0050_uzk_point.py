"""УЗК: какие точки парта специалист уже проверил (отметки на 3D-карте, app/uzk_points.py).

* uzk_point — строка = точка, проверенная в составе парта: day, week — как в uzk_part (0049);
  model — код модели на карте ('A13T'), spot и station — номер и станция точки; worker_id — кто отметил.
  Отметка «Проверен» у парта (uzk_part.done_at) от этих строк не зависит.

Данные не меняются: таблица новая и пустая.

Revision ID: 0050, Revises: 0049.
"""
from alembic import op

revision = '0050'
down_revision = '0049'
branch_labels = None
depends_on = None

SQL = (
    """
        CREATE TABLE IF NOT EXISTS uzk_point (
            UniqueID   INTEGER PRIMARY KEY AUTOINCREMENT,
            day        TEXT    NOT NULL,
            week       TEXT    NOT NULL,
            brand_id   INTEGER NOT NULL REFERENCES brand(UniqueID),
            part       INTEGER NOT NULL CHECK (part > 0),
            model      TEXT    NOT NULL,
            spot       TEXT    NOT NULL,
            station    TEXT    NOT NULL,
            worker_id  INTEGER NOT NULL REFERENCES worker(UniqueID),
            checked_at TEXT    NOT NULL,
            UNIQUE (day, model, part, spot, station)
        )""",
    'CREATE INDEX IF NOT EXISTS ix_uzk_point_week ON uzk_point (week, model)',
)


def upgrade() -> None:
    for sql in SQL:
        op.execute(sql)


def downgrade() -> None:
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблицы
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_uzk_point_{op_name}"')
    op.execute('DROP TABLE IF EXISTS uzk_point')
