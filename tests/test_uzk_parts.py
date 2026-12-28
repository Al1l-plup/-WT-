"""Парты УЗК на день: выбор специалистом, занятость, неделя по бренду, права."""
import sqlite3
from datetime import date

import pytest

from app import uzk_parts as up

URL = '/api/uzk/parts'


def _brand(state, name):
    return next(b for b in state['brands'] if b['brand'] == name)


def _act(c, brand_id, part, action='take'):
    return c.post(URL, json={'brand_id': brand_id, 'part': part, 'action': action})


@pytest.fixture()
def db(app):
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    yield con
    con.close()


def test_brands_have_their_number_of_parts(register_client):
    s = register_client(department='ОТК').get(URL).get_json()
    assert {b['brand']: len(b['parts']) for b in s['brands']} == {'Chery': 6, 'Changan': 6, 'GWM': 9}
    assert all(b['models'] for b in s['brands'])
    assert all(p['today'] is None and p['week'] is None for b in s['brands'] for p in b['parts'])


def test_specialist_takes_several_parts_and_others_see_them(register_client):
    a, b = register_client(department='ОТК', surname='Первый'), register_client(department='ОТК', surname='Второй')
    ch = _brand(a.get(URL).get_json(), 'Chery')['id']
    assert _act(a, ch, 2).status_code == 200
    mine = _brand(_act(a, ch, 4).get_json(), 'Chery')['parts']
    assert [p['part'] for p in mine if p['today'] and p['today']['mine']] == [2, 4]
    seen = _brand(b.get(URL).get_json(), 'Chery')['parts'][1]['today']
    assert seen == {'who': 'Первый', 'mine': False, 'done': False}


def test_taken_part_is_not_given_to_another(register_client, db):
    a, b = register_client(department='ОТК', surname='Первый'), register_client(department='ОТК')
    ch = _brand(a.get(URL).get_json(), 'Chery')['id']
    _act(a, ch, 1)
    r = _act(b, ch, 1)
    assert r.status_code == 409 and 'Первый' in r.get_json()['message'] and r.get_json()['brands']
    for action in ('done', 'drop', 'undone'):
        assert _act(b, ch, 1, action).status_code == 409
    assert _act(a, ch, 1).status_code == 200                      # повторное нажатие — не ошибка и не вторая строка
    assert db.execute('SELECT COUNT(*) FROM uzk_part').fetchone()[0] == 1


def test_done_counts_for_week_and_can_be_returned(register_client):
    c = register_client(department='ОТК')
    gwm = _brand(c.get(URL).get_json(), 'GWM')['id']
    _act(c, gwm, 9)
    p = _brand(_act(c, gwm, 9, 'done').get_json(), 'GWM')['parts'][8]
    assert p['today']['done'] and p['week'] == date.today().isoformat()
    assert _act(c, gwm, 9, 'drop').status_code == 409             # проверенный сначала возвращают
    assert _brand(_act(c, gwm, 9, 'undone').get_json(), 'GWM')['parts'][8]['week'] is None
    assert _brand(_act(c, gwm, 9, 'drop').get_json(), 'GWM')['parts'][8]['today'] is None


def test_week_starts_on_monday_and_part_is_free_next_day(register_client, db):
    register_client(department='ОТК')
    uid = db.execute('SELECT MAX(UniqueID) FROM worker').fetchone()[0]
    ch = db.execute("SELECT UniqueID FROM brand WHERE brand='Chery'").fetchone()[0]
    mon, tue, sun, nxt = date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 27), date(2026, 12, 28)
    assert up.change(db, uid, ch, 3, 'take', mon) is None and up.change(db, uid, ch, 3, 'done', mon) is None
    third = lambda d: _brand(up.board(db, uid, d), 'Chery')['parts'][2]  # noqa: E731
    assert third(tue) == {'part': 3, 'today': None, 'week': '2026-12-21'} == third(sun)
    assert third(nxt)['week'] is None
    assert up.change(db, uid, ch, 3, 'take', tue) is None         # тот же парт можно пройти ещё раз
    assert third(tue)['week'] == '2026-12-21'
    assert up.week_key(date(2027, 1, 1)) == '2026-W53'


@pytest.mark.parametrize('body', [None, [], {}, {'brand_id': 1, 'part': '1', 'action': 'take'},
                                  {'brand_id': True, 'part': 1, 'action': 'take'}, {'brand_id': 1, 'part': 1, 'action': 'x'}])
def test_bad_request(register_client, body):
    assert register_client(department='ОТК').post(URL, json=body).status_code == 400


def test_part_outside_brand_is_refused(register_client, db):
    c = register_client(department='ОТК')
    ch = _brand(c.get(URL).get_json(), 'Chery')['id']
    for brand_id, part in ((ch, 0), (ch, 7), (999, 1)):
        assert _act(c, brand_id, part).status_code == 409
    assert db.execute('SELECT COUNT(*) FROM uzk_part').fetchone()[0] == 0


def test_only_those_who_register_defects_take_parts(register_client, anon_client):
    pr = register_client(department='Производство')
    ch = _brand(pr.get(URL).get_json(), 'Chery')['id']
    assert _act(pr, ch, 1).status_code == 403
    assert _act(register_client(department='WeldTeam'), ch, 1).status_code == 200
    assert anon_client.get(URL).status_code in (302, 401)


def test_form_has_parts_block(register_client):
    html = register_client(department='ОТК').get('/defects').get_data(as_text=True)
    assert 'id="uzkParts"' in html and '/static/uzkparts.js' in html
