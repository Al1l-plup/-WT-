"""Доска дефектов: регистрация, цепочка согласования 4M (этапы/ОТО/серийность), фото."""
import hashlib
import json
import os
import threading
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta

from flask import Blueprint, current_app, g, jsonify, request, send_file, session

from app import defect_flow as df
from app import nameplates, stage_photos
from app.constants import NOT_DEFECT_CODES, dept_label
from app.db import get_db
from app.defect_handover import arrival, group_brief, own_words
from app.errors import api_error
from app.gun_view import shows_gun as _shows_gun
from app.gun_view import shows_params as _shows_params
from app.normalize import spot_key
from app.snapshots import SNAP_CORRECTION, SNAP_REGISTRATION, snap_note, snapshot_defect
from app.wb_source import point_gun, point_station

bp = Blueprint('defects', __name__)

_IMG_EXT = {'.jpg', '.jpeg', '.png', '.webp', '.gif'}


def _current_worker_id():
    """Кто регистрирует дефект — текущий вошедший пользователь (worker.UniqueID из сессии)."""
    return session.get('uid')


def _ctx():
    """(uid, dept, is_admin, privileged). privileged = админ или WeldTeam (аварийный клапан: любой
    этап). Без «Взять в работу» действует только is_admin."""
    dept = session.get('dept')
    is_admin = bool(session.get('is_admin'))
    return session.get('uid'), dept, is_admin, (is_admin or dept == 'WeldTeam')


def _denied():
    return jsonify({'status': 'error', 'message': 'Нет прав: дефект сейчас не на вашем этапе'}), 403


def _photo_dir():
    return stage_photos.folder(current_app.config['DB_PATH'])


def _open_stage_of(db, defect_id, dept=None):
    """UniqueID открытого этапа дефекта (left_at IS NULL); dept — только этап этого отдела."""
    r = db.execute("""SELECT UniqueID FROM defect_stage
                      WHERE defect_id=? AND left_at IS NULL AND (? IS NULL OR dept=?)
                      ORDER BY UniqueID DESC LIMIT 1""", (defect_id, dept, dept)).fetchone()
    return r[0] if r else None


def _can_upload_photo(dept, priv, current_stage_dept):
    """Добавить фото из карточки: отдел текущего этапа, УЗК (снимает дефект в любой момент)
    и WeldTeam/админ (аварийный клапан)."""
    return bool(priv or dept == df.OTK or (dept and dept == current_stage_dept))


def _photo_target(db, defect_id, dept, priv):
    """Куда ложится фото, добавленное из карточки, — на шаг ЗАГРУЗИВШЕГО, а не на этап, где
    сейчас дефект. Возвращает (stage_id, stage_dept, occurrence_id):
    1) у дефекта открыт этап отдела загрузившего → этот этап (УЗК на согласовании закрытия,
       Производство на своём этапе и т.д.);
    2) УЗК, когда дефект не на этапе УЗК, → к последнему выявлению: регистрация — шаг УЗК;
    3) WeldTeam/админ (аварийный клапан действует за текущий этап) → текущий открытый этап;
    4) иначе — последний этап отдела загрузившего; нет такого — фото без этапа.
    Регистрация кладёт фото к своему выявлению сама (см. _save_photos)."""
    own = _open_stage_of(db, defect_id, dept)
    if own:
        return own, dept, None
    if dept == df.OTK:
        occ = db.execute('SELECT MAX(UniqueID) FROM defect_occurrence WHERE defect_id=?', (defect_id,)).fetchone()[0]
        if occ:
            return None, df.OTK, occ
    if priv:
        cur = db.execute("""SELECT UniqueID, dept FROM defect_stage WHERE defect_id=? AND left_at IS NULL
                            ORDER BY UniqueID DESC LIMIT 1""", (defect_id,)).fetchone()
        if cur:
            return cur['UniqueID'], cur['dept'], None
    last = db.execute('SELECT MAX(UniqueID) FROM defect_stage WHERE defect_id=? AND dept=?',
                      (defect_id, dept)).fetchone()[0]
    return last, dept, None


def _del_photo_file(fname):
    """Удалить файл фото с диска (безопасно: только по basename в папке фото)."""
    try:
        p = os.path.join(_photo_dir(), os.path.basename(fname or ''))
        if fname and os.path.isfile(p):
            os.remove(p)
    except OSError:
        pass


# Фото дефекта со всем, что нужно правилу удаления (_can_delete_photo) и карточке: открыт ли
# этап фото; открыт ли этап, на котором дефект был в момент снимка (для фото выявления); кто
# снял. Одна выборка для карточки и для DELETE — правило не расходится.
_PHOTO_SQL = """
    SELECT dp.UniqueID, dp.path, dp.uploaded_by, dp.stage_id, dp.stage_dept, dp.occurrence_id, dp.ts,
           dp.taken_at_stage_id, s.left_at AS stage_left_at, ts_.left_at AS taken_stage_left_at,
           d.current_stage_dept,
           TRIM(w.surname || ' ' || substr(w.name, 1, 1) || '.') AS by_name
    FROM defect_photo dp
    JOIN defects d ON d.UniqueID = dp.defect_id
    LEFT JOIN defect_stage s ON s.UniqueID = dp.stage_id
    LEFT JOIN defect_stage ts_ ON ts_.UniqueID = dp.taken_at_stage_id
    LEFT JOIN worker w ON w.UniqueID = dp.uploaded_by"""


def _can_delete_photo(p, uid, is_admin):
    """Удалить фото: реальный админ — любое; остальные — ТОЛЬКО то, что загрузили САМИ
    (dp.uploaded_by == uid), и только пока его шаг не пройден (после передачи дальше —
    заморожено): фото этапа — пока этап открыт; фото выявления (регистрация УЗК) — пока
    открыт этап, на котором дефект был в момент снимка (taken_at_stage_id)."""
    if is_admin:
        return True
    if p['uploaded_by'] is None or p['uploaded_by'] != uid:
        return False
    if p['stage_id'] is not None:
        return p['stage_left_at'] is None                  # этап фото ещё не закрыт (не передан дальше)
    if p['occurrence_id'] is not None:                     # фото выявления: дефект ещё не ушёл дальше
        return p['taken_at_stage_id'] is None or p['taken_stage_left_at'] is None
    return p['stage_dept'] == p['current_stage_dept']      # старое фото без привязки — грубый прокси «активно»


def _denied_edit():
    return jsonify({'status': 'error',
                    'message': 'Править можно только свои записи/фото и только пока дефект на вашем этапе'}), 403


def _valid_photo(f):
    return bool(f and f.filename and os.path.splitext(f.filename)[1].lower() in _IMG_EXT)


def _reg_input():
    """Поля регистрации + список валидных фото. Поддержка multipart (форма ОТК с фото)
    и JSON (программно/тесты)."""
    if (request.content_type or '').startswith('multipart/'):
        return request.form, [f for f in request.files.getlist('photo') if _valid_photo(f)]
    return (request.get_json(silent=True) or {}), []


def _save_photos(db, defect_id, photos, uid, target, saved=None):
    """Сохранить фото на шаг загрузившего. target = (stage_id, stage_dept, occurrence_id):
    из _photo_target (фото из карточки) или (None, ОТК, выявление) — фото регистрации.
    saved — список, куда дописать имена файлов: сорвётся запись в базу — вызывающий их уберёт."""
    sid, sdept, occ = target
    taken_at = _open_stage_of(db, defect_id)   # где был дефект в момент снимка (для фото выявления — до какого шага удалять)
    for f in photos:
        ext = os.path.splitext(f.filename)[1].lower()
        fname = f'{defect_id}_{uuid.uuid4().hex}{ext}'
        if saved is not None:
            saved.append(fname)
        f.stream.seek(0)   # одно фото на несколько точек — у каждого дефекта свой файл (удаление не задевает соседей)
        f.save(os.path.join(_photo_dir(), fname))
        db.execute("""INSERT INTO defect_photo
                        (defect_id, path, uploaded_by, stage_dept, stage_id, occurrence_id, taken_at_stage_id, ts)
                      VALUES (?,?,?,?,?,?,?,?)""", (defect_id, fname, uid, sdept, sid, occ, taken_at, df._now()))


def _registration_target(res):
    """Фото, снятое при регистрации, — к ЭТОМУ выявлению (шаг УЗК), а не к этапу отдела,
    куда дефект ушёл после регистрации (Производство / отдел, закрывший дефект при повторе)."""
    return None, df.OTK, res['occurrence_id']


def _photo_required_error(db, photos):
    """Response-кортеж, если фото при регистрации обязательно, но его нет; иначе None.
    Флаг require_defect_photo — из defect_config (правится в Редакторе); дефолт — из config."""
    default = current_app.config.get('REQUIRE_DEFECT_PHOTO', False)
    if df.config_flag(db, 'require_defect_photo', default) and not photos:
        return jsonify({'status': 'error', 'message': 'Приложите фото дефекта — при фиксации это обязательно'}), 400
    return None


def _resolve_spot_gun(db, model_id, spot_number, on_date=None):
    """Точка и пистолет для регистрации/исправления по (модель, № точки).

    Пистолет — wb_source.point_gun: из WB, если он там один; в WB не определён —
    действующая связка точка↔пистолет; несколько в WB → None (Сверка). Номер точки
    сравнивается нормализованно ('0020' = '20'). on_date — дата дефекта при исправлении:
    пистолет на ту дату по истории связок. Вернёт {'spot_id', 'gun_id'} или None
    (карточки точки нет — ручной ввод)."""
    spot = db.execute('SELECT UniqueID FROM spot WHERE model_id=? AND spot_number=? ORDER BY UniqueID LIMIT 1',
                      (model_id, spot_number)).fetchone()
    if not spot:
        return None
    code = db.execute('SELECT model_code FROM model WHERE UniqueID=?', (model_id,)).fetchone()
    return {'spot_id': spot[0], 'gun_id': point_gun(db, code[0] if code else None, spot_number, spot[0], on_date)}


