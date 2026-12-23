"""Прошлые недели «Шпилек» из реестра Excel (просьба 2026-12-22: «пусть будет на сайте то, что в Excel за прошедшие
недели, а идентичные с сайтом пусть не дублирует»): app/stud_history.py и POST /api/studs/history."""
import datetime as dt
import io
import json
import re
import urllib.error
import zipfile
from email.message import Message
from pathlib import Path

import openpyxl
import pytest
from PIL import Image
from test_studs import ADMIN_EMAIL, VIN, _db, _post_record

from app import stud_history as sh
from app import stud_link

ROOT = Path(__file__).resolve().parents[1]
HEAD = ['№ ', 'VIN CODE \nкузова', 'Модель автомобиля', 'Дата выявления', 'Время выявления', 'Время устранения',
        'Потраченное время', 'Неделя', 'Категория дефекта', 'Изображение', 'Предполагаемый источник дефекта', 'Расположение',
        'Количество дефектных шпилек, шт.', 'Исполнитель', 'Фотофиксация', 'Номер шпильки']
STICK, MISSING, BROKEN = 'Непровар', 'Отсутствует / Missing', 'Сломана (по резьбе) / Broken (thread)'
TODAY = dt.date.today()
MONDAY = TODAY - dt.timedelta(days=TODAY.weekday())
LAST = MONDAY - dt.timedelta(days=4)                # четверг прошлой недели
OLD = LAST - dt.timedelta(weeks=5)


def _line(vin='7498', day=LAST, stud=278, category=BROKEN, model='A13T', station='FRONT FLOOR', qty=1, time=None,
          source='Кузовной цех', no=1):
    return [no, vin, model, dt.datetime.combine(day, dt.time()) if day else None, time, None, None, '=…', category, '#VALUE!',
            source, station, qty, 'Иванов', None, stud]


def _book(ga=(), bs=(), volumes=None, names=('', ' FL'), head=HEAD):
    """Файл как реестр цеха: у листа BS нет столбцов «Изображение» и «Исполнитель», внизу — пустые заготовки."""
    wb = openpyxl.Workbook()
    wb.active.title = 'data'
    for name, rows in zip(names, (ga, bs), strict=True):
        skip = {9, 13} if name in (' FL', ' BS') else set()
        ws = wb.create_sheet('Реестр дефектов' + name)
        for row in ([head, *rows]):
            ws.append([v for i, v in enumerate(row) if i not in skip])
        ws.append([99, None, None, None, None, None, dt.time(), '1900-W52'])
        wk = wb.create_sheet('WEEKLY ANALYSIS' + name)
        known = (volumes or {}).get(name, {})
        wk.append(['ЕЖЕНЕДЕЛЬНЫЙ МОНИТОРИНГ'])
        wk.append(['Показатель', *(w[5:] for w in known), 'W54'])
        wk.append(['Объём производства', *known.values(), None])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _shot(colour):
    out = io.BytesIO()
    Image.new('RGB', (64, 48), colour).save(out, 'PNG')
    return out.getvalue()


