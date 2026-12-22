"""«Шпильки → Журнал → Выгрузка в Excel»: шесть листов в форме реестра цеха, формулы и готовые значения."""
import datetime as dt
import io
import re
import sqlite3
import zipfile
from pathlib import Path

import openpyxl
import pytest
from PIL import Image

from app import stud_export as ex
from app import studs as st

ROOT = Path(__file__).resolve().parents[1]
SHEETS = ['data', 'Реестр дефектов GA', 'WEEKLY ANALYSIS GA', 'DASHBOARD GA', 'Реестр дефектов BS', 'WEEKLY ANALYSIS BS', 'DASHBOARD BS']
TODAY = dt.date(2026, 12, 12)               # суббота W50


def _rec(i, day, line='TRIM', category='stick', model='A13T', station='FRONT FLOOR', **kw):
    return {'id': i, 'created_at': f'{day}T08:15:00', 'vin_key': f'MXMDB21B7TK00{7000 + i}', 'model': model,
            'category': category, 'line': line, 'station': station, 'stud': '278', 'operator': 'Тестов Тест',
            'photo': None, **kw}


def _open(data, values=True):
    return openpyxl.load_workbook(io.BytesIO(data), data_only=values)


def _rows(ws):
    """{подпись строки: значения} листа WEEKLY ANALYSIS."""
    return {r[0]: list(r[1:]) for r in ws.iter_rows(values_only=True) if r[0]}


def test_six_sheets_split_by_line():
    wb = _open(ex.build([_rec(1, '2026-12-01'), _rec(2, '2026-12-08', 'FL', station='UNDERBODY', model='A01'),
                         _rec(3, '2026-12-09', 'FL')], TODAY))
    assert wb.sheetnames == SHEETS and wb['data'].sheet_state == 'hidden' and wb.active.title == 'Реестр дефектов GA'
    trim, fl = wb['Реестр дефектов GA'], wb['Реестр дефектов BS']
    assert [c.value for c in trim[1]][8:11] == ['Категория дефекта', 'Изображение', 'Предполагаемый источник дефекта']
    row = [c.value for c in trim[2]]
    assert row[:4] == [1, '7001', 'A13T', dt.datetime(2026, 12, 1)] and row[7:9] == ['2026-W49', 'Непровар']
    assert row[10:14] == ['Кузовной цех', 'FRONT FLOOR', 1, 'Тестов'] and row[15] == 278
    assert fl.max_row == 3 and [c.value for c in fl[2]][9:12] == ['Кузовной цех', 'UB', 1]


def test_weekly_values_match_formulas_source():
    recs = [_rec(1, '2026-12-01'), _rec(2, '2026-12-08', category='missing'), _rec(3, '2026-12-09', category='missing', model='P01')]
    data = ex.build(recs, TODAY)
    wk = _rows(_open(data)['WEEKLY ANALYSIS GA'])
    assert wk['Показатель'][:2] == ['W49', 'W50'] and wk['Общее количество дефектов'][:2] == [1, 2]
    assert wk['Отсутствует / Missing'][:2] == [0, 2] and wk['P01'][:2] == [0, 1]
    f = _open(data, values=False)['WEEKLY ANALYSIS GA']
    assert f['C4'].value == "=SUMIFS('Реестр дефектов GA'!$M:$M,'Реестр дефектов GA'!$H:$H,\"2026-W50\")"
    assert f['C5'].value == '=IF(N(C3)=0,"",C4/C3*100)'                    # без объёма — пусто, а не «0 %»
    assert f['C9'].value == '=IF(N(B3)=0,"",(C4-B4)/B3*100)'               # как в реестре: к объёму прошлой недели
    assert f['C3'].value is None                                           # объём производства вписывают руками


def test_known_volume_fills_percent_and_change():
    recs = [_rec(1, '2026-12-01'), _rec(2, '2026-12-08'), _rec(3, '2026-12-09')]
    wb = _open(ex.build(recs, TODAY, {'TRIM': {'2026-W49': 50, '2026-W50': 40}}))
    wk = _rows(wb['WEEKLY ANALYSIS GA'])
    assert wk['Объём производства'][:2] == [50, 40] and wk['Дефектность, %'][:2] == [2, 5]
    assert wk['Изменение к прошлой неделе, %'][:2] == ['-', 2]
    assert [wb['DASHBOARD GA'][c].value for c in ('A6', 'C6', 'E6', 'G6')] == [40, 2, 5, 2]
    assert not wb['DASHBOARD BS']['A6'].value


def test_trim_source_is_usual_for_defect_kind():
    kinds = {'broken': 'Цех сборки', 'torn': 'Цех сборки', 'stick': 'Кузовной цех', 'missing': 'Кузовной цех'}
    wb = _open(ex.build([_rec(i, '2026-12-08', category=k) for i, k in enumerate(kinds)], TODAY))
    assert [wb['Реестр дефектов GA'].cell(r, 11).value for r in range(2, 6)] == list(kinds.values())
    wk = _rows(wb['WEEKLY ANALYSIS GA'])
    assert wk['Дефекты сборки'][0] == 2 and wk['Дефекты производства'][0] == 2


