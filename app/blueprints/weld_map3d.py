"""3D-кузов с точками контактной сварки: запись дефекта УЗК, место дефекта, все текущие дефекты; обзор.

Своих дефектов карта не хранит: записывает форма «Дефектов». Из файла карты берётся только место точки на кузове
(и парт УЗК), а станция, клещи, листы и важность «В» — из Weld Balance. Точка, у которой в WB нет станции или
пистолета, на карте красная (wb_points → gap).

* /defects/3d                      — все текущие дефекты на кузове (модель — #A13T).
* /defects/3d?ctx=record           — выбор точек и видов дефекта для формы УЗК.
* /defects/3d?d=<id>               — место одного дефекта (кнопка в его карточке).
* /explorer/3d                     — «Обзор»: все точки и клещи.
* /defects/3d/info.json            — у каких моделей есть 3D; kinds.json — виды дефектов.
* /defects/3d/defects.json         — текущие дефекты (не закрытые) с местом на кузове; ?d=<id> — один.
* /defects/3d/wb.json?m=A13T       — данные Weld Balance по всем местам points.json, в том же порядке.
* /defects/3d/point.json?m=A13T&p=5 — карточка точки (p — номер места в points.json): данные WB, дефекты,
                                      а WeldTeam ещё параметры сварки (permissions.can_see_weld_params).
* /defects/3d/gun.json?m=A13T&g=5  — все точки клещей на кузове (по WB) и у каких из них сейчас есть дефект.
* /defects/3d/freq.json?m=A13T&days=30 — сколько раз на точках находили дефекты за период (days=0 — за всё время).
* /defects/3d/data/<модель>/<файл> — points.json, geo.json, geo.bin, *.webp из папки данных сервера
                                     data/weldmap3d/<модель>/ (НЕ в git: сделаны из карт УЗК и CAD).
* /defects/3d/js/weldmap3d.js      — код карты; three.js — общий с 3D-картой шпилек (/studs/3d/js/vendor/…).

Точка на карте = модель + № точки. Если номер есть на двух станциях (A13T: № 721 — RF2-20 и RF2-30),
берётся точка станции дефекта, а если станция не записана — показываются обе.
"""
import gzip
import json
import os
import re
import threading
from collections import Counter
from datetime import date, timedelta

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_from_directory, session

from app import defect_flow as df
from app.blueprints.stud_map3d import _send_gz, _sha
from app.db import get_db
from app.normalize import code_key, spot_key, station_key
from app.permissions import can_see_weld_params, sees_uzk_parts
from app.wb_source import SPOT_WELDING_TYPES, STUD_WELDING_TYPE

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
    return render_template('weld_map3d.html', index=index, ctx=ctx, defect_id=defect_id, params=_params(),
                           parts=sees_uzk_parts(session.get('dept')))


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
                 parts={m: v['parts'] for m, v in all_models.items()} if sees_uzk_parts(session.get('dept')) else {})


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