def _repeat_message(db, res, code, spot_number):
    """Сообщение ОТК о серийном повторе: что стало с прежним дефектом этой точки."""
    did = res['defect_id']
    own = db.execute('SELECT problem_code FROM defects WHERE UniqueID=?', (did,)).fetchone()[0]
    head = f'⚠ ПОВТОР (серийный)! {code} на точке №{spot_number} → дефект #{did} ({own})'
    if res['repeat'] == 'merged':
        return f'{head} ещё на рассмотрении у отдела «{dept_label(res["stage"])}» — повтор добавлен к нему.'
    return f'{head} переоткрыт и вернулся отделу «{dept_label(res["stage"])}» на перерассмотрение.'


def _gun_label(db, gun_id):
    """'G.123' — номер пистолета для людей; нет пистолета — None."""
    if gun_id is None:
        return None
    r = db.execute('SELECT g_num FROM gun WHERE UniqueID=?', (gun_id,)).fetchone()
    return f'G.{r[0]}' if r else None


@bp.route('/api/defects/spot_check')
def spot_check():
    """Подсказка формы фиксации по одной точке (модель + №): есть ли она в базе, каким ганом
    варится (УЗК ган не показываем) и на какой станции — по Weld Balance."""
    spot_number = (request.args.get('spot') or '').strip()
    try:
        model_id = int(request.args.get('model_id') or '')
    except ValueError:
        return jsonify({'status': 'error', 'message': 'Выберите модель авто'}), 400
    if not spot_number:
        return jsonify({'status': 'error', 'message': 'Укажите номер точки'}), 400
    db = get_db()
    row = _resolve_spot_gun(db, model_id, spot_number)
    station = None
    if row:
        code = db.execute('SELECT model_code FROM model WHERE UniqueID=?', (model_id,)).fetchone()
        sid = point_station(db, code[0] if code else None, spot_number)[0]
        r = db.execute('SELECT station_name FROM station WHERE UniqueID=?', (sid,)).fetchone() if sid else None
        station = r[0] if r else None
    gun_id = row['gun_id'] if row else None
    gun = {'gun_id': gun_id, 'gun': _gun_label(db, gun_id)} if _shows_gun() else {}
    return jsonify({'status': 'success', 'found': bool(row), 'station': station, **gun})


_MAX_POINTS = 30   # точек за одну фиксацию — с запасом на «вся деталь в дефектах»


def _reg_points(data):
    """Точки фиксации → ([{'spot_number', 'problem_code'}, …], ошибка | None).

    Форма шлёт points — JSON-список «точка + код»: контролёр видит много дефектов на одной
    детали и вписывает каждую точку в своё поле. Без points — одна точка (spot_number +
    problem_code), как раньше. Каждая точка дальше — обычный отдельный дефект."""
    raw = data.get('points')
    if raw in (None, ''):
        raw = [{'spot_number': data.get('spot_number', ''), 'problem_code': data.get('problem_code', '')}]
    elif isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    if not isinstance(raw, list) or not raw or not all(isinstance(p, dict) for p in raw):
        return None, 'Не удалось прочитать список точек — обновите страницу и повторите'
    if len(raw) > _MAX_POINTS:
        return None, f'За одну фиксацию — не больше {_MAX_POINTS} точек'
    return [{'spot_number': str(p.get('spot_number') or '').strip(),
             'problem_code': str(p.get('problem_code') or '').strip().upper()} for p in raw], None


def _code_error(*codes):
    """Среди кодов есть отметка, а не дефект (NA — у УЗК нет доступа к точке) → ответ с отказом или None."""
    bad = next((c for c in codes if c in NOT_DEFECT_CODES), None)
    if bad:
        return jsonify({'status': 'error', 'message': f'{bad} — не дефект: это отметка, что к точке нет доступа. '
                                                      'Выберите код дефекта'}), 400
    return None


def _gun_groups(rows):
    """Номера точек (индексы rows), разложенные по ганам: в группе — точки одного гана. Точки без
    гана (нет в базе, в WB не определён) идут с первой группой — их уточнят при рассмотрении."""
    groups = {}
    for i, r in enumerate(rows):
        if r and r['gun_id'] is not None:
            groups.setdefault(r['gun_id'], []).append(i)
    loose = [i for i, r in enumerate(rows) if not r or r['gun_id'] is None]
    out = list(groups.values()) or [[]]
    out[0].extend(loose)
    return out


# Повтор той же отправки (ответ потерялся, кнопку нажали ещё раз) не должен записать дефекты второй
# раз: форма шлёт req — номер отправки, сервер помнит ответы принятых отправок в таблице uzk_sent. Номер
# пишется вместе с дефектами, одной транзакцией: телефон без связи может повторить отправку и через день.
_ONCE_LOCK, _KEEP_DAYS = threading.Lock(), 45


def _sent_before(db, uid, req):
    row = db.execute('SELECT sent, answer FROM uzk_sent WHERE worker_id=? AND req=?', (uid, req)).fetchone()
    return (row[0], json.loads(row[1])) if row else None


def _remember(db, out):
    """Запомнить ответ на текущую отправку — до commit её дефектов."""
    if getattr(g, 'sent', None):
        db.execute('DELETE FROM uzk_sent WHERE at < ?', ((datetime.now() - timedelta(days=_KEEP_DAYS)).isoformat(),))
        db.execute('INSERT INTO uzk_sent (worker_id, req, sent, answer, at) VALUES (?,?,?,?,?)',
                   (*g.sent, json.dumps(out, ensure_ascii=False), datetime.now().isoformat()))
    return out


def _found_day(data):
    """День находки: запись, сделанная без связи, приходит позже и сама говорит, когда её сделали."""
    day = str(data.get('day') or '').strip()
    if not day:
        return None
    try:
        when = date.fromisoformat(day)
    except ValueError:
        when = None
    if when is None or not timedelta(0) <= date.today() - when <= timedelta(days=30):
        raise ValueError('Дата записи неверная')
    return when.isoformat()


def _once(uid, data, photos, record):
    """Записать один раз на номер отправки. record() → dict успешного ответа или (ответ, код)
    ошибки. Ошибку не запоминаем: её повтор — новая попытка."""
    req = str(data.get('req') or '').strip()[:64]
    if not req:
        out = record()
        return jsonify(out) if isinstance(out, dict) else out
    sent = hashlib.sha256(json.dumps([sorted((k, str(data.get(k))) for k in data if k not in ('req', 'day')),
                                      [f.filename for f in photos]], ensure_ascii=False).encode()).hexdigest()
    with _ONCE_LOCK:                        # второе нажатие ждёт, пока запишется первое
        was = _sent_before(get_db(), uid, req)
        if was and was[0] == sent:
            return jsonify(was[1])
        if was:                             # после потерянного ответа форму поправили
            nums = [d['spot_number'] for d in was[1].get('defects', []) if d['spot_number']]
            what = f' (точки {", ".join("№" + n for n in nums)})' if nums else ''
            return jsonify({'status': 'error', 'already': nums,
                            'message': f'Прошлое нажатие уже записано{what}. Проверьте форму '
                                       'и зафиксируйте остальное.'}), 409
        g.sent = (uid, req, sent)
        out = record()
        return jsonify(out) if isinstance(out, dict) else out


def _register_point(db, model_id, point, row, uid, comment, when=None):
    """Зафиксировать одну точку как отдельный дефект → (результат register_occurrence, сообщение)."""
    code, num = point['problem_code'], point['spot_number']
    if row:
        res = df.register_occurrence(db, problem_code=code, spot_id=row['spot_id'],
                                     gun_id=row['gun_id'], registered_by=uid, comment=comment, when=when)
        msg = f'Дефект {code} на точке №{num} зафиксирован → отдел «{dept_label(res["stage"])}»'
    else:
        res = df.register_occurrence(db, problem_code=code, registered_by=uid, comment=comment, when=when,
                                     manual_spot_number=num, manual_model_id=model_id)
        msg = (f'Дефект {code} зарегистрирован → отдел «{dept_label(res["stage"])}». '
               f'⚠ Точка №{num} не найдена в БД — уточните при рассмотрении.')
    if res['serial']:
        msg = _repeat_message(db, res, code, num)
    return res, msg


@bp.route('/api/defects/register', methods=['POST'])
def register_defect():
    """Фиксация УЗК: одна точка или несколько сразу (points). Каждая точка — отдельный
    обычный дефект со своим кодом; фото и комментарий — общие, у каждого дефекта своя копия
    фото. Всё или ничего: повтор точки в списке или сбой — не записывается
    ни одна. Точки разных ганов делим на группы сами (_gun_groups): одна запись — один ган."""
    uid, dept, _is_admin, priv = _ctx()
    if not (dept == 'ОТК' or priv):
        return jsonify({'status': 'error', 'message': 'Регистрировать дефекты может УЗК'}), 403
    data, photos = _reg_input()
    comment = df.clean_comment(data.get('comment'))   # необязательно; хранится у каждого выявления
    points, perr = _reg_points(data)
    if perr:
        return jsonify({'status': 'error', 'message': perr}), 400
    if not data.get('model_id') or any(not p['spot_number'] or not p['problem_code'] for p in points):
        return jsonify({'status': 'error', 'message': 'Укажите модель авто, номер точки и код дефекта'}), 400
    err = _code_error(*(p['problem_code'] for p in points))
    if err:
        return err
    try:
        model_id = int(data.get('model_id'))
    except (TypeError, ValueError):
        return jsonify({'status': 'error', 'message': 'Выберите модель авто из списка'}), 400
    seen, dups = set(), []
    for p in points:
        k = spot_key(p['spot_number'])
        if k in seen:
            dups.append(p['spot_number'])
        seen.add(k)
    if dups:
        return jsonify({'status': 'error', 'bad': dups,
                        'message': f'Точка №{dups[0]} вписана дважды — уберите повтор'}), 400

    db = get_db()
    err = _photo_required_error(db, photos)
    if err:
        return err
    try:
        when = _found_day(data)
    except ValueError as e:
        return jsonify({'status': 'error', 'message': str(e)}), 400
    return _once(uid, data, photos, lambda: _record_points(db, model_id, points, photos, uid, comment, when))


