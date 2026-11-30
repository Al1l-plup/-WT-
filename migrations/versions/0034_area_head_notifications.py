"""Telegram: начальники участков — все дефекты своего участка, закрытия и итог дня.

Добавляет:
* worker.is_area_head — сотрудник «начальник участка» (ставит администратор на странице
  «Пользователи»). Участок — его зоны ответственности (worker_area); зон нет — весь цех.
  Начальник получает в Telegram каждый новый дефект и повтор в своём участке, окончательное
  закрытие и итог дня — на любом этапе, не только когда дефект в его «Моих входящих»;
* notification_outbox.kind — вид уведомления: NULL или 'stage' — пинг этапа (как раньше),
  'area_new' / 'area_closed' — сообщения начальнику, 'area_summary' — итог дня. По виду
  итог дня отправляется один раз в день, а начальник не получает два сообщения об одном дефекте;
* notification_outbox.parse_mode / buttons — оформление сообщения: 'HTML' (жирный, курсив) и
  кнопки под сообщением («Открыть дефект», «Мои входящие») в JSON reply_markup Telegram.
  NULL — простой текст без кнопок, как у старых строк.

Данные не меняются: у всех сотрудников is_area_head = 0, у старых строк очереди новые колонки NULL.

Downgrade: колонки оставляем — они безвредны, а DROP COLUMN в SQLite конфликтует с триггерами
аудита на worker (так же сделано в 0020/0021). Повторный upgrade их не дублирует.

Revision ID: 0034
Revises: 0033
Create Date: 2026-11-26
"""
from alembic import op

revision = '0034'
down_revision = '0033'
branch_labels = None
depends_on = None


def _has_column(conn, table, col):
    return any(r[1] == col for r in conn.exec_driver_sql(f'PRAGMA table_info({table})').fetchall())


def upgrade() -> None:
    conn = op.get_bind()
    if not _has_column(conn, 'worker', 'is_area_head'):
        op.execute('ALTER TABLE worker ADD COLUMN is_area_head INTEGER NOT NULL DEFAULT 0')
    for col in ('kind', 'parse_mode', 'buttons'):
        if not _has_column(conn, 'notification_outbox', col):
            op.execute(f'ALTER TABLE notification_outbox ADD COLUMN {col} TEXT')


def downgrade() -> None:
    # worker.is_area_head и колонки notification_outbox оставляем (см. описание выше).
    pass