def _with_photos(book, shots, sheet='Реестр дефектов'):
    """Фото в ячейках J, как их хранит Excel 365: номер значения (vm) → metadata → richData → файл. shots — {строка: картинка}.
    Первым значением стоит не картинка, а порядок файлов обратный: сайт обязан идти по ссылкам, а не по счёту."""
    old = zipfile.ZipFile(io.BytesIO(book))
    parts = {n: old.read(n) for n in old.namelist()}
    n = len(shots)
    ids = re.findall(r'<sheet [^>]*?name="([^"]+)"[^>]*?r:id="(\w+)"', parts['xl/workbook.xml'].decode())
    rels = parts['xl/_rels/workbook.xml.rels'].decode()
    link = next(x for x in re.findall(r'<Relationship [^>]*>', rels) if f'Id="{dict(ids)[sheet]}"' in x)
    part = 'xl/' + re.search(r'Target="/?(?:xl/)?([^"]+)"', link)[1]
    xml = parts[part].decode()
    for i, row in enumerate(shots):
        xml, done = re.subn(rf'<c r="J{row}"', f'<c r="J{row}" vm="{i + 2}"', xml)
        assert done == 1
    parts[part] = xml.encode()
    main, rich = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main', 'http://schemas.microsoft.com/office/spreadsheetml'
    office = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    parts['xl/metadata.xml'] = (
        f'<metadata xmlns="{main}" xmlns:r="{rich}/2017/richdata"><metadataTypes count="2"><metadataType name="XLDAPR"/>'
        '<metadataType name="XLRICHVALUE"/></metadataTypes><futureMetadata name="XLDAPR" count="1"><bk/></futureMetadata>'
        '<futureMetadata name="XLRICHVALUE">' + ''.join(f'<bk><extLst><ext><r:rvb i="{i}"/></ext></extLst></bk>' for i in range(n))
        + '</futureMetadata><cellMetadata count="1"><bk><rc t="1" v="0"/></bk></cellMetadata><valueMetadata><bk><rc t="1" v="0"/></bk>'
        + ''.join(f'<bk><rc t="2" v="{i}"/></bk>' for i in range(n)) + '</valueMetadata></metadata>').encode()
    parts['xl/richData/rdrichvaluestructure.xml'] = (
        f'<rvStructures xmlns="{rich}/2017/richdata"><s t="_localImage"><k n="_rvRel:LocalImageIdentifier" t="i"/>'
        '<k n="CalcOrigin" t="i"/></s></rvStructures>').encode()
    parts['xl/richData/rdrichvalue.xml'] = (
        f'<rvData xmlns="{rich}/2017/richdata">' + ''.join(f'<rv s="0"><v>{i}</v><v>5</v></rv>' for i in range(n)) + '</rvData>').encode()
    parts['xl/richData/richValueRel.xml'] = (
        f'<richValueRels xmlns="{rich}/2022/richvaluerel" xmlns:r="{office}">'
        + ''.join(f'<rel r:id="rId{n - i}"/>' for i in range(n)) + '</richValueRels>').encode()
    parts['xl/richData/_rels/richValueRel.xml.rels'] = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + ''.join(f'<Relationship Id="rId{n - i}" Target="../media/image{i + 1}.png"/>' for i in range(n)) + '</Relationships>').encode()
    for i, data in enumerate(shots.values(), 1):
        parts[f'xl/media/image{i}.png'] = data
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


def _send(c, book, **data):
    return c.post('/api/studs/history', data={'file': (io.BytesIO(book), 'реестр.xlsx'), **data},
                  content_type='multipart/form-data')


@pytest.fixture
def boss(register_client):
    return register_client(department='WeldTeam', login=ADMIN_EMAIL)


def _site(app, client, stud=278, day=LAST, category='broken', vin=VIN, line='TRIM'):
    """Запись сайта за нужный день; stud — номер цеха."""
    with _db(app) as con:
        no = con.execute("SELECT stud_no FROM stud WHERE scheme_code='A13T' AND shop_no=?", (str(stud),)).fetchone()[0]
    rid = _post_record(client, vin=vin, stud_no=no, category=category).get_json()['record']['id']
    with _db(app) as con:
        con.execute('UPDATE stud_defect SET created_at=?, source=? WHERE id=?', (f'{day}T13:38:00', line, rid))
    return rid


# ── сверка ──────────────────────────────────────────────────────────────────

def _excel(vin='7498', day='2026-12-16', stud='6090', category=STICK, station='WHEEL HOUSE', line='FL', qty=1, no='1'):
    return {'line': line, 'ref': f'{line}:{no}', 'reg_no': no, 'day': day, 'time': None, 'vin': vin, 'model': 'A01',
            'category': category, 'source': 'Кузовной цех', 'station': station, 'qty': qty, 'operator': None, 'stud': stud}


def _rec(vin='LGWEF6A57MH007498', day='2026-12-16', stud='6090', category='stick', station='WHEEL HOUSE', line='FL'):
    return {'vin': vin, 'day': day, 'stud': stud, 'category': category, 'station': station, 'line': line, 'model': 'A01'}


def _status(rows, known):
    return [r['status'] for r in sh.compare(rows, known, dt.date(2026, 12, 22))]