def _record_points(db, model_id, points, photos, uid, comment, when=None):
    """Записать точки как отдельные дефекты, группами по ганам, одной транзакцией → ответ (dict)
    или (ответ, код) ошибки. Сбой в любой группе — не остаётся ни записей, ни файлов фото."""
    done, saved = [None] * len(points), []
    try:
        rows = [_resolve_spot_gun(db, model_id, p['spot_number']) for p in points]
        for group in _gun_groups(rows):
            for i in group:
                res, msg = _register_point(db, model_id, points[i], rows[i], uid, comment, when)
                _save_photos(db, res['defect_id'], photos, uid, _registration_target(res), saved)
                done[i] = (points[i], rows[i], res, msg)
        first = done[0][2]
        out = {'status': 'success', 'serial': any(r['serial'] for _p, _row, r, _m in done),
               'stage': first['stage'], 'defect_id': first['defect_id'],
               'found_in_db': all(bool(row) for _p, row, _r, _m in done),
               'defects': [{'spot_number': p['spot_number'], 'defect_id': r['defect_id'], 'serial': r['serial'],
                            'found_in_db': bool(row)} for p, row, r, _m in done]}
        if len(done) == 1:
            out['message'] = done[0][3]
        else:
            out['message'] = '\n'.join([f'Зафиксировано дефектов: {len(done)}'] + [m for *_x, m in done])
        _remember(db, out)
        db.commit()
    except Exception as e:
        db.rollback()
        for fname in saved:
            _del_photo_file(fname)
        return api_error(e)
    return out


@bp.route('/api/defects/add', methods=['POST'])
def add_defect():
    if not _ctx()[3]:
        return jsonify({'status': 'error', 'message': 'Устаревшее действие доступно только WeldTeam'}), 403
    data = request.json or {}
    db = get_db()
    try:
        cur = db.cursor()
        cur.execute("""
            INSERT INTO defects (problem_code, description, root_cause, solution, df_date,
                                 worker_register_id, worker_solve_id, spot_id, gun_id, status)
            VALUES (?, '', '', 'В процессе устранения', DATE('now'), ?, NULL, ?, ?, 'registered')
        """, (data['problem_code'], _current_worker_id(), int(data['spot_id']), int(data['gun_id'])))
        snapshot_defect(db, cur.lastrowid, SNAP_REGISTRATION)
        db.commit()
        return jsonify({'status': 'success', 'message': 'Карточка дефекта сохранена!'})
    except Exception as e:
        db.rollback()
        return api_error(e)


def _occurrences_by_defect(db, ids):
    """{defect_id: [{date, by, name}, …]} — выявления дефектов по порядку записи.
    ids передаются одним JSON-параметром (json_each) — без лимита числа параметров SQLite."""
    out = defaultdict(list)
    if not ids:
        return out
    for o in db.execute("""
            SELECT o.defect_id, o.occ_date, o.registered_by,
                   TRIM(COALESCE(w.surname,'') || ' ' || COALESCE(w.name,'')) AS name
            FROM defect_occurrence o LEFT JOIN worker w ON w.UniqueID = o.registered_by
            WHERE o.defect_id IN (SELECT value FROM json_each(?))
            ORDER BY o.UniqueID""", (json.dumps(ids),)):
        out[o['defect_id']].append({'date': o['occ_date'], 'by': o['registered_by'], 'name': o['name']})
    return out


def _model_label(code, name, mtype):
    """Модель дефекта для доски — как её называет цех: код (A13T, CS55, A01), а у модели с
    несколькими исполнениями — и исполнение (A01 2WD / A01 4WD, P01G ToD). Без кода —
    название. Модели нет (дефект по пистолету без точки) — пусто."""
    base = (code or '').strip() or (name or '').strip()
    if base in ('', '—'):
        return ''
    t = (mtype or '').strip()
    return f'{base} {t}' if t and t.lower() != 'single' else base


def _model_full(code, name, mtype):
    """Модель полностью — для карточки: «Tiggo2 (A13T)», «Jolion 2WD (A01)»."""
    n = (name or '').strip()
    if n in ('', '—'):
        return _model_label(code, None, mtype)
    t = (mtype or '').strip()
    full = f'{n} {t}' if t and t.lower() != 'single' else n
    c = (code or '').strip()
    return f'{full} ({c})' if c and c != n else full


def _my_acts(db, uid):
    """{defect_id: [{date, at, what, dept}, …]} — что сотрудник сделал с дефектами (вкладка
    «Отработанные мной»): действия на этапах (what = исход этапа из df.ACTION_OUTCOMES, at —
    время) и регистрации (what='registered': каждое выявление; у старых дефектов без записей
    выявлений — сама карточка). По времени."""
    out = defaultdict(list)
    marks = ','.join('?' * len(df.ACTION_OUTCOMES))
    for r in db.execute(f"""SELECT defect_id, outcome, dept, left_at FROM defect_stage
                            WHERE actor_id=? AND left_at IS NOT NULL AND outcome IN ({marks})""",
                        (uid, *df.ACTION_OUTCOMES)):
        out[r['defect_id']].append({'date': r['left_at'][:10], 'at': r['left_at'], 'what': r['outcome'], 'dept': r['dept']})
    for r in db.execute("""SELECT defect_id, occ_date AS day FROM defect_occurrence WHERE registered_by=?
                           UNION ALL
                           SELECT d.UniqueID, d.df_date FROM defects d
                           WHERE d.worker_register_id=? AND d.df_date IS NOT NULL
                             AND NOT EXISTS (SELECT 1 FROM defect_occurrence o WHERE o.defect_id=d.UniqueID)""",
                        (uid, uid)):
        out[r['defect_id']].append({'date': r['day'], 'at': r['day'], 'what': 'registered', 'dept': df.OTK})
    for lst in out.values():
        lst.sort(key=lambda a: a['at'] or '')
    return out


def _handled_uid(db, myuid):
    """Чьи действия во вкладке «Отработанные мной»: свои; админ по запросу (?handled_by=<id>) —
    любого сотрудника. (uid, None) или (None, (сообщение, код))."""
    raw = (request.args.get('handled_by') or '').strip()
    if not raw:
        return myuid, None
    if not session.get('is_admin'):
        return None, ('Чужие действия может смотреть только админ', 403)
    if not raw.isdigit() or not db.execute('SELECT 1 FROM worker WHERE UniqueID=?', (int(raw),)).fetchone():
        return None, ('Нет такого сотрудника', 400)
    return int(raw), None


def _handled_people(db):
    """Сотрудники для выбора «Чьи действия» (админ): действующие — по отделам, затем неактивные."""
    return [dict(r) for r in db.execute("""
        SELECT UniqueID, TRIM(COALESCE(surname,'') || ' ' || COALESCE(name,'')) AS name,
               COALESCE(department,'') AS dept, COALESCE(is_active,1) AS is_active
        FROM worker ORDER BY COALESCE(is_active,1) DESC, department, surname, name""")]


def _period(df_from, df_to, today):
    """Период вкладок-отчётов («Контролёр», «Отработанные мной»): как на странице — без дат
    сегодня, одна граница — открытый с другой стороны."""
    if not df_from and not df_to:
        return today, today
    return df_from or '0000-00-00', df_to or '9999-12-31'


