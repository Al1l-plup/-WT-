"""УЗК: кто из специалистов какой парт бренда проверяет сегодня.

* uzk_part — строка = парт, взятый специалистом на день: day ('2026-12-24'), week ('2026-W52', ISO),
  brand_id, part (1…N, число партов — app/uzk_parts.py), worker_id, taken_at; done_at — отмечен проверенным.
  Один парт бренда в один день — у одного человека. Неделя закрыта, когда каждый парт бренда проверен
  хотя бы раз.

Данные не меняются: таблица новая и пустая.
Revision ID: 0049, Revises: 0048.
"""
from alembic import op

revision = '0049'
down_revision = '0048'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS uzk_part (
            UniqueID  INTEGER PRIMARY KEY AUTOINCREMENT,
            day       TEXT    NOT NULL,
            week      TEXT    NOT NULL,
            brand_id  INTEGER NOT NULL REFERENCES brand(UniqueID),
            part      INTEGER NOT NULL CHECK (part > 0),
            worker_id INTEGER NOT NULL REFERENCES worker(UniqueID),
            taken_at  TEXT    NOT NULL,
            done_at   TEXT,
            UNIQUE (day, brand_id, part)
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_uzk_part_week ON uzk_part (week)')


def downgrade() -> None:
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблицы
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_uzk_part_{op_name}"')
    op.execute('DROP TABLE IF EXISTS uzk_part')