@pytest.mark.parametrize('row, rec, want', [
    ({}, {}, 'same'),
    ({'station': 'UB'}, {}, 'same'),                                     # другой участок — та же шпилька
    ({'category': MISSING}, {}, 'same'),                                 # другой вид дефекта — та же шпилька
    ({'day': '2026-12-18'}, {}, 'same'),                                 # вписали через два дня
    ({'day': '2026-12-20'}, {}, 'new'),                                  # через четыре — уже другой дефект
    ({}, {'line': None}, 'same'),                                        # у оператора не задан участок
    ({}, {'line': 'TRIM'}, 'new'),                                       # та же шпилька на другом листе — повтор, как в Excel
    ({'stud': '6044'}, {'line': 'TRIM'}, 'new'),                         # другой лист и другая шпилька — своя запись
    ({'vin': '498'}, {}, 'same'), ({'vin': '007498'}, {}, 'same'), ({'vin': '7499'}, {}, 'new'),
    ({'stud': '6044'}, {}, 'similar'), ({'stud': '60106013'}, {}, 'similar'),     # номер с ошибкой
    ({'stud': None}, {}, 'same'), ({'stud': None, 'category': MISSING}, {}, 'similar'),
    ({'qty': 3}, {}, 'similar'),                                         # в строке три шпильки, на сайте одна
    ({}, {'stud': '6090?'}, 'same'),                                     # второй экземпляр номера в базе
    ({'vin': None}, {}, 'similar'), ({'vin': None, 'stud': None}, {}, 'new'),
    ({'day': '2026-12-21'}, {}, 'later'),                                # текущая неделя — ведёт сайт
])
def test_compare_one(row, rec, want):
    assert _status([_excel(**row)], [_rec(**rec)]) == [want]


def test_one_site_record_closes_one_row():
    """Пять дефектов одной машины: четыре на сайте, пятого нет — новый только он; точная пара — раньше похожей."""
    rows = [_excel(stud=s, no=s) for s in ('6044', '6011', '6012', '6013', '6014')]
    known = [_rec(stud=s) for s in ('6014', '6013', '6012', '6011')]
    assert _status(rows, known) == ['new', 'same', 'same', 'same', 'same']
    assert _status(rows, known[1:]) == ['new', 'same', 'same', 'same', 'new']
    # в Excel строка повторяется: сколько строк, столько и записей — дефектов за неделю поровну
    assert _status([_excel(), _excel(no='2')], [_rec()]) == ['same', 'new']
    assert _status([_excel(), _excel(no='2'), _excel(line='TRIM')], []) == ['new'] * 3


def test_reworded_category_is_still_loaded():
    """В загруженном раньше файле поправили подписи видов дефекта: строка та же, даже без VIN и номера шпильки."""
    row = _excel(vin=None, stud=None, category=MISSING)
    loaded = {**_rec(vin='', stud='', category='missing'), 'excel': row}
    assert _status([{**row, 'category': MISSING + ' / Missing'}], [loaded]) == ['loaded']
    assert _status([{**row, 'category': STICK}], [loaded]) == ['new']


# ── загрузка ────────────────────────────────────────────────────────────────

def test_only_missing_rows_are_added(app, client, boss):
    """Главное: одинаковое с сайтом не дублируется, похожее не добавляется само, остальное — на сайте."""
    kept = _site(app, client)
    _site(app, client, stud=284)
    week = sh.week_key(OLD.isoformat())
    book = _book(ga=[_line(vin=VIN[-4:]), _line(vin=VIN[-4:], stud=291, no=2),
                     _line(vin='005001', day=OLD, stud=None, category=STICK, qty=9, time=dt.time(7, 23), no=3),
                     _line(day=MONDAY, no=4), _line(vin=None, model='P01', qty=0, no=5)],
                 bs=[_line(vin='5480', model='A01', stud=6091, category=STICK, station='UB')],
                 volumes={'': {week: 614}, ' FL': {}})
    seen = _send(boss, book).get_json()
    assert seen['count'] == {'new': 2, 'same': 1, 'loaded': 0, 'similar': 1, 'later': 1}
    assert seen['volumes'] == [week] and len(seen['skipped']) == 1 and '№5' in seen['skipped'][0]
    s = seen['similar'][0]
    assert (s['excel']['stud'], s['site']['stud'], s['ref']) == ('291', '284', 'TRIM:3')
    assert {(w['week'], w['line']): (w['total'], w['new']) for w in seen['weeks']}[week, 'TRIM'] == (9, 9)
    with _db(app) as con:                                                    # сверка ничего не пишет
        assert not con.execute('SELECT COUNT(*) FROM stud_history').fetchone()[0]
        before = [tuple(r) for r in con.execute('SELECT * FROM stud_defect')]
    assert _send(boss, book, apply='1').get_json()['added'] == 2
    again = _send(boss, book, apply='1').get_json()                          # тот же файл ещё раз
    assert again['added'] == 0 and _send(boss, book).get_json()['count']['loaded'] == 2
    with _db(app) as con:
        assert [tuple(r) for r in con.execute('SELECT * FROM stud_defect')] == before
        assert con.execute('SELECT line, week, bodies FROM stud_volume').fetchall()[0][:] == ('TRIM', week, 614)
    recs = client.get('/api/studs/records?status=all').get_json()
    assert recs['total'] == len(recs['records']) == 4
    assert [r['created_at'] for r in recs['records']] == sorted((r['created_at'] for r in recs['records']), reverse=True)
    old = recs['records'][-1]
    assert (old['excel'], old['qty'], old['vin'], old['stud_label'], old['created_at']) == (True, 9, '005001', '', f'{OLD}T07:23:00')
    assert old['source_label'] == 'GA' and old['category_label'] == 'Непровар' and old['reviewed_at']
    ub = next(r for r in recs['records'] if r['vin'] == '5480')
    assert (ub['station'], ub['station_label'], ub['source_label'], ub['created_at']) == ('UNDERBODY', 'UB', 'BS', str(LAST))
    assert kept in {r['id'] for r in recs['records'] if not r.get('excel')}