@bp.route('/api/defects/all')
def defects_all():
    db = get_db()
    acts_uid, err = _handled_uid(db, session.get('uid'))
    if err:
        return jsonify({'status': 'error', 'message': err[0]}), err[1]
    base = """
        SELECT d.UniqueID, d.df_date, d.problem_code,
               COALESCE(d.status,'registered')             as status,
               COALESCE(d.root_cause,'')                   as root_cause,
               COALESCE(d.solution,'')                     as solution,
               COALESCE(d.snap_spot_number, s.spot_number, d.manual_spot_number, '—') as spot_number,
               COALESCE(d.snap_brand, b.brand, enrich_b.brand, '—')     as brand,
               COALESCE(d.snap_model_name, m.model_name, enrich_m.model_name, '—') as model_name,
               COALESCE(d.snap_model_type, m.type, enrich_m.type, '')   as model_type,
               COALESCE(snap_m.model_code, m.model_code, enrich_m.model_code, '') as model_code,
               COALESCE(d.snap_g_num, g.g_num, 0)          as g_num,
               d.gun_id,                                   -- кейс по гану: карточки одного гана
               COALESCE(d.snap_gun_type, g.gun_type,'—')   as gun_model,
               COALESCE(d.snap_station_name, '—')          as station_name,
               COALESCE(w_asgn.surname,'')                 as asgn_surname,
               COALESCE(w_solv.surname,'')                 as solv_surname,
               d.manual_spot_number,
               d.manual_model_id,
               COALESCE(enrich_m.model_name, '')           as manual_model_name,
               CASE WHEN d.spot_id IS NULL AND d.manual_spot_number IS NOT NULL THEN 1 ELSE 0 END as needs_enrichment,
               d.current_stage_dept,
               d.delegated_from_dept,
               d.snap_brand_id,
               d.worker_register_id,
               d.assigned_worker_id,
               TRIM(COALESCE(w_asgn.surname,'') || ' ' || COALESCE(w_asgn.name,'')) as assignee_name,
               TRIM(COALESCE(w_reg.surname,'') || ' ' || COALESCE(w_reg.name,'')) as register_name,
               COALESCE(d.is_serial,0)                     as is_serial,
               COALESCE(d.return_count,0)                  as return_count,
               CASE WHEN EXISTS(SELECT 1 FROM weld_point wp WHERE wp.spot_id=d.spot_id AND wp.important='B')
                    THEN 1 ELSE 0 END                      as is_b_point,
               (SELECT COUNT(*) FROM defect_photo dp WHERE dp.defect_id=d.UniqueID) as photo_count,
               -- чем закончился прошлый этап: метка в списке «из ОТО» / «отказ УЗК» / «возврат»
               (SELECT st.outcome FROM defect_stage st WHERE st.defect_id=d.UniqueID AND st.left_at IS NOT NULL
                 ORDER BY st.UniqueID DESC LIMIT 1) as came,
               -- последнее выявление (повтор серии — сегодняшней датой); df_date — первое, не меняется
               COALESCE((SELECT MAX(o.occ_date) FROM defect_occurrence o WHERE o.defect_id=d.UniqueID),
                        d.df_date)                         as last_date
        FROM defects d
        LEFT JOIN spot   s       ON d.spot_id             = s.UniqueID
        LEFT JOIN model  m       ON s.model_id             = m.UniqueID
        LEFT JOIN brand  b       ON m.brand_id             = b.UniqueID
        LEFT JOIN model  enrich_m ON d.manual_model_id    = enrich_m.UniqueID
        LEFT JOIN brand  enrich_b ON enrich_m.brand_id    = enrich_b.UniqueID
        -- код модели — по модели из снимка дефекта (какой была машина в день дефекта)
        LEFT JOIN model  snap_m  ON d.snap_model_id       = snap_m.UniqueID
        LEFT JOIN gun    g       ON d.gun_id               = g.UniqueID
        -- станция и участок — ТОЛЬКО из снимка дефекта (как было в день дефекта): сегодняшний
        -- WB историю не переписывает. Не зафиксирована → «—» (карточка подскажет WB сейчас).
        LEFT JOIN worker w_asgn  ON d.assigned_worker_id  = w_asgn.UniqueID
        LEFT JOIN worker w_solv  ON d.worker_solve_id     = w_solv.UniqueID
        LEFT JOIN worker w_reg   ON d.worker_register_id  = w_reg.UniqueID
    """
    # GROUP BY d.UniqueID — одна строка на дефект (страховка: джойны не должны размножать
    # дефект ни при каких данных).
    # Приоритет списка: 1) точки B → 2) серийные → 3) остальные; внутри — по последнему выявлению.
    priority = """GROUP BY d.UniqueID
                  ORDER BY CASE WHEN is_b_point THEN 0 WHEN is_serial THEN 1 ELSE 2 END,
                           last_date DESC, d.UniqueID DESC"""
    open_in = ','.join('?' * len(df.OPEN_STATUSES))   # единый список «открытых» статусов (df.OPEN_STATUSES)
    open_rows = db.execute(base + f"""
        WHERE COALESCE(d.status,'registered') IN ({open_in})
    """ + priority, df.OPEN_STATUSES).fetchall()
    # COALESCE(...,'registered') (а не ''): статус 'unresolved' от этого не зависит
    # (NULL→'registered'≠'unresolved', как и NULL→''≠'unresolved'), зато выражение
    # совпадает с выражение-индексом ix_defects_status → фильтр идёт поиском, не сканом.
    unresolved_rows = db.execute(base + """
        WHERE COALESCE(d.status,'registered') = 'unresolved'
    """ + priority).fetchall()
    # Закрытые: без фильтра — 50 последних И все, выявленные сегодня (отчёт контролёра за день —
    # на любом этапе, даже если за день закрыли больше 50); с фильтром по датам — весь диапазон
    # с сервера. Дата дефекта = любое его выявление (первое или повтор серии); у старых
    # дефектов без записей выявлений — дата карточки.
    df_from = (request.args.get('date_from') or '').strip()
    df_to = (request.args.get('date_to') or '').strip()
    occ_in = 'EXISTS (SELECT 1 FROM defect_occurrence o WHERE o.defect_id=d.UniqueID AND o.occ_date BETWEEN ? AND ?)'
    no_occ = 'NOT EXISTS (SELECT 1 FROM defect_occurrence o WHERE o.defect_id=d.UniqueID)'
    closed_sql = base + " WHERE COALESCE(d.status,'registered') = 'closed'"
    if df_from and df_to:
        closed_sql += f' AND ({occ_in} OR ({no_occ} AND d.df_date BETWEEN ? AND ?))'
        closed_params = [df_from, df_to, df_from, df_to]
    else:
        today = date.today().isoformat()
        closed_sql += f""" AND (d.UniqueID IN (
                SELECT d2.UniqueID FROM defects d2 WHERE COALESCE(d2.status,'registered') = 'closed'
                ORDER BY COALESCE((SELECT MAX(o2.occ_date) FROM defect_occurrence o2 WHERE o2.defect_id=d2.UniqueID),
                                  d2.df_date) DESC, d2.UniqueID DESC
                LIMIT 50) OR {occ_in})"""
        closed_params = [today, today]
    closed_sql += ' GROUP BY d.UniqueID ORDER BY last_date DESC, d.UniqueID DESC'
    closed_rows = db.execute(closed_sql, closed_params).fetchall()
    mydept = session.get('dept')
    myuid = session.get('uid')
    privileged = bool(session.get('is_admin') or mydept == 'WeldTeam')

    # «Отработанные мной»: что я (админ — выбранный сотрудник) сделал с дефектами. Закрытые,
    # отработанные за период, но не попавшие в список закрытых (там 50 последних и выявленные
    # за период), — досылаем отдельно (handled_extra), чтобы не менять вкладку «Закрытые».
    acts = _my_acts(db, acts_uid) if acts_uid else {}
    h_from, h_to = _period(df_from, df_to, date.today().isoformat())
    shown = {r['UniqueID'] for r in (*open_rows, *unresolved_rows, *closed_rows)}
    extra_ids = [did for did, lst in acts.items()
                 if did not in shown and any(h_from <= (a['date'] or '') <= h_to for a in lst)]
    extra_rows = db.execute(base + """ WHERE d.UniqueID IN (SELECT value FROM json_each(?))
                                       GROUP BY d.UniqueID ORDER BY last_date DESC, d.UniqueID DESC""",
                            (json.dumps(extra_ids),)).fetchall() if extra_ids else []

    occ = _occurrences_by_defect(db, [r['UniqueID'] for r in (*open_rows, *unresolved_rows, *closed_rows, *extra_rows)])
    workers = db.execute('SELECT UniqueID, surname, name FROM worker WHERE is_active=1').fetchall()

    # Зоны ответственности (бренд+участок) текущего сотрудника — для «Моих входящих».
    # worker_areas → {(brand_id, участок)}; сопоставляем с дефектом по ИМЕНИ бренда
    # (snap_brand_id у незакрытых часто NULL, а текстовый бренд в выборке разрешён всегда).
    my_zones = df.worker_areas(db, myuid) if myuid else set()
    brand_name = {r[0]: r[1] for r in db.execute('SELECT UniqueID, brand FROM brand')}
    my_zone_pairs = {(brand_name.get(bid), seg) for (bid, seg) in my_zones}   # {(имя бренда, зона)}
    has_zones = bool(my_zones)

    shows_gun, shows_params = _shows_gun(), _shows_params()

    def row(r):
        d = dict(r)
        if not shows_gun:                                # УЗК клещи не показываем (can_see_guns)
            del d['g_num']
        if not shows_params:                             # тип клещей видит только WeldTeam (can_see_weld_params)
            del d['gun_model']
        seg = df.defect_area(r['station_name'])
        d['segment'] = seg                               # участок (MB, BS-L, EC…) — для фильтра и зон
        d['model'] = _model_label(r['model_code'], r['model_name'], r['model_type'])   # A13T, CS55, A01 4WD
        at_my_stage = bool(d.get('current_stage_dept') and d['current_stage_dept'] == mydept)
        # «Мои входящие» = мой этап И (мои участки ИЛИ без участка). WeldTeam/админ и без зон — только этап.
        d['mine'] = at_my_stage and (privileged or not has_zones or df.in_zones(
            my_zone_pairs, d.get('brand'), seg, df.station_zone(r['station_name'])))
        # выявления: первое и повторы серии — кто и когда (вкладка «Контролёр», колонки Дата/Контролёр).
        # У старых дефектов без записей выявлений — сама карточка.
        d['occ'] = occ.get(d['UniqueID']) or [{'date': d['df_date'], 'by': d['worker_register_id'],
                                               'name': d['register_name']}]
        # последнее: по дате, а в один день — более позднее по порядку записи (max берёт первое из равных)
        last = max(enumerate(d['occ']), key=lambda t: (t[1]['date'] or '', t[0]))[1]
        d['last_by'], d['last_by_name'] = last['by'], last['name']
        d['acts'] = acts.get(d['UniqueID'], [])          # что с ним сделал я (или выбранный админом) — «Отработанные мной»
        return d

    # полные справочники для фильтров (чтобы участок/бренд были доступны всегда,
    # даже если в текущих дефектах их ещё нет — напр. дефекты по пистолету без станции)
    all_segments = sorted({s for segs in df.segments_by_brand(db).values() for s in segs})
    all_brands = [r[0] for r in db.execute('SELECT brand FROM brand ORDER BY UniqueID')]
    my_zones_list = sorted({f"{brand_name.get(bid, '?')}·{seg}" for (bid, seg) in my_zones})
    extra = {'handled_people': _handled_people(db)} if session.get('is_admin') else {}
    return jsonify({'open': [row(r) for r in open_rows],
                    'unresolved': [row(r) for r in unresolved_rows],
                    'closed': [row(r) for r in closed_rows],
                    'handled_extra': [row(r) for r in extra_rows],
                    'handled_by': acts_uid,                  # чьи действия в acts
                    **extra,
                    'my_dept': mydept,
                    'privileged': privileged,
                    'zoned': has_zones and not privileged,   # «Мои входящие» ограничены зонами
                    'my_zones': my_zones_list,
                    'workers': [dict(w) for w in workers],
                    'all_segments': all_segments, 'all_brands': all_brands})