def test_chosen_source_goes_to_register_and_weekly_analysis():
    """Источник, выбранный при разборе, — в строке реестра и в недельном анализе; список сайта — список формы."""
    data = ex.build([_rec(1, '2026-12-08', category='broken', probable_source='supplier'), _rec(2, '2026-12-08', category='broken'),
                     _rec(3, '2026-12-08', 'FL', probable_source='supplier')], TODAY)
    wb = _open(data)
    assert [wb['Реестр дефектов GA'].cell(r, 11).value for r in (2, 3)] == ['Поставщик/Китай', 'Цех сборки']
    wk = _rows(wb['WEEKLY ANALYSIS GA'])
    assert (wk['Дефекты поставщика'][0], wk['Дефекты сборки'][0]) == (1, 1)
    assert _rows(wb['WEEKLY ANALYSIS BS'])['Дефекты поставщика'][0] == 1
    lists = [[c for c in col if c] for col in zip(*wb['data'].iter_rows(values_only=True))]
    assert list(st.PROBABLE_SOURCES.values()) in lists


def test_form_is_blank_and_look_is_kept():
    """Репозиторий публичный: в форме — только оформление и подписи, без записей, фото и служебных сведений."""
    with zipfile.ZipFile(ex.FORM) as z:
        assert not [n for n in z.namelist() if re.search('media|docProps|customXml|sharedStrings|printer', n)]
        assert not any(b'sharepoint' in z.read(n).lower() or b'Cache>' in z.read(n) for n in z.namelist())
    form, out = openpyxl.load_workbook(ex.FORM), _open(ex.build([_rec(1, '2026-12-08')], TODAY))
    for name in SHEETS[1:]:
        for col, dim in form[name].column_dimensions.items():
            assert out[name].column_dimensions[col].width == dim.width
    assert all(c.value is None for c in form['Реестр дефектов GA'][2])
    assert out['DASHBOARD GA']['A1'].style_id == form['DASHBOARD GA']['A1'].style_id


def test_charts_cover_all_weeks_with_ready_values():
    data = ex.build([_rec(1, '2026-12-01', 'FL'), _rec(2, '2026-12-08', 'FL', model='T19')], TODAY)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        trend, models = (z.read(f'xl/charts/chart{n}.xml').decode() for n in (5, 6))
    assert "'WEEKLY ANALYSIS BS'!$B$4:$C$4" in trend and trend.count('<c:v>1</c:v>') == 2
    assert models.count('<c:ser>') == 5 and '<c:v>T19</c:v>' in models and '"accent5"' in models

def test_dashboard_reads_its_own_line():
    data = ex.build([_rec(1, '2026-12-08', 'FL', category='bent'), _rec(2, '2026-12-08', category='torn')], TODAY)
    f, v = _open(data, values=False), _open(data)
    for name in ('DASHBOARD GA', 'DASHBOARD BS'):
        week = "'WEEKLY ANALYSIS" + name[len('DASHBOARD'):] + "'!"
        cells = [f[name][c].value for c in ('A6', 'C6', 'E6', 'G6', 'K3', 'K4', 'K5', 'K6', 'K7', 'K8')]
        assert all(c.count(week) == c.count("'!") for c in cells)
    assert v['DASHBOARD BS']['B4'].value == 'W50' and v['DASHBOARD BS']['C6'].value == 1
    assert [v['DASHBOARD BS'][f'K{r}'].value for r in range(3, 9)] == [0, 0, 0, 1, 0, 0]
    assert len(f['DASHBOARD GA']._charts) == 3 and len(f['DASHBOARD BS']._charts) == 5


@pytest.mark.parametrize('today, week', [(dt.date(2026, 12, 10), 'W49'), (dt.date(2026, 12, 11), 'W50'), (dt.date(2026, 12, 14), 'W50')])
def test_dashboard_opens_on_report_week(today, week):
    wb = _open(ex.build([_rec(1, '2026-12-01'), _rec(2, '2026-12-08')], today))
    assert wb['DASHBOARD GA']['B4'].value == week


def test_weeks_over_new_year():
    """01.01.2027 — это W53 2026 года; номера недель двух лет не совпадают."""
    recs = [_rec(1, '2026-12-30'), _rec(2, '2027-01-01'), _rec(3, '2027-01-05')]
    wb = _open(ex.build(recs, dt.date(2027, 1, 8)))
    assert [wb['Реестр дефектов GA'].cell(r, 8).value for r in (2, 3, 4)] == ['2026-W53', '2026-W53', '2027-W01']
    wk = _rows(wb['WEEKLY ANALYSIS GA'])
    assert wk['Показатель'][:3] == ['W53', 'W01', 'W02'] and wk['Общее количество дефектов'][:2] == [2, 1]


def test_more_than_a_year_of_weeks():
    wb = _open(ex.build([_rec(1, '2026-01-01'), _rec(2, '2027-01-05')], dt.date(2027, 1, 8)))
    names = [c.value for c in wb['WEEKLY ANALYSIS GA'][2][1:]]
    assert len(set(names)) == len(names) == 54 and names[0] == "W01'26" and names[-1] == "W01'27"


