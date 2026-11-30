"""«Аналитика» → «Шпильки»: как у прежней карты (она же сейчас в PROD) — панель «Карта дефектов шпилек»
(неделя, категория дефекта, итоги, виды дефектов, станции, по неделям с таблицей, дефектные шпильки на
кузове, карточка шпильки), а 3D над ней — новая, по CAD (/studs/3d?ctx=analytics — app/blueprints/stud_map3d.py).

Данные — только записи журнала «Шпильки» (stud_defect), в странице одним списком в формате прежней карты
(model, week, date, category, studs, stud_no, location, body_no, mass); панель считает их сама
(app/static/stud_analytics.js — перенос панели прежней карты), раскраску шпилек отдаёт 3D (window.SM.setDefects).
Старый адрес /studs/map ведёт сюда. Доступ — как у раздела «Шпильки» (app/permissions.py).
"""
from collections import Counter
from urllib.parse import quote

from flask import Blueprint, redirect, render_template

from app import studs as st
from app.blueprints import stud_map3d as sm3
from app.blueprints import studs as studs_bp
from app.db import get_db

bp = Blueprint('stud_map', __name__)

# вид дефекта (код записи) → категория прежней карты: подписи, порядок и цвета панели — те же
OLD_CATEGORY = {'stick': 'Непровар (SW)', 'missing': 'Отсутствует', 'broken': 'Сломана по резьбе', 'bent': 'Погнута',
                'torn': 'Сорвана (сварка ок)', 'shifted': 'Смещение'}
UNKNOWN = 'Не указано'
MASS_MIN = 10            # кузов с ≥10 дефектными шпильками за день — «массовое событие» (как у прежней карты)


def _photos():
    """деталь → адрес картинки «вид шпильки» (data/uploads/studs/parts/, её же показывает «Записать»):
    первая загруженная из каталога — фото в карточке шпильки, как у прежней карты."""
    out = {}
    for r in get_db().execute('SELECT DISTINCT part, colour FROM stud WHERE active=1 ORDER BY part, colour'):
        key = st.part_image_key(r['part'], r['colour'])
        if not key or r['part'] in out:
            continue
        img = studs_bp._image_info('parts', key)
        if img['has_image']:
            out[r['part']] = f"/api/studs/parts/{quote(key)}/image?v={img['img_v']}"
    return out


def panel_data():
    """Модели 3D (порядок кнопок), шпилек по станциям у каждой (для «· 47 шп.»), записи журнала и
    шпильки карты (деталь, схема-вид, фото) для карточки «Шпилька»."""
    index = sm3._index()
    have3d = sm3.scheme_models()
    rows = sm3.journal_rows(0)
    per_day = Counter((r['vin_key'], r['day']) for r in rows)
    studs = {m: sm3.model_studs(m) for m in index['order']}
    out = []
    for r in rows:
        model = have3d.get(r['scheme_code'])
        if not model:
            continue                       # модели без 3D (P01) в аналитике по карте нет
        no = sm3.map_no(r['label'])
        out.append({'model': model, 'week': r['week'], 'date': r['day'].isoformat(),
                    'category': OLD_CATEGORY.get(r['category'] or '', UNKNOWN), 'studs': 1,
                    'stud_no': no if no in studs[model] else None, 'location': r['station'] or UNKNOWN,
                    'body_no': '…' + str(r['vin_key'])[-6:], 'part': r.get('part') or '',
                    'mass': per_day[(r['vin_key'], r['day'])] >= MASS_MIN})
    models = [{'id': m, 'brand': index['models'][m].get('brand', ''), 'title': index['models'][m].get('title', m)}
              for m in index['order']]
    station_studs = {m: dict(Counter(sm3.station_name(s.get('station')) or UNKNOWN for s in studs[m].values()))
                     for m in index['order']}
    by_model = Counter(r['model'] for r in out)
    start = by_model.most_common(1)[0][0] if by_model else (index['order'][0] if index['order'] else '')
    photos = _photos()
    card = {m: {no: [s.get('part') or '', s.get('view') or '', photos.get(s.get('part') or '', '')]
                for no, s in studs[m].items()} for m in index['order']}
    return {'rows': out, 'models': models, 'stationStuds': station_studs, 'studs': card, 'start': start}


@bp.route('/studs/map')
def old_page():
    return redirect('/analytics/studs', 301)


@bp.route('/analytics/studs')
def page():
    data = panel_data()
    return render_template('stud_map.html', data=data, total=len(sm3.journal_rows(0)))
