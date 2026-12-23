"""Вкладка «Шпильки»: оператор сборки записывает недостающую шпильку (VIN с QR + тап по
схеме + фото), ИТО/УЗК разбирают записи по фото (категория). Источник записи — участок оператора
(BS / GA, в базе — FL / TRIM, worker.stud_line — ставит админ на «Пользователях»).

QR читается в телефоне (static/vendor/jsQR.js) — фото QR на сервер не приходит, только VIN.
Картинки в git не хранятся (чертежи OEM, снимки с водяными знаками), их загружает WeldTeam:
  схемы видов      — data/uploads/studs/views/<view_key>.<ext>      (A13T-top.jpg)
  вид шпилек       — data/uploads/studs/parts/<деталь>_<цвет>.<ext> (09170071_blue.png), для легенды.

«Шпильки поставщика» — такие же записи журнала, но без номера шпильки и с источником «Поставщик/Китай»: лежат в своей
таблице (stud_china — в конце файла), в «Журнале», «Аналитике», выгрузке и отчёте — вместе со всеми.
"""
import io
import json
import os
import uuid
from datetime import date, datetime, timedelta
from itertools import chain
from pathlib import Path

from flask import Blueprint, current_app, jsonify, render_template, request, send_file, session

from app import stud_export, stud_history, stud_link, stud_report
from app import studs as st
from app.blueprints import stud_map3d as sm3
from app.db import get_db
from app.defect_flow import _now
from app.errors import api_error

bp = Blueprint('studs', __name__)

_IMG_EXT = ('.jpg', '.jpeg', '.png', '.webp')
_MAGIC = ((b'\xff\xd8\xff', '.jpg'), (b'\x89PNG\r\n\x1a\n', '.png'))


def _ctx():
    return session.get('uid'), session.get('dept'), bool(session.get('is_admin'))


# Кнопки журнала и удаление записей — администратору и тем, кому он дал доступ на «Пользователях» (session — auth.py)
_NO_TOOLS = 'Нет доступа: его даёт администратор на странице «Пользователи»'
_NO_DELETE = 'Удалять записи нельзя: доступ даёт администратор на странице «Пользователи»'


def _err(msg, code=400):
    return jsonify({'status': 'error', 'message': msg}), code


def _dir(kind):
    d = os.path.join(os.path.dirname(current_app.config['DB_PATH']), 'uploads', 'studs', kind)
    os.makedirs(d, exist_ok=True)
    return d


def _image_kind(head: bytes) -> str | None:
    """Расширение по содержимому файла (не по имени): jpg/png/webp или None."""
    for magic, ext in _MAGIC:
        if head.startswith(magic):
            return ext
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return '.webp'
    return None


def _image_path(kind, key):
    """Файл картинки kind ('views' | 'parts') с ключом key или None."""
    d = _dir(kind)
    for ext in _IMG_EXT:
        p = os.path.join(d, key + ext)
        if os.path.isfile(p):
            return p
    return None


def _image_info(kind, key):
    """has_image + img_v (время файла): img_v идёт в адрес картинки, чтобы после повторной
    загрузки браузер взял новую, а не свою копию из кэша (картинки кэшируются на час)."""
    p = _image_path(kind, key)
    return {'has_image': p is not None, 'img_v': int(os.path.getmtime(p)) if p else 0}


def _part_keys(db):
    """{ключ картинки шпильки: (деталь, цвет)} — по активным шпилькам каталога."""
    out = {}
    for r in db.execute('SELECT DISTINCT part, colour FROM stud WHERE active=1'):
        key = st.part_image_key(r['part'], r['colour'])
        if key:
            out[key] = (r['part'], r['colour'])
    return out


# Номер шпильки для людей: номер цеха, без него — внутренний ключ stud_no (миграция 0029).
_LABEL_SQL = "COALESCE({t}.shop_no, CAST({t}.stud_no AS TEXT))"


def _ts_minus(minutes):
    return (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec='seconds')


# ── страница ────────────────────────────────────────────────────────────────

@bp.route('/studs')
def page():
    return render_template('studs.html')


# ── каталог ─────────────────────────────────────────────────────────────────

@bp.route('/api/studs/catalog')
def catalog():
    """Схемы, виды и шпильки целиком (несколько сотен строк) — страница грузит один раз."""
    uid, dept, is_admin = _ctx()
    db = get_db()
    schemes = [dict(r) for r in db.execute(
        'SELECT code, title, brand FROM stud_scheme ORDER BY sort_order, code')]
    views = {}
    for r in db.execute('SELECT view_key, scheme_code, title, width, height FROM stud_view ORDER BY sort_order'):
        v = dict(r)
        v.update(_image_info('views', v['view_key']))
        views.setdefault(v['scheme_code'], []).append(v)
    for s in schemes:
        s['views'] = views.get(s['code'], [])
    # label — номер, который видят люди: номер цеха (shop_no), а без него — внутренний stud_no
    studs = [dict(r) for r in db.execute(
        f'SELECT stud_no, {_LABEL_SQL.format(t="stud")} AS label, scheme_code, view_key, x, y, part, colour, station '
        'FROM stud WHERE active=1 ORDER BY stud_no')]
    for s in studs:                          # станция в карточке шпильки — та же, что попадёт в запись
        s['station'] = _station(s['scheme_code'], s['label'], s['station'])
    parts = [{'key': k, 'part': p, 'colour': c, **_image_info('parts', k)}
             for k, (p, c) in sorted(_part_keys(db).items())]
    can_manage = st.can_manage_schemes(dept, is_admin)
    # «модель из QR → схема» — WeldTeam видит и может забыть ошибочную (оператор ошибся с моделью)
    tokens = [dict(r) for r in db.execute(
        "SELECT t.token, t.scheme_code, t.created_at, TRIM(COALESCE(w.surname,'') || ' ' || COALESCE(w.name,'')) AS who "
        'FROM stud_model_token t LEFT JOIN worker w ON w.UniqueID = t.created_by ORDER BY t.token')] if can_manage else []
    return jsonify({
        'schemes': schemes, 'studs': studs, 'parts': parts, 'model_tokens': tokens,
        'categories': st.CATEGORIES, 'sources': st.SOURCES, 'probable_sources': st.PROBABLE_SOURCES,
        # какой источник сайт ставит сам: участок записи ('FL' или остальные — '') → вид дефекта → подпись
        'photos_max': st.PHOTOS_MAX,
        'auto_sources': {line: {c: stud_export.probable_source(c, line) for c in ('', *st.CATEGORIES)} for line in ('FL', '')},
        'china_areas': [{'code': k, 'title': v} for k, v in st.CHINA_AREAS.items()],     # порядок кнопок важен
        # схема → модель 3D-карты (только модели, что лежат на сервере); у схемы без неё — А-лист
        'map3d': sm3.scheme_models(),
        'can_review': st.can_review(dept, is_admin),
        'can_manage': can_manage,
        'can_tools': bool(session.get('stud_tools')), 'can_delete': bool(session.get('stud_delete')),
        'uid': uid, 'is_admin': is_admin,
    })