def test_nothing_is_lost():
    """Запись без участка — на своём листе; новый участок и новая модель — своей строкой в анализе."""
    wb = _open(ex.build([_rec(1, '2026-12-08', None), _rec(2, '2026-12-08', 'FL', station='BODY SIDE', model='T19')], TODAY))
    assert wb.sheetnames == SHEETS + ['Без участка'] and wb['Без участка'].max_row == 2
    wk = _rows(wb['WEEKLY ANALYSIS BS'])
    assert wk['BODY SIDE'][0] == 1 and wk['T19'][0] == 1


def test_empty_journal_still_opens():
    wb = _open(ex.build([], TODAY))
    assert wb.sheetnames == SHEETS and wb['DASHBOARD GA']['C6'].value == 0 and wb['Реестр дефектов GA'].max_row == 2


def test_photo_is_reduced_and_broken_photo_is_skipped(tmp_path):
    good, bad = tmp_path / 'a.jpg', tmp_path / 'b.jpg'
    Image.effect_noise((2000, 1500), 80).convert('RGB').save(good, 'JPEG')
    bad.write_bytes(b'\xff\xd8\xff\xe0' + b'\x00' * 64)
    with Image.open(io.BytesIO(ex.thumbnail(good))) as img:
        assert max(img.size) == ex.PHOTO_SIDE
    assert ex.thumbnail(bad) is None and ex.thumbnail(tmp_path / 'no.jpg') is None
    data = ex.build([_rec(1, '2026-12-08', photo=str(good)), _rec(2, '2026-12-08', photo=str(bad))], TODAY)
    assert len(data) < good.stat().st_size
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert [n for n in z.namelist() if 'media/' in n] == ['xl/media/image1.jpeg']
        sheet, types = z.read('xl/worksheets/sheet2.xml').decode(), z.read('[Content_Types].xml').decode()
    assert re.search(r'<c r="J2"[^>]* t="e" vm="1"><v>#VALUE!</v></c><c r="K2"', sheet) and 'vm="2"' not in sheet
    assert 'metadata.xml' in types
    with zipfile.ZipFile(io.BytesIO(ex.build([_rec(1, '2026-12-08')], TODAY))) as z:           # фото нет — и частей для них нет
        assert not [n for n in z.namelist() if 'richData' in n or 'metadata' in n]
        assert 'richData' not in (z.read('[Content_Types].xml') + z.read('xl/_rels/workbook.xml.rels')).decode()


def test_category_names_cover_site_categories():
    assert set(ex.CATEGORIES) == set(st.CATEGORIES)


def test_endpoint_exports_whole_journal(app, client, anon_client):
    from tests.test_studs import _post_record
    rid = _post_record(client).get_json()['record']['id']
    with sqlite3.connect(app.config['DB_PATH']) as con:
        con.execute("UPDATE stud_defect SET source='FL' WHERE id=?", (rid,))
    r = client.get('/api/studs/export.xlsx?status=new&scheme=A01')          # фильтры не действуют
    assert r.status_code == 200 and 'spreadsheetml' in r.content_type
    assert 'Stud Defect Register' in r.headers['Content-Disposition']
    ws = _open(r.data)['Реестр дефектов BS']
    assert ws['B2'].value == '3362' and ws['C2'].value == 'A13T' and ws['I2'].value == 'Отсутствует / Missing'
    assert 'spreadsheetml' not in anon_client.get('/api/studs/export.xlsx').content_type


def test_button_in_journal(client):
    page = client.get('/studs').get_data(as_text=True)
    log = page[page.index('id="tabLog"'):]
    assert '>Выгрузка в Excel</button>' in log and '.flt-per .btn,#fClearAll,#logExport,#volOpen{width:100%;min-height:44px}' in page
    js = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
    assert "fetch('/api/studs/export.xlsx')" in js and "$('logExport').addEventListener('click', exportLog);" in js


def test_sheets_are_named_ga_and_bs_everywhere():
    """TRIM → GA, FL → BS (просьба 2026-12-22): в книге нет старых имён, и каждая формула и график
    ссылается на лист, который в книге есть, — иначе Excel покажет #ССЫЛКА!."""
    data = ex.build([_rec(1, '2026-12-08'), _rec(2, '2026-12-08', 'FL'), _rec(3, '2026-12-08', None)], TODAY)
    names = set(_open(data).sheetnames)
    assert names == {*SHEETS, 'Без участка'} and not [n for n in names if n.endswith(' FL') or 'TRIM' in n]
    used = set()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for part in z.namelist():
            if part.endswith('.xml'):
                for f in re.findall(r'<(?:c:)?(?:f|formula1|formula2)>([^<]*)<', z.read(part).decode('utf-8')):
                    used |= {a or b for a, b in re.findall(r"'([^']+)'!|([A-Za-z]+)!", f)}
    assert used - {'data'} == set(SHEETS) - {'data'}