def _files(app):
    d = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs' / 'history'
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


def test_photos_come_with_the_rows(app, client, boss):
    """Фото из столбца «Изображение» — у своей записи: на сайте, в выгрузке и в отчёте; удалили запись — удалили и файл."""
    red, green, blue = _shot('red'), _shot('green'), _shot('blue')
    _site(app, client)                                                       # строка 2 закрыта записью сайта: фото не берём
    book = _with_photos(_book(ga=[_line(vin=VIN[-4:]), _line(vin='7499', no=2), _line(vin='7500', day=OLD, no=3), _line(vin='7501', no=4)]),
                        {2: red, 3: green, 4: blue})
    before = _files(app)
    seen = _send(boss, book).get_json()
    assert (seen['count']['new'], seen['photos']) == (3, 2) and _files(app) == before           # сверка ничего не пишет
    done = _send(boss, book, apply='1').get_json()
    assert (done['added'], done['photos']) == (3, 2) and 'фото: 2' in done['message']
    recs = {r['vin']: r for r in client.get('/api/studs/records?status=all').get_json()['records'] if r.get('excel')}
    assert {v: (r['has_photo'], r['photos']) for v, r in recs.items()} == {'7499': (True, 1), '7500': (True, 1), '7501': (False, 0)}
    url = lambda vin: f'/api/studs/history/{recs[vin]["id"]}/photo'  # noqa: E731
    assert client.get(url('7499')).data == green and client.get(url('7500')).data == blue
    assert client.get(url('7501')).status_code == 404 == client.get('/api/studs/history/99999/photo').status_code
    xlsx = zipfile.ZipFile(io.BytesIO(client.get('/api/studs/export.xlsx').data))
    assert sum(n.startswith('xl/media/') for n in xlsx.namelist()) == 2      # обе из Excel; у записи сайта в тесте не снимок
    shots = client.get(f'/api/studs/report?days={OLD}').get_json()['report']['photos']
    assert [(p['id'], p['excel'], p['china']) for p in shots] == [(recs['7500']['id'], True, False)]
    again = _send(boss, book, apply='1').get_json()
    assert (again['added'], again['photos']) == (0, 0) and len(_files(app)) == len(before) + 2
    assert boss.delete(f'/api/studs/history/{recs["7499"]["id"]}').status_code == 200
    assert len(_files(app)) == len(before) + 1 and client.get(url('7500')).data == blue


def test_rows_loaded_before_get_their_photos(app, client, boss):
    """Файл уже загружали без фото: повторная загрузка добавляет только их, каждое — строке со своим «№»."""
    rows = [_line(vin='7499', no=1), _line(vin='7499', no=2), _line(vin='7499', no=3)]
    _send(boss, _book(ga=rows), apply='1')
    book = _with_photos(_book(ga=rows), {3: _shot('red'), 4: b'not an image'})
    seen = _send(boss, book).get_json()
    assert (seen['count']['new'], seen['count']['loaded'], seen['photos']) == (0, 3, 1)
    done = _send(boss, book, apply='1').get_json()
    assert (done['photos'], done['message']) == (1, 'Добавлено фото: 1')
    recs = client.get('/api/studs/records?status=all').get_json()['records']
    assert {r['reg_no']: r['has_photo'] for r in recs} == {'1': False, '2': True, '3': False}
    assert _send(boss, book).get_json()['photos'] == 0


