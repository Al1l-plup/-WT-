"""УЗК: контроль после ремонта убран — удаляется его настройка uzk_recheck_days. Записи дефектов и партов не меняются.

Revision ID: 0052, Revises: 0051.
"""
from alembic import op

revision = '0052'
down_revision = '0051'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM defect_config WHERE key = 'uzk_recheck_days'")


def downgrade() -> None:
    op.execute("INSERT OR IGNORE INTO defect_config (key, value) VALUES ('uzk_recheck_days', '7')")
