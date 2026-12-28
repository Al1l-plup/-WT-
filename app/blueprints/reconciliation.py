"""«Сверка» — потеряшки и противоречия данных относительно Weld Balance.

WB — единственный источник станции точки и пистолета (app/wb_source.py). Здесь —
всё, что не сходится; это запрос ИТО на рассмотрение: статус, ответственный,
комментарий. Видят все отделы — работа базы прозрачна (права: app/permissions.py,
раздел 'reconciliation': просмотр всем, изменение — ИТО/WeldTeam/админ).

Наполняется и закрывается автоматически (rebuild_issues) при старте, после сохранения
документов Редактора и при открытии страницы; решения ИТО при этом не затираются.
"""
import json
import sqlite3

from flask import Blueprint, current_app, jsonify, render_template, request, session

from app import gun_view
from app.db import get_db
from app.errors import api_error
from app.wb_source import (
    ISSUE_HELP,
    ISSUE_KINDS,
    ISSUE_STATUSES,
    OPEN_ISSUE_STATUSES,
    IssueRows,
    open_issue_count,
    rebuild_issues,
    record_station_history,
    run_wb_sync,
    wb_health,
)

bp = Blueprint('reconciliation', __name__)


def _can_edit():
    return bool(session.get('is_admin')) or session.get('dept') in ('ИТО', 'WeldTeam')


@bp.route('/reconciliation')
def reconciliation_page():
    return render_template('reconciliation.html')


@bp.route('/api/wb-issues')
def list_issues():
    """Список строк Сверки (перед выдачей — пересборка, чтобы было актуально; заодно
    история станций WB видит изменения, внесённые мимо Редактора)."""
    db = get_db()
    try:
        db.execute('BEGIN IMMEDIATE')   # открыли несколько человек сразу — пересборка по очереди
        record_station_history(db)
        rebuild_issues(db)
        db.commit()
    except sqlite3.OperationalError as e:
        db.rollback()
        if 'locked' not in str(e):      # база занята другим — отдаём прошлую пересборку
            return api_error(e)
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
    status = request.args.get('status', 'open')
    where, params = '', []
    if status == 'open':
        where = f"WHERE i.status IN ({','.join('?' * len(OPEN_ISSUE_STATUSES))})"
        params = list(OPEN_ISSUE_STATUSES)
    elif status in ISSUE_STATUSES:
        where, params = 'WHERE i.status = ?', [status]
    rows = db.execute(f"""
        SELECT i.id, i.kind, i.model_code, i.spot_number, COALESCE(i.g_num, g.g_num) AS g_num, i.gun_id,
               i.defect_id, i.wb_station, i.details, i.where_found, i.rows_count, i.status,
               i.assignee_id, i.comment, i.first_seen, i.resolved_at,
               TRIM(COALESCE(w.surname,'') || ' ' || COALESCE(w.name,'')) AS assignee_name
        FROM wb_issue i
        LEFT JOIN gun g ON g.UniqueID = i.gun_id
        LEFT JOIN worker w ON w.UniqueID = i.assignee_id
        {where}
        ORDER BY CASE i.status WHEN 'new' THEN 0 WHEN 'in_review' THEN 1 WHEN 'assigned' THEN 2
                               WHEN 'accepted' THEN 3 ELSE 4 END,
                 i.kind, i.model_code, i.spot_number, i.g_num""", params).fetchall()
    ph = ','.join('?' * len(OPEN_ISSUE_STATUSES))
    by_kind = {k: n for k, n in db.execute(
        f'SELECT kind, COUNT(*) FROM wb_issue WHERE status IN ({ph}) GROUP BY kind', OPEN_ISSUE_STATUSES)}
    engineers = db.execute("SELECT UniqueID, TRIM(surname || ' ' || COALESCE(name,'')) AS name FROM worker "
                           "WHERE department='ИТО' AND is_active=1 ORDER BY surname").fetchall()
    # где исправлять: место для группировки и документы Редактора со строками проблемы
    index, issues = IssueRows(db), []
    seen = set(gun_view.issue_kinds(ISSUE_KINDS))       # УЗК — без строк о самих клещах
    by_kind = {k: n for k, n in by_kind.items() if k in seen}
    for r in rows:
        if r['kind'] not in seen:
            continue
        it = dict(r)
        found = index.rows(it)
        it['cluster'], it['targets'] = index.cluster(it, found), index.targets(found)
        issues.append(gun_view.issue(it))
    # jsonify сортирует ключи словарей — порядок статусов «по ходу разбора» отдаём списком
    return jsonify({'issues': issues, 'help': {k: v for k, v in ISSUE_HELP.items() if k in seen},
                    'kinds': {k: v for k, v in ISSUE_KINDS.items() if k in seen},
                    'statuses': ISSUE_STATUSES, 'status_order': list(ISSUE_STATUSES),
                    'open_by_kind': by_kind, 'open_total': sum(by_kind.values()),
                    'engineers': [dict(e) for e in engineers], 'can_edit': _can_edit(),
                    'health': wb_health(db), 'sync': _sync_view(current_app.config.get('WB_SYNC_LAST'))})