def _token_row(db, token):
    """Строка stud_model_token модели из QR: None — модель незнакома; scheme_code NULL — модель
    известна, но схемы шпилек для неё нет."""
    if not token:
        return None
    return db.execute('SELECT scheme_code FROM stud_model_token WHERE token=?', (token,)).fetchone()


@bp.route('/api/studs/vin')
def vin_lookup():
    """Машина по QR контрольной карты (qr= — весь текст) или по VIN (vin=, ручной ввод).

    scheme_source='qr' — модель из верхнего QR знакома, схема определена надёжно;
    'vin' — только подсказка по началу VIN (оператор выбирает модель сам); None — нет данных.
    no_scheme — модель знакома, но схемы шпилек для неё нет (подсказку по VIN тогда не даём:
    у Chery Tiggo 4 и Tiggo 2 Pro начало VIN одинаковое)."""
    db = get_db()
    qr = request.args.get('qr')
    token = None
    if qr is not None:
        parsed = st.parse_card_qr(qr)
        if not parsed['vin']:
            return _err('В этом QR нет VIN — сфотографируйте QR на контрольной карте')
        raw, token = parsed['vin'], parsed['model_token']
    else:
        raw = (request.args.get('vin') or '').strip()
    key = st.vin_key(raw)
    if not st.is_valid_vin(key):
        return _err('VIN — 17 знаков: латинские буквы (кроме I, O, Q) и цифры')
    row = _token_row(db, token)
    no_scheme = bool(row) and not row['scheme_code']
    scheme, source = (row['scheme_code'], 'qr') if row and row['scheme_code'] else (None, None)
    if not row and token:
        # модель из QR ещё не в списке, но это название схемы на сайте — открываем сразу, без выбора
        by_name = st.scheme_by_model_name(token, db.execute('SELECT code, title FROM stud_scheme').fetchall())
        if by_name:
            scheme, source = by_name, 'qr'
    if not row and not scheme:
        r = db.execute('SELECT scheme_code FROM stud_vin_prefix WHERE prefix=?', (st.vin_prefix(key),)).fetchone()
        scheme, source = (r['scheme_code'], 'vin') if r else (None, None)
    return jsonify({'status': 'success', 'vin': raw, 'vin_key': key, 'model_token': token,
                    'scheme_code': scheme, 'scheme_source': source, 'no_scheme': no_scheme})


@bp.route('/api/studs/model-tokens/<token>', methods=['DELETE'])
def model_token_delete(token):
    """Забыть модель из QR (оператор ошибся с моделью) — при следующем скане её выберут заново.
    Записи журнала не меняются: схема у каждой записи своя. WeldTeam/админ."""
    _uid, dept, is_admin = _ctx()
    if not st.can_manage_schemes(dept, is_admin):
        return _err('Модели из QR правит WeldTeam', 403)
    db = get_db()
    if not db.execute('DELETE FROM stud_model_token WHERE token=?', (token,)).rowcount:
        return _err('Такой модели нет', 404)
    db.commit()
    return jsonify({'status': 'success', 'message': f'Модель {token} забыта — при следующем скане её выберут заново'})


@bp.route('/api/studs/views/<view_key>/image')
def view_image(view_key):
    p = _image_path('views', os.path.basename(view_key))
    if not p:
        return _err('Картинка схемы не загружена', 404)
    return send_file(p, max_age=3600)


@bp.route('/api/studs/parts/<key>/image')
def part_image(key):
    p = _image_path('parts', os.path.basename(key))
    if not p:
        return _err('Картинка шпильки не загружена', 404)
    return send_file(p, max_age=3600)


@bp.route('/api/studs/views/images', methods=['POST'])
def view_images_upload():
    """Загрузить картинки (WeldTeam/админ), можно все сразу. По имени файла:
    ключ вида (A13T-top.jpg) — схема; деталь_цвет (09170071_blue.png) — вид шпильки в легенде."""
    _uid, dept, is_admin = _ctx()
    if not st.can_manage_schemes(dept, is_admin):
        return _err('Картинки схем загружает WeldTeam', 403)
    files = request.files.getlist('images')
    if not files:
        return _err('Файлы не переданы')
    db = get_db()
    views = {r[0] for r in db.execute('SELECT view_key FROM stud_view')}
    parts = _part_keys(db)
    saved, skipped = [], []
    for f in files:
        name = os.path.basename(f.filename or '')
        key = os.path.splitext(name)[0]
        kind = 'views' if key in views else 'parts' if key in parts else None
        if not kind:
            skipped.append({'name': name, 'reason': 'нет такого вида или детали_цвета'})
            continue
        head = f.stream.read(16)
        f.stream.seek(0)
        ext = _image_kind(head)
        if not ext:
            skipped.append({'name': name, 'reason': 'не картинка (нужен JPG/PNG/WEBP)'})
            continue
        d = _dir(kind)
        for old in _IMG_EXT:
            p = os.path.join(d, key + old)
            if os.path.isfile(p):
                os.remove(p)
        f.save(os.path.join(d, key + ext))
        saved.append(key)
    msg = f'Загружено картинок: {len(saved)}' + (f', пропущено: {len(skipped)}' if skipped else '')
    return jsonify({'status': 'success' if saved else 'error', 'message': msg, 'saved': saved, 'skipped': skipped})


# ── записи ──────────────────────────────────────────────────────────────────

RECORDS_MAX = 5000        # записей журнала за один запрос

_RECORD_SQL = """
    SELECT d.id, d.created_at, d.created_by, d.vin, d.vin_key, d.scheme_code, d.stud_no,
           COALESCE(s.shop_no, CAST(d.stud_no AS TEXT)) AS stud_label, d.station,
           d.photo IS NOT NULL AND d.photo <> '' AS has_photo,
           (SELECT COUNT(*) FROM stud_photo p WHERE p.defect_id = d.id) AS more_photos,
           d.category, d.source, d.probable_source, d.comment, d.reviewed_at,
           sc.title AS scheme_title, v.title AS view_title, s.part,
           TRIM(COALESCE(w.surname,'') || ' ' || COALESCE(w.name,'')) AS operator, w.stud_line AS operator_line,
           TRIM(COALESCE(rw.surname,'') || ' ' || COALESCE(rw.name,'')) AS reviewer
    FROM stud_defect d
    LEFT JOIN stud s ON s.stud_no = d.stud_no
    LEFT JOIN stud_view v ON v.view_key = s.view_key
    LEFT JOIN stud_scheme sc ON sc.code = d.scheme_code
    LEFT JOIN worker w ON w.UniqueID = d.created_by
    LEFT JOIN worker rw ON rw.UniqueID = d.reviewed_by
"""


