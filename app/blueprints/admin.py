"""Генерик-редактор БД + журнал версий (аудит) с откатом.

Позволяет просматривать/менять/добавлять/удалять строки любой пользовательской таблицы.
Каждое изменение фиксируется в change_log (через триггеры), автор проставляется здесь.
ВНИМАНИЕ: аутентификации пока нет — доступ открыт (журнал+откат страхуют). Auth — отдельный этап.
"""
import json
import uuid

from flask import Blueprint, current_app, jsonify, render_template, request, session

from app import gun_view
from app.audit import (
    RIGHTS_COLUMNS,
    create_restore_point,
    editable_tables,
    max_change_id,
    public_columns,
    revert_batch,
    revert_change,
    rollback_to,
    stamp_audit,
    strip_secrets,
    table_meta,
)
from app.data_map import ABOUT, about_key, groups, site_map
from app.db import get_db
from app.documents import TOKEN_RE, close_removed_wb_rows, doc_list, get_documents, resolve_weld_point_links
from app.equipment import sync_register
from app.errors import api_error
from app.snapshots import SNAP_CORRECTION, SNAP_MANUAL, snapshot_defect
from app.wb_source import (
    ISSUE_KINDS,
    OPEN_ISSUE_STATUSES,
    ModelResolver,
    issue_doc_ids,
    open_issue_count,
    rebuild_issues,
    record_station_history,
    relinkable_gun_rows,
)

bp = Blueprint('admin', __name__)

DEFAULT_LIMIT = 50


