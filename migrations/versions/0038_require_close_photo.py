"""Фото при сохранении этапа дефекта: «Закрыть» — с фото точки после контрмеры.

* defect_config.require_close_photo = '1' — без фото точки (на этапе отдела) закрыть нельзя.
  Флаг правится в «Редакторе» → «Параметры дефектов» ('1' вкл / '0' выкл); УЗК не касается.

Тем же решением (2026-12-15) фото шильдика сварочного пистолета перенесено с «Взять в работу» на
«Передать дальше» / «В ОТО» — это правило кода (defect_flow.perform_action), флаг прежний:
require_nameplate_photo (0037). Схема и данные дефектов не меняются — одна строка настроек.
Revision ID: 0038, Revises: 0037.
"""
from alembic import op

revision = '0038'
down_revision = '0037'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().exec_driver_sql(
        "INSERT OR IGNORE INTO defect_config (key, value) VALUES ('require_close_photo', '1')")


def downgrade() -> None:
    op.get_bind().exec_driver_sql("DELETE FROM defect_config WHERE key='require_close_photo'")