def test_unknown_photo_format_does_not_stop_the_load(app, client, boss):
    book = _with_photos(_book(ga=[_line()]), {2: _shot('red')})
    src, out = zipfile.ZipFile(io.BytesIO(book)), io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name in src.namelist():
            z.writestr(name, b'<rvData/>' if name.endswith('rdrichvalue.xml') else src.read(name))
    done = _send(boss, out.getvalue(), apply='1').get_json()
    assert (done['added'], done['photos']) == (1, 0)


def test_similar_is_added_only_when_ticked(app, client, boss):
    _site(app, client, stud=284)
    book = _book(ga=[_line(vin=VIN[-4:], stud=291)])
    assert _send(boss, book, apply='1').get_json()['added'] == 0
    assert _send(boss, book, apply='1', add=json.dumps(['TRIM:2', 'FL:77'])).get_json()['added'] == 1
    assert client.get('/api/studs/records?status=all').get_json()['total'] == 2


def test_not_in_new_and_not_in_car_list(app, client, boss):
    """Не разобранные (status=new) и «Записано по этой машине» — только записи сайта; фильтры периода и номера действуют."""
    _send(boss, _book(ga=[_line(day=OLD), _line(vin='0650', stud=280)]), apply='1')
    q = lambda s: client.get('/api/studs/records?' + s).get_json()['total']  # noqa: E731
    assert q('status=new') == 0 and q('status=all&vin=' + VIN) == 0
    assert q('status=all') == 2 and q(f'status=all&date_from={LAST}') == 1 and q(f'status=all&date_to={OLD}') == 1
    assert q('status=all&q=280') == 1 and q('status=all&q=0650') == 1 and q('status=all&scheme=CS55') == 0
    assert q('status=all&scheme=A13T') == 2


def test_supplier_rows_go_to_their_tab(app, client, boss):
    """Лист GA, номера нет и источник «Поставщик/Китай» — «Шпильки поставщика»; в «Аналитике» считаются, как в Excel."""
    from app.blueprints import stud_map3d as sm3
    _send(boss, _book(ga=[_line(vin='0649', stud=None, source='Поставщик/Китай', qty=2), _line(vin='0650', stud=None, no=2),
                          _line(vin='0651', source='Поставщик/Китай', no=3)], bs=[_line(vin='0652', stud=None, no=4)]), apply='1')
    recs = client.get('/api/studs/records?status=all').get_json()['records']
    assert {r['vin'][-4:]: r['supplier'] for r in recs} == {'0649': True, '0650': False, '0651': False, '0652': False}
    with app.test_request_context():
        assert sum(r['qty'] for r in sm3.journal_rows(0)) == 5


def test_quantity_counts_in_analytics_and_export(app, client, boss):
    from app.blueprints import stud_map
    from app.blueprints import stud_map3d as sm3
    _send(boss, _book(ga=[_line(day=OLD, stud=None, qty=9), _line(day=OLD, vin=None, stud=280, qty=2, time=dt.time(9, 5))]),
          apply='1')
    with app.test_request_context():
        rows = sm3.journal_rows(0)
        assert sum(r['qty'] for r in rows) == 11 and sm3.model_defects('A13T', rows)['rows'] == 11
        data = stud_map.panel_data()
        assert sh.week_key(OLD.isoformat()) == data['weeks'][0]
        assert sum(r['studs'] for r in data['rows']) == 11 or not data['models']
        assert {r['body_no'] for r in data['rows']} == {'…7498', ''} and not any(r['mass'] for r in data['rows'])
    weeks = [w['week'] for w in client.get('/api/studs/volumes').get_json()['weeks']]
    assert weeks[-1] == sh.week_key(OLD.isoformat())
    wb = openpyxl.load_workbook(io.BytesIO(client.get('/api/studs/export.xlsx').data), data_only=True)
    reg = [r for r in wb['Реестр дефектов GA'].iter_rows(min_row=2, values_only=True) if r[2]]
    assert sorted((r[12], r[4] in (None, ''), r[1] or '') for r in reg) == [(2, False, ''), (9, True, '7498')]
    assert wb['WEEKLY ANALYSIS GA']['B4'].value == 11


def test_own_export_adds_nothing(app, client, boss):
    """Листы, как их зовёт выгрузка сайта («GA» и «BS»), читаются, и её же записи на сайт не возвращаются."""
    _site(app, client)
    _send(boss, _book(ga=[_line(day=OLD)], bs=[_line(vin='5480', model='A01', stud=6091)], names=(' GA', ' BS')), apply='1')
    seen = _send(boss, client.get('/api/studs/export.xlsx').data).get_json()
    assert seen['count']['new'] == seen['count']['similar'] == 0 and seen['count']['same'] + seen['count']['loaded'] == 3


