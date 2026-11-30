"""Telegram: роль на участке (начальник, мастер, оператор), оформление сообщений бота.

Добавляет:
* worker.area_role — роль на участке, её ставит администратор на «Пользователях»:
    'head'     — начальник участка: все дефекты своих зон на любом этапе — новые, повторы,
                 закрытия, итог дня (зон нет — весь цех);
    'master'   — мастер: дефект пришёл во «Входящие» и напоминания, пока никто не взял;
    'operator' — оператор: новый дефект и повтор на своих станциях, без напоминаний
                 (зон нет — ничего: оператор привязан к станции);
    NULL       — как раньше: сотрудник отдела получает пинги своего этапа (как мастер).
  Зоны — те же worker_area. Сотрудник может быть без входа на сайт (только Telegram):
  администратор присылает ему ссылку-приглашение в бота;
* notification_outbox.kind — вид уведомления: NULL или 'stage' — пинг этапа, 'area_new' /
  'area_closed' — новый дефект или повтор / закрытие (начальнику, оператору), 'area_summary' —
  итог дня. По виду итог уходит раз в день, а один дефект не приходит человеку дважды;
* notification_outbox.parse_mode / buttons — оформление: 'HTML' и кнопки под сообщением
  («Открыть дефект», «Мои входящие») в JSON reply_markup Telegram. NULL — простой текст.

Данные не меняются: у всех сотрудников area_role = NULL, у старых строк очереди новые колонки NULL.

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
    if not _has_column(conn, 'worker', 'area_role'):
        op.execute('ALTER TABLE worker ADD COLUMN area_role TEXT')
    for col in ('kind', 'parse_mode', 'buttons'):
        if not _has_column(conn, 'notification_outbox', col):
            op.execute(f'ALTER TABLE notification_outbox ADD COLUMN {col} TEXT')


def downgrade() -> None:
    # worker.area_role и колонки notification_outbox оставляем (см. описание выше).
    pass
