"""Вкладка «Шпильки»: оператор сборки записывает недостающую шпильку (VIN с QR + тап по
схеме + фото), ИТО/УЗК разбирают записи по фото (категория). Источник записи — участок оператора
(BS / GA, в базе — FL / TRIM, worker.stud_line — ставит админ на «Пользователях»).

QR читается в телефоне (static/vendor/jsQR.js) — фото QR на сервер не приходит, только VIN.
Картинки в git не хранятся (чертежи OEM, снимки с водяными знаками), их загружает WeldTeam:
  схемы видов      — data/uploads/studs/views/<view_key>.<ext>      (A13T-top.jpg)
  вид шпилек       — data/uploads/studs/parts/<деталь>_<цвет>.<ext> (09170071_blue.png), для легенды.

«Китайские шпильки» — записи без номера шпильки: только VIN и фото (таблица stud_china, в конце файла).
"""
import io
import os
import uuid
from datetime import date, datetime, timedelta

from flask import Blueprint, current_app, jsonify, render_template, request, send_file, session

from app import stud_export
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
        'auto_sources': {line: {c: stud_export.probable_source(c, line) for c in ('', *st.CATEGORIES)} for line in ('FL', '')},
        # схема → модель 3D-карты (только модели, что лежат на сервере); у схемы без неё — А-лист
        'map3d': sm3.scheme_models(),
        'can_review': st.can_review(dept, is_admin),
        'can_manage': can_manage,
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
    подходит всего (журнал говорит, если загружены не все)."""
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
    return jsonify({'status': 'success', 'records': rows, 'total': total})


def _volumes(db):
    """Объём производства: {'TRIM': {'2026-W50': 548}, 'FL': {…}}."""
    out = {line: {} for line in st.VOLUME_LINES}
    for r in db.execute('SELECT line, week, bodies FROM stud_volume'):
        out[r['line']][r['week']] = r['bodies']
    return out


def _volume_weeks(db):
    """Недели журнала — те же, что столбцы выгрузки: от первой записи до текущей, свежие сверху."""
    first = db.execute('SELECT MIN(created_at) FROM stud_defect').fetchone()[0]
    today = date.today()
    return stud_export.weeks_between(date.fromisoformat(first[:10]) if first else today, today)[::-1]


@bp.route('/api/studs/volumes')
def volumes():
    """Объём производства (кузовов за неделю) по GA и BS (коды TRIM и FL) для окна «Объём производства»."""
    db = get_db()
    known = _volumes(db)
    return jsonify({'status': 'success', 'weeks': [
        {'week': w, **{line: known[line].get(w) for line in st.VOLUME_LINES}} for w in _volume_weeks(db)]})


@bp.route('/api/studs/volumes', methods=['PUT'])
def volumes_save():
    """Сохранить изменённые клетки: {items: [{line, week, bodies}]}; bodies пустой — убрать число.
    Всё или ничего: одна неверная клетка — не сохраняется ни одна. Права — как у разбора записей."""
    uid, dept, is_admin = _ctx()
    if not st.can_review(dept, is_admin):
        return _err('Объём производства вводят ИТО, УЗК и WeldTeam', 403)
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
    """Весь журнал одним файлом Excel в форме реестра цеха (app/stud_export.py): GA и BS — реестр,
    WEEKLY ANALYSIS, DASHBOARD. Фильтры журнала не действуют: недельный анализ верен только по всем записям."""
    db = get_db()
    photos = {r['id']: r['photo'] for r in db.execute("SELECT id, photo FROM stud_defect WHERE COALESCE(photo,'') <> ''")}
    folder = _dir('photos')
    recs = []
    for r in db.execute(_RECORD_SQL + ' ORDER BY d.id'):
        d = _row_out(r)
        photo = photos.get(d['id'])
        recs.append({'id': d['id'], 'created_at': d['created_at'], 'vin_key': d['vin_key'],
                     'model': sm3.SCHEME_MODEL.get(d['scheme_code'], d['scheme_code']), 'category': d['category'],
                     'line': d['line'], 'probable_source': d['probable_source'], 'station': d['station'], 'stud': d['stud_label'],
                     'operator': d['operator'], 'photo': os.path.join(folder, os.path.basename(photo)) if photo else None})
    try:
        data = stud_export.build(recs, volumes=_volumes(db))
    except Exception as e:  # noqa: BLE001
        return api_error(e)
    return send_file(io.BytesIO(data), as_attachment=True, max_age=0,
                     download_name=f'Stud Defect Register {datetime.now():%Y-%m-%d}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@bp.route('/api/studs/records', methods=['POST'])
def record_create():
    """Новая запись: VIN (как прочитан), схема, номер шпильки, вид дефекта (category — код из
    st.CATEGORIES, обязательно: оператор выбирает его до фото), фото шпильки (обязательно),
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
    dup = db.execute('SELECT id FROM stud_defect WHERE vin_key=? AND stud_no=? AND created_at>=? '
                     'ORDER BY id DESC LIMIT 1', (key, stud_no, _ts_minus(st.DUPLICATE_WINDOW_MINUTES))).fetchone()
    if dup:
        return jsonify({'status': 'success', 'message': f'Шпилька {stud["label"]} на этой машине уже записана',
                        'duplicate': True, 'record': _record(db, dup['id'])})
    f = request.files.get('photo')
    if not f or not f.filename:
        return _err('Сделайте фото шпильки')
    head = f.stream.read(16)
    f.stream.seek(0)
    ext = _image_kind(head)
    if not ext:
        return _err('Фото не похоже на снимок (нужен JPG/PNG/WEBP)')
    fname = f'{uuid.uuid4().hex}{ext}'
    path = os.path.join(_dir('photos'), fname)
    try:
        f.save(path)
        now = _now()
        cur = db.execute('INSERT INTO stud_defect (created_at, created_by, vin, vin_key, scheme_code, stud_no, station, '
                         'category, source, photo, card_qr) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                         (now, uid, raw_vin, key, scheme, stud_no, _station(scheme, stud['label'], stud['station']),
                          category, _operator_line(db, uid), fname, card_qr))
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
        try:
            os.remove(path)
        except OSError:
            pass
        return api_error(e)