def _record(db, rid):
    r = db.execute(_RECORD_SQL + ' WHERE d.id=?', (rid,)).fetchone()
    return _row_out(r) if r else None


def _station(scheme_code, label, own):
    """Станция записи: своя у шпильки (stud.station), иначе — участок шпильки на 3D-карте (studs.json
    модели: FF-30 → FRONT FLOOR; app/blueprints/stud_map3d.py: stud_station). Нет данных — None."""
    if own:
        return own
    return sm3.stud_station(scheme_code, label)


def _set_line(d):
    src = d['source'] if d['source'] in st.SOURCES else d.get('operator_line')
    d['line'] = src if src in st.SOURCES else None
    d['source_label'] = st.SOURCES.get(d['line'], '')


def _row_out(r):
    d = dict(r)
    if not d.get('station'):                 # запись без станции (сделана до того, как станцию стали выводить) — выводим её
        d['station'] = _station(d['scheme_code'], d['stud_label'], None)
    d['has_photo'] = bool(d['has_photo'])
    d['photos'] = d['has_photo'] + d.pop('more_photos')      # сколько всего: 0, 1 или несколько из галереи
    d['category_label'] = st.CATEGORIES.get(d['category'] or '', d['category'] or '')
    # источник — участок оператора: записанный в записи, у старых записей — текущий у оператора.
    # line — код из базы (FL / TRIM), по нему делит листы выгрузка; source_label — подпись на экране (BS / GA)
    _set_line(d)
    # столбцы реестра цеха (Excel) — теми же словами, что в выгрузке
    d['model'] = sm3.SCHEME_MODEL.get(d['scheme_code'], d['scheme_code'])
    d['station_label'] = stud_export.STATION_LABEL.get(d['station'], d['station'])
    d['week'] = stud_export.week_key(datetime.fromisoformat(d['created_at']).date())
    # probable_source — код выбранного при разборе (None — не выбран), подпись — он или обычный для вида дефекта
    d['probable_source_label'] = stud_export.probable_source(d['category'], d['line'], d['probable_source'])
    return d


def _history(db, date_from=None, date_to=None):
    """Прошлые недели из реестра Excel (stud_history) — теми же полями, что записи журнала, новые сверху.
    excel — запись не сайта: без разбора, у неё свой адрес и номер в своей таблице; фото — из столбца «Изображение»."""
    titles = {r['code']: r['title'] for r in db.execute('SELECT code, title FROM stud_scheme')}
    out = []
    for h in stud_history.rows(db, date_from, date_to):
        scheme = sm3.MODEL_SCHEME.get(h['model'])
        station = _station(scheme, h['stud'], h['station'])
        raw = h.pop('raw')
        out.append({**h, 'excel': True, 'reg_no': raw['reg_no'], 'reviewed_at': raw['loaded_at'], 'scheme_code': scheme,
                    'scheme_title': titles.get(scheme), 'stud_label': h['stud'], 'station': station, 'source': h['line'],
                    'station_label': stud_export.STATION_LABEL.get(station, station), 'has_photo': bool(raw['photo']), 'photos': int(bool(raw['photo'])),
                    'source_label': st.SOURCES[h['line']], 'week': stud_history.week_key(h['day']),
                    'category_label': st.CATEGORIES.get(h['category'], raw['category'] or ''),
                    'probable_source_label': stud_export.probable_source(h['category'], h['line'], h['probable_source'])})
    return out[::-1]


def _operator_line(db, uid):
    """Участок оператора (FL / TRIM) — источник его новой записи; не задан — None."""
    r = db.execute('SELECT stud_line FROM worker WHERE UniqueID=?', (uid,)).fetchone() if uid else None
    return r['stud_line'] if r and r['stud_line'] in st.SOURCES else None


@bp.route('/api/studs/records')
def records():
    """Журнал. Фильтры: status=new (не разобрано ИТО/УЗК: вид дефекта ставит оператор при записи,
    разбор его проверяет по фото) | all, scheme, vin (рабочий ключ),
    q — номер шпильки (номер цеха; «7035» находит и «7035?») или часть VIN,
    date_from/date_to (YYYY-MM-DD). Новые сверху; limit — не больше RECORDS_MAX, total — сколько записей
    подходит всего (журнал говорит, если загружены не все). Вместе с ними — шпильки поставщика (china: true) и
    прошлые недели из Excel (excel: true); в «не разобранных» и по одной машине (vin — полный VIN) строк Excel нет."""
    where, args = [], []
    if request.args.get('status') == 'new':
        where.append('d.reviewed_at IS NULL')
    if request.args.get('scheme'):
        where.append('d.scheme_code = ?')
        args.append(request.args['scheme'])
    if request.args.get('vin'):
        where.append('d.vin_key = ?')
        args.append(st.vin_key(request.args['vin']))
    q = (request.args.get('q') or '').strip()
    if q:
        num = q.rstrip('?')
        if num.isdigit() and len(num) <= 5:
            where.append('(s.shop_no IN (?, ?) OR (s.shop_no IS NULL AND d.stud_no = ?) OR d.vin_key LIKE ?)')
            args += [num, num + '?', int(num), f'%{num}%']
        else:
            where.append('d.vin_key LIKE ?')
            args.append(f'%{st.vin_key(q)}%')
    if request.args.get('date_from'):
        where.append('d.created_at >= ?')
        args.append(request.args['date_from'])
    if request.args.get('date_to'):
        where.append('d.created_at < ?')
        args.append(request.args['date_to'] + 'T99')
    try:
        limit = max(1, min(int(request.args.get('limit', 300)), RECORDS_MAX))
    except ValueError:
        limit = 300
    cond = ' WHERE ' + ' AND '.join(where) if where else ''
    db = get_db()
    rows = [_row_out(r) for r in db.execute(_RECORD_SQL + cond + ' ORDER BY d.id DESC LIMIT ?', (*args, limit))]
    total = len(rows)
    if total == limit:
        total = db.execute('SELECT COUNT(*) FROM stud_defect d LEFT JOIN stud s ON s.stud_no = d.stud_no' + cond,
                           args).fetchone()[0]
    span = request.args.get('date_from'), request.args.get('date_to')
    new, vin = request.args.get('status') == 'new', request.args.get('vin')
    more = _china_rows(db, *span, vin=vin, new=new) + ([] if new or vin else _history(db, *span))
    more = [r for r in more if request.args.get('scheme') in (None, '', r['scheme_code'])
            and (not q or q.rstrip('?') == r['stud_label'] or st.vin_key(q) in r['vin_key'])]
    if more:
        total += len(more)
        rows = sorted(rows + more, key=lambda r: r['created_at'], reverse=True)[:limit]
    return jsonify({'status': 'success', 'records': rows, 'total': total})


