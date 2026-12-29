"""Отчёт «Журнала» шпилек за день или неделю (просьба 2026-12-22: одна кнопка, выбрать дату и дни):
app/stud_report.py — числа, app/static/studs-report.js — страницы PDF."""
import datetime as dt
from pathlib import Path

import pytest
from test_studs import ADMIN_EMAIL, _db
from test_studs_history import LAST, MONDAY, _book, _line, _send, _site

from app import stud_report as sr

ROOT = Path(__file__).resolve().parents[1]
STUDS = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
STUDS_JS = (ROOT / 'app/static/studs.js').read_text(encoding='utf-8')
REPORT_JS = (ROOT / 'app/static/studs-report.js').read_text(encoding='utf-8')
WEEK = [MONDAY - dt.timedelta(days=7 - n) for n in range(7)]           # прошлая неделя, LAST — её четверг


def _get(c, *days):
    return c.get('/api/studs/report', query_string={'days': ','.join(d.isoformat() for d in days)})


@pytest.fixture
def week(app, client, register_client):
    """Сайт: GA 278 ×2 (чт) и BS 278 (чт); Excel: GA 280 ×3 от поставщика (ср); объём GA — 200 кузовов."""
    boss = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    ids = [_site(app, client, 278, LAST), _site(app, client, 278, LAST, vin='MXMDB21B0TK000002'),
           _site(app, client, 278, LAST, vin='MXMDB21B0TK000003', line='FL', category='missing')]
    _send(boss, _book(ga=[_line(vin='0650', day=WEEK[2], stud=280, qty=3, source='Поставщик/Китай')]), apply='1')
    with _db(app) as con:
        con.execute("INSERT INTO stud_volume (line, week, bodies, updated_at) VALUES ('TRIM', ?, 200, '')",
                    (sr.stud_export.week_key(LAST),))
    return ids


def test_one_day(client, week):
    r = _get(client, LAST).get_json()['report']
    assert (r['title'], r['file']) == (f'{LAST:%d.%m.%Y}', f'Шпильки_{LAST}.pdf')
    assert [(x['label'], x['defects'], x['cars']) for x in r['lines']] == [('GA', 2, 2), ('BS', 1, 1)]
    assert r['total']['defects'] == 3 and r['by_day'] == []
    assert not any(x['rate'] or x['bodies'] for x in r['lines'])          # объёма за день нет — процента тоже
    assert [(t['stud'], t['category'], t['line'], t['count']) for t in r['top']] == [
        ('278', 'Сломана', 'GA', 2), ('278', 'Отсутствует', 'BS', 1)]
    assert [p['id'] for p in r['photos']] == [week[1], week[2]]           # по одному фото на вид дефекта, свежее
    assert {c['name']: c['split'] for c in r['categories'] if c['count']} == {'Сломана': [2, 0], 'Отсутствует': [0, 1]}


def test_whole_week(client, week):
    r = _get(client, *WEEK).get_json()['report']
    key = sr.stud_export.week_key(LAST)
    assert r['title'] == f'{key[5:]} · {WEEK[0]:%d.%m}–{WEEK[6]:%d.%m.%Y}' and r['file'] == f'Шпильки_{key}.pdf'
    ga, bs = r['lines']
    assert (ga['defects'], ga['bodies'], ga['rate'], ga['supplier']) == (5, 200, 2.5, 3)   # Excel — по количеству
    assert (bs['defects'], bs['bodies'], bs['rate']) == (1, None, None)                    # объём не введён
    assert [d['split'] for d in r['by_day']] == [[0, 0], [0, 0], [3, 0], [2, 1], [0, 0], [0, 0], [0, 0]]
    assert r['top'][0]['count'] == 3 and sum(m['count'] for m in r['models']) == 6 == sum(s['count'] for s in r['sources'])


def test_some_days_of_a_week(client, week):
    r = _get(client, WEEK[0], LAST).get_json()['report']
    assert r['total']['defects'] == 3 and r['lines'][0]['rate'] is None    # не вся неделя — без процента
    assert r['title'].endswith(f'{WEEK[0]:%d.%m}, {LAST:%d.%m}.{LAST:%Y}')
    key = sr.stud_export.week_key(LAST)
    assert r['file'] == f'Шпильки_{key}_{WEEK[0]:%d.%m}_{LAST:%d.%m}.pdf'
    r = _get(client, *WEEK[:4]).get_json()['report']
    assert (r['total']['defects'], r['file']) == (6, f'Шпильки_{key}_{WEEK[0]:%d.%m}-{LAST:%d.%m}.pdf')


def test_wrong_days(client):
    tomorrow = dt.date.today() + dt.timedelta(days=1)
    for days, text in ((None, 'Выберите дату'), ('вчера', 'Выберите дату'), (f'{LAST},{MONDAY}', 'одной недели'),
                       (str(tomorrow), 'не наступил')):
        r = client.get('/api/studs/report', query_string={'days': days} if days else {})
        assert r.status_code == 400 and text in r.get_json()['message']


def test_empty_day_then_supplier_stud(app, client):
    """Шпилька поставщика — обычный дефект отчёта (решение 2026-12-22): в итогах, в списке видов и среди фото."""
    assert _get(client, LAST).get_json()['report']['total'] == {'defects': 0, 'cars': 0, 'records': 0}
    with _db(app) as con:
        con.execute("INSERT INTO stud_china (created_at, vin, vin_key, station, category, source, photo) "
                    "VALUES (?, 'X', 'X', 'FRONT FLOOR', 'bent', 'FL', 'x.jpg')", (f'{LAST}T10:00:00',))
    rep = _get(client, LAST).get_json()['report']
    assert rep['total'] == {'defects': 1, 'cars': 1, 'records': 1}
    assert [(ln['label'], ln['defects'], ln['supplier']) for ln in rep['lines']] == [('GA', 0, 0), ('BS', 1, 1)]
    assert [(t['stud'], t['supplier'], t['category'], t['station']) for t in rep['top']] == [('', True, 'Погнута', 'FRONT FLOOR')]
    assert rep['photos'][0]['china'] is True and [s['name'] for s in rep['sources']] == ['Поставщик/Китай']


def test_one_button_and_window():
    log = STUDS[STUDS.index('id="logCard"'):STUDS.index('id="imgCard"')]
    assert log.count('id="repOpen"') == 1 and '>Отчёт PDF</button>' in log
    dlg = STUDS[STUDS.index('<dialog id="repDlg"'):]
    dlg = dlg[:dlg.index('</dialog>')]
    assert 'data-p="day"' in dlg and 'data-p="week"' in dlg and 'type="date" id="repDate"' in dlg and 'id="repDays"' in dlg
    assert STUDS.index('/static/studs-report.js?v=2') < STUDS.index('/static/studs.js?v=')
    assert "'repDlg'" in STUDS_JS[STUDS_JS.index('const closeDialogs'):][:120]      # «назад» закрывает окно
    # страница — 16:9, как сменные отчёты завода; файл собирается в браузере, без сторонних библиотек
    assert 'const W = 1920, H = 1080;' in REPORT_JS and 'window.StudsReport = ' in REPORT_JS and '/DCTDecode' in REPORT_JS
