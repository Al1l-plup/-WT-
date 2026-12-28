"""«Сверка»: шпильки сайта против Weld Balance (модель + № шпильки, тип сварки SW)."""
import sqlite3

from app.normalize import code_key
from app.wb_source import ISSUE_HELP, ISSUE_KINDS, rebuild_issues
from tests.test_admin_docs import wb_doc

KINDS = ('studs_not_in_wb', 'stud_not_in_wb', 'stud_two_stations', 'wb_stud_not_on_site')


def _row(client, no, station, kind='SW'):
    r = client.post(f"/api/admin/doc/{wb_doc(client, 'A13T')}/batch", json={'changes': [{'op': 'insert', 'values': {
        'spot_number': str(no), 'model_code': 'A13T', 'wb_station': station, 'welding_type': kind}}]})
    assert r.get_json()['status'] == 'success', r.get_json()


def _open(client, kind):
    data = client.get('/api/wb-issues').get_json()
    return {(i['model_code'], i['spot_number']): i for i in data['issues'] if i['kind'] == kind}


def _studs(app):
    with sqlite3.connect(app.config['DB_PATH']) as db:
        return {(code_key(c), n) for c, n in db.execute('SELECT scheme_code, shop_no FROM stud WHERE active=1')}


def test_every_kind_is_explained():
    assert set(KINDS) <= set(ISSUE_KINDS) and set(KINDS) <= set(ISSUE_HELP)


def test_stud_leaves_the_list_when_it_appears_in_wb(client, app):
    studs = _studs(app)
    models = {m for m, _ in studs}
    assert not _open(client, 'stud_not_in_wb')              # в WB шпилек ещё нет: одна строка на модель
    assert set(_open(client, 'studs_not_in_wb')) == {(m, None) for m in models}
    no = min(n for m, n in studs if m == 'A13T')
    _row(client, no, 'RF2-40', 'PSW')                       # точка контактной сварки с тем же номером — не шпилька
    assert ('A13T', None) in _open(client, 'studs_not_in_wb')
    _row(client, no, 'RF2-40')
    left = {s for s in studs if s[0] == 'A13T'} - {('A13T', no)}
    assert set(_open(client, 'stud_not_in_wb')) == left and ('A13T', None) not in _open(client, 'studs_not_in_wb')
    again = min(n for _, n in left)
    _row(client, again, 'RF2-40')
    assert ('A13T', again) not in _open(client, 'stud_not_in_wb')
    with sqlite3.connect(app.config['DB_PATH']) as db:
        assert db.execute('SELECT status FROM wb_issue WHERE issue_key=?', (f'stud:A13T:{again}',)).fetchone() == ('resolved',)


def test_two_stations_is_a_stud_issue_not_a_point_issue(client, app):
    no = min(n for m, n in _studs(app) if m == 'A13T')
    _row(client, no, 'RF2-40')
    assert not _open(client, 'stud_two_stations')
    _row(client, no, 'CH-RF2-30')
    it = _open(client, 'stud_two_stations')[('A13T', no)]
    assert it['details'] == 'RF2-30 / RF2-40' and it['rows_count'] == 2
    assert it['targets'][0]['n'] == 2 and it['cluster'] == 'A13T'                    # «↗» открывает ровно эти строки
    assert ('A13T', no) not in _open(client, 'point_two_stations')


def test_wb_stud_unknown_to_the_site(client):
    _row(client, 99001, 'RF2-40')
    it = _open(client, 'wb_stud_not_on_site')[('A13T', '99001')]
    assert it['wb_station'] == 'RF2-40' and it['targets'][0]['n'] == 1


def test_engineer_decision_is_kept(client, app):
    with sqlite3.connect(app.config['DB_PATH']) as db:
        rebuild_issues(db)
        db.execute("UPDATE wb_issue SET status='accepted' WHERE kind='studs_not_in_wb'")
        rebuild_issues(db)
        assert db.execute("SELECT DISTINCT status FROM wb_issue WHERE kind='studs_not_in_wb'").fetchall() == [('accepted',)]