@bp.route('/api/studs/days')
def days():
    """Сколько дефектов в каждый день — для «ленты недель» над журналом (static/week-strip.js), отдельно по вкладкам:
    all, ga, bs, cn (шпильки поставщика), none (без GA / BS). Правила — те же, что у вкладок (LOG_TABS в
    static/studs.js); строка прошлых недель из Excel идёт с её количеством. Дни без записей не перечислены."""
    db = get_db()
    rows = [{**dict(r), 'supplier': table == 'stud_china'} for table in ('stud_defect', 'stud_china') for r in db.execute(
        f"""SELECT substr(d.created_at, 1, 10) AS day, d.source, w.stud_line AS operator_line, COUNT(*) AS qty
            FROM {table} d LEFT JOIN worker w ON w.UniqueID = d.created_by GROUP BY 1, 2, 3""")]
    for r in rows:
        _set_line(r)
    out = {}
    for r in chain(rows, stud_history.rows(db)):
        day = out.setdefault(r['day'], dict.fromkeys(('all', 'ga', 'bs', 'cn', 'none'), 0))
        for tab in ('all', {'TRIM': 'ga', 'FL': 'bs'}.get(r['line'], 'none'), *(['cn'] if r['supplier'] else [])):
            day[tab] += r['qty']
    return jsonify({'status': 'success', 'today': date.today().isoformat(), 'days': out})


def _volumes(db):
    """Объём производства: {'TRIM': {'2026-W50': 548}, 'FL': {…}}."""
    out = {line: {} for line in st.VOLUME_LINES}
    for r in db.execute('SELECT line, week, bodies FROM stud_volume'):
        out[r['line']][r['week']] = r['bodies']
    return out


def _volume_weeks(db):
    """Недели журнала — те же, что столбцы выгрузки: от первой записи до текущей, свежие сверху."""
    first = db.execute('SELECT MIN(at) FROM (SELECT MIN(created_at) AS at FROM stud_defect '
                       'UNION ALL SELECT MIN(created_at) FROM stud_china UNION ALL SELECT MIN(day) FROM stud_history)').fetchone()[0]
    today = date.today()
    return stud_export.weeks_between(date.fromisoformat(first[:10]) if first else today, today)[::-1]


@bp.route('/api/studs/volumes')
def volumes():
    """Объём производства (кузовов за неделю) по GA и BS (коды TRIM и FL) для окна «Объём производства»."""
    if not session.get('stud_tools'):
        return _err(_NO_TOOLS, 403)
    db = get_db()
    known = _volumes(db)
    return jsonify({'status': 'success', 'weeks': [
        {'week': w, **{line: known[line].get(w) for line in st.VOLUME_LINES}} for w in _volume_weeks(db)]})


@bp.route('/api/studs/volumes', methods=['PUT'])
def volumes_save():
    """Сохранить изменённые клетки: {items: [{line, week, bodies}]}; bodies пустой — убрать число.
    Всё или ничего: одна неверная клетка — не сохраняется ни одна."""
    if not session.get('stud_tools'):
        return _err(_NO_TOOLS, 403)
    uid = _ctx()[0]
    db = get_db()
    weeks = set(_volume_weeks(db))
    items = (request.get_json(silent=True) or {}).get('items')
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        return _err('Нет данных для сохранения')
    rows = []
    for i in items:
        line, week, raw = i.get('line'), i.get('week'), str(i.get('bodies') or '').strip()
        if line not in st.VOLUME_LINES or week not in weeks:
            return _err('Неизвестная неделя или участок — обновите страницу')
        if raw and not (raw.isascii() and raw.isdigit() and 0 < int(raw) <= st.VOLUME_MAX):
            return _err(f'{week[5:]}, {st.SOURCES[line]}: число кузовов — целое, от 1 до {st.VOLUME_MAX}')
        rows.append((line, week, int(raw) if raw else None))
    try:
        for line, week, bodies in rows:
            if bodies is None:
                db.execute('DELETE FROM stud_volume WHERE line=? AND week=?', (line, week))
            else:
                db.execute('INSERT INTO stud_volume (line, week, bodies, updated_at, updated_by) VALUES (?,?,?,?,?) '
                           'ON CONFLICT (line, week) DO UPDATE SET bodies=excluded.bodies, '
                           'updated_at=excluded.updated_at, updated_by=excluded.updated_by',
                           (line, week, bodies, _now(), uid))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    return jsonify({'status': 'success', 'message': 'Сохранено'})


