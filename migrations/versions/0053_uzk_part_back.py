"""УЗК: парты возвращаются, когда «Не вышел» сняли; отметки «проверено» по каждой точке убраны.

* uzk_absent.parts — чьи парты раздали: [[brand_id, part], …], чтобы вернуть их человеку.
* uzk_part.given   — 1: парт отдали человеку, 0: взял сам.
* uzk_point        — удаляется: парт отмечают проверенным целиком (uzk_part.done_at).

Revision ID: 0053, Revises: 0052.
"""
from alembic import op

revision = '0053'
down_revision = '0052'
branch_labels = None
depends_on = None

COLUMNS = (('uzk_absent', 'parts', "TEXT NOT NULL DEFAULT '[]'"), ('uzk_part', 'given', 'INTEGER NOT NULL DEFAULT 0'))
UZK_POINT = (
    """CREATE TABLE IF NOT EXISTS uzk_point (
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


def _drop_audit(*tables):
    """Триггеры аудита (app.audit) перечисляют колонки таблицы: снять до её правки, при запуске сайт создаст их заново."""
    for table in tables:
        for op_name in ('ins', 'upd', 'del'):
            op.execute(f'DROP TRIGGER IF EXISTS "audit_{table}_{op_name}"')


def upgrade() -> None:
    con = op.get_bind()
    _drop_audit('uzk_point', 'uzk_absent', 'uzk_part')
    for table, col, ddl in COLUMNS:
        if col not in [r[1] for r in con.exec_driver_sql(f'PRAGMA table_info({table})')]:
            op.execute(f'ALTER TABLE {table} ADD COLUMN {col} {ddl}')
    op.execute('DROP TABLE IF EXISTS uzk_point')


def downgrade() -> None:
    _drop_audit('uzk_absent', 'uzk_part')
    for table, col, _ddl in COLUMNS:
        op.execute(f'ALTER TABLE {table} DROP COLUMN {col}')
    for sql in UZK_POINT:
        op.execute(sql)