def _q(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


# Из чего снимок дефекта: правка этого — исправление ввода, снимок идёт за ней (доска и
# карточка читают снимок — иначе так и висел бы старый G). Явная правка snap_* — как есть.
_DEFECT_SNAP_INPUTS = {'gun_id', 'spot_id', 'manual_spot_number', 'manual_model_id'}


def _resnap_defect(db, table, pk_val, cols, inserted=False):
    """Правка (или новая строка) дефекта в Редакторе → снимок за ней: correction / manual."""
    if table != 'defects' or any(c.startswith('snap_') for c in cols):
        return
    if inserted:
        snapshot_defect(db, int(pk_val), SNAP_MANUAL)
    elif _DEFECT_SNAP_INPUTS & set(cols):
        snapshot_defect(db, int(pk_val), SNAP_CORRECTION)


def _natural_order(expr: str, direction: str) -> str:
    """Натуральная сортировка: числовые значения — как числа (9 < 10), затем текст."""
    return (f"ORDER BY (CASE WHEN ({expr}) GLOB '[0-9]*' OR ({expr}) GLOB '-[0-9]*' THEN 0 ELSE 1 END) {direction}, "
            f"CAST(({expr}) AS REAL) {direction}, ({expr}) {direction}")


def _author() -> str:
    from urllib.parse import unquote

    if session.get('uname'):  # авторизованный пользователь — автор из входа
        return session['uname']
    data = request.get_json(silent=True) or {}
    hdr = request.headers.get('X-Author')
    # фронт кодирует кириллицу через encodeURIComponent (HTTP-заголовки — только latin-1)
    return (unquote(hdr) if hdr else None) or data.get('author') or 'anonymous'


def _require_table(db, name: str, write=False):
    """Вернуть (pk, columns) или None, если таблица недоступна для редактирования.
    Секретных колонок (хеш пароля) в списке нет: их не прочитать и не записать через Редактор."""
    if name not in gun_view.tables(editable_tables(db)):
        return None
    pk, cols = table_meta(db, name)
    cols = public_columns(name, cols)
    # Тип клещей при добавлении клещей обязателен: ИТО его вписывает, но прочитать не может
    return pk, [c for c in cols if c in gun_view.columns(cols) or (write and name == 'gun' and gun_view.shows_gun())]


# Записи журнала «Шпильки»: удаляют только те, кому администратор дал «Удаление записей», и не в обход — Редактором
_STUD_RECORDS = ('stud_defect', 'stud_china', 'stud_history', 'stud_photo')


def _parts_settings_denied():
    return jsonify({'status': 'error', 'message': 'Настройки партов УЗК здесь меняют WeldTeam и администратор'}), 403


@bp.before_request
def _guard_parts_settings():
    """Строки uzk_… в «Параметрах дефектов» — настройки партов УЗК: остальным отделам их не записать и отсюда."""
    if request.method in ('POST', 'PUT', 'DELETE') and '/defect_config' in request.path and not gun_view.shows_params():
        said = request.path + json.dumps(request.get_json(silent=True), ensure_ascii=False)
        if 'uzk_' in said:
            return _parts_settings_denied()
    return None


def _no_right(table: str, cols=(), deleting=False):
    """Ответ 403, если правка таблицы обходит личные права (их даёт администратор на «Пользователях»), иначе None."""
    if not session.get('is_admin') and RIGHTS_COLUMNS.get(table, frozenset()) & set(cols):
        msg = 'Права и логин меняет только администратор на странице «Пользователи»'
    elif deleting and table in _STUD_RECORDS and not session.get('stud_delete'):
        msg = 'Удалять записи шпилек нельзя: доступ даёт администратор на странице «Пользователи»'
    elif table == 'stud_volume' and not session.get('stud_tools'):
        msg = 'Объём производства: доступ даёт администратор на странице «Пользователи»'
    else:
        return None
    return jsonify({'status': 'error', 'message': msg}), 403


def _no_undo_right(db, where: str, value):
    """То же для отката истории: отменить добавление записи — значит удалить её."""
    if not gun_view.shows_params() and db.execute(
            f"SELECT 1 FROM change_log WHERE ({where}) AND (table_name LIKE 'uzk~_%' ESCAPE '~' OR "
            "(table_name = 'defect_config' AND row_pk LIKE 'uzk~_%' ESCAPE '~')) LIMIT 1", (value,)).fetchone():
        return _parts_settings_denied()
    for table, op in db.execute(f'SELECT DISTINCT table_name, op FROM change_log WHERE {where}', (value,)):
        denied = _no_right(table, deleting=op == 'INSERT')
        if denied:
            return denied
    return None


def _fk_map(db, table: str) -> dict:
    fks = {}
    for r in db.execute(f'PRAGMA foreign_key_list({_q(table)})'):
        fks[r[3]] = {'table': r[2], 'column': r[4]}  # from -> {ref table, ref col}
    return fks


# ── страницы ────────────────────────────────────────────────────────────────
@bp.route('/admin')
def admin_page():
    return render_template('admin.html')


@bp.route('/history')
def history_page():
    return render_template('history.html')


# ── список таблиц ────────────────────────────────────────────────────────────
@bp.route('/api/admin/tables')
def list_tables():
    db = get_db()
    out = []
    for t in gun_view.tables(editable_tables(db)):
        cnt = db.execute(f'SELECT COUNT(*) FROM {_q(t)}').fetchone()[0]
        out.append({'name': t, 'rows': cnt})
    return jsonify(out)


# ── чтение таблицы ───────────────────────────────────────────────────────────
@bp.route('/api/admin/table/<name>')
def read_table(name):
    db = get_db()
    meta = _require_table(db, name)
    if not meta:
        return jsonify({'status': 'error', 'message': 'Таблица недоступна'}), 404
    pk, cols = meta
    fks = _fk_map(db, name)
    limit = min(int(request.args.get('limit', DEFAULT_LIMIT)), 100000)
    offset = int(request.args.get('offset', 0))
    q = request.args.get('q', '').strip()
    sort = request.args.get('sort', '').strip()
    direction = 'DESC' if request.args.get('dir', 'asc').lower() == 'desc' else 'ASC'

    conds, params = [], []
    if name == 'defect_config' and not gun_view.shows_params():
        conds.append(gun_view.NO_PARTS_SETTINGS.format('key'))
    if q:
        conds.append('(' + ' OR '.join(f'{_q(c)} || \'\' LIKE ?' for c in cols) + ')')
        params += [f'%{q}%'] * len(cols)
    fcol = request.args.get('filter_col', '').strip()
    if fcol in cols:
        conds.append(f'{_q(fcol)}=?')
        params.append(request.args.get('filter_val', ''))
    where = ' WHERE ' + ' AND '.join(conds) if conds else ''

    order = ' ' + _natural_order(_q(sort), direction) if sort in cols else ''
    total = db.execute(f'SELECT COUNT(*) FROM {_q(name)}{where}', params).fetchone()[0]
    select = ', '.join(_q(c) for c in cols)
    rows = db.execute(
        f'SELECT {select} FROM {_q(name)}{where}{order} LIMIT ? OFFSET ?', params + [limit, offset]
    ).fetchall()
    columns = [{'name': c, 'pk': c == pk, 'fk': fks.get(c)} for c in cols]
    return jsonify({'table': name, 'pk': pk, 'columns': columns,
                    'rows': [dict(r) for r in rows], 'total': total,
                    'limit': limit, 'offset': offset})


# ── запись (insert/update/delete) с фиксацией автора ─────────────────────────
def _stamp_commit(db, since, batch):
    stamp_audit(db, _author(), batch, since)
    db.commit()


@bp.route('/api/admin/table/<name>', methods=['POST'])
def insert_row(name):
    db = get_db()
    meta = _require_table(db, name, write=True)
    if not meta:
        return jsonify({'status': 'error', 'message': 'Таблица недоступна'}), 404
    _pk, cols = meta
    values = (request.get_json(silent=True) or {}).get('values', {})
    bad = [c for c in values if c not in cols]
    if bad:
        return jsonify({'status': 'error', 'message': f'Неизвестные колонки: {bad}'}), 400
    denied = _no_right(name, values)
    if denied:
        return denied
    keys = list(values)
    try:
        _validate_business(db, name, values)
        since, batch = max_change_id(db), uuid.uuid4().hex
        if keys:
            sql = (f'INSERT INTO {_q(name)} ({", ".join(_q(k) for k in keys)}) '
                   f'VALUES ({", ".join("?" * len(keys))})')
            cur = db.execute(sql, [values[k] for k in keys])
        else:
            cur = db.execute(f'INSERT INTO {_q(name)} DEFAULT VALUES')
        if name == 'weld_point':
            resolve_weld_point_links(db, {cur.lastrowid})
        _resnap_defect(db, name, cur.lastrowid, values, inserted=True)
        _stamp_commit(db, since, batch)
        if name == 'weld_point':
            _refresh_reconciliation(db)
        return jsonify({'status': 'success', 'id': cur.lastrowid})
    except ValueError as e:
        db.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 400
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/admin/table/<name>/<pk_val>', methods=['PUT'])
def update_row(name, pk_val):
    db = get_db()
    meta = _require_table(db, name, write=True)
    if not meta:
        return jsonify({'status': 'error', 'message': 'Таблица недоступна'}), 404
    pk, cols = meta
    values = (request.get_json(silent=True) or {}).get('values', {})
    values = {k: v for k, v in values.items() if k != pk}  # PK не меняем
    bad = [c for c in values if c not in cols]
    if bad:
        return jsonify({'status': 'error', 'message': f'Неизвестные колонки: {bad}'}), 400
    denied = _no_right(name, values)
    if denied:
        return denied
    if not values:
        return jsonify({'status': 'error', 'message': 'Нет полей для обновления'}), 400
    try:
        _validate_business(db, name, values, exclude_pk=pk_val)
        since, batch = max_change_id(db), uuid.uuid4().hex
        sets = ', '.join(f'{_q(k)}=?' for k in values)
        db.execute(f'UPDATE {_q(name)} SET {sets} WHERE {_q(pk)}=?',
                   list(values.values()) + [pk_val])
        if name == 'weld_point':
            resolve_weld_point_links(db, {pk_val})
        _resnap_defect(db, name, pk_val, values)
        _stamp_commit(db, since, batch)
        if name == 'weld_point':
            _refresh_reconciliation(db)
        return jsonify({'status': 'success'})
    except ValueError as e:
        db.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 400
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/admin/table/<name>/<pk_val>', methods=['DELETE'])
def delete_row(name, pk_val):
    db = get_db()
    meta = _require_table(db, name, write=True)
    if not meta:
        return jsonify({'status': 'error', 'message': 'Таблица недоступна'}), 404
    pk, _cols = meta
    denied = _no_right(name, deleting=True)
    if denied:
        return denied
    try:
        since, batch = max_change_id(db), uuid.uuid4().hex
        removed = []
        if name == 'weld_point':
            r = db.execute('SELECT model_code, spot_number, gun_id FROM weld_point WHERE id=?',
                           (pk_val,)).fetchone()
            if r:
                removed.append(tuple(r))
        db.execute(f'DELETE FROM {_q(name)} WHERE {_q(pk)}=?', (pk_val,))
        if removed:
            close_removed_wb_rows(db, removed)
        _stamp_commit(db, since, batch)
        return jsonify({'status': 'success'})
    except Exception as e:
        db.rollback()
        return api_error(e)


# ── пакетное сохранение (Excel-редактор) ────────────────────────────────────
@bp.route('/api/admin/table/<name>/batch', methods=['POST'])
def batch_apply(name):
    db = get_db()
    meta = _require_table(db, name, write=True)
    if not meta:
        return jsonify({'status': 'error', 'message': 'Таблица недоступна'}), 404
    pk, cols = meta
    changes = (request.get_json(silent=True) or {}).get('changes', [])
    for ch in changes:
        bad = [c for c in ch.get('values', {}) if c not in cols]
        if bad:
            return jsonify({'status': 'error', 'message': f'Неизвестные колонки: {bad}'}), 400
        denied = _no_right(name, ch.get('values', {}), deleting=ch.get('op') == 'delete')
        if denied:
            return denied
    try:
        since, batch = max_change_id(db), uuid.uuid4().hex
        counts = {'insert': 0, 'update': 0, 'delete': 0}
        wp_touched, wp_removed = [], []
        for ch in changes:
            op = ch.get('op')
            if op == 'update':
                vals = {k: v for k, v in ch.get('values', {}).items() if k != pk}
                if not vals:
                    continue
                _validate_business(db, name, vals, exclude_pk=ch.get('pk'))
                sets = ', '.join(f'{_q(k)}=?' for k in vals)
                db.execute(f'UPDATE {_q(name)} SET {sets} WHERE {_q(pk)}=?',
                           list(vals.values()) + [ch.get('pk')])
                _resnap_defect(db, name, ch.get('pk'), vals)
                if name == 'weld_point':
                    wp_touched.append(ch.get('pk'))
            elif op == 'insert':
                vals = ch.get('values', {})
                _validate_business(db, name, vals)
                keys = list(vals)
                if keys:
                    cur = db.execute(f'INSERT INTO {_q(name)} ({", ".join(_q(k) for k in keys)}) '
                                     f'VALUES ({", ".join("?" * len(keys))})', [vals[k] for k in keys])
                else:
                    cur = db.execute(f'INSERT INTO {_q(name)} DEFAULT VALUES')
                _resnap_defect(db, name, cur.lastrowid, vals, inserted=True)
                if name == 'weld_point':
                    wp_touched.append(cur.lastrowid)
            elif op == 'delete':
                if name == 'weld_point':
                    r = db.execute('SELECT model_code, spot_number, gun_id FROM weld_point WHERE id=?',
                                   (ch.get('pk'),)).fetchone()
                    if r:
                        wp_removed.append(tuple(r))
                db.execute(f'DELETE FROM {_q(name)} WHERE {_q(pk)}=?', (ch.get('pk'),))
            else:
                continue
            counts[op] += 1
        if wp_touched:
            resolve_weld_point_links(db, set(wp_touched))
        if wp_removed:
            close_removed_wb_rows(db, wp_removed)
        stamp_audit(db, _author(), batch, since)
        db.commit()
        _refresh_reconciliation(db)
        return jsonify({'status': 'success', 'batch_id': batch, **counts})
    except ValueError as e:
        db.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 400
    except Exception as e:
        db.rollback()
        return api_error(e)


# ── документы (Перечень оборудования / Weld Balance / Параметры) ─────────────
@bp.route('/api/admin/docs')
def list_docs():
    db = get_db()
    seen = gun_view.documents(get_documents(db))
    return jsonify([d for d in doc_list(db, gun_view.shows_gun(), gun_view.shows_params()) if d['id'] in seen])


def _doc_issues(db, doc_id, cfg):
    """Открытые строки Сверки, относящиеся к документу (+ ссылка на Сверку с этим фильтром).
    Вкладка WB — только своя модель (по коду модели вкладки)."""
    kinds = gun_view.issue_kinds(ABOUT.get(about_key(doc_id), {}).get('issue_kinds') or [])
    if not kinds:
        return {}
    sql = (f"SELECT COUNT(*) FROM wb_issue WHERE status IN ({','.join('?' * len(OPEN_ISSUE_STATUSES))}) "
           f"AND kind IN ({','.join('?' * len(kinds))})")
    params = [*OPEN_ISSUE_STATUSES, *kinds]
    link = '/reconciliation?kinds=' + ','.join(kinds)
    model = (cfg.get('insert_defaults') or {}).get('model_code') if about_key(doc_id) == 'weld_balance' else None
    if model:
        sql += ' AND model_code = ?'
        params.append(model)
        link += '&model=' + model
    return {'issues': db.execute(sql, params).fetchone()[0], 'issues_link': link}


@bp.route('/api/admin/data-map')
def data_map():
    """«Карта данных» Редактора: какие вкладки сайта что берут из документов + живые цифры
    (строк в документе, открытых строк Сверки по нему). Тексты — app/data_map.py."""
    db = get_db()
    docs = gun_view.documents(get_documents(db))
    out = {}
    for doc_id, cfg in docs.items():
        where = f" WHERE {cfg['where']}" if cfg.get('where') else ''
        out[doc_id] = {'title': cfg['title'],
                       'rows': db.execute(f"SELECT COUNT(*) {cfg['base']}{where}").fetchone()[0],
                       **_doc_issues(db, doc_id, cfg)}
    return jsonify({'groups': groups(gun_view.shows_gun()),
                    'tabs': site_map(docs, gun_view.shows_gun(), gun_view.shows_params()), 'docs': out, 'open_issues': open_issue_count(db, gun_view.issue_kinds(ISSUE_KINDS))})


@bp.route('/api/admin/wb-tabs', methods=['POST'])
def create_wb_tab():
    """Создать новую вкладку Weld Balance (для новой модели)."""
    db = get_db()
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    token = (data.get('token') or '').strip()
    if not title or not token:
        return jsonify({'status': 'error', 'message': 'Укажите название и код модели'}), 400
    if not TOKEN_RE.match(token):
        return jsonify({'status': 'error', 'message': 'Код модели: только буквы/цифры/точка/дефис/подчёркивание'}), 400
    if db.execute('SELECT 1 FROM wb_tab WHERE match_token=?', (token,)).fetchone():
        return jsonify({'status': 'error', 'message': f'Вкладка с кодом {token} уже есть'}), 400
    try:
        pos = db.execute('SELECT COALESCE(MAX(position),0)+1 FROM wb_tab').fetchone()[0]
        cur = db.execute('INSERT INTO wb_tab (title, match_token, manual_src, position) VALUES (?,?,?,?)',
                         (title, token, f'manual {token}', pos))
        db.commit()
        return jsonify({'status': 'success', 'id': cur.lastrowid, 'doc_id': f'weld_balance_{cur.lastrowid}'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/admin/wb-tabs/<int:tab_id>', methods=['DELETE'])
def delete_wb_tab(tab_id):
    """Удалить вкладку WB (только пустую — без строк под её фильтром)."""
    db = get_db()
    row = db.execute('SELECT match_token FROM wb_tab WHERE id=?', (tab_id,)).fetchone()
    if not row:
        return jsonify({'status': 'error', 'message': 'Вкладка не найдена'}), 404
    n = db.execute("SELECT COUNT(*) FROM weld_point WHERE source_file LIKE ?",
                   (f'%{row[0]}%',)).fetchone()[0]
    if n:
        return jsonify({'status': 'error', 'message': f'Во вкладке {n} строк — сначала удалите/перенесите их'}), 400
    try:
        db.execute('DELETE FROM wb_tab WHERE id=?', (tab_id,))
        db.commit()
        return jsonify({'status': 'success'})
    except Exception as e:
        db.rollback()
        return api_error(e)


def _known_model_codes(db):
    return [r[0] for r in db.execute('SELECT DISTINCT model_code FROM model')]


def _canonical_model_code(db, raw):
    """Код модели из значения колонки BA («Models»/model_variant): точное совпадение с
    карточкой модели, иначе единственное совпадение по префиксу (P01 → P01G); иначе —
    значение как есть (напр. A04: такого кода нет, подвязка не создастся, строка отметится)."""
    v = str(raw or '').strip()
    if not v:
        return ''
    return ModelResolver(db).known(v) or v      # то же правило, что у рабочего ключа модели WB


def _is_known_model(db, code):
    return code in (None, '') or str(code).upper() in {c.upper() for c in _known_model_codes(db)}


def _validate_business(db, table, values, exclude_pk=None, allow_unknown_model=False):
    """Доменная валидация перед записью. Ошибка → ValueError (уйдёт клиенту как 400).
    allow_unknown_model=True (модель пришла из BA «Models» при вставке/пасте) — неизвестный
    код НЕ блокирует пакет (строка сохранится без подвязки и будет отмечена в ответе)."""
    if table == 'gun' and 'g_num' in values and values['g_num'] not in (None, ''):
        try:
            gnum = int(values['g_num'])
        except (TypeError, ValueError):
            raise ValueError('Номер клещей (G) должен быть целым числом')
        q = 'SELECT UniqueID FROM gun WHERE g_num=?'
        p = [gnum]
        if exclude_pk is not None:
            q += ' AND UniqueID!=?'
            p.append(exclude_pk)
        if db.execute(q, p).fetchone():
            raise ValueError(f'Клещи G.{gnum} уже существуют — номер должен быть уникальным')
    if table == 'spot':
        cur = {}
        if exclude_pk is not None:
            r = db.execute('SELECT model_id, spot_number FROM spot WHERE UniqueID=?', (exclude_pk,)).fetchone()
            if r:
                cur = {'model_id': r[0], 'spot_number': r[1]}
        model_id = values.get('model_id', cur.get('model_id'))
        spot_number = values.get('spot_number', cur.get('spot_number'))
        if model_id not in (None, '') and spot_number not in (None, ''):
            q = 'SELECT UniqueID FROM spot WHERE model_id=? AND spot_number=?'
            p = [model_id, spot_number]
            if exclude_pk is not None:
                q += ' AND UniqueID!=?'
                p.append(exclude_pk)
            if db.execute(q, p).fetchone():
                raise ValueError(f'Точка №{spot_number} уже есть в этой модели — номер уникален в пределах модели')
    if table == 'weld_point' and values.get('model_code') not in (None, '') and not allow_unknown_model:
        codes = _known_model_codes(db)
        if str(values['model_code']).upper() not in {c.upper() for c in codes}:
            raise ValueError(f'Неизвестный код модели «{values["model_code"]}». Допустимые: {", ".join(sorted(codes))}')


def _refresh_reconciliation(db):
    """После сохранения правок пересобрать «Сверку» (WB ↔ Перечень/ТО/дефекты) и записать
    в историю станций WB, что изменилось (на дату — для дефектов задним числом).
    Отдельно от сохранения: правка уже записана, сбой пересборки её не откатывает."""
    try:
        record_station_history(db)
        rebuild_issues(db)
        db.commit()
    except Exception:  # noqa: BLE001
        db.rollback()
        current_app.logger.warning('Не удалось пересобрать Сверку', exc_info=True)


def sync_parameter_guns(db, parameter_id, value):
    """Синхронизировать привязку параметра к клещам (M:N через welding_setup) по списку G-номеров."""
    import re as _re
    from datetime import date as _date
    nums = [int(x) for x in _re.findall(r'\d+', str(value or ''))]
    missing = [n for n in nums
               if not db.execute('SELECT 1 FROM gun WHERE g_num=?', (n,)).fetchone()]
    if missing:
        raise ValueError(f'Клещи не найдены: {", ".join("G." + str(n) for n in missing)}')
    want = {db.execute('SELECT UniqueID FROM gun WHERE g_num=?', (n,)).fetchone()[0] for n in nums}
    have = {r[0] for r in db.execute(
        'SELECT DISTINCT gun_id FROM welding_setup WHERE parameter_id=? AND is_active=1', (parameter_id,))}
    today = _date.today().isoformat()
    for gun_id in want - have:
        db.execute("INSERT INTO welding_setup (comments, start_date, is_active, auto_created, spot_id, gun_id, parameter_id) "
                   "VALUES ('привязка из редактора', ?, 1, 1, NULL, ?, ?)", (today, gun_id, parameter_id))
    for gun_id in have - want:
        db.execute("UPDATE welding_setup SET is_active=0, end_date=? WHERE parameter_id=? AND gun_id=? AND is_active=1",
                   (today, parameter_id, gun_id))


def set_raw_extra(db, wp_id, key, value):
    """Записать служебную колонку Excel в weld_point.raw_extra (JSON). Пусто → удалить ключ."""
    if value in (None, ''):
        db.execute("UPDATE weld_point SET raw_extra=json_remove(COALESCE(raw_extra,'{}'), ?) WHERE id=?",
                   (f'$.{key}', wp_id))
    else:
        db.execute("UPDATE weld_point SET raw_extra=json_set(COALESCE(raw_extra,'{}'), ?, ?) WHERE id=?",
                   (f'$.{key}', str(value), wp_id))


# Прямые (не material) поля детали, разрешённые к записи в weld_point_part.
_WB_PART_DIRECT = {'part_name', 'part_number', 'coating', 'thickness'}


def set_wb_part(db, wp_id, layer, field, value):
    """Записать плоскую колонку детали слоя в weld_point_part (одна строка на слой).
    Материал нормализуется через wb_material (upsert по имени)."""
    row = db.execute('SELECT id FROM weld_point_part WHERE weld_point_id=? AND layer_no=? LIMIT 1',
                     (wp_id, layer)).fetchone()
    if field == 'material':
        mat_id = None
        name = str(value).strip() if value not in (None, '') else ''
        if name:
            m = db.execute('SELECT id FROM wb_material WHERE name=?', (name,)).fetchone()
            mat_id = m[0] if m else db.execute('INSERT INTO wb_material (name) VALUES (?)', (name,)).lastrowid
        if row:
            db.execute('UPDATE weld_point_part SET material_id=? WHERE id=?', (mat_id, row[0]))
        elif mat_id is not None:
            db.execute('INSERT INTO weld_point_part (weld_point_id, layer_no, material_id) VALUES (?,?,?)',
                       (wp_id, layer, mat_id))
        return
    if field not in _WB_PART_DIRECT:
        raise ValueError(f'Недопустимое поле детали: {field}')
    if row:
        db.execute(f'UPDATE weld_point_part SET {_q(field)}=? WHERE id=?', (value, row[0]))
    elif value not in (None, ''):
        db.execute(f'INSERT INTO weld_point_part (weld_point_id, layer_no, {_q(field)}) VALUES (?,?,?)',
                   (wp_id, layer, value))


def _run_doc_setter(db, c, pks, value, wp_pk):
    """Записать значение виртуальной (setter) колонки документа в её целевые таблицы."""
    s = c['setter']
    if s == 'parameter_guns':
        pid = pks.get('parameters')
        if pid not in (None, ''):
            sync_parameter_guns(db, pid, value)
    elif s == 'raw_extra':
        if wp_pk not in (None, ''):
            set_raw_extra(db, wp_pk, c['raw_key'], value)
    elif s == 'wb_part':
        if wp_pk not in (None, ''):
            set_wb_part(db, wp_pk, c['part_layer'], c['part_field'], value)


MAX_ISSUE_FILTER = 5000


def _id_list(raw):
    """'1,2,3' → [1, 2, 3] (мусор пропускается, не больше MAX_ISSUE_FILTER); нет параметра → None."""
    if raw is None:
        return None
    return [int(x) for x in str(raw).split(',') if x.strip().isdigit()][:MAX_ISSUE_FILTER]


def _doc_read(db, cfg, args):
    cols = cfg['columns']
    pk_sel = [f'{expr} AS "__pk_{tbl}"' for tbl, expr in cfg['pks'].items()]
    col_sel = [f'({c["expr"]}) AS "{c["field"]}"' for c in cols]
    base = cfg['base']

    q = args.get('q', '').strip()
    conds, params = [], []
    if cfg.get('where'):
        conds.append(f"({cfg['where']})")
    if q:
        conds.append('(' + ' OR '.join(f'({c["expr"]}) || \'\' LIKE ?' for c in cols) + ')')
        params += [f'%{q}%'] * len(cols)
    # ссылка из «Сверки» (?issues=1,2,3): только строки документа, где эти проблемы исправляют
    issues = _id_list(args.get('issues'))
    if issues is not None:
        ids = issue_doc_ids(db, issues, cfg['primary'])
        conds.append(f"({cfg['pks'][cfg['primary']]}) IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(sorted(ids)))
    where = ' WHERE ' + ' AND '.join(conds) if conds else ''

    sort = args.get('sort', '').strip()
    direction = 'DESC' if args.get('dir', 'asc').lower() == 'desc' else 'ASC'
    sort_expr = next((c['expr'] for c in cols if c['field'] == sort), None)
    order = ' ' + _natural_order(sort_expr, direction) if sort_expr else f' ORDER BY {cfg["order"]}'

    limit = min(int(args.get('limit', 200)), 100000)
    offset = int(args.get('offset', 0))
    total = db.execute(f'SELECT COUNT(*) {base}{where}', params).fetchone()[0]
    rows = db.execute(f'SELECT {", ".join(pk_sel + col_sel)} {base}{where}{order} LIMIT ? OFFSET ?',
                      params + [limit, offset]).fetchall()
    # origin — откуда значение колонки (цвет заголовка): 'wb' — из Weld Balance,
    # 'auto' — заполняется само; у редактируемых колонок — None (вводится вручную)
    columns = [{'field': c['field'], 'label': c['label'], 'editable': bool(c.get('edit')),
                'fk': c.get('fk'), 'hidden': bool(c.get('hidden')), 'hint': c.get('hint'),
                'origin': c.get('origin') or (None if c.get('edit') else 'auto')}
               for c in cols]
    return {'title': cfg['title'], 'columns': columns, 'rows': [dict(r) for r in rows],
            'total': total, 'primary': cfg['primary'], 'child': cfg.get('child'),
            'limit': limit, 'offset': offset}


@bp.route('/api/admin/doc/<doc_id>')
def read_doc(doc_id):
    db = get_db()
    cfg = gun_view.documents(get_documents(db)).get(doc_id)
    if not cfg:
        return jsonify({'status': 'error', 'message': 'Документ не найден'}), 404
    return jsonify(_doc_read(db, cfg, request.args))


@bp.route('/api/admin/doc/<doc_id>/batch', methods=['POST'])
def batch_doc(doc_id):
    db = get_db()
    cfg = gun_view.documents(get_documents(db)).get(doc_id)
    if not cfg:
        return jsonify({'status': 'error', 'message': 'Документ не найден'}), 404
    editable = {c['field']: c for c in cfg['columns'] if c.get('edit')}
    primary = cfg['primary']
    changes = (request.get_json(silent=True) or {}).get('changes', [])
    try:
        since, batch = max_change_id(db), uuid.uuid4().hex
        updates = {}      # (table, pk_value) -> {col: value}
        wp_touched = []   # затронутые weld_point.id — для авто-привязки gun_id/spot_id
        wp_removed = []   # (model_code, spot_number, gun_id) удалённых строк WB
        warnings = []     # строки с нераспознанной моделью из BA (напр. A04) — сохранены без подвязки
        for ch in changes:
            op = ch.get('op')
            if op == 'update':
                c = editable.get(ch.get('field'))
                if not c:
                    continue
                if c.get('setter'):  # виртуальная колонка со спец-логикой записи
                    pks = ch.get('row_pks') or {}
                    _run_doc_setter(db, c, pks, ch.get('value'), pks.get('weld_point'))
                    continue
                pkval = (ch.get('row_pks') or {}).get(c['table'])
                if pkval in (None, ''):
                    continue  # связанной строки нет (напр. станция не назначена) — пропускаем
                updates.setdefault((c['table'], pkval), {})[c['col']] = ch.get('value')
                if c['table'] == 'weld_point':
                    wp_touched.append(pkval)
            elif op == 'insert':
                row_vals = ch.get('values') or {}
                # прямые колонки первичной таблицы (setter-колонки пишутся отдельно ниже)
                vals = {editable[f]['col']: v for f, v in row_vals.items()
                        if f in editable and editable[f].get('table') == primary and not editable[f].get('setter')}
                # Модель строки WB берём из BA («Models»/model_variant): нормализуем к коду
                # (P01→P01G) и кладём в model_code. Пустая BA → код вкладки (insert_defaults).
                from_ba = primary == 'weld_point' and vals.get('model_variant') not in (None, '')
                if from_ba:
                    vals['model_code'] = _canonical_model_code(db, vals['model_variant'])
                # обязательные значения по умолчанию (напр. source_file WB-документа, код вкладки)
                for k, v in (cfg.get('insert_defaults') or {}).items():
                    vals.setdefault(k, v)
                _validate_business(db, primary, vals, allow_unknown_model=from_ba)
                if from_ba and not _is_known_model(db, vals.get('model_code')):
                    warnings.append(f"Модель «{vals['model_variant']}» не распознана "
                                    f"(№ точки {row_vals.get('spot_number', '?')}) — строка сохранена без привязки точки")
                keys = list(vals)
                if keys:
                    cur = db.execute(f'INSERT INTO {_q(primary)} ({", ".join(_q(k) for k in keys)}) '
                                     f'VALUES ({", ".join("?" * len(keys))})', [vals[k] for k in keys])
                else:
                    cur = db.execute(f'INSERT INTO {_q(primary)} DEFAULT VALUES')
                newpk = cur.lastrowid
                _resnap_defect(db, primary, newpk, vals, inserted=True)
                if primary == 'weld_point':
                    wp_touched.append(newpk)
                # setter-колонки новой строки (детали слоёв, raw_extra) — по свежему pk
                wp_pk = newpk if primary == 'weld_point' else None
                for f, v in row_vals.items():
                    col = editable.get(f)
                    if col and col.get('setter'):
                        _run_doc_setter(db, col, {}, v, wp_pk)
            elif op == 'delete':
                pkcol, _ = table_meta(db, primary)
                if primary == 'weld_point':
                    r = db.execute('SELECT model_code, spot_number, gun_id FROM weld_point WHERE id=?',
                                   (ch.get('pk'),)).fetchone()
                    if r:
                        wp_removed.append(tuple(r))
                db.execute(f'DELETE FROM {_q(primary)} WHERE {_q(pkcol)}=?', (ch.get('pk'),))
        for (tbl, pkval), colvals in updates.items():
            # правка BA («Models») тянет за собой код модели (BB) — источник модели = BA
            from_ba = tbl == 'weld_point' and 'model_variant' in colvals
            if from_ba:
                colvals['model_code'] = _canonical_model_code(db, colvals['model_variant'])
                if not _is_known_model(db, colvals['model_code']):
                    warnings.append(f"Модель «{colvals['model_variant']}» не распознана — точка не привязана")
            _validate_business(db, tbl, colvals, exclude_pk=pkval, allow_unknown_model=from_ba)
            pkcol, _ = table_meta(db, tbl)
            sets = ', '.join(f'{_q(k)}=?' for k in colvals)
            db.execute(f'UPDATE {_q(tbl)} SET {sets} WHERE {_q(pkcol)}=?', list(colvals.values()) + [pkval])
            _resnap_defect(db, tbl, pkval, colvals)
        # авто-привязка созданных/изменённых точек WB к клещам и точкам (как импортёр)
        if wp_touched:
            resolve_weld_point_links(db, set(wp_touched))
        if wp_removed:
            close_removed_wb_rows(db, wp_removed)
        # Перечень (Excel цеха) → справочник пистолетов и их трансформаторы — тем же пакетом
        if primary == 'equipment_item' and changes:
            sync_register(db)
            relink = relinkable_gun_rows(db)        # новые G из Перечня — сразу в строки WB
            if relink:
                resolve_weld_point_links(db, relink)
        stamp_audit(db, _author(), batch, since)
        db.commit()
        _refresh_reconciliation(db)
        resp = {'status': 'success', 'batch_id': batch, 'rows_updated': len(updates)}
        if warnings:
            # не больше 10 строк в подсказке, остальное свёрнём счётчиком
            resp['warnings'] = warnings[:10]
            resp['warnings_total'] = len(warnings)
        return jsonify(resp)
    except ValueError as e:
        db.rollback()
        return jsonify({'status': 'error', 'message': str(e)}), 400
    except Exception as e:
        db.rollback()
        return api_error(e)


# ── журнал изменений ─────────────────────────────────────────────────────────
# Русские названия таблиц для журнала (остальные показываются техническим именем).
TABLE_TITLES = {
    'weld_point': 'Weld Balance', 'weld_point_part': 'Детали точки', 'wb_material': 'Материалы',
    'equipment_item': 'Перечень оборудования',
    'gun': 'Клещи', 'parameters': 'Параметры сварки', 'station': 'Станции', 'brand': 'Линии',
    'model': 'Модели', 'spot': 'Точки', 'trans': 'Трансформаторы', 'worker': 'Сотрудники',
    'transformer_station_assignment': 'Привязка станции', 'gun_transformer_assignment': 'Привязка клещей',
    'welding_setup': 'Уставки (связки)', 'maintenance': 'Записи ТО', 'defects': 'Дефекты',
    'maintenance_schedule': 'План ТО', 'maintenance_daily_task': 'Задачи ТО', 'defect_code': 'Коды дефектов',
}


@bp.route('/api/admin/field-labels')
def field_labels():
    """Русские метки полей (из конфигурации документов) + названия таблиц — для журнала."""
    # справочники, которые заполняются из Перечня (своих колонок в документах у них нет)
    labels = {'gun': {'g_num': 'Номер (G)', 'gun_type': 'Тип клещей'},
              'trans': {'transID': 'Трансформатор', 'type': 'Тип (AC/DC)'},
              'gun_transformer_assignment': {'transformer_id': 'Трансформатор', 'gun_id': 'Пистолет',
                                             'is_active': 'Активна', 'start_date': 'С', 'end_date': 'По',
                                             'comments': 'Комментарий'}}
    if not gun_view.shows_gun():
        labels = {'trans': labels['trans']}
    for cfg in gun_view.documents(get_documents(get_db())).values():
        for c in cfg['columns']:
            if c.get('table') and c.get('col'):
                labels.setdefault(c['table'], {})[c['col']] = c['label']
    return jsonify({'fields': labels, 'tables': TABLE_TITLES})


@bp.route('/api/admin/history')
def history():
    db = get_db()
    limit = min(int(request.args.get('limit', 100)), 1000)
    offset = int(request.args.get('offset', 0))
    conds, params = [], []
    if gun_view.hidden_tables():
        conds.append('table_name NOT IN (SELECT value FROM json_each(?))')
        params.append(json.dumps(gun_view.hidden_tables()))
        conds.append(f"(table_name <> 'defect_config' OR {gun_view.NO_PARTS_SETTINGS.format('row_pk')})")
    if request.args.get('table', '').strip():
        conds.append('table_name=?'); params.append(request.args['table'].strip())
    if request.args.get('author', '').strip():
        conds.append('author LIKE ?'); params.append(f"%{request.args['author'].strip()}%")
    if request.args.get('date_from', '').strip():
        conds.append('ts >= ?'); params.append(request.args['date_from'].strip())
    if request.args.get('date_to', '').strip():
        conds.append('ts <= ?'); params.append(request.args['date_to'].strip() + ' 23:59:59')
    cond = ' WHERE ' + ' AND '.join(conds) if conds else ''
    total = db.execute(f'SELECT COUNT(*) FROM change_log{cond}', params).fetchone()[0]
    rows = db.execute(
        f'SELECT id, ts, table_name, row_pk, op, before_json, after_json, author, is_revert, batch_id '
        f'FROM change_log{cond} ORDER BY id DESC LIMIT ? OFFSET ?', params + [limit, offset]
    ).fetchall()
    entries = []
    for r in rows:
        e = dict(r)
        e['before_json'] = gun_view.snapshot(strip_secrets(e['table_name'], e['before_json']))
        e['after_json'] = gun_view.snapshot(strip_secrets(e['table_name'], e['after_json']))
        entries.append(e)
    return jsonify({'total': total, 'entries': entries})


@bp.route('/api/admin/history/<int:change_id>/revert', methods=['POST'])
def revert(change_id):
    db = get_db()
    denied = _no_undo_right(db, 'id=?', change_id)
    if denied:
        return denied
    try:
        ok = revert_change(db, change_id, author=_author())
        if not ok:
            return jsonify({'status': 'error', 'message': 'Запись журнала не найдена'}), 404
        return jsonify({'status': 'success', 'message': 'Изменение откачено'})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/admin/history/batch/<batch_id>/revert', methods=['POST'])
def revert_batch_ep(batch_id):
    db = get_db()
    denied = _no_undo_right(db, 'batch_id=?', batch_id)
    if denied:
        return denied
    try:
        n = revert_batch(db, batch_id, author=_author())
        if not n:
            return jsonify({'status': 'error', 'message': 'Пакет не найден'}), 404
        return jsonify({'status': 'success', 'reverted': n, 'message': f'Откачено изменений: {n}'})
    except Exception as e:
        db.rollback()
        return api_error(e)


# ── точки восстановления ─────────────────────────────────────────────────────
@bp.route('/api/admin/restore-points')
def list_restore_points():
    db = get_db()
    rows = db.execute(
        'SELECT id, name, created_at, last_change_id, author, note FROM restore_point ORDER BY id DESC'
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@bp.route('/api/admin/restore-points', methods=['POST'])
def add_restore_point():
    db = get_db()
    data = request.get_json(silent=True) or {}
    name = (data.get('name') or '').strip()
    if not name:
        return jsonify({'status': 'error', 'message': 'Укажите название точки'}), 400
    try:
        rp_id = create_restore_point(db, name, author=_author(), note=data.get('note'))
        return jsonify({'status': 'success', 'id': rp_id})
    except Exception as e:
        db.rollback()
        return api_error(e)


@bp.route('/api/admin/restore-points/<int:rp_id>/rollback', methods=['POST'])
def rollback_restore_point(rp_id):
    db = get_db()
    denied = _no_undo_right(db, 'id > (SELECT last_change_id FROM restore_point WHERE id=?)', rp_id)
    if denied:
        return denied
    try:
        n = rollback_to(db, rp_id, author=_author())
        return jsonify({'status': 'success', 'message': f'Откачено изменений: {n}', 'reverted': n})
    except Exception as e:
        db.rollback()
        return api_error(e)
