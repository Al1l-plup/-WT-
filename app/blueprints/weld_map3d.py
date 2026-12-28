"""3D-кузов с точками контактной сварки: запись дефекта УЗК, место дефекта, все текущие дефекты; обзор для WeldTeam.

Своих дефектов карта не хранит: записывает форма «Дефектов», станция и листы точки — из Weld Balance.

* /defects/3d                      — все текущие дефекты на кузове (модель — #A13T).
* /defects/3d?ctx=record           — выбор точек и видов дефекта для формы УЗК.
* /defects/3d?d=<id>               — место одного дефекта (кнопка в его карточке).
* /explorer/3d                     — «Обзор»: все точки, клещи и режим; для WeldTeam (permissions.can_see_weld_params).
* /defects/3d/info.json            — у каких моделей есть 3D; kinds.json — виды дефектов.
* /defects/3d/defects.json         — текущие дефекты (не закрытые) с местом на кузове; ?d=<id> — один.
* /defects/3d/point.json?m=A13T&p=5 — карточка точки (p — номер места в points.json): станция и листы из WB, дефекты,
                                      а технологам ещё клещи и режим.
* /defects/3d/check.json?m=A13T    — отметки «проверено» по точкам (app/uzk_points.py); POST {m, p, on} — поставить или снять.
* /defects/3d/recheck.json?m=A13T  — точки после ремонта: дефект закрыт в последние дни (uzk_recheck_days), а УЗК точку
                                     после этого ещё не проверил.
* /defects/3d/gun.json?m=A13T&g=5  — все точки клещей на кузове и у каких из них сейчас есть дефект (технологам).
* /defects/3d/freq.json?m=A13T&days=30 — сколько раз на точках находили дефекты за период (days=0 — за всё время).
* /defects/3d/data/<модель>/<файл> — points.json, geo.json, geo.bin, *.webp из папки данных сервера
                                     data/weldmap3d/<модель>/ (НЕ в git: сделаны из карт УЗК и CAD).
* /defects/3d/js/weldmap3d.js      — код карты; three.js — общий с 3D-картой шпилек (/studs/3d/js/vendor/…).

Точка на карте = модель + № точки. Если номер есть на двух станциях (A13T: № 721 — RF2-20 и RF2-30),
берётся точка станции дефекта, а если станция не записана — показываются обе.
"""
import json
import os
import re
import threading
from collections import Counter
from datetime import date, timedelta

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_from_directory, session

from app import defect_flow as df
from app import uzk_points, uzk_shift
from app.blueprints.stud_map3d import _send_gz, _sha
from app.db import get_db
from app.errors import api_error
from app.normalize import code_key, spot_key, station_key
from app.permissions import can_see_weld_params
from app.wb_source import STUD_WELDING_TYPE

bp = Blueprint('weld_map3d', __name__)

CURRENT = df.OPEN_STATUSES + ('unresolved',)       # «текущие» — всё, что не закрыто
_MODEL = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$')
_FILE = re.compile(r'^(points\.json|geo\.json|geo\.bin|[A-Za-z0-9_]{1,32}\.webp)$')
_MIME = {'.json': 'application/json', '.bin': 'application/octet-stream', '.webp': 'image/webp'}
_NEED = ('points.json', 'geo.json', 'geo.bin')
_lock = threading.Lock()
_cache = {}                # папка модели → (подпись файлов, модель)


def data_dir():
    """data/weldmap3d/ рядом с БД (в тестах — во временной папке)."""
    return os.path.join(os.path.dirname(current_app.config['DB_PATH']), 'weldmap3d')