@bp.route('/api/studs/export.xlsx')
def records_export():
    """Журнал одним файлом Excel в форме реестра цеха (app/stud_export.py): GA и BS — реестр, WEEKLY ANALYSIS,
    DASHBOARD. weeks — недели через запятую (2026-W51,2026-W52), нет — весь журнал. Остальные фильтры журнала не
    действуют: недельный анализ верен только по всем записям недели."""
    if not session.get('stud_tools'):
        return _err(_NO_TOOLS, 403)
    try:
        weeks = stud_export.parse_weeks(request.args.get('weeks'))
    except stud_export.BadWeeks as e:
        return _err(str(e))
    db = get_db()
    photos = {r['id']: r['photo'] for r in db.execute("SELECT id, photo FROM stud_defect WHERE COALESCE(photo,'') <> ''")}
    old = {r['id']: os.path.join(_dir('history'), r['photo'])
           for r in db.execute('SELECT id, photo FROM stud_history WHERE photo IS NOT NULL')}
    folder = _dir('photos')
    recs = []
    for r in db.execute(_RECORD_SQL + ' ORDER BY d.id'):
        d = _row_out(r)
        photo = photos.get(d['id'])
        recs.append({'id': d['id'], 'created_at': d['created_at'], 'vin_key': d['vin_key'],
                     'model': sm3.SCHEME_MODEL.get(d['scheme_code'], d['scheme_code']), 'category': d['category'],
                     'line': d['line'], 'probable_source': d['probable_source'], 'station': d['station'], 'stud': d['stud_label'],
                     'operator': d['operator'], 'photo': os.path.join(folder, os.path.basename(photo)) if photo else None})
    recs += [{'id': h['id'], 'created_at': h['created_at'], 'vin_key': h['vin_key'], 'model': h['model'],
              'category': h['category'], 'line': h['line'], 'probable_source': h['probable_source'], 'station': h['station'],
              'stud': h['stud'], 'operator': h['operator'], 'photo': old.get(h['id']), 'qty': h['qty']} for h in _history(db)]
    recs += [{**{k: c[k] for k in ('id', 'created_at', 'vin_key', 'model', 'category', 'line', 'probable_source', 'station', 'operator')},
              'stud': None, 'photo': os.path.join(_dir('china'), os.path.basename(_china_photos(db, c['id'])[0]))} for c in _china_rows(db)]
    if weeks and not any(stud_export.week_key(date.fromisoformat(r['created_at'][:10])) in weeks for r in recs):
        return _err('За выбранные недели записей нет', 404)
    try:
        data = stud_export.build(recs, volumes=_volumes(db), weeks=weeks)
    except Exception as e:  # noqa: BLE001
        return api_error(e)
    return send_file(io.BytesIO(data), as_attachment=True, max_age=0,
                     download_name=f'Stud Defect Register {stud_export.weeks_name(weeks) + " " if weeks else ""}{datetime.now():%Y-%m-%d}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@bp.route('/api/studs/report')
def report():
    """Числа отчёта за день или неделю: days — от одного до семи дней одной недели через запятую
    (app/stud_report.py); страницы PDF рисует app/static/studs-report.js."""
    if not session.get('stud_tools'):
        return _err(_NO_TOOLS, 403)
    try:
        days = stud_report.parse_days(request.args.get('days'), date.today())
    except stud_report.BadDays as e:
        return _err(str(e))
    db = get_db()
    span = (days[0].isoformat(), days[-1].isoformat() + 'T99')
    rows = [_row_out(r) for r in db.execute(_RECORD_SQL + ' WHERE d.created_at >= ? AND d.created_at < ? ORDER BY d.id DESC', span)]
    rows += _china_rows(db, days[0].isoformat(), days[-1].isoformat()) + _history(db, days[0].isoformat(), days[-1].isoformat())
    return jsonify({'status': 'success', 'report': stud_report.build(rows, days, _volumes(db))})


def _one_at_a_time(db):
    """Проверка «уже записано» и сама запись — без чужой записи между ними: одно и то же, пришедшее дважды в один миг
    (повтор после обрыва, двое у одной машины), иначе легло бы двумя строками. Отпускает commit или конец запроса."""
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')


def _sent_photos():
    """Фото из запроса (одно с камеры или несколько из галереи): {имя будущего файла: содержимое}, текст ошибки."""
    files = [f for f in request.files.getlist('photo') if f.filename]
    if not files:
        return {}, 'Сделайте фото шпильки'
    if len(files) > st.PHOTOS_MAX:
        return {}, f'Можно не больше {st.PHOTOS_MAX} фото за раз'
    photos = {}
    for f in files:
        data = f.read()
        ext = _image_kind(data[:16])
        if not ext:
            if data[4:8] == b'ftyp':          # HEIC/HEIF из галереи: сайт и Excel его не откроют
                return {}, 'Фото в формате HEIC сайт не открывает — снимите кнопкой «Сфотографировать»'
            return {}, 'Фото не похоже на снимок (нужен JPG/PNG/WEBP)'
        photos[f'{uuid.uuid4().hex}{ext}'] = data
    return photos, None


def _save_photos(kind, photos):
    for name, data in photos.items():
        with open(os.path.join(_dir(kind), name), 'wb') as out:
            out.write(data)


def _remove_photos(kind, names):
    for name in names:
        try:
            os.remove(os.path.join(_dir(kind), os.path.basename(name)))
        except OSError:
            pass


@bp.route('/api/studs/records', methods=['POST'])
def record_create():
    """Новая запись: VIN (как прочитан), схема, номер шпильки, вид дефекта (category — код из
    st.CATEGORIES, обязательно: оператор выбирает его до фото), фото шпильки — одно или несколько полей photo,
    до st.PHOTOS_MAX (первое — в stud_defect.photo, остальные — в stud_photo),
    card_qr — сырой текст QR карты (если машину записали по QR). Разбор ИТО/УЗК (PATCH) вид
    дефекта может поправить; до разбора запись — «не разобрано» (reviewed_at пуст).

    Новое начало VIN и новая модель из QR запоминаются за выбранной схемой. Та же шпилька
    той же машины в течение DUPLICATE_WINDOW_MINUTES — не дубль, а уже существующая запись."""
    uid, _dept, _is_admin = _ctx()
    form = request.form
    raw_vin = (form.get('vin') or '').strip()
    key = st.vin_key(raw_vin)
    if not st.is_valid_vin(key):
        return _err('VIN — 17 знаков: латинские буквы (кроме I, O, Q) и цифры')
    card_qr = (form.get('card_qr') or '').strip()[:st.CARD_QR_MAX] or None
    token = None
    if card_qr:
        parsed = st.parse_card_qr(card_qr)
        if parsed['vin'] != key:
            return _err('VIN не совпадает с QR — отсканируйте QR заново')
        token = parsed['model_token']
    scheme = (form.get('scheme_code') or '').strip()
    try:
        stud_no = int(form.get('stud_no') or 0)
    except ValueError:
        return _err('Номер шпильки — число')
    category = (form.get('category') or '').strip()
    if category not in st.CATEGORIES:
        return _err('Выберите вид дефекта')
    db = get_db()
    stud = db.execute(f'SELECT stud_no, {_LABEL_SQL.format(t="stud")} AS label, scheme_code, station '
                      'FROM stud WHERE stud_no=? AND active=1', (stud_no,)).fetchone()
    if not stud:
        return _err('Нет такой шпильки')
    if stud['scheme_code'] != scheme:
        return _err('Шпилька не с этой схемы — обновите страницу')
    photos, bad = _sent_photos()
    if bad:
        return _err(bad)
    _one_at_a_time(db)
    dup = db.execute('SELECT id FROM stud_defect WHERE vin_key=? AND stud_no=? AND created_at>=? '
                     'ORDER BY id DESC LIMIT 1', (key, stud_no, _ts_minus(st.DUPLICATE_WINDOW_MINUTES))).fetchone()
    if dup:
        return jsonify({'status': 'success', 'message': f'Шпилька {stud["label"]} на этой машине уже записана',
                        'duplicate': True, 'record': _record(db, dup['id'])})
    names = list(photos)
    try:
        _save_photos('photos', photos)
        now = _now()
        cur = db.execute('INSERT INTO stud_defect (created_at, created_by, vin, vin_key, scheme_code, stud_no, station, '
                         'category, source, photo, card_qr) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                         (now, uid, raw_vin, key, scheme, stud_no, _station(scheme, stud['label'], stud['station']),
                          category, _operator_line(db, uid), names[0], card_qr))
        db.executemany('INSERT INTO stud_photo (defect_id, photo) VALUES (?,?)', [(cur.lastrowid, n) for n in names[1:]])
        db.execute('INSERT OR IGNORE INTO stud_vin_prefix (prefix, scheme_code, created_at, created_by) VALUES (?,?,?,?)',
                   (st.vin_prefix(key), scheme, now, uid))
        if token:   # незнакомая модель из QR: выбор оператора запоминается — дальше схема откроется сама
            db.execute('INSERT OR IGNORE INTO stud_model_token (token, scheme_code, created_at, created_by) '
                       'VALUES (?,?,?,?)', (token, scheme, now, uid))
        db.commit()
        return jsonify({'status': 'success', 'message': f'Записано: шпилька {stud["label"]}',
                        'record': _record(db, cur.lastrowid)})
    except Exception as e:  # noqa: BLE001
        db.rollback()
        _remove_photos('photos', names)
        return api_error(e)


