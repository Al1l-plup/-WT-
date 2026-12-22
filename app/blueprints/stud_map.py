"""«Аналитика» → «Шпильки»: 3D по CAD (/studs/3d?ctx=analytics — app/blueprints/stud_map3d.py), под ней панель
«Карта дефектов шпилек»: сверху и снизу — как у прежней карты (неделя, категория дефекта, итоги; дефектные
шпильки на кузове, карточка шпильки), между ними — GA и BS, как слайды еженедельной презентации.

Данные панели — как у прежней карты:
* записи журнала «Шпильки» (stud_defect) одним списком (model, week, date, category, studs, stud_no,
  location, body_no, mass) — панель считает их сама (app/static/stud_analytics.js — перенос панели прежней
  карты), раскраску шпилек отдаёт 3D (window.SM.setDefects);
* шпилек по станциям («FRONT FLOOR · 47 шп.») и карточка шпильки (деталь, название, «Схема: …», фото) —
  из папки прежней карты data/stud_map/ на сервере (body.json, views.json, parts/), как сейчас в PROD.
  Папки нет — из файлов новой 3D (studs.json) и картинок «вида шпилек» раздела.
Старый адрес /studs/map ведёт сюда. Доступ — как у раздела «Шпильки» (app/permissions.py).
"""
import datetime as dt
import json
import os
import re
from collections import Counter, defaultdict
from urllib.parse import quote

from flask import Blueprint, abort, current_app, redirect, render_template, send_from_directory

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
START_MODEL = 'A13T'     # прежняя карта открывается на Chery A13T
_PHOTO = re.compile(r'[\w.-]+\.png')
# бренды в графике «по неделям» (порядок столбика снизу вверх) и подписи моделей в таблицах
BRANDS = (('Chery', ('A13T',)), ('Changan', ('CS55p',)), ('GWM', ('A01', 'P01')))
LABEL = {'CS55p': 'CS55 Plus'}       # «CS55 Plus · передний пол»; остальные — кодом модели
SHORT = {'CS55p': 'CS55'}            # подпись под точкой в графике повторов
MAX_WEEKS = 104                      # недель подряд в странице — не больше двух лет


def _old_dir():
    """data/stud_map/ — папка прежней карты рядом с БД (не в git)."""
    return os.path.join(os.path.dirname(current_app.config['DB_PATH']), 'stud_map')


def _load_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _old_map():
    """(шпилек по станциям, карточки) прежней карты, если её папка на сервере, иначе ({}, {}).
    Карточка: {модель: {номер: [деталь, название, виды схемы, фото]}} — те же поля, что у прежней карты."""
    d = _old_dir()
    body = _load_json(os.path.join(d, 'body.json')) or {}
    views = _load_json(os.path.join(d, 'views.json')) or {}
    if not isinstance(body, dict) or not isinstance(views, dict):
        return {}, {}
    parts = views.get('parts') or {}
    names = defaultdict(list)
    for v in views.get('views') or []:
        for s in v.get('studs') or []:
            names[(v.get('model'), str(s.get('no')))].append(v.get('name') or '')
    card = {}
    for m, studs in (body.get('body') or {}).items():
        for s in studs or []:
            no, key = str(s.get('no')), str(s.get('part') or '')
            p = parts.get(key) or {}
            photo = (f'/analytics/studs/parts/{quote(key)}.png'
                     if key and os.path.isfile(os.path.join(d, 'parts', key + '.png')) else '')
            card.setdefault(m, {})[no] = [p.get('pn') or key, p.get('name') or '', ', '.join(names[(m, no)]), photo]
    return body.get('stations') or {}, card


