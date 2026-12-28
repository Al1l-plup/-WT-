"""Панель администратора: управление учётными записями.

Доступна только админу (session.is_admin — по ADMIN_EMAIL/роли; гейт в create_app).
Пароли в открытом виде НЕ хранятся и НЕ показываются (только хеши). Вместо «просмотра
пароля» админ его сбрасывает: система генерирует одноразовый ВРЕМЕННЫЙ пароль, показывает
его админу один раз, а пользователь обязан задать свой при следующем входе.
"""
import secrets
import string

from flask import Blueprint, current_app, jsonify, render_template, request, session
from werkzeug.security import generate_password_hash

from app import defect_flow as df
from app import studs as st
from app import uzk_shift
from app.constants import DEPARTMENTS, ZONE_DEPTS
from app.db import get_db
from app.errors import api_error
from app.notifications import AREA_ROLES
from app.permissions import sees_uzk_parts

bp = Blueprint('admin_users', __name__)

# Без похожих символов (0/O, 1/l/I) — временный пароль диктуют/переписывают вручную.
_TEMP_ALPHABET = string.ascii_lowercase.replace('l', '') + '23456789'


def _gen_temp_password(n: int = 10) -> str:
    return ''.join(secrets.choice(_TEMP_ALPHABET) for _ in range(n))


def _admin_email() -> str:
    return (current_app.config.get('ADMIN_EMAIL') or '').lower()


@bp.route('/users')
def users_page():
    return render_template('users.html')


@bp.route('/api/admin/users')
def list_users():
    db = get_db()
    rows = db.execute("""
        SELECT UniqueID, surname, name, father_name, position, department,
               login, email, role, is_active, must_change_password, start_date, area_role, stud_line, stud_tools, stud_delete,
               CASE WHEN tg_chat_id IS NOT NULL AND tg_chat_id <> '' THEN 1 ELSE 0 END AS tg_connected
        FROM worker
        WHERE login IS NOT NULL AND login <> ''
        ORDER BY is_active DESC, department, surname
    """).fetchall()
    admin_email = _admin_email()
    seniors = uzk_shift.rules(db)['seniors']
    users = []
    for r in rows:
        d = dict(r)
        # корневой админ (по почте) всегда админ — его роль менять/снимать нельзя
        d['is_root'] = (d.get('login') or '').lower() == admin_email
        d['uzk_senior'] = d['UniqueID'] in seniors
        d['areas'] = df.worker_areas_map(db, d['UniqueID'])   # {brand_id: [участки]}
        users.append(d)
    # Сотрудники без входа на сайт (справочник «Сотрудники»): им Telegram подключают ссылкой-
    # приглашением от администратора — для операторов без почты.
    staff = []
    for r in db.execute("""
        SELECT UniqueID, surname, name, father_name, position, department,
               COALESCE(is_active, 1) AS is_active, area_role,
               CASE WHEN tg_chat_id IS NOT NULL AND tg_chat_id <> '' THEN 1 ELSE 0 END AS tg_connected
        FROM worker
        WHERE login IS NULL OR login = ''
        ORDER BY COALESCE(is_active, 1) DESC, department, surname
    """).fetchall():
        d = dict(r)
        d['areas'] = df.worker_areas_map(db, d['UniqueID'])
        staff.append(d)
    return jsonify({'departments': DEPARTMENTS, 'zone_depts': list(ZONE_DEPTS), 'users': users, 'staff': staff,
                    'area_roles': AREA_ROLES, 'areas_ref': df.brands_with_areas(db),
                    'stud_lines': st.SOURCES,          # участок шпилек: источник записей оператора
                    'tg_available': bool(current_app.config.get('TG_BOT_TOKEN')
                                         and current_app.config.get('TG_BOT_USERNAME'))})