def _load(folder):
    names = sorted(n for n in os.listdir(folder) if _FILE.match(n))
    if any(n not in names for n in _NEED):
        return None
    sig = tuple((n, os.stat(os.path.join(folder, n)).st_mtime_ns, os.path.getsize(os.path.join(folder, n))) for n in names)
    with _lock:
        hit = _cache.get(folder)
    if hit and hit[0] == sig:
        return hit[1]
    with open(os.path.join(folder, 'points.json'), encoding='utf-8') as f:
        raw = json.load(f)
    by_no = {}
    for i, p in enumerate(raw['points']):
        by_no.setdefault(spot_key(p['no']), []).append((i, station_key(p['station'])))
    places = [(spot_key(p['no']), station_key(p['station']), tuple(p.get('parts') or ())) for p in raw['points']]
    parts = Counter(k for place in places for k in place[2])             # парт УЗК → сколько в нём точек
    model = {'title': raw['title'], 'files': {n: _sha(os.path.join(folder, n)) for n in names}, 'by_no': by_no,
             'nos': [spot_key(p['no']) for p in raw['points']], 'stations': [p['station'] for p in raw['points']],
             'places': places, 'parts': dict(parts)}
    with _lock:
        _cache[folder] = (sig, model)
    return model


def models():
    """{код модели: {title, files: {файл: хеш}, by_no: {№: [(номер в points, станция)]}}} — что лежит на сервере."""
    root, out = data_dir(), {}
    for m in sorted(os.listdir(root)) if os.path.isdir(root) else ():
        folder = os.path.join(root, m)
        if not (_MODEL.match(m) and os.path.isdir(folder)):
            continue
        try:
            model = _load(folder)
        except (OSError, ValueError, KeyError, TypeError) as e:
            current_app.logger.warning('3D-карта сварки: модель %s не читается: %s', m, e)
            continue
        if model:
            out[m] = model
    return out


def find_points(model, spot_number, station_name=None):
    """Места точки на карте (номера в points.json). Несколько станций с этим номером — берём станцию дефекта."""
    hits = model['by_no'].get(spot_key(spot_number), [])
    if len(hits) > 1 and station_name:
        own = [h for h in hits if h[1] == station_key(station_name)]
        hits = own or hits
    return [i for i, _st in hits]


_SQL = """
    SELECT d.UniqueID AS id, d.problem_code AS code, COALESCE(c.name, '') AS name,
           COALESCE(d.status, 'registered') AS status, d.current_stage_dept AS dept, COALESCE(d.is_serial, 0) AS serial,
           COALESCE(d.snap_spot_number, s.spot_number, d.manual_spot_number) AS spot, d.snap_station_name AS station,
           COALESCE(sm.model_code, m.model_code, mm.model_code, '') AS model_code,
           COALESCE((SELECT MAX(o.occ_date) FROM defect_occurrence o WHERE o.defect_id = d.UniqueID), d.df_date) AS day
    FROM defects d
    LEFT JOIN spot s ON s.UniqueID = d.spot_id
    LEFT JOIN model m ON m.UniqueID = s.model_id
    LEFT JOIN model sm ON sm.UniqueID = d.snap_model_id
    LEFT JOIN model mm ON mm.UniqueID = d.manual_model_id
    LEFT JOIN defect_code c ON c.code = d.problem_code
"""


def _params():
    return can_see_weld_params(session.get('dept'), bool(session.get('is_admin')))


def _page(ctx, defect_id=None):
    index = {m: {'title': v['title'], 'files': v['files']} for m, v in models().items()}
    return render_template('weld_map3d.html', index=index, ctx=ctx, defect_id=defect_id, params=_params())


@bp.route('/defects/3d')
def page():
    return _page('record' if request.args.get('ctx') == 'record' else '', request.args.get('d', type=int))


@bp.route('/explorer/3d')
def view_page():
    return _page('view')


@bp.route('/defects/3d/info.json')
def info():
    """{id модели в базе: код модели, у которой есть 3D} — форме и карточке «Дефектов»; сколько точек в партах УЗК."""
    all_models = models()
    have = {code_key(m): m for m in all_models}
    rows = get_db().execute('SELECT UniqueID, model_code FROM model').fetchall()
    return _json(models={str(r[0]): have[code_key(r[1])] for r in rows if code_key(r[1]) in have},
                 parts={m: v['parts'] for m, v in all_models.items()})