@bp.route('/api/studs/records/<int:rid>/photo')
@bp.route('/api/studs/records/<int:rid>/photo/<int:n>')
def record_photo(rid, n=0):
    """Фото записи; n — какое по счёту из остальных (1 — второе фото)."""
    db = get_db()
    if n:
        r = db.execute('SELECT photo FROM stud_photo WHERE defect_id=? ORDER BY id LIMIT 1 OFFSET ?', (rid, n - 1)).fetchone()
    else:
        r = db.execute('SELECT photo FROM stud_defect WHERE id=?', (rid,)).fetchone()
    if not r or not r['photo']:
        return _err('Фото не найдено', 404)
    p = os.path.join(_dir('photos'), os.path.basename(r['photo']))
    if not os.path.isfile(p):
        return _err('Файл фото отсутствует', 404)
    return send_file(p, max_age=86400)


@bp.route('/api/studs/records/<int:rid>', methods=['PATCH'])
def record_review(rid):
    """Разбор по фото: категория, предполагаемый источник и комментарий. ИТО, УЗК, WeldTeam, админ. Участок
    оператора (FL / TRIM) разбор не меняет — он ставится при записи."""
    uid, dept, is_admin = _ctx()
    if not st.can_review(dept, is_admin):
        return _err('Разбирают записи ИТО и УЗК', 403)
    body = request.get_json(silent=True) or {}
    category = (body.get('category') or '').strip() or None
    comment = (body.get('comment') or '').strip()[:500] or None
    if category and category not in st.CATEGORIES:
        return _err('Неизвестная категория')
    source = (body.get('probable_source') or '').strip() or None
    if source and source not in st.PROBABLE_SOURCES:
        return _err('Неизвестный источник')
    db = get_db()
    row = db.execute('SELECT probable_source FROM stud_defect WHERE id=?', (rid,)).fetchone()
    if not row:
        return _err('Запись не найдена', 404)
    try:
        reviewed = category or comment or source
        if 'probable_source' not in body:      # страница открыта до обновления сайта — выбранное не стираем
            source = row['probable_source']
        db.execute('UPDATE stud_defect SET category=?, probable_source=?, comment=?, reviewed_by=?, reviewed_at=? WHERE id=?',
                   (category, source, comment, uid if reviewed else None, _now() if reviewed else None, rid))
        db.commit()
        return jsonify({'status': 'success', 'message': 'Сохранено', 'record': _record(db, rid)})
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)


@bp.route('/api/studs/records/<int:rid>', methods=['DELETE'])
def record_delete(rid):
    """Удалить ошибочную запись вместе с фото. Нужен личный доступ «Удаление записей»: оператор свои записи не удаляет."""
    if not session.get('stud_delete'):
        return _err(_NO_DELETE, 403)
    db = get_db()
    r = db.execute('SELECT photo FROM stud_defect WHERE id=?', (rid,)).fetchone()
    if not r:
        return _err('Запись не найдена', 404)
    names = [p['photo'] for p in (r, *db.execute('SELECT photo FROM stud_photo WHERE defect_id=?', (rid,))) if p['photo']]
    try:
        db.execute('DELETE FROM stud_photo WHERE defect_id=?', (rid,))
        db.execute('DELETE FROM stud_defect WHERE id=?', (rid,))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    _remove_photos('photos', names)
    return jsonify({'status': 'success', 'message': 'Запись удалена'})


# ── прошлые недели из реестра Excel ─────────────────────────────────────────

