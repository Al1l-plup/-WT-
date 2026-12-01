"""Шпильки: участок оператора (FL / TRIM) — источник его записей в «Журнале».

Добавляет worker.stud_line — участок, на котором человек записывает недостающие шпильки: 'FL'
(финальная линия) или 'TRIM' (сборка); NULL — не задан. Ставит администратор на «Пользователях».
Новая запись журнала (stud_defect.source) получает участок оператора на момент записи; у записей,
сделанных раньше, «Журнал» показывает текущий участок их оператора (app/blueprints/studs.py).

Данные не меняются: у всех сотрудников stud_line = NULL, записи журнала не трогаются.

Downgrade: колонку оставляем — она безвредна, а DROP COLUMN в SQLite конфликтует с триггерами
аудита на worker (так же сделано в 0020/0021/0034). Повторный upgrade её не дублирует.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-01
"""
from alembic import op

revision = '0036'
down_revision = '0035'
branch_labels = None
depends_on = None


def _has_column(conn, table, col):
    return any(r[1] == col for r in conn.exec_driver_sql(f'PRAGMA table_info({table})').fetchall())


def upgrade() -> None:
    conn = op.get_bind()
    if not _has_column(conn, 'worker', 'stud_line'):
        op.execute('ALTER TABLE worker ADD COLUMN stud_line TEXT')


def downgrade() -> None:
    # worker.stud_line оставляем (см. описание выше).
    pass