@bp.route('/api/defects/take', methods=['POST'])
def take_defect():
    if not _ctx()[3]:
        return jsonify({'status': 'error', 'message': 'Устаревшее действие доступно только WeldTeam'}), 403
    data = request.json or {}
    db = get_db()
    try:
        db.execute("""
            UPDATE defects SET status='in_work', assigned_worker_id=?, root_cause=?
            WHERE UniqueID=? AND COALESCE(status,'registered')='registered'
        """, (int(data['worker_id']), data.get('root_cause',''), int(data['defect_id'])))
        if db.execute('SELECT changes()').fetchone()[0] == 0:
            return jsonify({'status': 'error', 'message': 'Дефект уже взят в работу или не найден'}), 400
        db.commit()
        return jsonify({'status': 'success', 'message': 'Дефект взят в работу!'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/update', methods=['POST'])
def update_defect():
    if not _ctx()[3]:
        return jsonify({'status': 'error', 'message': 'Устаревшее действие доступно только WeldTeam'}), 403
    data = request.json or {}
    db = get_db()
    try:
        db.execute("""
            UPDATE defects SET solution=?, worker_solve_id=?, status='closed'
            WHERE UniqueID=?
        """, (data['solution'], int(data['worker_solve_id']), int(data['defect_id'])))
        db.commit()
        return jsonify({'status': 'success', 'message': 'Дефект закрыт!'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/close', methods=['POST'])
def close_defect():
    if not _ctx()[3]:
        return jsonify({'status': 'error', 'message': 'Устаревшее действие доступно только WeldTeam'}), 403
    data            = request.json or {}
    defect_id       = data.get('defect_id')
    worker_solve_id = data.get('worker_solve_id')
    root_cause      = data.get('root_cause', '')
    solution        = data.get('solution', '')
    model_id        = data.get('model_id')
    gun_num         = data.get('gun_num')

    if not defect_id or not worker_solve_id:
        return jsonify({'status': 'error', 'message': 'Обязательны: defect_id, worker_solve_id'}), 400
    if not solution:
        return jsonify({'status': 'error', 'message': 'Введите контрмеру/решение'}), 400

    db = get_db()
    defect = db.execute(
        'SELECT manual_spot_number, spot_id FROM defects WHERE UniqueID=?',
        (int(defect_id),)
    ).fetchone()
    if not defect:
        return jsonify({'status': 'error', 'message': 'Дефект не найден'}), 404

    needs_enrichment = defect['spot_id'] is None and defect['manual_spot_number']
    try:
        cur = db.cursor()
        if needs_enrichment and model_id and gun_num:
            spot_number = defect['manual_spot_number']
            gun = db.execute('SELECT UniqueID FROM gun WHERE g_num=? ORDER BY UniqueID LIMIT 1',
                             (int(gun_num),)).fetchone()
            if gun:
                gun_id = gun['UniqueID']
            else:
                cur.execute("INSERT INTO gun (g_num, gun_type) VALUES (?, 'Ручной ввод')", (int(gun_num),))
                gun_id = cur.lastrowid
            existing_spot = db.execute(
                'SELECT UniqueID FROM spot WHERE spot_number=? AND model_id=?',
                (spot_number, int(model_id))
            ).fetchone()
            if existing_spot:
                spot_id = existing_spot['UniqueID']
                new_spot = False
            else:
                cur.execute('INSERT INTO spot (spot_number, model_id) VALUES (?, ?)', (spot_number, int(model_id)))
                spot_id = cur.lastrowid
                new_spot = True
            cur.execute("""
                INSERT INTO welding_setup (comments, start_date, is_active, auto_created, spot_id, gun_id, parameter_id)
                VALUES ('', DATE('now'), 1, 1, ?, ?, NULL)
            """, (spot_id, gun_id))
            cur.execute("""
                UPDATE defects
                SET spot_id=?, gun_id=?, status='closed',
                    worker_solve_id=?, root_cause=?, solution=?,
                    auto_created_spot_id=?
                WHERE UniqueID=?
            """, (spot_id, gun_id, int(worker_solve_id), root_cause, solution,
                  spot_id if new_spot else None, int(defect_id)))
            # у дефекта появились точка/пистолет (ввёл человек) — переснять снимок
            snapshot_defect(db, int(defect_id), SNAP_CORRECTION)
        else:
            cur.execute("""
                UPDATE defects SET solution=?, root_cause=?, worker_solve_id=?, status='closed'
                WHERE UniqueID=?
            """, (solution, root_cause, int(worker_solve_id), int(defect_id)))
        db.commit()
        return jsonify({'status': 'success', 'message': 'Дефект закрыт!'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/<int:defect_id>', methods=['DELETE'])
def delete_defect(defect_id):
    if not _ctx()[3]:
        return jsonify({'status': 'error', 'message': 'Устаревшее действие доступно только WeldTeam'}), 403
    db = get_db()
    try:
        defect = db.execute(
            'SELECT auto_created_spot_id FROM defects WHERE UniqueID=?', (defect_id,)
        ).fetchone()
        # почистить связанные фото (файлы + строки) — FK без каскада, иначе остаются orphan
        photo_files = [r[0] for r in db.execute(
            'SELECT path FROM defect_photo WHERE defect_id=?', (defect_id,)).fetchall()]
        plate_files = [r[0] for r in db.execute(
            'SELECT nameplate_path FROM defect_claim WHERE defect_id=? AND nameplate_path IS NOT NULL',
            (defect_id,)).fetchall()]
        db.execute('DELETE FROM defect_photo WHERE defect_id=?', (defect_id,))
        db.execute('DELETE FROM defect_claim WHERE defect_id=?', (defect_id,))
        db.execute('DELETE FROM defect_stage_cause WHERE defect_id=?', (defect_id,))
        db.execute('DELETE FROM defect_stage WHERE defect_id=?', (defect_id,))
        db.execute('DELETE FROM defect_occurrence WHERE defect_id=?', (defect_id,))
        db.execute('DELETE FROM defects WHERE UniqueID=?', (defect_id,))

        if defect and defect['auto_created_spot_id']:
            sid = defect['auto_created_spot_id']
            db.execute(
                "DELETE FROM welding_setup WHERE spot_id=? AND auto_created=1", (sid,)
            )
            still_used = db.execute(
                'SELECT COUNT(*) FROM welding_setup WHERE spot_id=?', (sid,)
            ).fetchone()[0]
            if still_used == 0:
                db.execute('DELETE FROM spot WHERE UniqueID=?', (sid,))

        db.commit()
        for fn in photo_files:
            _del_photo_file(fn)
        for fn in plate_files:
            nameplates.remove(current_app.config['DB_PATH'], fn)
        return jsonify({'status': 'success', 'message': 'Дефект удалён'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/enrich', methods=['POST'])
def enrich_defect():
    if not _ctx()[3]:
        return jsonify({'status': 'error', 'message': 'Устаревшее действие доступно только WeldTeam'}), 403
    data       = request.json or {}
    defect_id  = data.get('defect_id')
    model_id   = data.get('model_id')
    gun_num    = data.get('gun_num')
    worker_id  = data.get('worker_id')
    root_cause = data.get('root_cause', '')

    if not defect_id or not model_id or not gun_num or not worker_id:
        return jsonify({'status': 'error', 'message': 'Обязательны: defect_id, model_id, gun_num, worker_id'}), 400

    db = get_db()
    defect = db.execute(
        'SELECT manual_spot_number, manual_brand_id, spot_id FROM defects WHERE UniqueID=?',
        (int(defect_id),)
    ).fetchone()
    if not defect:
        return jsonify({'status': 'error', 'message': 'Дефект не найден'}), 404
    if defect['spot_id'] is not None:
        return jsonify({'status': 'error', 'message': 'Дефект уже привязан к точке'}), 400

    spot_number = defect['manual_spot_number']

    try:
        cur = db.cursor()

        # Find or create gun
        gun = db.execute('SELECT UniqueID FROM gun WHERE g_num=? ORDER BY UniqueID LIMIT 1',
                         (int(gun_num),)).fetchone()
        if gun:
            gun_id = gun['UniqueID']
        else:
            cur.execute("INSERT INTO gun (g_num, gun_type) VALUES (?, 'Ручной ввод')", (int(gun_num),))
            gun_id = cur.lastrowid

        # Find or create spot
        existing_spot = db.execute(
            'SELECT UniqueID FROM spot WHERE spot_number=? AND model_id=?',
            (spot_number, int(model_id))
        ).fetchone()
        if existing_spot:
            spot_id = existing_spot['UniqueID']
            new_spot = False
        else:
            cur.execute(
                'INSERT INTO spot (spot_number, model_id) VALUES (?, ?)',
                (spot_number, int(model_id))
            )
            spot_id = cur.lastrowid
            new_spot = True

        # Create welding_setup linking spot → gun (no parameter for now)
        cur.execute("""
            INSERT INTO welding_setup (comments, start_date, is_active, auto_created, spot_id, gun_id, parameter_id)
            VALUES ('', DATE('now'), 1, 1, ?, ?, NULL)
        """, (spot_id, gun_id))

        # Update defect
        cur.execute("""
            UPDATE defects
            SET spot_id=?, gun_id=?, status='in_work',
                assigned_worker_id=?, root_cause=?,
                auto_created_spot_id=?
            WHERE UniqueID=?
        """, (spot_id, gun_id, int(worker_id), root_cause,
              spot_id if new_spot else None, int(defect_id)))

        # Перезаписать снимок: у дефекта появились точка/пистолет (ввёл человек)
        snapshot_defect(db, int(defect_id), SNAP_CORRECTION)
        db.commit()
        return jsonify({'status': 'success', 'message': 'Точка создана, дефект взят в работу!'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/register_manual', methods=['POST'])
def register_defect_manual():
    uid, dept, _is_admin, priv = _ctx()
    if not (dept == 'ОТК' or priv):
        return jsonify({'status': 'error', 'message': 'Регистрировать дефекты может УЗК'}), 403
    data, photos = _reg_input()
    try:
        when = _found_day(data)
    except ValueError as e:
        return jsonify({'status': 'error', 'message': str(e)}), 400
    if not _shows_gun() and not data.get('g_num'):   # номер клещей прислала форма прежней версии — примем как раньше
        return _register_manual_no_gun(uid, data, photos, when)
    g_num        = data.get('g_num')
    problem_code = str(data.get('problem_code', '')).strip().upper()
    if not g_num or not problem_code:
        return jsonify({'status': 'error', 'message': 'Укажите номер пистолета и код дефекта'}), 400
    db  = get_db()
    err = _code_error(problem_code) or _photo_required_error(db, photos)
    if err:
        return err

    def record():
        saved = []
        try:
            gun = db.execute('SELECT UniqueID FROM gun WHERE g_num=? ORDER BY UniqueID LIMIT 1',
                             (int(g_num),)).fetchone()
            if gun:
                gun_id = gun['UniqueID']
            else:
                gun_id = db.execute("INSERT INTO gun (g_num, gun_type) VALUES (?, 'Ручной ввод')",
                                    (int(g_num),)).lastrowid
            res = df.register_occurrence(db, problem_code=problem_code, gun_id=gun_id, registered_by=uid, when=when,
                                         comment=df.clean_comment(data.get('comment')))
            _save_photos(db, res['defect_id'], photos, uid, _registration_target(res), saved)
            out = {'status': 'success', 'stage': res['stage'], 'serial': res['serial'], 'defect_id': res['defect_id'],
                    'message': f'Дефект {problem_code} на пистолете №{g_num} зафиксирован → отдел «{dept_label(res["stage"])}»'}
            _remember(db, out)
            db.commit()
        except Exception as e:
            db.rollback()
            for fname in saved:
                _del_photo_file(fname)
            return api_error(e)
        return out
    return _once(uid, data, photos, record)


def _register_manual_no_gun(uid, data, photos, when=None):
    """Ручной ввод УЗК: модель и код, номер клещей не нужен. Номер точки — если его видно (точка есть
    в базе — обычная фиксация по ней); если нет — место на кузове словами в комментарии."""
    code = str(data.get('problem_code') or '').strip().upper()
    num = str(data.get('spot_number') or '').strip()
    comment = df.clean_comment(data.get('comment'))
    try:
        model_id = int(data.get('model_id') or '')
    except (TypeError, ValueError):
        return jsonify({'status': 'error', 'message': 'Выберите модель авто'}), 400
    if not code:
        return jsonify({'status': 'error', 'message': 'Выберите код дефекта'}), 400
    if not num and not comment:
        return jsonify({'status': 'error', 'message': 'Укажите номер точки или опишите место на кузове'}), 400
    db = get_db()
    err = _code_error(code) or _photo_required_error(db, photos)
    if err:
        return err
    if num:
        point = {'spot_number': num, 'problem_code': code}
        return _once(uid, data, photos, lambda: _record_points(db, model_id, [point], photos, uid, comment, when))

    def record():
        saved = []
        try:
            res = df.register_occurrence(db, problem_code=code, registered_by=uid, comment=comment, when=when,
                                         manual_model_id=model_id)
            _save_photos(db, res['defect_id'], photos, uid, _registration_target(res), saved)
            out = {'status': 'success', 'stage': res['stage'], 'serial': res['serial'], 'defect_id': res['defect_id'],
                    'message': f'Дефект {code} без номера точки зафиксирован → отдел «{dept_label(res["stage"])}». '
                               'Место уточнят при рассмотрении.'}
            _remember(db, out)
            db.commit()
        except Exception as e:
            db.rollback()
            for fname in saved:
                _del_photo_file(fname)
            return api_error(e)
        return out
    return _once(uid, data, photos, record)


# ── Цепочка согласования: действия на этапе ──────────────────────────────────
@bp.route('/api/defects/<int:defect_id>/act', methods=['POST'])
def defect_act(defect_id):
    """Единая точка действий: checklist | close | pass | bounce | delegate_oto | oto | reopen.
    Право действия проверяется по текущему этапу (владение) + WeldTeam=аварийный клапан.
    Сами правила — defect_flow.perform_action: их же вызывает Telegram-бот."""
    uid, dept, is_admin, priv = _ctx()
    data = request.json or {}
    action = (data.get('action') or '').strip()
    db = get_db()
    try:
        code, msg = df.perform_action(db, defect_id, uid, dept, is_admin, priv, action, data)
    except Exception as e:
        db.rollback()
        return api_error(e)
    return jsonify({'status': 'success' if code == 200 else 'error', 'message': msg}), code


def _act_with_nameplate(defect_id, action, data):
    """Действие + фото шильдика сварочного пистолета одним запросом (multipart, поле photo).
    Правило одно с /act и ботом — df.perform_action; файл кладём до проверки и убираем, если
    действие не прошло или снимок не понадобился (не записан в defect_claim)."""
    uid, dept, is_admin, priv = _ctx()
    f = request.files.get('photo')
    if f and f.filename and not _valid_photo(f):
        return jsonify({'status': 'error', 'message': 'Только изображения (jpg/png/webp/gif)'}), 400
    db, db_path = get_db(), current_app.config['DB_PATH']
    fname = None
    try:
        if _valid_photo(f):
            fname = nameplates.new_name(defect_id, os.path.splitext(f.filename)[1].lower())
            f.save(os.path.join(nameplates.folder(db_path), fname))
        code, msg = df.perform_action(db, defect_id, uid, dept, is_admin, priv, action, data, nameplate=fname)
    except Exception as e:
        db.rollback()
        nameplates.remove(db_path, fname)
        return api_error(e)
    if code != 200:
        nameplates.remove(db_path, fname)
        return jsonify({'status': 'error', 'message': msg}), code
    if fname and not db.execute('SELECT 1 FROM defect_claim WHERE nameplate_path=?', (fname,)).fetchone():
        nameplates.remove(db_path, fname)                 # снимок не понадобился — файл не оставляем
    try:
        nameplates.purge_expired(db, db_path)          # срок хранения старых шильдиков
    except Exception:  # noqa: BLE001 — уборка не отменяет действие
        db.rollback()
        current_app.logger.warning('Не удалось удалить старые фото шильдиков', exc_info=True)
    return jsonify({'status': 'success', 'message': msg})


@bp.route('/api/defects/<int:defect_id>/plate-act', methods=['POST'])
def defect_plate_act(defect_id):
    """«Передать дальше» / «В ОТО» — с фото шильдика (поля формы: action, note / reason, photo).
    checklist — чек-лист причин, итог которого — передать (causes — JSON-строка ответов, comment)."""
    action = (request.form.get('action') or '').strip()
    if action not in df.PLATE_ACTIONS + ('checklist',):
        return jsonify({'status': 'error', 'message': 'Неизвестное действие'}), 400
    data = {k: request.form.get(k, '') for k in ('note', 'reason', 'comment', 'vin')}
    if action == 'checklist':
        try:
            data['causes'] = json.loads(request.form.get('causes') or '[]')
        except ValueError:
            return jsonify({'status': 'error', 'message': 'Неверный формат ответов чек-листа'}), 400
    return _act_with_nameplate(defect_id, action, data)


@bp.route('/api/defects/<int:defect_id>/claim', methods=['POST'])
def defect_claim(defect_id):
    """«Взять в работу» с фото шильдика — так брали до 2026-12-15; маршрут оставлен для страниц,
    ещё открытых у людей со старой версией. Новая страница берёт через /act без фото."""
    return _act_with_nameplate(defect_id, 'claim', {})


@bp.route('/api/defects/claim/<int:claim_id>/nameplate')
def defect_nameplate_get(claim_id):
    if not _shows_gun():                                 # на шильдике номер клещей (can_see_guns)
        return jsonify({'status': 'error', 'message': 'Фото шильдика вашему отделу не показываем'}), 403
    r = get_db().execute('SELECT nameplate_path FROM defect_claim WHERE UniqueID=?', (claim_id,)).fetchone()
    if not r or not r[0]:
        return jsonify({'status': 'error', 'message': 'Фото шильдика нет: удалено после закрытия дефекта'}), 404
    path = os.path.join(nameplates.folder(current_app.config['DB_PATH']), os.path.basename(r[0]))
    if not os.path.exists(path):
        return jsonify({'status': 'error', 'message': 'Файл отсутствует'}), 404
    return send_file(path)


@bp.route('/api/defects/<int:defect_id>')
def defect_detail(defect_id):
    """Карточка дефекта: сам дефект + история этапов + появления + фото."""
    db = get_db()
    d = db.execute("""
        SELECT d.UniqueID, d.df_date, d.problem_code, COALESCE(d.status,'registered') as status,
               d.current_stage_dept, d.delegated_from_dept, d.closed_by_dept,
               COALESCE(d.is_serial,0) as is_serial, COALESCE(d.return_count,0) as return_count,
               COALESCE(d.vin,'') as vin, COALESCE(d.created_at, d.df_date, '') as created_at,
               COALESCE(d.manual_model_id, d.snap_model_id) as model_id,
               d.assigned_worker_id,
               (SELECT TRIM(w.surname || ' ' || substr(w.name,1,1) || '.') FROM worker w WHERE w.UniqueID=d.assigned_worker_id) as assignee_name,
               (SELECT TRIM(w.surname || ' ' || w.name) FROM worker w WHERE w.UniqueID=d.worker_register_id) as register_name,
               COALESCE(d.snap_brand, b.brand, '—') as brand,
               COALESCE(d.root_cause,'') as root_cause, COALESCE(d.solution,'') as solution,
               COALESCE(d.snap_spot_number, s.spot_number, d.manual_spot_number, '—') as spot_number,
               COALESCE(d.snap_model_name, m.model_name, '—') as model_name,
               COALESCE(d.snap_model_type, m.type, snap_m.type, '') as model_type,
               COALESCE(snap_m.model_code, m.model_code, '') as model_code,
               COALESCE(d.snap_g_num, g.g_num, 0) as g_num,
               COALESCE(d.snap_gun_type, g.gun_type, '') as gun_type,   -- тип пистолета, как в «Обзоре»
               d.snap_source, d.snap_dated, d.snap_at,
               CASE WHEN EXISTS(SELECT 1 FROM weld_point wp WHERE wp.spot_id=d.spot_id AND wp.important='B')
                    THEN 1 ELSE 0 END as is_b_point
        FROM defects d
        LEFT JOIN spot s ON d.spot_id=s.UniqueID
        LEFT JOIN model m ON s.model_id=m.UniqueID
        LEFT JOIN brand b ON m.brand_id=b.UniqueID
        LEFT JOIN model snap_m ON snap_m.UniqueID = COALESCE(d.snap_model_id, d.manual_model_id)
        LEFT JOIN gun g ON d.gun_id=g.UniqueID
        WHERE d.UniqueID=?""", (defect_id,)).fetchone()
    if not d:
        return jsonify({'status': 'error', 'message': 'Дефект не найден'}), 404
    defect = dict(d)
    if not _shows_gun():                                 # УЗК клещи не показываем (can_see_guns)
        del defect['g_num']
    if not _shows_params():                              # тип клещей видит только WeldTeam (can_see_weld_params)
        del defect['gun_type']
    defect['model'] = _model_label(d['model_code'], d['model_name'], d['model_type'])
    defect['model_full'] = _model_full(d['model_code'], d['model_name'], d['model_type'])
    stages = db.execute("""
        SELECT st.UniqueID as stage_id, st.dept, st.entered_at, st.left_at, st.outcome,
               COALESCE(st.cause,'') as cause, COALESCE(st.countermeasure,'') as countermeasure,
               COALESCE(st.note,'') as note, COALESCE(w.surname,'') as actor,
               st.group_id, COALESCE(gr.size, 0) as group_size   -- отработан группой карточек кейса
        FROM defect_stage st LEFT JOIN worker w ON st.actor_id=w.UniqueID
        LEFT JOIN defect_group gr ON gr.UniqueID = st.group_id
        WHERE st.defect_id=? ORDER BY st.UniqueID""", (defect_id,)).fetchall()
    # чек-лист причин 4M: что нашли на каждом этапе и что с этим сделали
    found = defaultdict(list)
    for r in db.execute("""SELECT stage_id, text, COALESCE(other_text, '') AS other_text, result, to_dept
                           FROM defect_stage_cause WHERE defect_id=? ORDER BY UniqueID""", (defect_id,)):
        found[r['stage_id']].append({'text': r['text'], 'other_text': r['other_text'], 'result': r['result'],
                                     'to_dept': r['to_dept']})
    # выявления: первое и повторы серии — дата, контролёр, его комментарий
    occ = db.execute("""
        SELECT o.UniqueID, o.occ_date, TRIM(COALESCE(w.surname,'') || ' ' || COALESCE(w.name,'')) AS by_name,
               COALESCE(o.comment,'') AS comment
        FROM defect_occurrence o LEFT JOIN worker w ON w.UniqueID = o.registered_by
        WHERE o.defect_id=? ORDER BY o.UniqueID""", (defect_id,)).fetchall()
    photo_rows = db.execute(_PHOTO_SQL + ' WHERE dp.defect_id=? ORDER BY dp.UniqueID', (defect_id,)).fetchall()
    # can_delete и место для нового фото (photo_target) считает СЕРВЕР теми же правилами, что
    # DELETE и загрузка (_can_delete_photo, _photo_target): интерфейс не дублирует логику.
    uid, dept, is_admin, priv = _ctx()
    photos = [{'UniqueID': p['UniqueID'], 'stage_dept': p['stage_dept'], 'stage_id': p['stage_id'],
               'occurrence_id': p['occurrence_id'], 'ts': p['ts'], 'by': p['by_name'],
               'can_delete': _can_delete_photo(p, uid, is_admin)} for p in photo_rows]
    target = None
    if _can_upload_photo(dept, priv, d['current_stage_dept']):
        t_sid, _t_dept, t_occ = _photo_target(db, defect_id, dept, priv)
        target = {'stage_id': t_sid, 'occurrence_id': t_occ}
    station = df.station_name_for(db, defect_id)          # как было в день дефекта (снимок)
    # кто брал в работу и с каким фото шильдика (файл удаляется после закрытия — отметка остаётся)
    claims = db.execute("""
        SELECT c.UniqueID, c.stage_id, c.claimed_at, c.released_at,
               c.nameplate_path IS NOT NULL AS photo, c.nameplate_purged_at IS NOT NULL AS purged,
               TRIM(w.surname || ' ' || substr(w.name, 1, 1) || '.') AS by_name
        FROM defect_claim c LEFT JOIN worker w ON w.UniqueID = c.worker_id
        WHERE c.defect_id=? ORDER BY c.UniqueID""", (defect_id,)).fetchall()
    checklist = None                          # пункты для того, кто сейчас отрабатывает этап
    cdept = df.checklist_dept(d['current_stage_dept'], dept)
    if df.checklist_required(db, defect_id, d['problem_code'], cdept, d['status']):
        checklist = {'dept': cdept, 'next_dept': df.next_dept(db, defect_id),
                     'items': [i | {'choices': df.cause_choices(i)}
                               for i in df.cause_checklist(db, d['problem_code'], cdept)]}
    wait_dept, wait_causes = df.pending_handover(db, defect_id)

    def stage(r):                              # comment — слова сотрудника без текста, что составил сайт
        causes = found.get(r['stage_id'], [])
        return dict(r) | {'causes': causes,
                          'comment': own_words(r['countermeasure'] or r['note'], causes) if causes else ''}
    return jsonify({'status': 'success', 'defect': defect,
                    'arrival': arrival(db, defect_id),           # откуда пришла карточка и что с ней сделали
                    'cause_trail': df.cause_trail(db, defect_id),  # возможные причины: каждая отдельно, что с ней
                    # причина за отделом, который карточку ещё не видел: закрыть нельзя, «Дальше» — ему
                    'pending': {'dept': wait_dept, 'causes': wait_causes} if wait_dept else None,
                    'stages': [stage(r) for r in stages],
                    'checklist': checklist,   # None — чек-листа нет (выключен, нет пунктов, ОТО, возврат от ОТО)
                    'back_from_oto': df.back_from_oto(db, defect_id),
                    'occurrences': [{'id': r['UniqueID'], 'date': r['occ_date'], 'by': r['by_name'],
                                     'comment': r['comment']} for r in occ],
                    'photos': photos,
                    'photo_target': target,   # куда ляжет новое фото из карточки (None — добавлять нельзя)
                    'claims': [{'id': c['UniqueID'], 'stage_id': c['stage_id'], 'by': c['by_name'],
                                'at': c['claimed_at'], 'released_at': c['released_at'],
                                'photo': bool(c['photo']) and _shows_gun(),       # шильдик УЗК не показываем
                                'purged': bool(c['purged']) and _shows_gun()} for c in claims],
                    # фото при сохранении этапа: «Передать дальше» / «В ОТО» — шильдик, «Закрыть» — точка
                    'plate_needed': df.plate_needed(db, defect_id, dept, is_admin),
                    'close_photo_required': not is_admin and df.close_photo_required(db, dept),
                    'stage_has_photo': df.stage_has_photo(db, defect_id),
                    'vin_required': df.vin_required(db, defect_id),
                    'station_name': station,
                    'segment': df.defect_area(station),   # участок: на телефоне в строке его нет — показывает карточка
                    # не зафиксирована — подсказка «сейчас по WB» (не факт дефекта)
                    'station_now': None if station else df.station_now_for(db, defect_id),
                    'snap_note': snap_note(d['snap_source'], d['snap_at'], d['snap_dated']),
                    'my_dept': session.get('dept'),
                    'privileged': bool(session.get('is_admin') or session.get('dept') == 'WeldTeam')})


# ── Кейсы по гану: карточки одной части кейса — одним действием ─────────────
# Список кейсов страница собирает сама из доски (/api/defects/all, поле gun_id); здесь — чек-лист
# группы, план «что закроется / что останется», «Взять часть» и само действие. Правила — в
# defect_flow (group_*), по каждой карточке — perform_action, как у одной карточки.
def _case_ids_json():
    j = request.get_json(silent=True) or {}
    return j, j.get('ids')


@bp.route('/api/cases/checklist', methods=['POST'])
def case_checklist():
    """Чек-лист для отмеченных карточек части кейса: объединение пунктов по их кодам + режим."""
    _uid, dept, _is_admin, priv = _ctx()
    _j, ids = _case_ids_json()
    db = get_db()
    cards, part, err = df.group_cards(db, ids, dept, priv)
    if err:
        return jsonify({'status': 'error', 'message': err}), (403 if err == df.DENIED else 400)
    mode, items = df.group_checklist(db, cards, part)
    return jsonify({'status': 'success', 'mode': mode, 'part': part, 'dept': part, 'items': items,
                    # без чек-листа: что просили ОТО сделать / что ОТО сделал
                    'brief': group_brief(db, [c['id'] for c in cards]) if mode in ('oto', 'plain') else [],
                    # закрыть нельзя ни одну: у каждой осталась причина за другим отделом
                    'pass_only': mode == 'plain' and all(df.pending_handover(db, c['id'])[0] for c in cards),
                    'cards': [{'id': c['id'], 'code': c['code']} for c in cards]})


@bp.route('/api/cases/plan', methods=['POST'])
def case_plan():
    """Что будет с каждой отмеченной карточкой при этих ответах — до отправки (ничего не меняет)."""
    uid, dept, is_admin, priv = _ctx()
    j, ids = _case_ids_json()
    code, res = df.group_preview(get_db(), ids, dept, is_admin, priv, (j.get('action') or '').strip(), j)
    return jsonify({'status': 'success' if code == 200 else 'error', **res}), code


@bp.route('/api/cases/claim', methods=['POST'])
def case_claim():
    """«Взять часть»: свободные отмеченные карточки — в работу одним нажатием."""
    uid, dept, is_admin, priv = _ctx()
    _j, ids = _case_ids_json()
    db = get_db()
    try:
        code, msg, res = df.group_claim(db, ids, uid, dept, is_admin, priv)
    except Exception as e:
        db.rollback()
        return api_error(e)
    return jsonify({'status': 'success' if code == 200 else 'error', 'message': msg, **res}), code


def _image_upload(field):
    """(байты, расширение) загруженного изображения; нет файла — (None, None); не картинка — ошибка."""
    f = request.files.get(field)
    if not (f and f.filename):
        return None, None, None
    if not _valid_photo(f):
        return None, None, 'Только изображения (jpg/png/webp/gif)'
    return f.read(), os.path.splitext(f.filename)[1].lower(), None


@bp.route('/api/cases/act', methods=['POST'])
def case_act():
    """Отработать отмеченные карточки части кейса одним действием (multipart): ids, action, causes
    (JSON), comment, vin, cause, countermeasure, note, reason, to_dept; photo — одно фото точки для
    закрываемых, plate — одно фото шильдика для передаваемых (у каждой карточки своя копия файла:
    удаление фото одной карточки и срок хранения шильдиков не задевают соседей)."""
    uid, dept, is_admin, priv = _ctx()
    form = request.form
    try:
        ids = json.loads(form.get('ids') or '[]')
        causes = json.loads(form.get('causes') or '[]')
    except ValueError:
        return jsonify({'status': 'error', 'message': 'Неверный формат запроса'}), 400
    data = {k: form.get(k, '') for k in ('comment', 'vin', 'cause', 'countermeasure', 'note', 'reason', 'to_dept')}
    data['causes'] = causes
    action = (form.get('action') or '').strip()
    spot, spot_ext, err = _image_upload('photo')
    plate_bytes, plate_ext, err2 = _image_upload('plate')
    if err or err2:
        return jsonify({'status': 'error', 'message': err or err2}), 400
    db, db_path = get_db(), current_app.config['DB_PATH']
    written = []                                   # файлы этой группы: не сохранилась — убираем

    def save_spot(defect_id, stage_id):
        fname = f'{defect_id}_{uuid.uuid4().hex}{spot_ext}'
        with open(os.path.join(_photo_dir(), fname), 'wb') as fh:
            fh.write(spot)
        written.append(('photo', fname))
        db.execute("""INSERT INTO defect_photo
                        (defect_id, path, uploaded_by, stage_dept, stage_id, occurrence_id, taken_at_stage_id, ts)
                      VALUES (?,?,?,(SELECT dept FROM defect_stage WHERE UniqueID=?),?,NULL,?,?)""",
                   (defect_id, fname, uid, stage_id, stage_id, stage_id, df._now()))

    def save_plate(defect_id):
        fname = nameplates.new_name(defect_id, plate_ext)
        with open(os.path.join(nameplates.folder(db_path), fname), 'wb') as fh:
            fh.write(plate_bytes)
        written.append(('plate', fname))
        return fname

    def drop_files():
        for kind, fname in written:
            if kind == 'photo':
                _del_photo_file(fname)
            else:
                nameplates.remove(db_path, fname)

    try:
        code, msg, results = df.group_act(db, ids, uid, dept, is_admin, priv, action, data,
                                          spot_photo=save_spot if spot else None,
                                          plate=save_plate if plate_bytes else None)
    except Exception as e:
        db.rollback()
        drop_files()
        return api_error(e)
    if code != 200:
        drop_files()
        return jsonify({'status': 'error', 'message': msg}), code
    try:
        nameplates.purge_expired(db, db_path)      # срок хранения старых шильдиков
    except Exception:  # noqa: BLE001 — уборка не отменяет действие
        db.rollback()
        current_app.logger.warning('Не удалось удалить старые фото шильдиков', exc_info=True)
    return jsonify({'status': 'success', 'message': msg, 'results': results})


@bp.route('/api/defects/<int:defect_id>/photo', methods=['POST'])
def defect_photo_upload(defect_id):
    """Фото дефекта: любой на своём этапе (+ УЗК/WeldTeam) — ложится на шаг загрузившего
    (_photo_target). Изображения, хранятся в data/uploads/defects."""
    uid, dept, _is_admin, priv = _ctx()
    db = get_db()
    d = db.execute('SELECT current_stage_dept FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()
    if not d:
        return jsonify({'status': 'error', 'message': 'Дефект не найден'}), 404
    if not _can_upload_photo(dept, priv, d['current_stage_dept']):
        return _denied()
    f = request.files.get('photo')
    if not _valid_photo(f):
        msg = 'Файл не передан' if not (f and f.filename) else 'Только изображения (jpg/png/webp/gif)'
        return jsonify({'status': 'error', 'message': msg}), 400
    try:
        _save_photos(db, defect_id, [f], uid, _photo_target(db, defect_id, dept, priv))
        db.commit()
        return jsonify({'status': 'success', 'message': 'Фото добавлено'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/<int:defect_id>/photo/<int:photo_id>', methods=['DELETE'])
def defect_photo_delete(defect_id, photo_id):
    """Удалить СВОЁ загруженное фото, пока его этап ещё открыт; после передачи дальше —
    заморожено. Реальный админ удаляет любое. Чистит и файл."""
    uid, _dept, is_admin, _priv = _ctx()
    db = get_db()
    p = db.execute(_PHOTO_SQL + ' WHERE dp.UniqueID=? AND dp.defect_id=?', (photo_id, defect_id)).fetchone()
    if not p:
        return jsonify({'status': 'error', 'message': 'Фото не найдено'}), 404
    if not _can_delete_photo(p, uid, is_admin):
        return _denied_edit()
    try:
        db.execute('DELETE FROM defect_photo WHERE UniqueID=?', (photo_id,))
        db.commit()
        _del_photo_file(p['path'])
        return jsonify({'status': 'success', 'message': 'Фото удалено'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/<int:defect_id>/stage/<int:stage_id>', methods=['PATCH', 'POST'])
def defect_stage_edit(defect_id, stage_id):
    """Правка комментария СВОЕГО этапа (cause/countermeasure/note), пока дефект на моём
    этапе (этап не закрыт). Чужой/замороженный этап — только реальный админ. Правка — в аудит."""
    _uid, dept, is_admin, _priv = _ctx()
    data = request.json or {}
    db = get_db()
    st = db.execute("""SELECT s.dept, s.left_at, d.current_stage_dept
                       FROM defect_stage s JOIN defects d ON d.UniqueID=s.defect_id
                       WHERE s.UniqueID=? AND s.defect_id=?""", (stage_id, defect_id)).fetchone()
    if not st:
        return jsonify({'status': 'error', 'message': 'Этап не найден'}), 404
    frozen = st['left_at'] is not None            # этап закрыт и передан дальше → заморожен
    if not (is_admin or (st['dept'] == dept and not frozen)):
        return _denied_edit()
    fields = {k: (data.get(k) or '').strip() for k in ('cause', 'countermeasure', 'note') if k in data}
    if not fields:
        return jsonify({'status': 'error', 'message': 'Нечего менять: передайте cause/countermeasure/note'}), 400
    try:
        sets = ', '.join(f'{k}=?' for k in fields)
        db.execute(f'UPDATE defect_stage SET {sets} WHERE UniqueID=?', (*fields.values(), stage_id))
        db.commit()
        return jsonify({'status': 'success', 'message': 'Запись этапа обновлена'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/<int:defect_id>/correct', methods=['POST'])
def defect_correct(defect_id):
    """ОТК исправляет справочные данные дефекта (код/модель/номер точки), пока дефект ВОЗВРАЩЁН
    на этап ОТК (bounce в ОТК). Точку перепривязываем как при регистрации, снимок переснимаем.
    Можно приложить фото (ляжет на текущий этап ОТК). Реальный админ — всегда."""
    uid, dept, is_admin, priv = _ctx()
    data, photos = _reg_input()
    db = get_db()
    d = db.execute('SELECT current_stage_dept, df_date, problem_code FROM defects WHERE UniqueID=?',
                   (defect_id,)).fetchone()
    if not d:
        return jsonify({'status': 'error', 'message': 'Дефект не найден'}), 404
    if not (is_admin or (dept == 'ОТК' and d['current_stage_dept'] == 'ОТК')):
        return jsonify({'status': 'error',
                        'message': 'Исправлять данные может УЗК, пока дефект возвращён на этап УЗК'}), 403
    code = str(data.get('problem_code', '')).strip().upper()
    spot_number = str(data.get('spot_number', '')).strip()
    model_id = data.get('model_id')
    if not code or not spot_number or not model_id:
        return jsonify({'status': 'error', 'message': 'Укажите код, модель и номер точки'}), 400
    err = None if code == d['problem_code'] else _code_error(code)     # прежний код карточки не мешает исправить точку
    if err:
        return err
    try:
        # как при регистрации: из WB, но пистолет — на дату дефекта (история связок)
        row = _resolve_spot_gun(db, int(model_id), spot_number, on_date=d['df_date'])
        if row:
            db.execute("""UPDATE defects SET problem_code=?, spot_id=?, gun_id=?,
                            manual_spot_number=NULL, manual_model_id=NULL WHERE UniqueID=?""",
                       (code, row['spot_id'], row['gun_id'], defect_id))
        else:
            db.execute("""UPDATE defects SET problem_code=?, spot_id=NULL, gun_id=NULL,
                            manual_spot_number=?, manual_model_id=? WHERE UniqueID=?""",
                       (code, spot_number, int(model_id), defect_id))
        if photos:
            _save_photos(db, defect_id, photos, uid, _photo_target(db, defect_id, dept, priv))
        snapshot_defect(db, defect_id, SNAP_CORRECTION)
        db.commit()
        msg = 'Данные исправлены' if row else 'Данные исправлены (точка не найдена в БД — сохранена как ручная)'
        return jsonify({'status': 'success', 'message': msg, 'found_in_db': bool(row)})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/defects/photo/<int:photo_id>')
def defect_photo_get(photo_id):
    db = get_db()
    p = db.execute('SELECT path FROM defect_photo WHERE UniqueID=?', (photo_id,)).fetchone()
    if not p:
        return jsonify({'status': 'error', 'message': 'Фото не найдено'}), 404
    path = os.path.join(_photo_dir(), os.path.basename(p['path']))
    if not os.path.exists(path):
        return jsonify({'status': 'error', 'message': 'Файл отсутствует'}), 404
    return send_file(path)