@bp.route('/defects/3d/kinds.json')
def kinds_json():
    """Виды дефектов для записи на 3D, частые сверху."""
    rows = get_db().execute("""SELECT c.code, c.name FROM defect_code c LEFT JOIN defects d ON d.problem_code = c.code
                               GROUP BY c.code, c.name ORDER BY COUNT(d.UniqueID) DESC, c.code""").fetchall()
    return _json(kinds=[dict(r) for r in rows])


@bp.route('/defects/3d/defects.json')
def defects_json():
    """Дефекты для карты. model — модель карты (None — 3D этой модели нет), pts — места точки (пусто — точки нет на 3D)."""
    have = models()
    keys = {code_key(m): m for m in have}
    did = request.args.get('d', type=int)
    if did:                                             # один дефект — кнопка 3D в его карточке, в том числе закрытого
        rows = get_db().execute(_SQL + ' WHERE d.UniqueID = ?', (did,)).fetchall()
        if not rows:
            abort(404)
    else:
        marks = ','.join('?' * len(CURRENT))
        rows = get_db().execute(_SQL + f" WHERE COALESCE(d.status, 'registered') IN ({marks}) ORDER BY day DESC, d.UniqueID DESC",
                                CURRENT).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d['spot'] = spot_key(d['spot'])
        d['model'] = keys.get(code_key(d['model_code']))
        d['pts'] = find_points(have[d['model']], d['spot'], d['station']) if d['model'] and d['spot'] else []
        out.append(d)
    return _json(defects=out)


# Действующие клещи и режим точки. Давление в базе в ньютонах, ток в амперах, времена в миллисекундах
# (листы параметров WeldTeam дают их в периодах 50 Гц: 12 периодов = 240).
_WELD_SQL = """
    SELECT DISTINCT g.g_num AS gun, g.gun_type, st.station_name AS station, p.mode, p.pressure, p.squeeze_time AS squeeze,
           p.up_slope_time AS up, p.weld_1, p.heat_1, p.cool_1, p.weld_2, p.heat_2, p.hold, p.turn_R AS turn, ws.start_date AS since
    FROM spot s
    JOIN welding_setup ws ON ws.spot_id = s.UniqueID AND ws.is_active = 1
    LEFT JOIN gun g ON g.UniqueID = ws.gun_id
    LEFT JOIN parameters p ON p.UniqueID = ws.parameter_id
    LEFT JOIN gun_transformer_assignment ga ON ga.gun_id = g.UniqueID AND ga.is_active = 1
    LEFT JOIN transformer_station_assignment ts ON ts.transformer_id = ga.transformer_id AND ts.is_active = 1
    LEFT JOIN station st ON st.UniqueID = ts.station_id
    WHERE s.spot_number = ? AND s.model_id IN ({})
    ORDER BY g.g_num
"""


def _model_ids(db, code):
    return [r[0] for r in db.execute('SELECT UniqueID, model_code FROM model').fetchall() if code_key(r[1]) == code_key(code)]


def _model_arg():
    code = request.args.get('m', '')
    model = models().get(code)
    if not model:
        abort(404)
    return code, model


def _gun_points(db, model, ids, gun):
    """Места всех точек, которые варят эти клещи."""
    if not ids:
        return []
    rows = db.execute(f"""SELECT DISTINCT s.spot_number FROM welding_setup ws JOIN spot s ON s.UniqueID = ws.spot_id
                          JOIN gun g ON g.UniqueID = ws.gun_id
                          WHERE ws.is_active = 1 AND g.g_num = ? AND s.model_id IN ({','.join('?' * len(ids))})""", (gun, *ids))
    return sorted({i for r in rows for i in find_points(model, r[0])})


def _json(**data):
    resp = jsonify(data)
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.route('/defects/3d/gun.json')
def gun_json():
    code, model = _model_arg()
    gun, db = request.args.get('g', type=int), get_db()
    pts = _gun_points(db, model, _model_ids(db, code), gun) if gun is not None else []
    if not pts:
        abort(404)
    marks, bad = ','.join('?' * len(CURRENT)), set()
    for r in db.execute(_SQL + f" WHERE COALESCE(d.status, 'registered') IN ({marks})", CURRENT).fetchall():
        if code_key(r['model_code']) == code_key(code):
            bad.update(find_points(model, r['spot'], r['station']))
    kind = db.execute('SELECT gun_type FROM gun WHERE g_num = ?', (gun,)).fetchone()
    return _json(gun=gun, type=kind[0] if kind else '', pts=pts, bad=sorted(bad.intersection(pts)))


