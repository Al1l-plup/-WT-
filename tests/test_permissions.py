"""Ролевой доступ по отделам (RBAC) и админ-панель.

Матрица: WeldTeam — всё; ИТО — видит все вкладки, правит Редактор+Обзор; ОТК —
видит всё, фиксирует дефекты; Производство/ОТО — только просмотр; админ (по почте)
— всё + Пользователи. /api/me.pages — список доступных страниц.
"""
ADMIN_EMAIL = 'al.galimov@astana-motors.kz'


# ── WeldTeam: полный доступ ───────────────────────────────────────────────────
def test_weldteam_full_access(register_client):
    c = register_client(department='WeldTeam')
    me = c.get('/api/me').get_json()
    assert me['readonly'] is False and me['is_admin'] is False and me['can_edit_docs'] is True
    assert set(me['pages']) >= {'/', '/maintenance', '/defects', '/analytics',
                                '/workers', '/explorer', '/admin', '/history'}
    assert '/users' not in me['pages']            # не админ — панели пользователей нет
    assert c.get('/maintenance').status_code == 200
    # запись разрешена везде
    assert c.post('/api/admin/table/gun', json={'values': {'g_num': 90101, 'gun_type': 'X'}}).status_code == 200


# ── ИТО: видит все вкладки, правит Редактор + Обзор ──────────────────────────
def test_ito_views_all_edits_editor(register_client):
    c = register_client(department='ИТО')
    me = c.get('/api/me').get_json()
    assert me['readonly'] is False and me['can_edit_docs'] is True
    # видит все основные вкладки (не только Редактор/Обзор), кроме ТО: замеры и уставки клещей только у WeldTeam
    assert '/maintenance' not in me['pages'] and c.get('/maintenance').status_code in (302, 403)
    assert set(me['pages']) >= {'/', '/defects', '/analytics',
                                '/workers', '/explorer', '/admin', '/history'}
    assert '/users' not in me['pages']
    # ранее закрытые вкладки теперь открываются в режиме просмотра
    assert c.get('/defects').status_code == 200
    assert c.get('/analytics').status_code == 200
    # запись в Редакторе и Обзоре разрешена
    assert c.post('/api/admin/table/gun', json={'values': {'g_num': 90102, 'gun_type': 'X'}}).status_code == 200
    assert c.put('/api/explorer/gun/1', json={'values': {'gun_type': 'ITO'}}).status_code == 200
    # запись в чужой области (Дефекты) запрещена — только просмотр
    assert c.post('/api/defects/register', json={'model_id': 1, 'spot_number': 1, 'problem_code': 'CR'}).status_code == 403


# ── ОТК: видит всё, фиксирует дефекты, остальное — просмотр ──────────────────
def test_otk_defects_only(register_client):
    c = register_client(department='ОТК')
    me = c.get('/api/me').get_json()
    assert me['readonly'] is False and me['can_edit_docs'] is False   # запись только в Дефекты
    assert '/maintenance' not in me['pages'] and '/admin' in me['pages']
    assert c.get('/maintenance').status_code in (302, 403) and c.get('/admin').status_code == 200
    # фиксация дефекта разрешена (не 403 от щита; создаётся запись)
    assert c.post('/api/defects/register_manual', json={'g_num': 90777, 'problem_code': 'CR'}).status_code == 200
    # остальные области — только чтение (403 от щита прав)
    assert c.post('/api/admin/table/gun', json={'values': {'g_num': 90103, 'gun_type': 'X'}}).status_code == 403
    assert c.post('/api/maintenance', json={}).status_code == 403
    assert c.put('/api/explorer/gun/1', json={'values': {'gun_type': 'x'}}).status_code == 403
    # встроенный редактор фактов — только чтение (раздел «Редактор» = r)
    assert c.get('/api/admin/doc/defects').status_code == 200
    assert c.post('/api/admin/doc/defects/batch', json={'changes': []}).status_code == 403


def test_proizvodstvo_defects_chain_only(register_client):
    """Производство участвует в цепочке дефектов (запись в Дефекты есть), но НЕ регистрирует
    (это ОТК) и не правит другие разделы."""
    c = register_client(department='Производство')
    me = c.get('/api/me').get_json()
    assert me['readonly'] is False and me['can_edit_docs'] is False        # есть запись в Дефекты
    assert c.post('/api/admin/table/gun', json={'values': {'g_num': 90104, 'gun_type': 'X'}}).status_code == 403
    # регистрировать дефекты может только ОТК
    assert c.post('/api/defects/register_manual', json={'g_num': 90105, 'problem_code': 'CR'}).status_code == 403