@bp.route('/api/studs/history', methods=['POST'])
def history_load():
    """Реестр цеха (file, .xlsx, или url — ссылка SharePoint, app/stud_link.py) → записи прошлых недель, которых на сайте
    нет (app/stud_history.py). Без apply — только сверка, база не меняется; stamp из её ответа возвращают с apply: по ссылке файл
    читается заново, и если его успели изменить, отмеченные строки могли сдвинуться. apply=1 — добавить новые и те
    похожие, что отметил человек (add — JSON-список ref); сверка идёт заново: между показом и нажатием на сайте могла появиться запись. Объём производства — только в
    пустые клетки. Записи сайта не меняются, повторная загрузка того же файла ничего не добавляет. Фото из столбца
    «Изображение» — добавленным строкам и тем, что загружены раньше, но ещё без фото."""
    if not session.get('stud_tools'):
        return _err(_NO_TOOLS, 403)
    uid = _ctx()[0]
    f, link = request.files.get('file'), request.form.get('url')
    if not link and not (f and f.filename):
        return _err('Выберите файл реестра')
    try:
        add = set(json.loads(request.form.get('add') or '[]'))
    except (ValueError, TypeError):
        return _err('Список отмеченных записей не читается — выберите файл ещё раз')
    try:
        book = stud_link.fetch(link, current_app.config['MAX_CONTENT_LENGTH']) if link else f.stream
        rows, volumes, skipped = stud_history.read_register(book)
    except stud_history.BadRegister as e:
        return _err(str(e))
    stamp = stud_history.stamp(rows)
    if request.form.get('stamp', stamp) != stamp:
        return _err('Реестр за это время изменили — проверьте его ещё раз', 409)
    db = get_db()
    known = [{**_row_out(r), 'day': r['created_at'][:10], 'stud': r['stud_label']} for r in db.execute(_RECORD_SQL)]
    known += [{**c, 'day': c['created_at'][:10], 'stud': ''} for c in _china_rows(db)]
    known += [{**h, 'excel': h['raw']} for h in stud_history.rows(db)]
    checked = stud_history.compare(rows, known, date.today())
    have = _volumes(db)
    volumes = {k: v for k, v in volumes.items() if k[1] < stud_history.week_key(_now()) and k[1] not in have[k[0]]}
    fresh = [r for r in checked if r['status'] == 'new' or r['status'] == 'similar' and r['ref'] in add]
    bare = [r for r in checked if r['status'] == 'loaded' and not r['match']['excel']['photo']]
    apply = request.form.get('apply') == '1'
    try:
        # по ссылке при сверке считаем фото, не скачивая их: качать их дважды долго
        shots = stud_history.photos(book, fresh + bare, read=apply or not link)
    except stud_history.BadRegister as e:
        return _err(str(e))
    if apply or not link:
        shots = {ref: data for ref, data in shots.items() if _image_kind(data[:16])}
    if apply:
        now = _now()
        names = {ref: f'{uuid.uuid4().hex}{_image_kind(data[:16])}' for ref, data in shots.items()}
        try:
            _save_photos('history', {names[ref]: data for ref, data in shots.items()})
            stud_history.save(db, fresh, now, uid, names)
            db.executemany('UPDATE stud_history SET photo=? WHERE id=?',
                           [(names[r['ref']], r['match']['id']) for r in bare if r['ref'] in names])
            db.executemany('INSERT INTO stud_volume (line, week, bodies, updated_at, updated_by) VALUES (?,?,?,?,?)',
                           [(line, week, n, now, uid) for (line, week), n in volumes.items()])
            db.commit()
        except Exception as e:  # noqa: BLE001
            db.rollback()
            _remove_photos('history', names.values())
            return api_error(e)
        parts = [f'записей: {len(fresh)}' if fresh or not names else '', f'фото: {len(names)}' if names else '',
                 f'объём производства, недель: {len({w for _, w in volumes})}' if volumes else '']
        return jsonify({'status': 'success', 'added': len(fresh), 'photos': len(names),
                        'message': 'Добавлено ' + ' · '.join(p for p in parts if p)})

    def side(r, vin, stud, station, category):
        return {'day': r['day'], 'line': st.SOURCES.get(r['line'], ''), 'vin': vin, 'stud': stud or '', 'station': stud_export.STATION_LABEL.get(station, station) or '',
                'category': st.CATEGORIES.get(category, '')}
    similar = [{'ref': r['ref'], 'line': st.SOURCES[r['line']], 'reg_no': r['reg_no'], 'qty': r['qty'],
                'excel': side(r, r['vin'] or '', r['stud'], r['station'], stud_history.category_code(r['category'])),
                'site': side(r['match'], r['match']['vin'][-4:], r['match']['stud'], r['match']['station'], r['match']['category']),
                'from_excel': bool(r['match'].get('excel'))} for r in checked if r['status'] == 'similar']
    count = {s: sum(r['status'] == s for r in checked) for s in ('new', 'same', 'loaded', 'similar', 'later')}
    return jsonify({'status': 'success', 'stamp': stamp, 'count': count, 'photos': len(shots), 'similar': similar, 'sources': st.SOURCES,
                    'weeks': stud_history.by_week(checked), 'volumes': sorted({w for _, w in volumes}),
                    'skipped': [f'{st.SOURCES[r["line"]]} №{r["reg_no"]}: {why}' for r, why in skipped]})


@bp.route('/api/studs/history/<int:rid>/photo')
def history_photo(rid):
    r = get_db().execute('SELECT photo FROM stud_history WHERE id=?', (rid,)).fetchone()
    p = os.path.join(_dir('history'), os.path.basename(r['photo'])) if r and r['photo'] else None
    if not p or not os.path.isfile(p):
        return _err('Фото не найдено', 404)
    return send_file(p, max_age=86400)


@bp.route('/api/studs/history/<int:rid>', methods=['DELETE'])
def history_delete(rid):
    """Убрать с сайта одну запись, загруженную из Excel, вместе с фото. Доступ — как у обычных записей."""
    if not session.get('stud_delete'):
        return _err(_NO_DELETE, 403)
    db = get_db()
    r = db.execute('SELECT photo FROM stud_history WHERE id=?', (rid,)).fetchone()
    if not r:
        return _err('Запись не найдена', 404)
    try:
        db.execute('DELETE FROM stud_history WHERE id=?', (rid,))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    _remove_photos('history', [r['photo']] if r['photo'] else [])
    return jsonify({'status': 'success', 'message': 'Запись удалена'})


# ── «Шпильки поставщика»: фото по VIN ────────────────────────────────────────
# Обычная запись журнала (решение 2026-12-22): вкладки GA / BS, проценты, «Аналитика», Excel и отчёт — как у всех.
# Отличия два: номера шпильки нет, источник всегда «Поставщик/Китай». Таблица своя (stud_china), потому что у
# stud_defect номер и модель обязательны; участок кузова оператор выбирает сам — по номеру его не вывести.

_CHINA_SQL = """
    SELECT d.id, d.created_at, d.created_by, d.vin, d.vin_key, d.scheme_code, d.station, d.source, d.card_qr,
           1 + (SELECT COUNT(*) FROM stud_photo p WHERE p.china_id = d.id) AS photos,
           d.category, d.comment, d.reviewed_at, sc.title AS scheme_title,
           TRIM(COALESCE(w.surname,'') || ' ' || COALESCE(w.name,'')) AS operator, w.stud_line AS operator_line,
           TRIM(COALESCE(rw.surname,'') || ' ' || COALESCE(rw.name,'')) AS reviewer
    FROM stud_china d
    LEFT JOIN stud_scheme sc ON sc.code = d.scheme_code
    LEFT JOIN worker w ON w.UniqueID = d.created_by
    LEFT JOIN worker rw ON rw.UniqueID = d.reviewed_by
"""


def _china_out(r):
    d = dict(r)
    _set_line(d)
    token = st.parse_card_qr(d.pop('card_qr'))['model_token']
    # модели нет на сайте (схемы шпилек для неё нет) — как она названа в QR
    d['model'] = sm3.SCHEME_MODEL.get(d['scheme_code'], d['scheme_code']) or token or ''
    d['category_label'] = st.CATEGORIES.get(d['category'] or '', d['category'] or '')
    d['week'] = stud_export.week_key(datetime.fromisoformat(d['created_at']).date())
    d['station_label'] = d['station']
    d['stud_no'], d['stud_label'] = None, ''
    d['probable_source'], d['probable_source_label'] = 'supplier', st.PROBABLE_SOURCES['supplier']
    d['has_photo'] = d['china'] = d['supplier'] = True
    return d