@bp.route('/defects/3d/freq.json')
def freq_json():
    """Частота дефектов: каждая находка (и повтор серийного дефекта) — один раз, закрытые дефекты тоже считаются."""
    code, model = _model_arg()
    days, db = max(0, request.args.get('days', 30, type=int)), get_db()
    since = (date.today() - timedelta(days=days - 1)).isoformat() if days else ''
    seen = {}
    for r in db.execute('SELECT defect_id, SUBSTR(occ_date, 1, 10) FROM defect_occurrence').fetchall():
        seen.setdefault(r[0], []).append(r[1])
    pts, total, off = {}, 0, 0
    for r in db.execute(_SQL).fetchall():
        if code_key(r['model_code']) != code_key(code):
            continue
        n = sum(1 for d in seen.get(r['id']) or [str(r['day'] or '')[:10]] if d >= since)
        if not n:
            continue
        total += n
        at = find_points(model, r['spot'], r['station']) if r['spot'] else []
        off += 0 if at else n
        for i in at:
            pts[i] = pts.get(i, 0) + n
    return _json(pts=pts, total=total, off=off)


def _bare(station):
    """«WH2-L10» и «CH-WH2 L-10» — одна станция."""
    return re.sub(r'[\s-]', '', station_key(station) or '')


def _sheets(layers):
    """{слой: толщина из Weld Balance} → [0.7, 1.2] либо None (не число или меньше двух листов)."""
    try:
        t = [round(float(x.replace(',', '.')), 2) for n in sorted(layers)
             for x in re.sub(r'мм\.?', ' ', str(layers[n] or '')).split()]
    except (ValueError, OverflowError):
        return None
    return t if 2 <= len(t) <= 4 and all(.3 <= v <= 6 for v in t) else None


def from_wb(db, model, no, station):
    """Станция и листы точки из Weld Balance: {'station': 'RF2-20' | None, 't': [0.7, 1.2] | None}; строки нет — None.
    Номер стоит на нескольких станциях — берём строку станции с карты; её среди них нет — станцию не угадываем (None)."""
    rows = db.execute('''SELECT k.weld_point_id, k.station_key FROM weld_point_key k JOIN weld_point w ON w.id = k.weld_point_id
                         WHERE k.model_key = ? AND k.spot_key = ? AND UPPER(TRIM(COALESCE(w.welding_type, ''))) <> ?
                         ORDER BY 1''', (code_key(model), spot_key(no), STUD_WELDING_TYPE)).fetchall()          # № шпильки может совпасть с № точки
    rows = [r for r in rows if _bare(r[1]) == _bare(station)] or rows
    if not rows:
        return None
    sheets = []
    for wid, _st in rows:
        t = _sheets(dict(db.execute('SELECT layer_no, thickness FROM weld_point_part WHERE weld_point_id = ?', (wid,)).fetchall()))
        if t and t not in sheets:
            sheets.append(t)
    stations = {r[1] for r in rows if r[1]}
    return {'station': stations.pop() if len(stations) == 1 else None, 't': sheets[0] if len(sheets) == 1 else None}


_KIND = re.compile(r'Вид: ([^\s.]+)\.')             # так df.register_occurrence помечает повтор другого вида


def _brand_of(db, code):
    row = next((r for r in db.execute('SELECT model_code, brand_id FROM model').fetchall() if code_key(r[0]) == code_key(code)), None)
    return row[1] if row else None


def _checks(db, model, code, brand):
    """Отметки в номерах мест карты: {место: [парты]}."""
    b, done = uzk_points.board(db, session.get('uid'), brand, code), {}
    for spot, station, part in b['done']:
        for i, st in model['by_no'].get(spot, ()):
            if st == station:
                done.setdefault(i, []).append(part)
    return {'mine': b['mine'], 'done': done, 'uid': session.get('uid')}


