"""3D-карта шпилек по CAD: точные места шпилек цеха на облегчённых моделях кузовов (CS55p, A13T, A01 …).
Это единственная 3D-карта сайта: она же в «Шпильки» → «Записать» и в «Аналитика» → «Шпильки».

* /studs/3d                      — страница карты. Ссылка на модель и участок: /studs/3d#A13T-FF,
                                   /studs/3d#A01-RF-60 (грузятся только узлы участка).
  ?ctx=record                    — во фрейме «Записать»: только 3D, нажатие на шпильку открывает запись
                                   (window.__smRecordStud у страницы «Шпильки»); &lock=1 — модель машины, без
                                   выбора модели.
  ?ctx=analytics&weeks=N         — во фрейме «Аналитика» → «Шпильки»: шпильки раскрашены по числу дефектов из
                                   журнала «Шпильки» за N последних недель (0 — за всё время).
* /studs/3d/data/<модель>/<файл> — данные модели из папки данных сервера data/studmap3d/<модель>/
                                   (НЕ в git — модели сделаны из CAD кузовов OEM): studs.json, catalog.json,
                                   models/<узел>.glb. Другие файлы папки не отдаются. defects.json — не файл:
                                   считается из журнала (stud_defect) на каждый запрос.
* /studs/3d/js/<файл>            — код карты (app/static/studmap3d.js, studmap3d-bvh.js, studmap3d-worst.js, studmap3d-cube.js) и three.js (app/static/vendor/three-r180/),
                                   сжатые gzip на лету: на телефон идёт ~0,3 МБ вместо ~1 МБ.

Модели не загружаются через сайт: папку studmap3d кладут в папку данных сервера. Новая модель — новая
подпапка; список моделей и хеши файлов (для кеша телефонов) сайт считает сам, когда файлы поменялись.
Номер шпильки на карте — номер цеха (stud.shop_no); второй экземпляр номера на карте — «6024*», в базе — «6024?».
Доступ — как у раздела «Шпильки» (app/permissions.py: blueprint stud_map3d → studs).
"""
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import threading
import time
from collections import Counter
from itertools import chain

from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, send_from_directory

from app import stud_history
from app import studs as st
from app.db import get_db

bp = Blueprint('stud_map3d', __name__)

ORDER = ('CS55p', 'A13T', 'A01', 'P01')        # Changan, Chery, GWM — порядок кнопок моделей
# схема раздела «Шпильки» (stud_scheme.code) → модель 3D-карты; номер шпильки у них общий — номер цеха
SCHEME_MODEL = {'A13T': 'A13T', 'A01': 'A01', 'P01G': 'P01', 'CS55': 'CS55p'}
MODEL_SCHEME = {m: s for s, m in SCHEME_MODEL.items()}
# участок на карте (код станции цеха: FF, FF-30, EC-10, WH, UB-80) → станция в записи и «Журнале» — так же,
# как в колонке «Расположение» реестра цеха и в миграции 0035
STATION_NAMES = {'EC': 'ENGINE COMP', 'FF': 'FRONT FLOOR', 'RF': 'REAR FLOOR', 'WH': 'WHEEL HOUSE',
                 'FWH': 'FR WHEEL HOUSE', 'UB': 'UNDERBODY', 'BS': 'BODY SIDE'}
CTX = ('record', 'analytics')
NO_CATEGORY = 'Вид не указан'
_MODEL = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$')
_GLB = re.compile(r'^models/[A-Za-z0-9][A-Za-z0-9_-]{0,31}\.glb$')
_JS = re.compile(r'^(studmap3d(-bvh|-worst|-cube)?\.js|vendor/three-r180/[A-Za-z0-9_./-]+\.js)$')
_lock = threading.Lock()
_index_cache = {}          # папка данных → (подпись файлов, список моделей)
_gz_cache = {}             # путь → ((mtime, size), сжатые байты)
_studs_cache = {}          # путь studs.json → ((mtime, size), {номер на карте: шпилька})


def data_dir():
    """data/studmap3d/ рядом с БД (в тестах — во временной папке)."""
    return os.path.join(os.path.dirname(current_app.config['DB_PATH']), 'studmap3d')


def _sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]


