"""«Шпильки» → «Журнал»: кнопки («Объём производства», «Выгрузка в Excel», «Отчёт PDF»), загрузка прошлых недель и удаление
записей — только администратору и тем, кому он дал доступ на «Пользователях» (просьба 2026-12-22). Два права на
человека: worker.stud_tools и worker.stud_delete. Скрытая кнопка — не защита: отказывает и сервер."""
import datetime as dt
import sqlite3
from pathlib import Path

import pytest

from tests.conftest import studs_js
from tests.test_studs import ADMIN_EMAIL, _post_record

ROOT = Path(__file__).resolve().parents[1]
WEEK = '{0}-W{1:02d}'.format(*dt.date.today().isocalendar())
TOOLS = [('get', '/api/studs/volumes', {}), ('put', '/api/studs/volumes', {'json': {'items': []}}),
         ('get', '/api/studs/export.xlsx', {}), ('get', f'/api/studs/report?days={dt.date.today()}', {}),
         ('post', '/api/studs/history', {})]


@pytest.fixture
def boss(register_client):
    return register_client(department='WeldTeam', login=ADMIN_EMAIL)


def _uid(app, login):
    con = sqlite3.connect(app.config['DB_PATH'])
    try:
        return con.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]
    finally:
        con.close()


def _codes(c):
    return [getattr(c, m)(url, **kw).status_code for m, url, kw in TOOLS]


@pytest.mark.parametrize('dept', ['Производство', 'ОТК', 'ИТО', 'ОТО', 'WeldTeam'])
def test_buttons_need_access_whatever_the_department(app, boss, register_client, dept):
    c = register_client(department=dept, login='man@weldteam.kz')
    assert _codes(c) == [403] * 5
    assert 'администратор' in c.get('/api/studs/volumes').get_json()['message']
    cat = c.get('/api/studs/catalog').get_json()
    assert cat['can_tools'] is False and cat['can_delete'] is False
    # доступ дан — действует сразу, без нового входа; удалять он по-прежнему не может
    url = f"/api/admin/users/{_uid(app, 'man@weldteam.kz')}"
    assert boss.put(url, json={'stud_tools': True}).status_code == 200
    assert _codes(c) == [200, 200, 200, 200, 400]                       # 400 — не приложен файл Excel
    cat = c.get('/api/studs/catalog').get_json()
    assert cat['can_tools'] is True and cat['can_delete'] is False
    assert c.delete('/api/studs/records/999999').status_code == 403
    assert boss.put(url, json={'stud_tools': False}).status_code == 200
    assert _codes(c) == [403] * 5


def test_admin_always_has_both(boss):
    cat = boss.get('/api/studs/catalog').get_json()
    assert cat['can_tools'] is True and cat['can_delete'] is True and _codes(boss) == [200, 200, 200, 200, 400]


def test_delete_is_a_separate_right(app, boss, register_client):
    c = register_client(department='ОТО', login='del@weldteam.kz')      # раздел у ОТО только для чтения — право личное
    writer = register_client(department='Производство')
    rid = _post_record(writer).get_json()['record']['id']
    assert c.delete(f'/api/studs/records/{rid}').status_code == 403
    boss.put(f"/api/admin/users/{_uid(app, 'del@weldteam.kz')}", json={'stud_delete': True})
    assert c.get('/api/studs/catalog').get_json()['can_delete'] is True and _codes(c) == [403] * 5
    assert c.delete(f'/api/studs/records/{rid}').get_json()['status'] == 'success'
    assert c.delete('/api/studs/history/999999').status_code == 404 == c.delete('/api/studs/china/999999').status_code