@bp.route('/api/admin/staff', methods=['POST'])
def add_staff():
    """Сотрудник без входа на сайт — только Telegram (оператор без почты): ФИО, отдел, роль.
    Зоны — отдельно (/areas), Telegram — ссылкой-приглашением (/tg-invite)."""
    data = request.get_json(silent=True) or {}
    surname, name = (data.get('surname') or '').strip(), (data.get('name') or '').strip()
    dept = data.get('department') or 'Производство'
    role = data.get('area_role') or None
    if not surname or not name:
        return jsonify({'status': 'error', 'message': 'Укажите фамилию и имя'}), 400
    if len(surname) > 20 or len(name) > 100:
        return jsonify({'status': 'error', 'message': 'Слишком длинные фамилия или имя'}), 400
    if dept not in DEPARTMENTS:
        return jsonify({'status': 'error', 'message': 'Неизвестный отдел'}), 400
    if role is not None and role not in AREA_ROLES:
        return jsonify({'status': 'error', 'message': 'Роль: начальник участка, мастер или оператор'}), 400
    db = get_db()
    try:
        wid = db.execute("INSERT INTO worker (surname, name, father_name, position, department, email, password, "
                         "start_date, is_active, area_role) VALUES (?,?,?,?,?,'','',DATE('now'),1,?)",
                         (surname, name, (data.get('father_name') or '').strip()[:100],
                          AREA_ROLES.get(role, ''), dept, role)).lastrowid
        db.commit()
    except Exception as e:
        db.rollback()
        return api_error(e)
    return jsonify({'status': 'success', 'id': wid})


@bp.route('/api/admin/users/<int:uid>/tg-invite', methods=['POST'])
def tg_invite(uid):
    """Ссылка-приглашение в бота для сотрудника: человек открывает её у себя в Telegram и
    нажимает Start — уведомления подключены, вход на сайт не нужен. Код одноразовый; новая
    ссылка отменяет прежнюю."""
    username = current_app.config.get('TG_BOT_USERNAME')
    if not (current_app.config.get('TG_BOT_TOKEN') and username):
        return jsonify({'status': 'error', 'message': 'Бот Telegram не настроен на сервере'}), 503
    db = get_db()
    if not _get_user(db, uid):
        return jsonify({'status': 'error', 'message': 'Сотрудник не найден'}), 404
    code = secrets.token_urlsafe(8)
    db.execute('UPDATE worker SET tg_link_code=? WHERE UniqueID=?', (code, uid))
    db.commit()
    return jsonify({'status': 'success', 'link': f'https://t.me/{username}?start={code}'})


@bp.route('/api/admin/users/<int:uid>/tg-unlink', methods=['POST'])
def tg_unlink_user(uid):
    """Отключить Telegram сотруднику (сменил телефон, уволился, ссылку открыл не тот человек)."""
    db = get_db()
    if not _get_user(db, uid):
        return jsonify({'status': 'error', 'message': 'Сотрудник не найден'}), 404
    db.execute('UPDATE worker SET tg_chat_id=NULL, tg_link_code=NULL WHERE UniqueID=?', (uid,))
    db.commit()
    return jsonify({'status': 'success'})


@bp.route('/api/areas')
def areas():
    """Справочник участков по брендам (для формы зон ответственности)."""
    return jsonify(df.brands_with_areas(get_db()))


@bp.route('/api/admin/users/<int:uid>/areas', methods=['PUT'])
def set_user_areas(uid):
    """Назначить зоны ответственности сотруднику: {areas: {brand_id: [участки]}}."""
    db = get_db()
    if not _get_user(db, uid):
        return jsonify({'status': 'error', 'message': 'Пользователь не найден'}), 404
    amap, unknown = df.clean_zone_map(db, (request.get_json(silent=True) or {}).get('areas') or {})
    if unknown:
        return jsonify({'status': 'error', 'message': 'Неизвестные участки: ' + ', '.join(unknown)}), 400
    try:
        df.set_worker_areas(db, uid, amap)
        db.commit()
        return jsonify({'status': 'success', 'areas': df.worker_areas_map(db, uid)})
    except Exception as e:
        db.rollback()
        return api_error(e)


def _get_user(db, uid):
    return db.execute('SELECT UniqueID, login, role, is_active FROM worker WHERE UniqueID=?',
                      (uid,)).fetchone()


@bp.route('/api/admin/users/<int:uid>/reset-password', methods=['POST'])
def reset_password(uid):
    """Сбросить пароль: выдать одноразовый временный, пользователь сменит его при входе."""
    db = get_db()
    u = _get_user(db, uid)
    if not u:
        return jsonify({'status': 'error', 'message': 'Пользователь не найден'}), 404
    temp = _gen_temp_password()
    try:
        db.execute('UPDATE worker SET password=?, must_change_password=1 WHERE UniqueID=?',
                   (generate_password_hash(temp), uid))
        db.commit()
    except Exception as e:
        db.rollback()
        return api_error(e)
    # временный пароль возвращается ОДИН раз — в БД он уже только хешем
    return jsonify({'status': 'success', 'login': u['login'], 'temp_password': temp})


