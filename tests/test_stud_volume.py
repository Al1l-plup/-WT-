"""«Шпильки» → «Журнал» → «Объём производства»: кузовов за неделю, по ним процент в выгрузке."""
import datetime as dt
import io
import sqlite3

import openpyxl

from app import stud_export as ex

URL = '/api/studs/volumes'
WEEK = ex.week_key(dt.date.today())


def _save(c, *items):
    return c.put(URL, json={'items': [dict(zip(('line', 'week', 'bodies'), i)) for i in items]})


def _week(c, week=WEEK):
    return next(w for w in c.get(URL).get_json()['weeks'] if w['week'] == week)


def test_save_change_and_clear(client):
    assert _week(client) == {'week': WEEK, 'TRIM': None, 'FL': None}
    assert _save(client, ('TRIM', WEEK, '548'), ('FL', WEEK, 538)).status_code == 200
    assert _week(client) == {'week': WEEK, 'TRIM': 548, 'FL': 538}
    assert _save(client, ('TRIM', WEEK, '550'), ('FL', WEEK, '')).status_code == 200
    assert _week(client) == {'week': WEEK, 'TRIM': 550, 'FL': None}


def test_wrong_cell_saves_nothing(client):
    for bad in ('0', '-5', '12,5', 'сто', '²', '100000'):
        r = _save(client, ('FL', WEEK, '538'), ('TRIM', WEEK, bad))
        assert r.status_code == 400 and ', GA: ' in r.get_json()['message'], bad
    assert _save(client, ('GA', WEEK, '5')).status_code == 400
    assert _save(client, ('TRIM', '2001-W01', '5')).status_code == 400
    assert client.put(URL, json={'items': 'x'}).status_code == 400 and client.put(URL).status_code == 400
    assert _week(client) == {'week': WEEK, 'TRIM': None, 'FL': None}


def test_only_reviewers_write(register_client):
    c = register_client(department='Производство')
    assert _save(c, ('TRIM', WEEK, '5')).status_code == 403 and c.get(URL).status_code == 200
    assert _save(register_client(department='ОТК'), ('TRIM', WEEK, '5')).status_code == 200


def test_weeks_from_first_record_newest_first(client, app):
    con = sqlite3.connect(app.config['DB_PATH'])
    first = dt.date.today() - dt.timedelta(weeks=3)
    no, scheme = con.execute('SELECT stud_no, scheme_code FROM stud LIMIT 1').fetchone()
    con.execute('INSERT INTO stud_defect (created_at, vin, vin_key, scheme_code, stud_no, category, source) '
                "VALUES (?, 'MXMDB21B7TK003362', 'MXMDB21B7TK003362', ?, ?, 'stick', 'TRIM')", (f'{first}T08:00:00', scheme, no))
    con.commit()
    con.close()
    weeks = [w['week'] for w in client.get(URL).get_json()['weeks']]
    assert len(weeks) == 4 and weeks[0] == WEEK and weeks[-1] == ex.week_key(first)

    _save(client, ('TRIM', weeks[-1], '50'))
    ws = openpyxl.load_workbook(io.BytesIO(client.get('/api/studs/export.xlsx').data), data_only=True)['WEEKLY ANALYSIS GA']
    assert [ws.cell(r, 2).value for r in (3, 4, 5)] == [50, 1, 2]              # 1 шпилька на 50 кузовов = 2 %


def test_window_on_page(client):
    page = client.get('/studs').get_data(as_text=True)
    assert 'id="volOpen"' in page[page.index('id="tabLog"'):] and '<dialog id="volDlg"' in page
    assert '<th>Неделя</th><th>GA</th><th>BS</th>' in page
    assert '.sp-vollist input{width:100%;min-width:0;min-height:44px;font-size:16px' in page     # телефон: без зума и промахов