@bp.route('/defects/3d/check.json')
def check_json():
    code, model = _model_arg()
    db = get_db()
    if not uzk_points.ready(db):
        return _json(mine=[], done={})
    return _json(**_checks(db, model, code, _brand_of(db, code)))


@bp.route('/defects/3d/check.json', methods=['POST'])
def check_save():
    if not (session.get('dept') in ('ОТК', 'WeldTeam') or session.get('is_admin')):
        return jsonify({'status': 'error', 'message': 'Точки отмечают специалисты УЗК'}), 403
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    code, i, on = data.get('m'), data.get('p'), data.get('on')
    model = models().get(code) if isinstance(code, str) else None
    if not model or type(i) is not int or not 0 <= i < len(model['places']) or type(on) is not bool:
        return jsonify({'status': 'error', 'message': 'Укажите модель, точку и отметку'}), 400
    today = date.today()
    if data.get('uid') is not None:                          # отметка ждала связи в телефоне: чья она и за какой день
        try:
            today = date.fromisoformat(str(data.get('day')))
        except ValueError:
            return jsonify({'status': 'error', 'message': 'Дата отметки неверная'}), 400
        if data['uid'] != session.get('uid') or not timedelta(0) <= date.today() - today <= timedelta(days=30):
            return jsonify({'status': 'error', 'message': 'Отметку сделал другой специалист или давно'}), 400
    db = get_db()
    if not uzk_points.ready(db):
        return jsonify({'status': 'error', 'message': 'База ещё не обновлена для отметок по точкам'}), 409
    brand, (spot, station, parts) = _brand_of(db, code), model['places'][i]
    try:
        error = uzk_points.mark(db, session.get('uid'), brand, code, spot, station, parts, on, today)
        db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    state = _checks(db, model, code, brand)
    if error:
        return jsonify({'status': 'error', 'message': error, **state}), 409
    return jsonify({'status': 'success', **state})


def _recheck(db, code, model, day=None):
    """{место: [дефекты]} — закрыты за последние дни, точка после закрытия ещё не отмечена проверенной."""
    day = day or date.today()
    since, until = (day - timedelta(days=uzk_shift.rules(db)['days'])).isoformat(), (day + timedelta(days=1)).isoformat()
    closed = {}
    for r in db.execute("""SELECT s.defect_id, MAX(s.left_at), (SELECT c.countermeasure FROM defect_stage c
                                  WHERE c.defect_id = s.defect_id AND c.outcome = 'closed' ORDER BY c.UniqueID DESC LIMIT 1)
                           FROM defect_stage s WHERE s.outcome = 'otk_approved' GROUP BY s.defect_id""").fetchall():
        if since <= str(r[1]) < until:
            closed[r[0]] = (str(r[1]).replace('T', ' '), r[2])     # в uzk_point время через пробел
    if not closed:
        return {}
    seen = {(r[0], r[1]): r[2] for r in db.execute(
        'SELECT spot, station, MAX(checked_at) FROM uzk_point WHERE model=? AND checked_at < ? GROUP BY spot, station', (code, until))}
    out = {}
    for r in db.execute(_SQL + " WHERE d.status = 'closed'").fetchall():
        if r['id'] not in closed or code_key(r['model_code']) != code_key(code):
            continue
        at, did = closed[r['id']]
        for i in find_points(model, r['spot'], r['station']):
            if str(seen.get(tuple(model['places'][i][:2]), '')) <= at:
                out.setdefault(i, []).append({'id': r['id'], 'code': r['code'], 'name': r['name'], 'day': at[:10], 'did': did or ''})
    return out


@bp.route('/defects/3d/recheck.json')
def recheck_json():
    code, model = _model_arg()
    db = get_db()
    return _json(points=_recheck(db, code, model) if uzk_points.ready(db) else {})