@bp.route('/api/admin/users/<int:uid>', methods=['PUT'])
def update_user(uid):
    """Сменить отдел / активность / роль аккаунта / роль на участке / участок шпилек (доступ
    раздаёт отдел; роль admin — передача админских прав другому пользователю). Корневой
    админ (по ADMIN_EMAIL) всегда остаётся админом — его роль здесь менять нельзя."""
    db = get_db()
    u = _get_user(db, uid)
    if not u:
        return jsonify({'status': 'error', 'message': 'Пользователь не найден'}), 404
    data = request.get_json(silent=True) or {}
    is_root = (u['login'] or '').lower() == _admin_email()

    if 'is_active' in data:
        active = 1 if data['is_active'] else 0
        if not active and is_root:
            return jsonify({'status': 'error', 'message': 'Нельзя деактивировать админский аккаунт'}), 400
        db.execute('UPDATE worker SET is_active=? WHERE UniqueID=?', (active, uid))

    if 'department' in data:
        dept = data['department']
        if dept not in DEPARTMENTS:
            return jsonify({'status': 'error', 'message': 'Неизвестный отдел'}), 400
        db.execute('UPDATE worker SET department=? WHERE UniqueID=?', (dept, uid))

    if 'role' in data:
        role = data['role']
        if role not in ('admin', 'user'):
            return jsonify({'status': 'error', 'message': 'Роль: admin или user'}), 400
        if is_root:
            return jsonify({'status': 'error', 'message': 'Роль корневого админа (по почте) менять нельзя'}), 400
        db.execute('UPDATE worker SET role=? WHERE UniqueID=?', (role, uid))

    if 'area_role' in data:
        # Роль на участке — что человеку приходит в Telegram (app/notifications.py): начальник
        # участка — всё о зонах, мастер — входящие и напоминания, оператор — дефекты своих станций.
        # Пусто — роли нет. Сами зоны задаются отдельно — /api/admin/users/<id>/areas.
        role = data['area_role'] or None
        if role is not None and role not in AREA_ROLES:
            return jsonify({'status': 'error', 'message': 'Роль: начальник участка, мастер или оператор'}), 400
        db.execute('UPDATE worker SET area_role=? WHERE UniqueID=?', (role, uid))

    if 'stud_line' in data:
        # Участок шпилек (коды FL / TRIM, на экране BS / GA) — источник записей этого оператора в «Шпильки» → «Журнал»
        line = data['stud_line'] or None
        if line is not None and line not in st.SOURCES:
            return jsonify({'status': 'error', 'message': 'Участок шпилек: ' + ' или '.join(st.SOURCES.values())}), 400
        db.execute('UPDATE worker SET stud_line=? WHERE UniqueID=?', (line, uid))

    # Личный доступ в «Журнале» шпилек: кнопки (объём, Excel, PDF) и удаление записей. У админа есть всегда.
    for right in ('stud_tools', 'stud_delete'):
        if right in data:
            db.execute(f'UPDATE worker SET {right}=? WHERE UniqueID=?', (1 if data[right] else 0, uid))

    if 'uzk_senior' in data:                                  # старший УЗК: «Настройка» партов (app/uzk_shift.py)
        dept = db.execute('SELECT department FROM worker WHERE UniqueID=?', (uid,)).fetchone()[0]
        if data['uzk_senior'] and not sees_uzk_parts(dept):
            db.rollback()
            return jsonify({'status': 'error', 'message': 'Старшим назначают специалиста УЗК'}), 400
        uzk_shift.set_senior(db, uid, bool(data['uzk_senior']))

    try:
        db.commit()
    except Exception as e:
        db.rollback()
        return api_error(e)
    # если админ сменил СВОЙ отдел — обновим сессию, чтобы навигация не рассинхронилась
    if uid == session.get('uid') and 'department' in data:
        session['dept'] = data['department']
    return jsonify({'status': 'success'})