def _signature(root):
    """(путь, mtime, размер) всех файлов моделей — список пересчитывается, только когда они поменялись."""
    sig = []
    for m in sorted(os.listdir(root)):
        d = os.path.join(root, m)
        if not (_MODEL.match(m) and os.path.isfile(os.path.join(d, 'studs.json'))):
            continue
        md = os.path.join(d, 'models')
        glbs = ['models/' + n for n in sorted(os.listdir(md)) if n.endswith('.glb')] if os.path.isdir(md) else []
        for rel in ['studs.json', 'catalog.json'] + glbs:
            p = os.path.join(d, rel)
            if os.path.isfile(p):
                st = os.stat(p)
                sig.append((m, rel, st.st_mtime_ns, st.st_size))
    return tuple(sig)


def build_index(root):
    """Модели из папки данных: {'order': [...], 'models': {код: {title, brand, assemblies, models: {узел: хеш},
    catalog, studs, stations}}, 'skipped': {код: причина}} — как window.STUDMAP_INDEX у карты."""
    index = {'order': [], 'models': {}, 'skipped': {}}
    if not os.path.isdir(root):
        return index
    found = [m for m in os.listdir(root) if _MODEL.match(m) and os.path.isfile(os.path.join(root, m, 'studs.json'))]
    for m in [k for k in ORDER if k in found] + sorted(k for k in found if k not in ORDER):
        d = os.path.join(root, m)
        try:
            with open(os.path.join(d, 'studs.json'), encoding='utf-8') as f:
                s = json.load(f)
            asm = s['assemblies']
            missing = [a['k'] for a in asm if not (_MODEL.match(a['k']) and os.path.isfile(os.path.join(d, 'models', a['k'] + '.glb')))]
            if missing or not os.path.isfile(os.path.join(d, 'catalog.json')):
                index['skipped'][m] = 'нет файлов: ' + ', '.join(['models/' + k + '.glb' for k in missing] or ['catalog.json'])
                continue
            index['models'][m] = {
                'title': s.get('title', m), 'brand': s.get('brand', ''), 'assemblies': asm,
                'models': {a['k']: _sha(os.path.join(d, 'models', a['k'] + '.glb')) for a in asm},
                'catalog': _sha(os.path.join(d, 'catalog.json')), 'studs': _sha(os.path.join(d, 'studs.json')),
                'stations': {k: v['asm'] for k, v in s['stations'].items()}}
            index['order'].append(m)
        except (OSError, ValueError, KeyError, TypeError) as e:
            index['skipped'][m] = f'studs.json не читается: {e}'
    return index


def _index():
    root = data_dir()
    sig = _signature(root) if os.path.isdir(root) else ()
    with _lock:
        hit = _index_cache.get(root)
        if hit and hit[0] == sig:
            return hit[1]
    index = build_index(root)
    for m, why in index['skipped'].items():
        current_app.logger.warning('3D-карта шпилек: модель %s пропущена: %s', m, why)
    with _lock:
        _index_cache[root] = (sig, index)
    return index


def scheme_models():
    """{схема раздела «Шпильки»: модель 3D-карты} — только модели, которые лежат на сервере."""
    have = _index()['models']
    return {sc: m for sc, m in SCHEME_MODEL.items() if m in have}


def map_no(label):
    """Номер шпильки в базе (номер цеха) → номер на карте: второй экземпляр номера в базе «6024?», на карте «6024*»."""
    s = str(label if label is not None else '').strip()
    return s[:-1] + '*' if s.endswith('?') else s


def station_name(code):
    """Участок на карте (FF-30, EC, UB-80) → станция записи (FRONT FLOOR, ENGINE COMP, UNDERBODY)."""
    code = str(code or '').strip()
    return STATION_NAMES.get(code.split('-', 1)[0].upper(), code) or None


def model_studs(model):
    """{номер на карте: шпилька из studs.json} модели — разбирается заново, только когда файл поменялся.
    Модели на сервере нет — {}."""
    if not _MODEL.match(model or ''):
        return {}
    path = os.path.join(data_dir(), model, 'studs.json')
    try:
        stt = os.stat(path)
    except OSError:
        return {}
    key = (stt.st_mtime_ns, stt.st_size)
    with _lock:
        hit = _studs_cache.get(path)
    if hit and hit[0] == key:
        return hit[1]
    try:
        with open(path, encoding='utf-8') as f:
            studs = {str(s['no']): s for s in json.load(f)['studs']}
    except (OSError, ValueError, KeyError, TypeError):
        studs = {}
    with _lock:
        _studs_cache[path] = (key, studs)
    return studs


