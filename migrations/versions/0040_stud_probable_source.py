"""Шпильки: «Предполагаемый источник дефекта» записи — как в реестре цеха, выбирают при разборе.

* stud_defect.probable_source — код из app/studs.py: PROBABLE_SOURCES (body, supplier, paint, other,
  assembly); NULL — не выбран, тогда «Журнал» и выгрузка в Excel показывают обычный для вида дефекта
  (app/stud_export.py: probable_source).

Данные не меняются: у всех записей источник остаётся «не выбран». Прежний разбор до 0036 писал похожие
коды в stud_defect.source — они там и остаются, сюда не переносятся.

Downgrade: колонку оставляем — она безвредна, а DROP COLUMN в SQLite конфликтует с триггерами аудита
(так же в 0020/0021/0034/0036). Повторный upgrade её не дублирует.
Revision ID: 0040, Revises: 0039.
"""
from alembic import op

revision = '0040'
down_revision = '0039'
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = [r[1] for r in op.get_bind().exec_driver_sql('PRAGMA table_info(stud_defect)')]
    if 'probable_source' not in cols:
        op.execute('ALTER TABLE stud_defect ADD COLUMN probable_source TEXT')


def downgrade() -> None:
    # stud_defect.probable_source оставляем (см. описание выше).
    pass
