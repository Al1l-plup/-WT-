"""Шпильки: несколько фото в одной записи (выбраны из галереи).

* stud_photo — второе и следующие фото записи: обычной (defect_id → stud_defect, файл в uploads/studs/photos) или
  шпильки поставщика (china_id → stud_china, файл в uploads/studs/china); photo — имя файла.
  Первое фото по-прежнему в самой записи: его показывают таблица «Журнала» и выгрузка в Excel.

Данные не меняются: таблица новая и пустая, у прежних записей одно фото.
Revision ID: 0042, Revises: 0041.
"""
from alembic import op

revision = '0042'
down_revision = '0041'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS stud_photo (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            defect_id INTEGER REFERENCES stud_defect(id),
            china_id  INTEGER REFERENCES stud_china(id),
            photo     TEXT    NOT NULL,
            CHECK ((defect_id IS NULL) <> (china_id IS NULL))
        )""")
    op.execute('CREATE INDEX IF NOT EXISTS ix_stud_photo_defect ON stud_photo(defect_id)')
    op.execute('CREATE INDEX IF NOT EXISTS ix_stud_photo_china ON stud_photo(china_id)')


def downgrade() -> None:
    # триггеры аудита (app.audit) создаются по таблицам схемы — снять до удаления таблицы
    for op_name in ('ins', 'upd', 'del'):
        op.execute(f'DROP TRIGGER IF EXISTS "audit_stud_photo_{op_name}"')
    op.execute('DROP TABLE IF EXISTS stud_photo')