def stud_station(scheme_code, label):
    """Станция шпильки по 3D-карте: участок, к которому она отнесена в studs.json своей модели. Нет — None."""
    s = model_studs(SCHEME_MODEL.get(scheme_code, '')).get(map_no(label))
    return station_name(s.get('station')) if s and s.get('station') else None


# ── дефекты из журнала «Шпильки» (stud_defect) — для «Аналитика» → «Шпильки» ──────────────────────

_JOURNAL_SQL = """
    SELECT d.id, d.created_at, d.vin_key, d.scheme_code, COALESCE(s.shop_no, CAST(d.stud_no AS TEXT)) AS label,
           COALESCE(NULLIF(d.station, ''), NULLIF(s.station, '')) AS station, d.category, d.reviewed_at, s.part,
           d.probable_source, d.source, w.stud_line AS operator_line, 0 AS supplier
    FROM stud_defect d LEFT JOIN stud s ON s.stud_no = d.stud_no
    LEFT JOIN worker w ON w.UniqueID = d.created_by
"""
# шпильки поставщика (app/blueprints/studs.py) — такие же дефекты, только без номера: на карте — по станции
_SUPPLIER_SQL = """
    SELECT d.id, d.created_at, d.vin_key, d.scheme_code, '' AS label, d.station, d.category, d.reviewed_at, NULL AS part,
           'supplier' AS probable_source, d.card_qr, d.source, w.stud_line AS operator_line, 1 AS supplier
    FROM stud_china d LEFT JOIN worker w ON w.UniqueID = d.created_by
"""


def week_key(day):
    y, w, _ = day.isocalendar()
    return f'{y}-W{w:02d}'


def period_start(weeks, today=None):
    """Понедельник первой из N последних недель (текущая — последняя). 0 — за всё время: None."""
    if not weeks:
        return None
    today = today or dt.date.today()
    return today - dt.timedelta(days=today.weekday() + 7 * (weeks - 1))


def weeks_arg():
    """?weeks=N — период в неделях (0 — за всё время)."""
    try:
        return max(0, min(520, int(request.args.get('weeks', 0))))
    except ValueError:
        return 0


def journal_rows(weeks=0, today=None):
    """Записи журнала «Шпильки» за период — как их видит карта: день, неделя, модель карты, номер, станция
    (своя у записи → у шпильки в базе → по 3D-карте), вид дефекта подписью и qty — сколько шпилек: у записи сайта
    одна, у строки прошлых недель из Excel (app/stud_history.py) может быть несколько."""
    since = period_start(weeks, today)
    where, args = (' WHERE d.created_at >= ?', (since.isoformat(),)) if since else ('', ())
    rows = []
    for r in chain.from_iterable(get_db().execute(sql + where + ' ORDER BY d.id', args) for sql in (_JOURNAL_SQL, _SUPPLIER_SQL)):
        d = dict(r)
        try:
            d['day'] = dt.date.fromisoformat(str(d['created_at'])[:10])
        except ValueError:
            continue
        d['week'] = week_key(d['day'])
        d['model'] = SCHEME_MODEL.get(d['scheme_code'])
        d['station'] = d['station'] or stud_station(d['scheme_code'], d['label'])
        d['category_label'] = st.CATEGORIES.get(d['category'] or '', d['category'] or '') or NO_CATEGORY
        # источник — участок оператора (FL / TRIM): записанный в записи, у старых — текущий у оператора
        d['line'] = d['source'] if d['source'] in st.SOURCES else (d['operator_line'] if d['operator_line'] in st.SOURCES else None)
        d['qty'] = 1
        rows.append(d)
    for h in stud_history.rows(get_db(), since and since.isoformat()):
        scheme, day = MODEL_SCHEME.get(h['model']), dt.date.fromisoformat(h['day'])
        shop = model_studs(h['model']).get(map_no(h['stud'])) or {}
        rows.append({**h, 'day': day, 'week': week_key(day), 'scheme_code': scheme, 'label': h['stud'],
                     'model': h['model'] if scheme else None, 'part': shop.get('part'),
                     'station': h['station'] or stud_station(scheme, h['stud']),
                     'category_label': st.CATEGORIES.get(h['category'], NO_CATEGORY)})
    return rows


