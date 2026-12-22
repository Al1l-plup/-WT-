"""Шпильки: личный доступ к кнопкам журнала и к удалению записей.

* worker.stud_tools — 1: человеку доступны «Объём производства», «Выгрузка в Excel», «Отчёт PDF», «Загрузить из Excel»;
* worker.stud_delete — 1: он может удалять записи журнала.

Администратору доступно и то и другое всегда. Остальным даёт администратор на «Пользователях» (app/blueprints/admin_users.py).
Данные не меняются: после обновления доступа нет ни у кого, кроме администраторов.

Downgrade: колонки оставляем — они безвредны, а DROP COLUMN в SQLite конфликтует с триггерами аудита на worker
(так же в 0036). Повторный upgrade их не дублирует.
Revision ID: 0045, Revises: 0044.
"""
from alembic import op

revision = '0045'
down_revision = '0044'
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = [r[1] for r in op.get_bind().exec_driver_sql('PRAGMA table_info(worker)')]
    for col in ('stud_tools', 'stud_delete'):
        if col not in cols:
            op.execute(f'ALTER TABLE worker ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0')


def downgrade() -> None:
    # worker.stud_tools и worker.stud_delete оставляем (см. описание выше).
    pass
