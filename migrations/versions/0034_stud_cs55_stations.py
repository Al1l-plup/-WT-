"""Шпильки: станции шпилек Changan CS55 Plus (схема CS55) — по реестру цеха.

* stud.station у 42 шпилек CS55 заполняется по нумерации цеха: 8001 — ENGINE COMP,
  8002–8012 — FRONT FLOOR, 8013–8030 — REAR FLOOR, 8031–8043 — WHEEL HOUSE (8037 нет).
  Это совпадает с листом «Time Analysis» реестра (EC-10 — 1 шпилька, FF-30 — 11, RF-60 — 18).
  Раньше станция у CS55 выводилась (самая частая в реестре → зона на 3D); 8018/8019 стоят на
  стыке переднего и заднего пола и по зонам могли уйти не на свой участок.
* Значения — те же, что в колонке «Расположение» реестра и на кнопках карты (FF, RF, WH, EC),
  поэтому фильтры станций на карте и в «Журнале» работают как раньше.

Данные — migrations/data/0034_stud_cs55_stations.json. Ставится только туда, где станции ещё нет:
станцию, заполненную руками, миграция не трогает. Записи журнала (stud_defect) не меняются.
Правки справочника видны в Журнале правок — подписываем, как 0031.
Revision ID: 0034, Revises: 0033.
"""
import json
import os

from alembic import op

revision = '0034'
down_revision = '0033'
branch_labels = None
depends_on = None

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', '0034_stud_cs55_stations.json')


def load_data(path=DATA):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def apply_stations(run, data):
    """Станция по номеру цеха; уже заполненная (руками) не затирается."""
    for station, shop_nos in data['stations'].items():
        for shop_no in shop_nos:
            run("UPDATE stud SET station=? WHERE scheme_code=? AND shop_no=? AND COALESCE(TRIM(station), '')=''",
                (station, data['scheme'], shop_no))


def signed(run, tag, fn):
    """Правки, которые сделает fn, подписываются в Журнале правок как правки миграции (как 0031)."""
    since = run('SELECT COALESCE(MAX(id), 0) FROM change_log').fetchone()[0]
    fn()
    run('UPDATE change_log SET author=?, batch_id=? WHERE id>? AND author IS NULL',
        (f'миграция {tag}', f'migration-{tag}', since))


def upgrade():
    run = op.get_bind().exec_driver_sql
    signed(run, '0034', lambda: apply_stations(run, load_data()))


def downgrade():
    run, data = op.get_bind().exec_driver_sql, load_data()

    def clear():
        for station, shop_nos in data['stations'].items():
            for shop_no in shop_nos:
                run('UPDATE stud SET station=NULL WHERE scheme_code=? AND shop_no=? AND station=?',
                    (data['scheme'], shop_no, station))
    signed(run, '0034-откат', clear)