# Режим точки — для WeldTeam. Давление в базе в ньютонах, ток в амперах, времена в миллисекундах
# (листы параметров WeldTeam дают их в периодах 50 Гц: 12 периодов = 240).
_WELD_SQL = """
    SELECT DISTINCT g.g_num AS gun, p.mode, p.pressure, p.squeeze_time AS squeeze, p.up_slope_time AS up,
           p.weld_1, p.heat_1, p.cool_1, p.weld_2, p.heat_2, p.hold, p.turn_R AS turn, ws.start_date AS since
    FROM spot s
    JOIN welding_setup ws ON ws.spot_id = s.UniqueID AND ws.is_active = 1
    JOIN parameters p ON p.UniqueID = ws.parameter_id
    LEFT JOIN gun g ON g.UniqueID = ws.gun_id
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


def _json(**data):
    resp = jsonify(data)
    resp.headers['Cache-Control'] = 'no-cache'
    return resp


@bp.route('/defects/3d/gun.json')
def gun_json():
    code, model = _model_arg()
    gun, db = request.args.get('g', type=int), get_db()
    guns = [(i, x) for i, w in enumerate(wb_points(db, code, model)) if w for x in w['guns'] if x['g'] == gun]
    if not guns:
        abort(404)
    pts = [i for i, _x in guns]
    marks, bad = ','.join('?' * len(CURRENT)), set()
    for r in db.execute(_SQL + f" WHERE COALESCE(d.status, 'registered') IN ({marks})", CURRENT).fetchall():
        if code_key(r['model_code']) == code_key(code):
            bad.update(find_points(model, r['spot'], r['station']))
    return _json(gun=gun, type=guns[0][1]['type'], pts=pts, bad=sorted(bad.intersection(pts)))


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


def _wb_rows(db, code, no=None):
    """{№ точки: [строки Weld Balance]} модели, без шпилек: № шпильки может совпасть с № точки."""
    where, args = ' AND k.spot_key = ?' if no else '', (code_key(code), *((spot_key(no),) if no else ()), STUD_WELDING_TYPE)
    where += " AND UPPER(TRIM(COALESCE(w.welding_type, ''))) <> ?"
    layers = {}
    for wid, n, mm in db.execute(f"""SELECT l.weld_point_id, l.layer_no, l.thickness FROM weld_point_key k
                                     JOIN weld_point w ON w.id = k.weld_point_id JOIN weld_point_part l ON l.weld_point_id = w.id
                                     WHERE k.model_key = ?{where}""", args).fetchall():
        layers.setdefault(wid, {})[n] = mm
    out = {}
    for r in db.execute(f"""SELECT k.weld_point_id AS id, k.spot_key AS spot, k.station_key AS station, k.g_num AS g,
                                   UPPER(TRIM(COALESCE(w.welding_type, ''))) AS kind, w.gun_id, w.important,
                                   COALESCE(NULLIF(TRIM(w.gun_type), ''), g.gun_type, '') AS type
                            FROM weld_point_key k JOIN weld_point w ON w.id = k.weld_point_id LEFT JOIN gun g ON g.UniqueID = w.gun_id
                            WHERE k.model_key = ?{where} ORDER BY 1""", args).fetchall():
        out.setdefault(r['spot'], []).append({**dict(r), 't': _sheets(layers.get(r['id'], {}))})
    return out


def _accepted(db, code):
    """{(вид, № точки)} — в «Сверке» решили «Принято как есть»: красным такую точку не отмечаем."""
    return {(r[0], spot_key(r[2])) for r in db.execute(
        "SELECT kind, model_code, spot_number FROM wb_issue WHERE status = 'accepted' AND kind IN ('wb_no_station', 'wb_spot_no_gun')")
        if code_key(r[1]) == code_key(code)}


def _wb_point(rows, no, place, accepted=()):
    """Точка карты по строкам WB; строк нет — None. place — станция этого места на карте УЗК: номер стоит в WB
    на нескольких станциях — берём строку своей станции, а нет такой — станцию не угадываем (station None).
    gap — чего в WB не хватает, те же правила, что в «Сверке»: 'station', 'gun' (только контактная сварка), 'both'."""
    rows = [r for r in rows or () if _bare(r['station']) == _bare(place)] or rows
    if not rows:
        return None
    stations = sorted({r['station'] for r in rows if r['station']})
    guns = {r['g']: {'g': r['g'], 'type': r['type'], 'known': r['gun_id'] is not None} for r in rows if r['g'] is not None}
    sheets = [r['t'] for r in rows if r['t']]
    kinds = sorted({r['kind'] for r in rows if r['kind']})
    lost = [name for name, bad, issue in (('station', not stations, 'wb_no_station'),
                                          ('gun', not guns and any(k in SPOT_WELDING_TYPES for k in kinds), 'wb_spot_no_gun'))
            if bad and (issue, spot_key(no)) not in accepted]
    return {'station': stations[0] if len(stations) == 1 else None, 'stations': stations, 'guns': [guns[g] for g in sorted(guns)],
            'kind': ' / '.join(kinds), 't': sheets[0] if sheets and all(t == sheets[0] for t in sheets) else None,
            'b': any(str(r['important'] or '').strip().upper() in ('B', 'В') for r in rows),       # буква бывает и русской
            'gap': 'both' if len(lost) == 2 else lost[0] if lost else ''}


def wb_points(db, code, model):
    """Данные Weld Balance по местам карты, в порядке points.json; None — такой точки в WB нет."""
    rows, accepted = _wb_rows(db, code), _accepted(db, code)
    return [_wb_point(rows.get(no), no, place, accepted) for no, place in zip(model['nos'], model['stations'], strict=True)]


@bp.route('/defects/3d/wb.json')
def wb_json():
    code, model = _model_arg()
    resp = _json(points=wb_points(get_db(), code, model))
    if 'gzip' in request.headers.get('Accept-Encoding', ''):           # две тысячи точек: 660 КБ → 8 КБ, важно телефонам
        resp.set_data(gzip.compress(resp.get_data(), 5))
        resp.headers['Content-Encoding'] = 'gzip'
    resp.headers['Vary'] = 'Accept-Encoding'
    return resp


_KIND = re.compile(r'Вид: ([^\s.]+)\.')             # так df.register_occurrence помечает повтор другого вида


def shift_data(db, day):
    """Для итога смены: дефекты за день строками."""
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
    return lines


@bp.route('/defects/3d/point.json')
def point_json():
    """Данные одной точки для карточки: что о ней в WB, какие дефекты записаны, а для WeldTeam — параметры сварки."""
    code, i = request.args.get('m', ''), request.args.get('p', type=int)
    model = models().get(code)
    if not model or i is None or not 0 <= i < len(model['nos']):
        abort(404)
    no, db = model['nos'][i], get_db()
    ids = _model_ids(db, code)
    marks = ','.join('?' * len(ids))
    show = _params()
    weld = [dict(r) for r in db.execute(_WELD_SQL.format(marks), (no, *ids)).fetchall()] if ids and show else []
    now, closed = [], 0
    rows = db.execute(f"SELECT * FROM ({_SQL}) WHERE LTRIM(TRIM(spot), '0') = ? ORDER BY day DESC, id DESC", (no.lstrip('0'),)).fetchall()
    for r in rows:
        if code_key(r['model_code']) != code_key(code) or i not in find_points(model, r['spot'], r['station']):
            continue
        if r['status'] in CURRENT:
            now.append({**dict(r), 'spot': no, 'model': code, 'pts': find_points(model, no, r['station'])})
        else:
            closed += 1
    return _json(defects=now, closed=closed, wb=_wb_point(_wb_rows(db, code, no).get(no), no, model['stations'][i], _accepted(db, code)), **({'weld': weld} if show else {}))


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