def shift_data(db, day):
    """Для итога смены: сколько точек в партах, дефекты за день строками и точки после ремонта без проверки."""
    totals, recheck = {}, []
    for code, model in models().items():
        totals[_brand_of(db, code)] = {int(k): n for k, n in model['parts'].items()}
        recheck += [f"№ {model['nos'][i]}" for i in sorted(_recheck(db, code, model, day))]
    names = {r[0]: r[1] for r in db.execute('SELECT model_code, model_name FROM model').fetchall()}
    kinds = {r[0]: r[1] or '' for r in db.execute('SELECT code, name FROM defect_code').fetchall()}
    rows = {r['id']: r for r in db.execute(_SQL).fetchall()}
    lines = []
    for o in db.execute("""SELECT o.defect_id, COALESCE(w.surname, w.name, ''), o.comment,
                                  EXISTS (SELECT 1 FROM defect_occurrence f WHERE f.defect_id = o.defect_id AND f.UniqueID < o.UniqueID)
                           FROM defect_occurrence o
                           LEFT JOIN worker w ON w.UniqueID = o.registered_by
                           WHERE SUBSTR(o.occ_date, 1, 10) = ? ORDER BY o.UniqueID""", (day.isoformat(),)).fetchall():
        r = rows.get(o[0])
        if r:
            said = _KIND.match(o[2] or '')                     # повтор другого вида: его код стоит в начале комментария
            kind = said[1] if said and said[1] in kinds else r['code']
            what = [names.get(r['model_code']) or r['model_code'], '№ ' + str(r['spot']).lstrip('№ ') if r['spot'] else 'без номера точки', r['station'],
                    f"{kind} {kinds.get(kind, r['name'])}".strip(), 'повтор' if o[3] else '', o[1]]
            lines.append(', '.join(str(x) for x in what if x))
    return totals, lines, recheck


@bp.route('/defects/3d/point.json')
def point_json():
    """Данные одной точки для карточки: станция и листы из WB, что по ней записано, чем и на каком режиме её варят."""
    code, i = request.args.get('m', ''), request.args.get('p', type=int)
    model = models().get(code)
    if not model or i is None or not 0 <= i < len(model['nos']):
        abort(404)
    no, db = model['nos'][i], get_db()
    ids = _model_ids(db, code)
    marks = ','.join('?' * len(ids))
    show = _params()
    weld = [dict(r) for r in db.execute(_WELD_SQL.format(marks), (no, *ids)).fetchall()] if ids and show else []
    for w in weld:
        w['station'] = station_key(w['station'])
        w['points'] = len(_gun_points(db, model, ids, w['gun'])) if w['gun'] is not None else 0
    now, closed = [], 0
    rows = db.execute(f"SELECT * FROM ({_SQL}) WHERE LTRIM(TRIM(spot), '0') = ? ORDER BY day DESC, id DESC", (no.lstrip('0'),)).fetchall()
    for r in rows:
        if code_key(r['model_code']) != code_key(code) or i not in find_points(model, r['spot'], r['station']):
            continue
        if r['status'] in CURRENT:
            now.append({**dict(r), 'spot': no, 'model': code, 'pts': find_points(model, no, r['station'])})
        else:
            closed += 1
    return _json(defects=now, closed=closed, wb=from_wb(db, code, no, model['stations'][i]), **({'weld': weld} if show else {}))


@bp.route('/defects/3d/data/<model>/<fname>')
def data_file(model, fname):
    if not _MODEL.match(model) or not _FILE.match(fname):
        abort(404)
    folder = os.path.join(data_dir(), model)
    if not os.path.isfile(os.path.join(folder, fname)):
        abort(404)
    max_age = 31536000 if request.args.get('v') else 0
    mime = _MIME[os.path.splitext(fname)[1]]
    if fname.endswith('.webp'):
        resp = send_from_directory(folder, fname, mimetype=mime, max_age=max_age)
    else:
        resp = _send_gz(folder, fname, mime, max_age)
    if not max_age:
        resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.route('/defects/3d/js/weldmap3d.js')
def js_file():
    return _send_gz(current_app.static_folder, 'weldmap3d.js', 'text/javascript', 31536000)