def _photos():
    """деталь → адрес картинки «вид шпильки» (data/uploads/studs/parts/, её же показывает «Записать») —
    фото в карточке, когда папки прежней карты нет."""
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
    """Модели 3D (порядок кнопок), записи журнала, шпилек по станциям (для «· 47 шп.») и карточки шпилек."""
    index = sm3._index()
    have3d = sm3.scheme_models()
    rows = sm3.journal_rows(0)
    per_day = Counter((r['vin_key'], r['day']) for r in rows)
    studs = {m: sm3.model_studs(m) for m in index['order']}
    old_stations, old_card = _old_map()
    photos = None
    card = {}
    for m in index['order']:
        if old_card.get(m):
            card[m] = old_card[m]
            continue
        photos = _photos() if photos is None else photos
        card[m] = {no: [s.get('part') or '', '', (s.get('view') or '')[:1].upper() + (s.get('view') or '')[1:],
                        photos.get(s.get('part') or '', '')] for no, s in studs[m].items()}
    out = []
    for r in rows:
        model = r['model']
        if not model:
            continue                       # схема без модели карты
        no = sm3.map_no(r['label'])
        on_map = no in card.get(model, {}) or no in studs.get(model, {}) or (model not in have3d.values() and no)
        out.append({'model': model, 'week': r['week'], 'date': r['day'].isoformat(),
                    'category': OLD_CATEGORY.get(r['category'] or '', UNKNOWN), 'studs': 1,
                    'stud_no': no if on_map else None,
                    'location': r['station'] or UNKNOWN, 'body_no': '…' + str(r['vin_key'])[-6:],
                    'part': r.get('part') or '', 'mass': per_day[(r['vin_key'], r['day'])] >= MASS_MIN,
                    'source': r.get('line')})
    models = [{'id': m, 'brand': index['models'][m].get('brand', ''), 'title': index['models'][m].get('title', m)}
              for m in index['order']]
    station_studs = {m: old_stations.get(m) or dict(Counter(sm3.station_name(s.get('station')) or UNKNOWN
                                                            for s in studs[m].values()))
                     for m in index['order']}
    start = START_MODEL if START_MODEL in index['order'] else (index['order'][0] if index['order'] else '')
    labels = {m: LABEL.get(m, m) for _b, ms in BRANDS for m in ms}
    brands = [{'key': b, 'label': b + ' ' + ' + '.join(labels[m] for m in ms), 'models': list(ms)} for b, ms in BRANDS]
    return {'rows': out, 'models': models, 'stationStuds': station_studs, 'studs': card, 'start': start,
            'brands': brands, 'labels': labels, 'short': {m: SHORT.get(m, m) for m in labels},
            'sources': st.SOURCES,             # участок записи: код TRIM / FL → подпись GA / BS
            'volumes': studs_bp._volumes(get_db()),   # объём производства по неделям — для процентов
            'today': dt.date.today().isoformat(),
            'weeks': _weeks([r['day'] for r in rows]), 'today_week': sm3.week_key(dt.date.today())}


def _weeks(days, today=None):
    """Недели подряд (2026-W47 …) от первой записи до текущей — окна графиков «по неделям» и повторов
    берут из них последние 9, 3 и 2 недели, в том числе недели без записей."""
    today = today or dt.date.today()
    start = min(days) if days else today
    start = max(start, today - dt.timedelta(weeks=MAX_WEEKS))
    monday = start - dt.timedelta(days=start.weekday())
    out = []
    while monday <= today:
        out.append(sm3.week_key(monday))
        monday += dt.timedelta(weeks=1)
    return out


@bp.route('/studs/map')
def old_page():
    return redirect('/analytics/studs', 301)


@bp.route('/analytics/studs')
def page():
    data = panel_data()
    return render_template('stud_map.html', data=data, total=len(sm3.journal_rows(0)))


@bp.route('/analytics/studs/parts/<fname>')
def old_part_photo(fname):
    """Фото детали в карточке шпильки — из data/stud_map/parts/, как у прежней карты."""
    if not _PHOTO.fullmatch(fname):
        abort(404)
    return send_from_directory(os.path.join(_old_dir(), 'parts'), fname, max_age=3600)
