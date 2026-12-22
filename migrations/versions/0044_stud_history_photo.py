"""Шпильки: фото у записей прошлых недель из Excel.

* stud_history.photo — имя файла в data/uploads/studs/history/. Картинку из столбца «Изображение» реестра сохраняет
  «Журнал» → «Загрузить из Excel» (app/stud_history.py: photos); нет фото в файле — NULL.

Данные не меняются. Записям, загруженным раньше, фото добавит повторная загрузка того же файла.

Downgrade: колонку оставляем — она безвредна, а DROP COLUMN в SQLite конфликтует с триггерами аудита
(так же в 0040). Повторный upgrade её не дублирует.
Revision ID: 0044, Revises: 0043.
"""
from alembic import op

revision = '0044'
down_revision = '0043'
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = [r[1] for r in op.get_bind().exec_driver_sql('PRAGMA table_info(stud_history)')]
    if 'photo' not in cols:
        op.execute('ALTER TABLE stud_history ADD COLUMN photo TEXT')


def downgrade() -> None:
    # stud_history.photo оставляем (см. описание выше).
    pass
