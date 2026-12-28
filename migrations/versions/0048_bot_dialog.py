"""Telegram-бот: начатый ответ (вопрос за вопросом) переживает перезапуск сервера.

chat — чат Telegram, dialog — состояние диалога (JSON без снимков). Живёт 15 минут, см. app/tg_actions.py.
Revision ID: 0048, Revises: 0047.
"""
from alembic import op

revision = '0048'
down_revision = '0047'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute('CREATE TABLE IF NOT EXISTS bot_dialog (chat TEXT PRIMARY KEY, dialog TEXT NOT NULL)')


def downgrade() -> None:
    op.execute('DROP TABLE IF EXISTS bot_dialog')