def model_defects(model, rows):
    """defects.json карты для модели: по номеру шпильки — сколько записей, виды, недели, станции, последняя
    дата; записи, чьего номера на карте нет, — по станциям (unnumbered)."""
    studs = model_studs(model)
    per, unnum, weeks, n = {}, Counter(), set(), 0
    for r in rows:
        if r['model'] != model:
            continue
        n += r['qty']
        weeks.add(r['week'])
        no = map_no(r['label'])
        if no not in studs:
            unnum[r['station'] or 'не указано'] += r['qty']
            continue
        s = per.setdefault(no, {'total': 0, 'cats': Counter(), 'weeks': Counter(), 'zones': Counter(), 'last': ''})
        s['total'] += r['qty']
        s['cats'][r['category_label']] += r['qty']
        s['weeks'][r['week']] += r['qty']
        s['zones'][r['station'] or 'не указано'] += r['qty']
        s['last'] = max(s['last'], r['day'].isoformat())
    return {'model': model, 'source': 'Журнал «Шпильки»', 'generated': dt.date.today().isoformat(), 'rows': n,
            'weeks': sorted(weeks), 'unnumbered': dict(unnum),
            'studs': {k: {'total': v['total'], 'cats': dict(v['cats']), 'weeks': dict(sorted(v['weeks'].items())),
                          'zones': dict(v['zones']), 'last': v['last']} for k, v in per.items()}}


def _send_gz(folder, fname, mimetype, max_age):
    """Файл как есть или сжатым gzip (если браузер принимает): сжатие — один раз на версию файла."""
    path = os.path.join(folder, fname)
    if 'gzip' not in request.headers.get('Accept-Encoding', ''):
        return send_from_directory(folder, fname, mimetype=mimetype, max_age=max_age)
    stt = os.stat(path)
    key = (stt.st_mtime_ns, stt.st_size)
    with _lock:
        hit = _gz_cache.get(path)
    if not hit or hit[0] != key:
        with open(path, 'rb') as f:
            hit = (key, gzip.compress(f.read(), 6))
        with _lock:
            _gz_cache[path] = hit
    resp = Response(hit[1], mimetype=mimetype)
    resp.headers['Content-Encoding'] = 'gzip'
    resp.headers['Vary'] = 'Accept-Encoding'
    resp.cache_control.public = True
    resp.cache_control.max_age = max_age
    return resp


@bp.route('/studs/3d')
def page():
    """Сама карта; ?ctx=record|analytics — она же во фрейме «Записать» / «Аналитики» (см. шапку модуля)."""
    index = _index()
    ctx = request.args.get('ctx', '')
    ctx = ctx if ctx in CTX else ''
    models, defq = index['models'], ''
    if ctx == 'analytics':                    # дефекты — из журнала, свежие на каждое открытие
        stamp = str(int(time.time()))
        models = {k: {**v, 'defects': stamp} for k, v in models.items()}
        defq = f'&weeks={weeks_arg()}'
    return render_template('stud_map3d.html', index={'order': index['order'], 'models': models}, ctx=ctx,
                           lock=bool(ctx) and request.args.get('lock') == '1', defq=defq)


@bp.route('/studs/3d/data/<model>/<path:fname>')
def data_file(model, fname):
    """studs.json, catalog.json и models/<узел>.glb модели. В ссылке карты всегда ?v=<хеш> — файл можно
    кешировать надолго; без ?v= — проверять каждый раз. defects.json — из журнала, без кеша."""
    if fname == 'defects.json':
        if model not in _index()['models']:
            abort(404)
        resp = jsonify(model_defects(model, journal_rows(weeks_arg())))
        resp.headers['Cache-Control'] = 'no-cache'
        return resp
    if not _MODEL.match(model) or not (fname in ('studs.json', 'catalog.json') or _GLB.match(fname)):
        abort(404)
    folder = os.path.join(data_dir(), model)
    if not os.path.isfile(os.path.join(folder, fname)):
        abort(404)
    max_age = 31536000 if request.args.get('v') else 0
    if fname.endswith('.json'):
        resp = _send_gz(folder, fname, 'application/json', max_age)
    else:
        resp = send_from_directory(folder, fname, mimetype='model/gltf-binary', max_age=max_age)
    if not max_age:
        resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.route('/studs/3d/js/<path:fname>')
def js_file(fname):
    """Код карты и three.js из app/static — со сжатием. three.js лежит в папке с версией (vendor/three-r180),
    код карты подключается с ?v=N: оба кешируются надолго."""
    if not _JS.match(fname) or '..' in fname.split('/'):
        abort(404)
    folder = current_app.static_folder
    if not os.path.isfile(os.path.join(folder, fname)):
        abort(404)
    return _send_gz(folder, fname, 'text/javascript', 31536000)
