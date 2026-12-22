"""Шпильки: «Шпильки поставщика» — фото по VIN и участку кузова, без номера шпильки.

* stud_china — записи кнопки «Шпильки поставщика» («Шпильки» → «Записать»): VIN, модель (если известна),
  station — участок кузова, как «Расположение» в реестре цеха (app/studs.py: CHINA_AREAS), фото, кто и когда.
  source — участок оператора ('TRIM' | 'FL'), как в stud_defect; card_qr — сырой текст QR карты.
  Вид дефекта выбирает оператор, проверяют и дополняют комментарием при разборе в «Журнале».

Таблица отдельная, потому что у stud_defect номер шпильки и модель обязательны; считаются эти записи вместе со всеми —
в «Журнале», процентах, «Аналитике» и выгрузке в Excel. Данные не меняются: таблица новая и пустая.

Revision ID: 0041, Revises: 0040.
"""
from alembic import op

revision = '0041'
down_revision = '0040'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS stud_china (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at  TEXT    NOT NULL,
            created_by  INTEGER REFERENCES worker(UniqueID),
            vin         TEXT    NOT NULL,
            vin_key     TEXT    NOT NULL,
            scheme_code TEXT    REFERENCES stud_scheme(code),
            station     TEXT    NOT NULL,
            source      TEXT    CHECK (source IN ('TRIM', 'FL')),
            photo       TEXT    NOT NULL,
            card_qr     TEXT,
            category    TEXT,
            comment     TEXT,
            reviewed_by INTEGER REFERENCES worker(UniqueID),
            reviewed_at TEXT
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_stud_china_created ON stud_china (created_at)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_stud_china_vin ON stud_china (vin_key)')


def downgrade() -> None:
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблицы
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_stud_china_{op_name}"')
    op.execute('DROP TABLE IF EXISTS stud_china')