def _china(db, rid):
    r = db.execute(_CHINA_SQL + ' WHERE d.id=?', (rid,)).fetchone()
    return _china_out(r) if r else None


def _china_rows(db, date_from=None, date_to=None, vin=None, new=False):
    """Шпильки поставщика теми же полями, что записи журнала, новые сверху; new — только не разобранные."""
    where, args = ['d.reviewed_at IS NULL'] if new else [], []
    for cond, value in (('d.vin_key = ?', st.vin_key(vin)), ('d.created_at >= ?', date_from),
                        ('d.created_at < ?', date_to and date_to + 'T99')):
        if value:
            where.append(cond)
            args.append(value)
    return [_china_out(r) for r in db.execute(
        _CHINA_SQL + (' WHERE ' + ' AND '.join(where) if where else '') + ' ORDER BY d.id DESC', args)]


@bp.route('/api/studs/china', methods=['POST'])
def china_create():
    """Новая запись: VIN (как прочитан), station — участок кузова (st.CHINA_AREAS), category — вид дефекта (как у обычной
    записи) и фото; scheme_code — если модель известна, card_qr — если был QR. Полей photo может быть несколько (до
    st.PHOTOS_MAX) — все фото в одной записи. Те же фото той же машины, участка и вида дефекта в течение
    DUPLICATE_WINDOW_MINUTES — повтор отправки после обрыва связи, а не новая запись."""
    uid = _ctx()[0]
    raw_vin = (request.form.get('vin') or '').strip()
    key = st.vin_key(raw_vin)
    if not st.is_valid_vin(key):
        return _err('VIN — 17 знаков: латинские буквы (кроме I, O, Q) и цифры')
    card_qr = (request.form.get('card_qr') or '').strip()[:st.CARD_QR_MAX] or None
    if card_qr and st.parse_card_qr(card_qr)['vin'] != key:
        return _err('VIN не совпадает с QR — отсканируйте QR заново')
    db = get_db()
    scheme = (request.form.get('scheme_code') or '').strip() or None
    if scheme and not db.execute('SELECT 1 FROM stud_scheme WHERE code=?', (scheme,)).fetchone():
        return _err('Нет такой модели — обновите страницу')
    station = (request.form.get('station') or '').strip()
    if station not in st.CHINA_AREAS:
        return _err('Выберите участок')
    category = (request.form.get('category') or '').strip()
    if category not in st.CATEGORIES:
        return _err('Выберите вид дефекта')
    photos, bad = _sent_photos()
    if bad:
        return _err(bad)
    _one_at_a_time(db)
    for r in db.execute('SELECT id FROM stud_china WHERE vin_key=? AND station=? AND category=? AND created_at>=?',
                        (key, station, category, _ts_minus(st.DUPLICATE_WINDOW_MINUTES))).fetchall():
        try:
            old = [Path(_dir('china'), name).read_bytes() for name in _china_photos(db, r['id'])]
        except OSError:
            continue
        if old == list(photos.values()):
            return jsonify({'status': 'success', 'message': 'Это фото уже записано', 'duplicate': True,
                            'record': _china(db, r['id'])})
    names = list(photos)
    try:
        _save_photos('china', photos)
        cur = db.execute('INSERT INTO stud_china (created_at, created_by, vin, vin_key, scheme_code, station, category, '
                         'source, photo, card_qr) VALUES (?,?,?,?,?,?,?,?,?,?)',
                         (_now(), uid, raw_vin, key, scheme, station, category, _operator_line(db, uid), names[0], card_qr))
        db.executemany('INSERT INTO stud_photo (china_id, photo) VALUES (?,?)', [(cur.lastrowid, n) for n in names[1:]])
        db.commit()
        return jsonify({'status': 'success', 'message': f'Записано: шпилька поставщика · {station}',
                        'record': _china(db, cur.lastrowid)})
    except Exception as e:  # noqa: BLE001
        db.rollback()
        _remove_photos('china', names)
        return api_error(e)


def _china_photos(db, rid):
    """Имена всех фото записи: первое — в stud_china, остальные — в stud_photo."""
    return [r['photo'] for r in (*db.execute('SELECT photo FROM stud_china WHERE id=?', (rid,)),
                                 *db.execute('SELECT photo FROM stud_photo WHERE china_id=? ORDER BY id', (rid,)))]


@bp.route('/api/studs/china/<int:rid>/photo')
@bp.route('/api/studs/china/<int:rid>/photo/<int:n>')
def china_photo(rid, n=0):
    """Фото записи; n — какое по счёту из остальных (1 — второе фото)."""
    p = [os.path.join(_dir('china'), name) for name in _china_photos(get_db(), rid)][n:n + 1]
    if not p or not os.path.isfile(p[0]):
        return _err('Фото не найдено', 404)
    return send_file(p[0], max_age=86400)


@bp.route('/api/studs/china/<int:rid>', methods=['PATCH'])
def china_review(rid):
    """Разбор по фото: вид дефекта и комментарий; источник у шпильки поставщика один. Права — как у обычных записей."""
    uid, dept, is_admin = _ctx()
    if not st.can_review(dept, is_admin):
        return _err('Разбирают записи ИТО и УЗК', 403)
    body = request.get_json(silent=True) or {}
    category = (body.get('category') or '').strip() or None
    comment = (body.get('comment') or '').strip()[:500] or None
    if category and category not in st.CATEGORIES:
        return _err('Неизвестная категория')
    reviewed = bool(category or comment)
    db = get_db()
    try:
        cur = db.execute('UPDATE stud_china SET category=?, comment=?, reviewed_by=?, reviewed_at=? WHERE id=?',
                         (category, comment, uid if reviewed else None, _now() if reviewed else None, rid))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    if not cur.rowcount:
        return _err('Запись не найдена', 404)
    return jsonify({'status': 'success', 'message': 'Сохранено', 'record': _china(db, rid)})


@bp.route('/api/studs/china/<int:rid>', methods=['DELETE'])
def china_delete(rid):
    """Удалить ошибочную запись вместе с фото. Доступ — как у обычных записей."""
    if not session.get('stud_delete'):
        return _err(_NO_DELETE, 403)
    db = get_db()
    names = _china_photos(db, rid)
    if not names:
        return _err('Запись не найдена', 404)
    try:
        db.execute('DELETE FROM stud_photo WHERE china_id=?', (rid,))
        db.execute('DELETE FROM stud_china WHERE id=?', (rid,))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    _remove_photos('china', names)
    return jsonify({'status': 'success', 'message': 'Запись удалена'})
