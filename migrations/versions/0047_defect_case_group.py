"""Кейсы по гану: журнал отработки карточек дефектов группой.

Кейс — открытые карточки дефектов одного гана; у каждого отдела своя часть (карточки на его
этапе). Сам кейс не хранится: это группировка карточек по defects.gun_id, поэтому «передали
дальше» само переносит карточки в часть следующего отдела, а новые дефекты гана сразу в кейсе
(идея и решения Алибека 2026-12-18).

Хранится только, какие карточки отработали одним действием:
* defect_group — групповое действие: ган, отдел, кто, что сделал, сколько карточек, когда;
* defect_stage.group_id — этап карточки, закрытый этим групповым действием (в истории карточки
  видно «отработано группой из N»).

Данные дефектов не меняются.
Revision ID: 0047, Revises: 0046.
"""
from alembic import op

revision = '0047'
down_revision = '0046'
branch_labels = None
depends_on = None


def _has_column(conn, table, col):
    return any(r[1] == col for r in conn.exec_driver_sql(f'PRAGMA table_info({table})'))


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS defect_group (
            UniqueID   INTEGER PRIMARY KEY AUTOINCREMENT,
            gun_id     INTEGER REFERENCES gun(UniqueID),
            dept       TEXT NOT NULL,
            action     TEXT NOT NULL,
            worker_id  INTEGER REFERENCES worker(UniqueID),
            size       INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_defect_group_gun ON defect_group (gun_id, created_at)')
    conn = op.get_bind()
    if not _has_column(conn, 'defect_stage', 'group_id'):
        op.execute('ALTER TABLE defect_stage ADD COLUMN group_id INTEGER REFERENCES defect_group(UniqueID)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_defect_stage_group ON defect_stage (group_id)')


def downgrade() -> None:
    op.execute('DROP INDEX IF EXISTS ix_defect_stage_group')
    # триггеры аудита (app.audit) ссылаются на колонки и не дали бы их удалить;
    # приложение пересоздаёт их при старте по текущей схеме
    for table in ('defect_stage', 'defect_group'):
        for op_name in ('ins', 'upd', 'del'):
            op.execute(f'DROP TRIGGER IF EXISTS "audit_{table}_{op_name}"')
    try:
        op.execute('ALTER TABLE defect_stage DROP COLUMN group_id')
    except Exception:  # noqa: BLE001 — старый SQLite без DROP COLUMN: поле безвредно
        pass
    op.execute('DROP INDEX IF EXISTS ix_defect_group_gun')
    op.execute('DROP TABLE IF EXISTS defect_group')