def test_site_volume_is_not_overwritten(app, boss):
    week = sh.week_key(LAST.isoformat())
    with _db(app) as con:
        con.execute("INSERT INTO stud_volume (line, week, bodies, updated_at) VALUES ('TRIM', ?, 500, 't')", (week,))
    _send(boss, _book(ga=[_line()], volumes={'': {week: 528}, ' FL': {}}), apply='1')
    with _db(app) as con:
        assert [r[0] for r in con.execute('SELECT bodies FROM stud_volume')] == [500]


@pytest.mark.parametrize('book, msg', [
    (b'not a book', 'не открывается'), (_book(names=(' старый', ' FL'), head=['a'] * 16), 'столбцы'),
    (_book(names=(' 1', ' 2')), 'нет листа')])
def test_wrong_file(app, boss, book, msg):
    r = _send(boss, book, apply='1')
    assert r.status_code == 400 and msg in r.get_json()['message']


def test_rights_and_delete(app, client, boss, register_client):
    book = _book(ga=[_line()])
    ito = register_client(department='ИТО', login='ito-h@weldteam.kz')
    assert _send(ito, book, apply='1').status_code == 403 and _send(boss, b'').status_code == 400
    _send(boss, book, apply='1')
    rid = client.get('/api/studs/records?status=all').get_json()['records'][0]['id']
    assert ito.delete(f'/api/studs/history/{rid}').status_code == 403
    assert boss.delete(f'/api/studs/history/{rid}').get_json()['status'] == 'success'
    assert boss.delete(f'/api/studs/history/{rid}').status_code == 404


