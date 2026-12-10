"""«Взять в работу» — с фото шильдика сварочного пистолета: кто, когда, на каком этапе.

* defect_claim — каждое «Взять в работу»: дефект, этап, отдел, сотрудник, время; когда отпустил
  или этап сменился (released_at). Раньше взятие оставляло след только в
  defects.assigned_worker_id, и он стирался при передаче дальше.
* defect_claim.nameplate_path — фото шильдика пистолета (папка uploads/nameplates): подтверждает,
  что человек был у пистолета. Через окно серийности после закрытия дефекта файл удаляется
  (nameplate_purged_at), а отметка «шильдик подтверждён» остаётся.
* defect_config.require_nameplate_photo = '1' — без фото шильдика взять в работу нельзя
  (УЗК не касается: УЗК проверяет точку на кузове, к пистолету не ходит). Флаг правится в
  «Редакторе» → «Параметры дефектов» ('1' вкл / '0' выкл).

Данные не меняются: таблица новая и пустая, у дефектов, взятых раньше, записей нет.
Revision ID: 0037, Revises: 0036.
"""
from alembic import op

revision = '0037'
down_revision = '0036'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS defect_claim (
            UniqueID            INTEGER PRIMARY KEY AUTOINCREMENT,
            defect_id           INTEGER NOT NULL REFERENCES defects(UniqueID),
            stage_id            INTEGER REFERENCES defect_stage(UniqueID),
            dept                TEXT,
            worker_id           INTEGER REFERENCES worker(UniqueID),
            claimed_at          TEXT NOT NULL,
            released_at         TEXT,
            nameplate_path      TEXT,
            nameplate_purged_at TEXT
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_defect_claim_defect ON defect_claim (defect_id)')
    conn = op.get_bind()
    conn.exec_driver_sql(
        "INSERT OR IGNORE INTO defect_config (key, value) VALUES ('require_nameplate_photo', '1')")


def downgrade() -> None:
    conn = op.get_bind()
    conn.exec_driver_sql("DELETE FROM defect_config WHERE key='require_nameplate_photo'")
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблицы
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_defect_claim_{op_name}"')
    op.execute('DROP INDEX IF EXISTS ix_defect_claim_defect')
    op.execute('DROP TABLE IF EXISTS defect_claim')