@bp.route('/api/studs/records/<int:rid>/photo')
def record_photo(rid):
    r = get_db().execute('SELECT photo FROM stud_defect WHERE id=?', (rid,)).fetchone()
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
    """Удалить ошибочную запись вместе с фото — только администратор: оператор свои записи не удаляет."""
    if not _ctx()[2]:
        return _err('Удалить запись может только администратор', 403)
    db = get_db()
    r = db.execute('SELECT photo FROM stud_defect WHERE id=?', (rid,)).fetchone()
    if not r:
        return _err('Запись не найдена', 404)
    try:
        db.execute('DELETE FROM stud_defect WHERE id=?', (rid,))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    if r['photo']:
        try:
            os.remove(os.path.join(_dir('photos'), os.path.basename(r['photo'])))
        except OSError:
            pass
    return jsonify({'status': 'success', 'message': 'Запись удалена'})


# ── «Китайские шпильки»: фото по VIN ────────────────────────────────────────
# Шпилька без номера цеха: оператор даёт только VIN и фото, вид дефекта ставят при разборе. Записи — в своей
# таблице (stud_china), поэтому в проценты, «Аналитику» и выгрузку в Excel не попадают.

_CHINA_SQL = """
    SELECT d.id, d.created_at, d.created_by, d.vin, d.vin_key, d.scheme_code, d.source, d.card_qr,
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
    d['has_photo'] = d['china'] = True
    return d


def _china(db, rid):
    r = db.execute(_CHINA_SQL + ' WHERE d.id=?', (rid,)).fetchone()
    return _china_out(r) if r else None


@bp.route('/api/studs/china')
def china_records():
    """Записи «Китайские шпильки», новые сверху. Фильтры: vin (рабочий ключ), date_from/date_to (YYYY-MM-DD);
    limit — не больше RECORDS_MAX, total — сколько записей подходит всего."""
    where, args = [], []
    for cond, value in (('d.vin_key = ?', st.vin_key(request.args.get('vin'))),
                        ('d.created_at >= ?', request.args.get('date_from')),
                        ('d.created_at < ?', request.args.get('date_to') and request.args['date_to'] + 'T99')):
        if value:
            where.append(cond)
            args.append(value)
    limit = max(1, min(request.args.get('limit', 300, type=int), RECORDS_MAX))
    cond = ' WHERE ' + ' AND '.join(where) if where else ''
    db = get_db()
    rows = [_china_out(r) for r in db.execute(_CHINA_SQL + cond + ' ORDER BY d.id DESC LIMIT ?', (*args, limit))]
    total = db.execute('SELECT COUNT(*) FROM stud_china d' + cond, args).fetchone()[0]
    return jsonify({'status': 'success', 'records': rows, 'total': total})


@bp.route('/api/studs/china', methods=['POST'])
def china_create():
    """Новая запись: VIN (как прочитан) и фото; scheme_code — если модель известна, card_qr — если был QR.
    Фотографий одной машины может быть несколько. То же самое фото той же машины в течение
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
    f = request.files.get('photo')
    if not f or not f.filename:
        return _err('Сделайте фото шпильки')
    data = f.read()
    ext = _image_kind(data[:16])
    if not ext:
        return _err('Фото не похоже на снимок (нужен JPG/PNG/WEBP)')
    folder = _dir('china')
    for r in db.execute('SELECT id, photo FROM stud_china WHERE vin_key=? AND created_at>=?',
                        (key, _ts_minus(st.DUPLICATE_WINDOW_MINUTES))).fetchall():
        try:
            with open(os.path.join(folder, r['photo']), 'rb') as old:
                same = old.read() == data
        except OSError:
            same = False
        if same:
            return jsonify({'status': 'success', 'message': 'Это фото уже записано', 'duplicate': True,
                            'record': _china(db, r['id'])})
    fname = f'{uuid.uuid4().hex}{ext}'
    path = os.path.join(folder, fname)
    try:
        with open(path, 'wb') as out:
            out.write(data)
        cur = db.execute('INSERT INTO stud_china (created_at, created_by, vin, vin_key, scheme_code, source, photo, card_qr) '
                         'VALUES (?,?,?,?,?,?,?,?)',
                         (_now(), uid, raw_vin, key, scheme, _operator_line(db, uid), fname, card_qr))
        db.commit()
        return jsonify({'status': 'success', 'message': 'Записано: китайская шпилька', 'record': _china(db, cur.lastrowid)})
    except Exception as e:  # noqa: BLE001
        db.rollback()
        try:
            os.remove(path)
        except OSError:
            pass
        return api_error(e)


@bp.route('/api/studs/china/<int:rid>/photo')
def china_photo(rid):
    r = get_db().execute('SELECT photo FROM stud_china WHERE id=?', (rid,)).fetchone()
    p = r and os.path.join(_dir('china'), r['photo'])
    if not p or not os.path.isfile(p):
        return _err('Фото не найдено', 404)
    return send_file(p, max_age=86400)


@bp.route('/api/studs/china/<int:rid>', methods=['PATCH'])
def china_review(rid):
    """Разбор по фото: вид дефекта и комментарий. Права — как у разбора обычных записей."""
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
    """Удалить ошибочную запись вместе с фото — только администратор, как у обычных записей."""
    if not _ctx()[2]:
        return _err('Удалить запись может только администратор', 403)
    db = get_db()
    r = db.execute('SELECT photo FROM stud_china WHERE id=?', (rid,)).fetchone()
    if not r:
        return _err('Запись не найдена', 404)
    try:
        db.execute('DELETE FROM stud_china WHERE id=?', (rid,))
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    try:
        os.remove(os.path.join(_dir('china'), r['photo']))
    except OSError:
        pass
    return jsonify({'status': 'success', 'message': 'Запись удалена'})