def test_migration(app, client):
    import importlib.util
    from types import SimpleNamespace
    _post_record(client)
    spec = importlib.util.spec_from_file_location('m0043', ROOT / 'migrations' / 'versions' / '0043_stud_history.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert (mod.revision, mod.down_revision) == ('0043', '0042')
    with _db(app) as con:
        mod.op = SimpleNamespace(execute=con.execute)
        old = [tuple(r) for r in con.execute('SELECT * FROM stud_defect')]
        mod.upgrade()
        mod.downgrade()
        assert not con.execute("SELECT name FROM sqlite_master WHERE name LIKE '%stud_history%'").fetchall()
        assert [tuple(r) for r in con.execute('SELECT * FROM stud_defect')] == old
        con.rollback()


def test_photo_migration():
    """0044: новая колонка один раз, данные на месте."""
    import importlib.util
    import sqlite3
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location('m0044', ROOT / 'migrations' / 'versions' / '0044_stud_history_photo.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert (mod.revision, mod.down_revision) == ('0044', '0043')
    con = sqlite3.connect(':memory:')
    con.execute('CREATE TABLE stud_history (id INTEGER PRIMARY KEY, day TEXT)')
    con.execute("INSERT INTO stud_history (day) VALUES ('2026-12-18')")
    mod.op = SimpleNamespace(get_bind=lambda: SimpleNamespace(exec_driver_sql=con.execute), execute=con.execute)
    mod.upgrade()
    mod.upgrade()
    mod.downgrade()
    assert con.execute('SELECT id, day, photo FROM stud_history').fetchall() == [(1, '2026-12-18', None)]


def test_load_button_is_in_the_extra_block():
    """Нужна очень редко (просьба 2026-12-23): не в ряду кнопок журнала, а в самом низу, в «Дополнительно»."""
    page = (ROOT / 'app' / 'templates' / 'studs.html').read_text(encoding='utf-8')
    js = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
    extra = page[page.index('id="logExtra"'):]
    extra = extra[:extra.index('</details>')]
    assert 'id="regCard" hidden' in extra and 'id="regOpen">Загрузить из Excel</button>' in extra
    assert page.count('id="regOpen"') == 1
    assert "$('logExtra').hidden = !(C.can_manage || C.can_tools);" in js and "$('regCard').hidden = !C.can_tools;" in js
    assert "'regDlg'" in js[js.index('const closeDialogs'):][:140]         # «назад» на Android закрывает и это окно


LINK = 'https://zavod-my.sharepoint.com/:x:/g/personal/reestr/AbC123?rtime=xyz'


class _Reply(io.BytesIO):
    def __init__(self, url, body, start, end, tag, status=206):
        super().__init__(body[start:end + 1])
        self.status, self._url = status, url
        self.headers = {'Content-Range': f'bytes {start}-{min(end, len(body) - 1)}/{len(body)}', 'ETag': tag} if status == 206 else {}

    def geturl(self):
        return self._url


@pytest.fixture
def sharepoint(monkeypatch):
    """SharePoint вместо сети: body — файл, отдаёт кусками; errors — что бросить вместо ответа (по разу); asked — запросы."""
    state = {'body': b'', 'tag': 'v1', 'status': 206, 'errors': [], 'asked': []}

    def reply(url, start, end):
        state['asked'].append((url, start, end))
        if state['errors']:
            raise state['errors'].pop(0)
        return _Reply(url, state['body'], start, end, state['tag'], state['status'])
    monkeypatch.setattr(stud_link, '_opener', lambda: reply)
    return state


def test_register_by_link(app, boss, sharepoint):
    """Ссылка работает как файл: сверка ничего не пишет, «Добавить» добавляет, повтор — ни одной лишней записи."""
    sharepoint['body'] = _with_photos(_book(ga=[_line(vin='7001', stud=278), _line(vin='7002', stud=280)]), {2: _shot('red')})
    r = boss.post('/api/studs/history', data={'url': f' {LINK} '}).get_json()
    assert (r['status'], r['count']['new'], r['photos']) == ('success', 2, 1)
    assert {u for u, *_ in sharepoint['asked']} == {'https://zavod-my.sharepoint.com/:x:/g/personal/reestr/AbC123?download=1'}
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM stud_history').fetchone()[0] == 0
    done = boss.post('/api/studs/history', data={'url': LINK, 'apply': '1', 'stamp': r['stamp']}).get_json()
    assert (done['added'], done['photos']) == (2, 1)
    again = boss.post('/api/studs/history', data={'url': LINK}).get_json()
    assert (again['count']['new'], again['count']['loaded'], again['photos']) == (0, 2, 0)


def test_register_changed_after_the_check(app, boss, sharepoint):
    """Файл по ссылке скачивается второй раз: вставили строку — отмеченные сдвинулись, писать нельзя."""
    first = [_line(vin='7001', stud=278), _line(vin='7002', stud=280)]
    sharepoint['body'] = _book(ga=first)
    stamp = boss.post('/api/studs/history', data={'url': LINK}).get_json()['stamp']
    sharepoint['body'] = _book(ga=[_line(vin='7003', stud=279), *first])
    r = boss.post('/api/studs/history', data={'url': LINK, 'apply': '1', 'stamp': stamp})
    assert r.status_code == 409 and 'изменили' in r.get_json()['message']
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM stud_history').fetchone()[0] == 0


@pytest.mark.parametrize('link', [
    'http://zavod.sharepoint.com/:x:/g/a', 'https://zavod.sharepoint.com.evil.kz/:x:/g/a', 'https://evilsharepoint.com/:x:/g/a',
    'https://127.0.0.1/:x:/g/a', 'https://a:b@zavod.sharepoint.com/:x:/g/a', 'https://zavod.sharepoint.com:8443/:x:/g/a',
    'https://zavod.sharepoint.com:x/:x:/g/a', 'https://zavod.sharepoint.com/personal/book.xlsx', 'file:///etc/passwd', 'реестр'])
def test_only_sharepoint_share_links(boss, sharepoint, link):
    r = boss.post('/api/studs/history', data={'url': link})
    assert r.status_code == 400 and 'SharePoint' in r.get_json()['message'] and not sharepoint['asked']


def test_redirect_never_leaves_sharepoint():
    go = stud_link._SharePointOnly().redirect_request
    req = stud_link.urllib.request.Request('https://zavod.sharepoint.com/:x:/g/a?download=1')
    assert go(req, None, 302, 'Found', Message(), 'https://zavod.sharepoint.com/personal/book.xlsx').full_url.endswith('/book.xlsx')
    for away in ('https://login.microsoftonline.com/common', 'http://10.0.0.5/', 'http://zavod.sharepoint.com/book.xlsx',
                 'https://zavod.sharepoint.com/_layouts/15/Authenticate.aspx?Source=x'):
        with pytest.raises(sh.BadRegister, match='просят вход'):
            go(req, None, 302, 'Found', Message(), away)


def test_link_troubles_are_told_in_plain_words(boss, sharepoint):
    def ask(**state):
        sharepoint.update({'body': b'', 'status': 206, 'errors': [], **state})
        r = boss.post('/api/studs/history', data={'url': LINK})
        assert r.status_code == 400
        return r.get_json()['message']

    def code(n):
        return urllib.error.HTTPError(LINK, n, 'no', Message(), None)
    assert 'просят вход' in ask(status=200, body=b'<html>Sign in</html>')
    assert 'просят вход' in ask(errors=[code(403)])
    assert 'код 404' in ask(errors=[code(404)])
    assert 'не достал' in ask(errors=[OSError('нет сети')] * stud_link.TRIES)
    assert 'не достал' in ask(errors=[code(503)] * stud_link.TRIES)
    assert 'не открывается' in ask(body=b'not a book')
    with pytest.raises(sh.BadRegister, match='больше 1 МБ'):
        sharepoint.update({'body': bytes(2 << 20), 'errors': []})
        stud_link.fetch(LINK, 1 << 20)


def test_only_the_needed_parts_are_read(app, boss, sharepoint, monkeypatch):
    """Из цеха до SharePoint бывает 0,1 МБ/с, а реестр — 30 МБ фото: сверка читает таблицы, запись — ещё и нужные фото.
    Кусок не пришёл — спрашиваем его заново."""
    monkeypatch.setattr(stud_link, 'BLOCK', 4096)
    noise = [Image.effect_noise((400, 300), 90 + i) for i in range(3)]
    shots = {}
    for i, img in enumerate(noise):
        out = io.BytesIO()
        img.save(out, 'PNG')
        shots[i + 2] = out.getvalue()
    book = _with_photos(_book(ga=[_line(vin=f'700{i}', stud=278) for i in range(3)]), shots)
    sharepoint.update(body=book, errors=[OSError('пауза')])
    r = boss.post('/api/studs/history', data={'url': LINK}).get_json()
    assert (r['count']['new'], r['photos']) == (3, 3)
    assert len(book) > 200_000 and (len(sharepoint['asked']) - 1) * 4096 < len(book) / 4
    done = boss.post('/api/studs/history', data={'url': LINK, 'apply': '1', 'stamp': r['stamp']}).get_json()
    assert (done['added'], done['photos']) == (3, 3)
    with _db(app) as con:
        names = [x[0] for x in con.execute('SELECT photo FROM stud_history ORDER BY vin')]
    folder = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs' / 'history'
    assert [(folder / n).read_bytes() for n in names] == list(shots.values())


def test_parts_of_two_versions_are_not_mixed(sharepoint, monkeypatch):
    monkeypatch.setattr(stud_link, 'BLOCK', 512)
    sharepoint['body'] = _book(ga=[_line()])
    f = stud_link.fetch(LINK, 1 << 20)
    assert f.read(100) == sharepoint['body'][:100] and (f.seek(-10, io.SEEK_END), f.read()) == (len(sharepoint['body']) - 10, sharepoint['body'][-10:])
    sharepoint['tag'] = 'v2'
    with pytest.raises(sh.BadRegister, match='меняют'):
        sh.read_register(f)


def test_link_needs_the_same_access(register_client, sharepoint):
    ito = register_client(department='ИТО', login='ito@weldteam.kz')
    assert ito.post('/api/studs/history', data={'url': LINK}).status_code == 403 and not sharepoint['asked']


def test_one_car_in_excel_and_on_the_site_is_one_car(app, client, boss, monkeypatch):
    """В реестре VIN — последние 4 знака, на сайте полный: для «Аналитики» это один кузов, как в отчёте PDF."""
    from app.blueprints import stud_map as sm
    monkeypatch.setattr(sm, 'MASS_MIN', 5)
    _site(app, client, 278, LAST)
    # строка 278 уже есть на сайте, а 280 той же машины — нет: её берём из Excel
    _send(boss, _book(ga=[_line(vin=VIN[-4:], day=LAST, stud=278), _line(vin=VIN[-4:], day=LAST, stud=280, qty=4),
                          _line(vin='0651', day=LAST, stud=278),
                          _line(vin=None, day=LAST, stud=278)]), apply='1')
    with app.app_context():
        rows = sm.panel_data()['rows']
    assert sorted((r['car'], r['studs'], r['mass']) for r in rows) == sorted(
        [(VIN[-4:], 1, True), (VIN[-4:], 4, True), ('0651', 1, False), ('', 1, False)])