def test_oto_defects_chain_only(register_client):
    """ОТО — исполнитель по оборудованию: запись в Дефекты есть, регистрация/прочее — нет."""
    c = register_client(department='ОТО')
    me = c.get('/api/me').get_json()
    assert me['readonly'] is False and me['can_edit_docs'] is False
    assert '/maintenance' not in me['pages']
    assert set(me['pages']) >= {'/', '/defects', '/analytics', '/explorer', '/admin', '/history'}
    assert c.get('/defects').status_code == 200                       # просмотр открыт
    assert c.post('/api/defects/register_manual', json={'g_num': 90106, 'problem_code': 'CR'}).status_code == 403
    assert c.post('/api/admin/table/gun', json={'values': {'g_num': 90107, 'gun_type': 'X'}}).status_code == 403


# ── Панель пользователей — только админ ──────────────────────────────────────
def test_useradmin_only_for_admin(register_client):
    weld = register_client(department='WeldTeam')
    assert weld.get('/users').status_code == 403
    assert weld.get('/api/admin/users').status_code == 403

    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL, surname='Галимов', name='Алибек')
    me = admin.get('/api/me').get_json()
    assert me['is_admin'] is True and me['role'] == 'admin' and '/users' in me['pages']
    assert admin.get('/users').status_code == 200
    data = admin.get('/api/admin/users').get_json()
    assert 'departments' in data and any(u['login'] == ADMIN_EMAIL for u in data['users'])


# ── Сброс пароля: временный + принудительная смена ───────────────────────────
def test_password_reset_flow(app, register_client):
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    register_client(department='ОТК', login='otk1@weldteam.kz')  # целевой пользователь
    uid = next(u['UniqueID'] for u in admin.get('/api/admin/users').get_json()['users']
               if u['login'] == 'otk1@weldteam.kz')

    r = admin.post(f'/api/admin/users/{uid}/reset-password')
    body = r.get_json()
    assert r.status_code == 200 and body['login'] == 'otk1@weldteam.kz'
    temp = body['temp_password']
    assert temp and len(temp) >= 8

    # старый пароль больше не работает
    fresh = app.test_client()
    assert fresh.post('/login', data={'login': 'otk1@weldteam.kz', 'password': 'test1234'}).status_code == 200  # рендер формы с ошибкой
    assert fresh.get('/api/me').status_code == 401  # вход не выполнен

    # вход по временному → принудительная смена пароля
    r = fresh.post('/login', data={'login': 'otk1@weldteam.kz', 'password': temp})
    assert r.status_code == 302 and '/change-password' in r.headers['Location']
    assert fresh.get('/api/me').get_json()['must_change'] is True
    # до смены пароля другие разделы закрыты
    assert fresh.get('/explorer').status_code == 302  # редирект на смену пароля
    # сменил пароль → доступ восстановлен, флаг снят
    r = fresh.post('/change-password', data={'password': 'newpass1', 'password2': 'newpass1'})
    assert r.status_code == 302
    assert fresh.get('/api/me').get_json()['must_change'] is False


def test_non_admin_cannot_reset(register_client):
    weld = register_client(department='WeldTeam')
    assert weld.post('/api/admin/users/1/reset-password').status_code == 403


# ── Передача админских прав ──────────────────────────────────────────────────
def test_admin_grant_and_revoke_admin(register_client):
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    register_client(department='Производство', login='worker1@weldteam.kz')
    uid = next(u['UniqueID'] for u in admin.get('/api/admin/users').get_json()['users']
               if u['login'] == 'worker1@weldteam.kz')
    # выдать админские права
    assert admin.put(f'/api/admin/users/{uid}', json={'role': 'admin'}).status_code == 200
    assert next(u['role'] for u in admin.get('/api/admin/users').get_json()['users']
                if u['UniqueID'] == uid) == 'admin'
    # снять
    assert admin.put(f'/api/admin/users/{uid}', json={'role': 'user'}).status_code == 200
    assert next(u['role'] for u in admin.get('/api/admin/users').get_json()['users']
                if u['UniqueID'] == uid) == 'user'


def test_root_admin_role_locked(register_client):
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    root = next(u for u in admin.get('/api/admin/users').get_json()['users'] if u['login'] == ADMIN_EMAIL)
    assert root['is_root'] is True
    r = admin.put(f"/api/admin/users/{root['UniqueID']}", json={'role': 'user'})
    assert r.status_code == 400 and 'корнев' in r.get_json()['message'].lower()


def test_non_admin_cannot_change_role(register_client):
    weld = register_client(department='WeldTeam')          # WeldTeam ≠ админ (не ADMIN_EMAIL)
    assert weld.put('/api/admin/users/1', json={'role': 'admin'}).status_code == 403


def test_admin_cannot_be_deactivated(register_client):
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    uid = next(u['UniqueID'] for u in admin.get('/api/admin/users').get_json()['users']
               if u['login'] == ADMIN_EMAIL)
    r = admin.put(f'/api/admin/users/{uid}', json={'is_active': False})
    assert r.status_code == 400 and 'админ' in r.get_json()['message'].lower()