def test_only_admin_gives_access(app, boss, register_client):
    c = register_client(department='ИТО', login='ito@weldteam.kz')
    uid = _uid(app, 'ito@weldteam.kz')
    assert c.put(f'/api/admin/users/{uid}', json={'stud_tools': True}).status_code == 403
    # «Редактор» правит таблицы цеха, но не права: иначе ИТО и WeldTeam выдали бы доступ (и роль админа) сами себе
    for col, val in (('stud_tools', 1), ('stud_delete', 1), ('role', 'admin'), ('login', ADMIN_EMAIL)):
        assert c.put(f'/api/admin/table/worker/{uid}', json={'values': {col: val}}).status_code == 403, col
        assert c.post('/api/admin/table/worker', json={'values': {'surname': 'Х', col: val}}).status_code == 403, col
        assert c.post('/api/admin/table/worker/batch',
                      json={'changes': [{'op': 'update', 'pk': uid, 'values': {col: val}}]}).status_code == 403, col
    assert c.get('/api/me').get_json()['is_admin'] is False and _codes(c) == [403] * 5
    assert c.put(f'/api/admin/table/worker/{uid}', json={'values': {'position': 'Инженер'}}).status_code == 200
    users = {u['UniqueID']: u for u in boss.get('/api/admin/users').get_json()['users']}
    assert not users[uid]['stud_tools'] and not users[uid]['stud_delete']


def test_undo_never_returns_rights(app, boss, register_client):
    """Права сняли — откат из истории правок их не возвращает (историю откатывают ИТО и WeldTeam)."""
    c = register_client(department='WeldTeam', login='wt@weldteam.kz')
    uid = _uid(app, 'wt@weldteam.kz')
    boss.put(f'/api/admin/users/{uid}', json={'stud_tools': True, 'stud_delete': True, 'role': 'admin'})
    boss.put(f'/api/admin/users/{uid}', json={'stud_tools': False, 'stud_delete': False, 'role': 'user'})
    con = sqlite3.connect(app.config['DB_PATH'])
    ids = [r[0] for r in con.execute("SELECT id FROM change_log WHERE table_name='worker' AND row_pk=? AND op='UPDATE'", (str(uid),))]
    con.close()
    assert ids
    for i in ids:
        c.post(f'/api/admin/history/{i}/revert')
    assert c.get('/api/me').get_json()['is_admin'] is False and _codes(c) == [403] * 5


def test_records_and_volumes_are_not_removed_around_the_rights(app, register_client):
    c = register_client(department='WeldTeam', login='wt@weldteam.kz')
    rid = _post_record(c).get_json()['record']['id']
    assert c.delete(f'/api/admin/table/stud_defect/{rid}').status_code == 403
    assert c.post('/api/admin/table/stud_defect/batch', json={'changes': [{'op': 'delete', 'pk': rid}]}).status_code == 403
    assert c.post('/api/admin/table/stud_volume', json={'values': {'line': 'FL', 'week': WEEK, 'bodies': 5}}).status_code == 403
    con = sqlite3.connect(app.config['DB_PATH'])
    cid = con.execute("SELECT id FROM change_log WHERE table_name='stud_defect' AND op='INSERT' AND row_pk=?", (str(rid),)).fetchone()[0]
    assert c.post(f'/api/admin/history/{cid}/revert').status_code == 403
    assert con.execute('SELECT COUNT(*) FROM stud_defect WHERE id=?', (rid,)).fetchone()[0] == 1
    con.close()


def test_page_hides_the_buttons_and_users_page_gives_access():
    page = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
    js = studs_js()
    menu = page[page.index('<details class="ff sp-rep" id="repMenu" hidden>'):]       # до ответа сервера кнопки не видно
    menu = menu[:menu.index('</details>')]
    assert all(f'id="{i}"' in menu for i in ('volOpen', 'logExport', 'repOpen'))        # одна кнопка «Отчёты», а не три
    assert "$('repMenu').hidden = !C.can_tools;" in js
    assert 'const canDelete = () => !!(C && C.can_delete);' in js
    users = (ROOT / 'app/templates/users.html').read_text(encoding='utf-8')
    assert '«Загрузить из Excel»' in users and 'Кнопки журнала' in users and 'Удаление записей' in users and 'saveRight(' in users


def test_migration_gives_nobody_access(app, client):
    con = sqlite3.connect(app.config['DB_PATH'])
    cols = {r[1]: r[4] for r in con.execute('PRAGMA table_info(worker)')}
    con.close()
    assert cols['stud_tools'] == '0' and cols['stud_delete'] == '0'
