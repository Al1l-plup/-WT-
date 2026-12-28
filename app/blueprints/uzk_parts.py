"""Парты УЗК на день (app/uzk_parts.py): блок «Парты на сегодня» в форме «Зафиксировать дефект».

* GET  /api/uzk/parts   — парты брендов: кто взял сегодня, что проверено за неделю; люди и настройки (app/uzk_shift.py).
* POST /api/uzk/parts   — {brand_id, part, action: take | done | undone | drop}; в ответе — новое состояние.
* POST /api/uzk/absent  — {worker_id, on}: отметить «Не вышел» или вернуть человека.
* POST /api/uzk/give    — {brand_id, part, worker_id}: отдать свободный парт человеку.
* POST /api/uzk/share   — {brand_id, people: [id]}: раздать свободные парты бренда поровну.
* POST /api/uzk/rules   — {by, seniors, split}: настройки (старший УЗК).
* GET  /api/uzk/summary?day=2026-12-25 — итог смены готовым текстом.
Всё это — только для УЗК (отдел ОТК), остальным отделам сервер отвечает 403.
"""
from datetime import date

from flask import Blueprint, jsonify, request, session

from app import uzk_parts, uzk_shift
from app.blueprints import weld_map3d
from app.db import get_db
from app.errors import api_error
from app.permissions import sees_uzk_parts

bp = Blueprint('uzk_parts', __name__)

ACTIONS = ('take', 'done', 'undone', 'drop')


@bp.before_request
def _uzk_only():
    if not sees_uzk_parts(session.get('dept')):
        return jsonify({'status': 'error', 'message': 'Парты видит только УЗК'}), 403
    return None


def _who():
    return session.get('uid'), session.get('dept')


def _state(db):
    uid, dept = _who()
    return {**uzk_parts.board(db, uid), **uzk_shift.board(db, uid, dept)}


def _body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _save(change):
    """change(db) → ошибка либо (ошибка, что получилось). Одна запись за раз: двое не раздадут один парт."""
    db = get_db()
    try:
        db.execute('BEGIN IMMEDIATE')
        res = change(db)
        error, note = res if isinstance(res, tuple) else (res, '')
        db.rollback() if error else db.commit()
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    if error:
        return jsonify({'status': 'error', 'message': error, **_state(db)}), 409
    return jsonify({'status': 'success', 'note': note, **_state(db)})


@bp.route('/api/uzk/parts')
def parts():
    return jsonify({'status': 'success', **_state(get_db())})


@bp.route('/api/uzk/parts', methods=['POST'])
def parts_change():
    uid, _dept = _who()
    data = _body()
    brand_id, part, action = data.get('brand_id'), data.get('part'), data.get('action')
    if type(brand_id) is not int or type(part) is not int or action not in ACTIONS:
        return jsonify({'status': 'error', 'message': 'Укажите бренд, парт и действие'}), 400
    return _save(lambda db: uzk_parts.change(db, uid, brand_id, part, action))


def _manage(change):
    uid, dept = _who()
    if not uzk_shift.can_manage(get_db(), uid, dept):
        return jsonify({'status': 'error', 'message': 'Это может только старший УЗК'}), 403
    return _save(change)


@bp.route('/api/uzk/absent', methods=['POST'])
def absent():
    data = _body()
    worker_id, on = data.get('worker_id'), data.get('on')
    if type(worker_id) is not int or type(on) is not bool:
        return jsonify({'status': 'error', 'message': 'Укажите специалиста'}), 400
    return _manage(lambda db: uzk_shift.absent(db, session.get('uid'), worker_id, on))


@bp.route('/api/uzk/give', methods=['POST'])
def give():
    data = _body()
    ids = [data.get(k) for k in ('brand_id', 'part', 'worker_id')]
    if any(type(x) is not int for x in ids):
        return jsonify({'status': 'error', 'message': 'Укажите парт и специалиста'}), 400
    return _manage(lambda db: uzk_shift.give(db, *ids))


@bp.route('/api/uzk/share', methods=['POST'])
def share():
    data = _body()
    brand_id, ids = data.get('brand_id'), data.get('people')
    if type(brand_id) is not int or not isinstance(ids, list) or any(type(x) is not int for x in ids):
        return jsonify({'status': 'error', 'message': 'Укажите бренд и специалистов'}), 400
    return _manage(lambda db: uzk_shift.share(db, brand_id, ids))


@bp.route('/api/uzk/rules', methods=['POST'])
def rules():
    uid, dept = _who()
    if not uzk_shift.is_senior(get_db(), uid, dept):
        return jsonify({'status': 'error', 'message': 'Настройки меняет старший УЗК'}), 403
    data = _body()
    return _save(lambda db: uzk_shift.save_rules(db, data))


@bp.route('/api/uzk/summary')
def summary():
    try:
        day = date.fromisoformat(request.args.get('day') or date.today().isoformat())
    except ValueError:
        return jsonify({'status': 'error', 'message': 'Проверьте дату'}), 400
    db = get_db()
    totals, defects = weld_map3d.shift_data(db, day)
    return jsonify({'status': 'success', 'day': day.isoformat(), 'today': date.today().isoformat(),
                    'text': uzk_shift.summary(db, day, totals, defects)})