def _sync_view(res):
    """Итог последней синхронизации с WB. Тексты ошибок — только тем, кто разбирает
    Сверку (ИТО/WeldTeam/админ): остальным достаточно «не удалась»."""
    if not res:
        return None
    out = {k: res.get(k) for k in ('ok', 'at', 'trigger', 'relinked', 'relink_failed',
                                   'stations_updated', 'errors_total')}
    if _can_edit():
        out['errors'] = res.get('errors') or []
    return out


@bp.route('/api/wb-issues/sync', methods=['POST'])
def sync_now():
    """«Синхронизировать сейчас»: то же, что при старте сервера (довязка G, станции, Сверка)."""
    if not _can_edit():
        return jsonify({'status': 'error', 'message': 'Запускать синхронизацию может ИТО'}), 403
    res = run_wb_sync(current_app.config['DB_PATH'], audit=current_app.config.get('AUDIT_ENABLED', True),
                      trigger=session.get('uname') or 'вручную')
    current_app.config['WB_SYNC_LAST'] = res
    (current_app.logger.info if res['ok'] else current_app.logger.warning)('Синхронизация с WB: %s', res)
    return jsonify({'status': 'success' if res['ok'] else 'error', 'sync': _sync_view(res),
                    'health': wb_health(get_db())})


@bp.route('/api/wb-issues/summary')
def issues_summary():
    """Счётчик открытых строк Сверки (для навигации) — без пересборки, дёшево."""
    return jsonify({'open': open_issue_count(get_db(), gun_view.issue_kinds(ISSUE_KINDS))})


def _issue_patch(db, data):
    """Проверенные правки строки Сверки → (['col=?', …], [значения]); ошибка → ValueError."""
    sets, vals = [], []
    if 'status' in data:
        if data['status'] not in ISSUE_STATUSES or data['status'] == 'resolved':
            raise ValueError('«Исправлено» ставится само, когда данные сошлись')
        sets.append('status=?'); vals.append(data['status'])
    if 'comment' in data:
        sets.append('comment=?'); vals.append((data.get('comment') or '').strip()[:1000] or None)
    if 'assignee_id' in data:
        aid = data.get('assignee_id') or None
        if aid is not None and not db.execute('SELECT 1 FROM worker WHERE UniqueID=? AND is_active=1',
                                              (int(aid),)).fetchone():
            raise ValueError('Сотрудник не найден')
        sets.append('assignee_id=?'); vals.append(int(aid) if aid else None)
    if not sets:
        raise ValueError('Нечего менять')
    return sets, vals


@bp.route('/api/wb-issues/<int:issue_id>', methods=['PUT'])
def update_issue(issue_id):
    """ИТО: статус / ответственный / комментарий строки Сверки."""
    if not _can_edit():
        return jsonify({'status': 'error', 'message': 'Разбирать Сверку может ИТО'}), 403
    db = get_db()
    if not db.execute('SELECT 1 FROM wb_issue WHERE id=?', (issue_id,)).fetchone():
        return jsonify({'status': 'error', 'message': 'Строка Сверки не найдена'}), 404
    try:
        sets, vals = _issue_patch(db, request.json or {})
    except ValueError as e:
        return jsonify({'status': 'error', 'message': str(e)}), 400
    try:
        db.execute(f'UPDATE wb_issue SET {", ".join(sets)} WHERE id=?', (*vals, issue_id))
        db.commit()
        return jsonify({'status': 'success'})
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)


@bp.route('/api/wb-issues/bulk', methods=['PUT'])
def update_issues_bulk():
    """ИТО: статус / ответственный / комментарий сразу для группы строк Сверки
    ({'ids': [...], …}). «Исправленные» не трогаем — они закрыты самими данными."""
    if not _can_edit():
        return jsonify({'status': 'error', 'message': 'Разбирать Сверку может ИТО'}), 403
    data = request.json or {}
    ids = [int(i) for i in data.get('ids') or [] if str(i).isdigit()]
    if not ids:
        return jsonify({'status': 'error', 'message': 'Не выбраны строки Сверки'}), 400
    db = get_db()
    try:
        sets, vals = _issue_patch(db, data)
    except ValueError as e:
        return jsonify({'status': 'error', 'message': str(e)}), 400
    try:
        cur = db.execute(f"UPDATE wb_issue SET {', '.join(sets)} WHERE status != 'resolved' "
                         'AND id IN (SELECT value FROM json_each(?))', (*vals, json.dumps(ids)))
        db.commit()
        return jsonify({'status': 'success', 'updated': cur.rowcount})
    except Exception as e:  # noqa: BLE001
        db.rollback()
        return api_error(e)
