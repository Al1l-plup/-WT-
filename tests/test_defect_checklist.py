"""Чек-лист причин дефекта по 4M — по матрице «Причина × код» с галочками (2026-12-15).

У кода дефекта отдел видит только причины, которые по физике дают этот дефект (Q = I²·R·t): нет
воды — перегрев (CR, BN, BT), точка рядом — недогрев (SN, LP, SW), состояние наконечника — и то, и другое. Отдел отмечает только НАЙДЕННОЕ; куда дефект пойдёт, решает сайт по причине: у неё
записано, кто устраняет — на месте, «сначала на месте, не вышло → отдел» или «сразу → отдел».
Итог: передали в ОТО → ОТО; передали отделу → ему, мимо маршрута; не исправили «Другое» или ничего
не нашли → дальше по маршруту; всё найденное исправили → закрыть. ОТО причины не рассматривает: пишет, что
сделал, — дефект возвращается отправителю; вернулось от ОТО — только «Закрыть / Дальше».
Фото — как при сохранении этапа: закрыть — фото точки, передать — шильдик.
"""
import io
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from app import defect_flow as df
from app.documents import get_documents
from tests.conftest import NAMEPLATE_JPEG, claim, spot_photo

ROOT = Path(__file__).resolve().parents[1]
DEFECTS = (ROOT / 'app' / 'templates' / 'defects.html').read_text(encoding='utf-8')
TIP = 'Несоответствие состояния наконечника'
DIRT = 'Поверхность детали загрязнена (масло, скотч, бумага, влага, стружка)'     # на месте, один вариант


def _db(app):
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    return con


def _reg(otk, g_num, code='CR'):
    return otk.post('/api/defects/register_manual', json={'g_num': g_num, 'problem_code': code}).get_json()['defect_id']


def _items(c, did):
    """Пункты чек-листа из карточки: текст → пункт."""
    cl = c.get(f'/api/defects/{did}').get_json()['checklist']
    return {i['text']: i for i in cl['items']}


def _check(c, did, causes=(), **extra):
    """Итог «закрыть» и у ОТО — обычный запрос (фото точки — заранее на этап)."""
    return c.post(f'/api/defects/{did}/act', json={'action': 'checklist', 'causes': list(causes), **extra})


def _check_plate(c, did, causes=(), comment=''):
    """Итог «передать» — со снимком шильдика одним запросом, как на странице."""
    return c.post(f'/api/defects/{did}/plate-act', content_type='multipart/form-data',
                  data={'action': 'checklist', 'causes': json.dumps(list(causes)), 'comment': comment,
                        'photo': (io.BytesIO(NAMEPLATE_JPEG), 'nameplate.jpg')})


def _state(app, did):
    with _db(app) as con:
        return tuple(con.execute('SELECT status, current_stage_dept, return_count FROM defects WHERE UniqueID=?',
                                 (did,)).fetchone())


@pytest.fixture()
def people(register_client):
    return {'otk': register_client(department='ОТК'),
            'prod': register_client(department='Производство', login='ck_prod@x.kz'),
            'wt': register_client(department='WeldTeam', login='ck_wt@x.kz'),
            'ito': register_client(department='ИТО', login='ck_ito@x.kz'),
            'oto': register_client(department='ОТО', login='ck_oto@x.kz')}


# ── справочник: матрица с галочками ──────────────────────────────────────────
def test_catalog_is_the_checkmark_matrix(app):
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_cause WHERE active=1').fetchone()[0] == 30
        assert con.execute("SELECT COUNT(*) FROM defect_cause WHERE dept='ОТО'").fetchone()[0] == 0    # не рассматривает
        assert con.execute("SELECT value FROM defect_config WHERE key='require_cause_checklist'").fetchone()[0] == '1'
        assert con.execute("SELECT COUNT(*) FROM defect_cause WHERE fix='pass' AND COALESCE(to_dept,'')=''").fetchone()[0] == 0
        cl = {(code, d): [i['text'] for i in df.cause_checklist(con, code, d)]
              for code in ('SN', 'CR', 'BE') for d in ('Производство', 'WeldTeam', 'ИТО', 'ОТО')}
    # наконечник — одной причиной у недогрева и перегрева; вода — только перегрев, точка рядом — только недогрев
    assert cl['SN', 'Производство'][0] == cl['CR', 'Производство'][0] == TIP
    water, near = 'Кран воды не открыт — колпак перегревается', 'Точка рядом'
    assert water in cl['CR', 'Производство'] and water not in cl['SN', 'Производство']
    assert near in cl['SN', 'Производство'] and near not in cl['CR', 'Производство']
    assert all(v[-1] == 'Другое' for (_c, d), v in cl.items() if d != 'ОТО')      # у любого кода, последним
    assert not any(v for (_c, d), v in cl.items() if d == 'ОТО')
    assert cl['BE', 'ИТО'] == ['Другое']                                  # своих причин у кода нет
    assert 'Ток / время сварки ВЫШЕ утверждённых' in cl['CR', 'WeldTeam']
    assert 'Ток / время сварки НИЖЕ утверждённых' not in cl['CR', 'WeldTeam']


def test_catalog_follows_shop_rules(app):
    """Правила Алибека (2026-12-25): один код недогрева или перегрева — вся группа; где «→ ОТО» — есть и
    «Исправили»; у каждой причины — объяснение."""
    with _db(app) as con:
        rows = con.execute('SELECT * FROM defect_cause WHERE active=1').fetchall()
    for r in rows:
        codes = df.cause_codes(r['codes'])
        for group in ({'SN', 'LP', 'SW'}, {'CR', 'BN', 'BT'}):
            assert not codes & group or group <= codes, r['text']
        assert r['fix'] == 'try' or r['to_dept'] != 'ОТО', r['text']
        assert (r['why'] or '').strip(), r['text']


def test_na_is_not_a_defect(app, people):
    """NA — у УЗК нет доступа к точке (Алибек, 2026-12-28): не выбрать, не прислать, своих причин и
    маршрута нет. Прежняя карточка с NA остаётся рабочей и подписанной."""
    otk = people['otk']
    codes = {c['code'] for c in otk.get('/api/defect_codes').get_json()}
    assert 'NA' not in codes and {'CR', 'SN', 'EO', 'MN', 'BE'} <= codes
    with _db(app) as con:
        before = con.execute('SELECT COUNT(*) FROM defects').fetchone()[0]
        model = con.execute('SELECT UniqueID FROM model LIMIT 1').fetchone()[0]
        assert con.execute("SELECT name FROM defect_code WHERE code='NA'").fetchone()
        assert not con.execute("SELECT 1 FROM defect_route WHERE code='NA'").fetchone()
        assert not con.execute("SELECT 1 FROM defect_cause WHERE active=1 AND codes LIKE '%NA%'").fetchone()
    for url, body in (('/api/defects/register_manual', {'g_num': 98841, 'problem_code': 'na'}),
                      ('/api/defects/register', {'model_id': model, 'points': [
                          {'spot_number': '988411', 'problem_code': 'CR'}, {'spot_number': '988412', 'problem_code': 'NA'}]})):
        r = otk.post(url, json=body)
        assert r.status_code == 400 and 'NA — не дефект' in r.get_json()['message']
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defects').fetchone()[0] == before      # не записалось ничего
    # исправление на этапе УЗК: NA вписать нельзя, а у прежней карточки с NA точка исправляется
    did = otk.post('/api/defects/register_manual', json={'g_num': 98841, 'problem_code': 'CR'}).get_json()['defect_id']
    with _db(app) as con:
        con.execute("UPDATE defects SET current_stage_dept='ОТК' WHERE UniqueID=?", (did,))
        con.commit()
    fix = lambda code: otk.post(f'/api/defects/{did}/correct',  # noqa: E731
                                json={'model_id': model, 'spot_number': '988413', 'problem_code': code})
    assert fix('NA').status_code == 400
    with _db(app) as con:
        con.execute("UPDATE defects SET problem_code='NA' WHERE UniqueID=?", (did,))
        con.commit()
        assert df.route_for(con, 'NA') == df.route_for(con, 'CR')                     # общий маршрут
    assert fix('NA').status_code == 200 and fix('LP').status_code == 200


def _sheet(*rows, codes=('SN', 'CR')):
    from openpyxl import Workbook
    ws = Workbook().active
    for c, v in enumerate(['№', 'Отдел', '4M', 'Причина', 'Объяснение', 'Что сделать', 'Кто', 'Куда', *codes, 'Что изменено'], 1):
        ws.cell(6, c, v)
    for r, row in enumerate(rows, 7):
        for c, v in enumerate(row, 1):
            ws.cell(r, c, v)
    return ws


def test_excel_rows_keep_their_numbers():
    """Excel цеха → справочник: № сохраняется, у новой причины — следующий; ошибка называет строку."""
    from scripts.causes_from_excel import BY_ROUTE, DEPTS, FIELDS, parse
    other = [[n, d, 'Man', 'Другое', None, None, 'Сначала на месте, не вышло → передать', BY_ROUTE, '✔', 'x']
             for n, d in zip((20, 34, 45), DEPTS, strict=True)]
    new = [None, 'Производство', 'Man', ' Новая  причина ', 'почему', None, 'Сначала на месте, не вышло → передать', 'ОТО', '✔']
    rows, errors = parse(_sheet([8, 'Производство', 'Man', 'Соосность', 'x', 'y', 'На месте (сам отдел)', '—', None, '✔'], new, *other))
    assert not errors, errors
    got = [dict(zip(FIELDS, r, strict=True)) for r in rows]
    assert [(g['no'], g['position'], g['codes'], g['fix'], g['to_dept']) for g in got[:3]] == [
        (8, 1, 'CR', 'here', None), (54, 2, 'SN', 'try', 'ОТО'), (20, 3, '*', 'try', None)]
    assert got[1]['text'] == 'Новая причина' and got[2]['other'] == 1
    bad = [8, 'ОТО', 'Man', 'Соосность', None, None, 'Сразу передать', 'ОТО', '✔']
    _rows, errors = parse(_sheet(bad, *other))
    assert any('строка 7: отдел «ОТО»' in e for e in errors) and any('всегда есть «Исправили»' in e for e in errors)


def test_excel_column_na_is_not_read():
    """В Excel цеха столбец NA остался: причина только с NA пропускается, у остальных NA не считается кодом."""
    from scripts.causes_from_excel import BY_ROUTE, DEPTS, FIELDS, parse
    here, to_next = 'На месте (сам отдел)', 'Сначала на месте, не вышло → передать'
    other = [[n, d, 'Man', 'Другое', None, None, to_next, BY_ROUTE, '✔', '✔', '✔'] for n, d in zip((20, 34, 45), DEPTS, strict=True)]
    rows, errors = parse(_sheet([44, 'ИТО', 'Method', 'Нет доступа', None, None, here, '—', None, '✔', None],
                                [8, 'ИТО', 'Man', 'Соосность', None, None, here, '—', '✔', '✔', None], *other, codes=('SN', 'NA', 'CR')))
    assert not errors, errors
    assert [(r[0], r[FIELDS.index('codes')]) for r in rows] == [(8, 'SN'), (20, '*'), (34, '*'), (45, '*')]


def test_codes_column_is_parsed_once_and_editable(app):
    assert df.cause_codes(' sn; LP ,sw\n') == {'SN', 'LP', 'SW'} and df.cause_codes('*') == {'*'}
    assert df.cause_codes(None) == set()
    with _db(app) as con:
        cid = con.execute("SELECT UniqueID FROM defect_cause WHERE text LIKE 'Точка рядом%'").fetchone()[0]
        assert cid not in [i['id'] for i in df.cause_checklist(con, 'CR', 'Производство')]
        con.execute("UPDATE defect_cause SET codes='MI, cr' WHERE UniqueID=?", (cid,))   # правка в Редакторе
        assert cid in [i['id'] for i in df.cause_checklist(con, 'CR', 'Производство')]
        con.execute('UPDATE defect_cause SET active=0 WHERE UniqueID=?', (cid,))
        assert cid not in [i['id'] for i in df.cause_checklist(con, 'CR', 'Производство')]
    with _db(app) as con:
        doc = get_documents(con)['defect_cause']
    assert [c['field'] for c in doc['columns']] == ['dept', 'grp', 'position', 'text', 'codes', 'fix', 'to_dept',
                                                    'hint', 'why', 'other', 'active']


# ── итог решает сайт ─────────────────────────────────────────────────────────
def test_old_actions_refused_while_checklist_on(people):
    p = people
    did = _reg(p['otk'], 73001)
    claim(p['prod'], did)
    for action, data in (('close', {'countermeasure': 'x', 'vin': 'V'}), ('pass', {'note': 'x'}),
                         ('delegate_oto', {'reason': 'x'})):
        r = p['prod'].post(f'/api/defects/{did}/act', json={'action': action, **data})
        assert r.status_code == 400 and r.get_json()['message'] == df.CHECKLIST_REQUIRED


def test_nothing_found_passes_by_route_with_nameplate(people, app):
    p = people
    did = _reg(p['otk'], 73002)
    claim(p['prod'], did)
    r = _check(p['prod'], did)
    assert r.status_code == 400 and r.get_json()['message'] == df.NAMEPLATE_MISSING      # передают — шильдик
    r = _check_plate(p['prod'], did)
    assert r.get_json()['message'] == 'Передано отделу «WeldTeam»' and _state(app, did) == ('in_review', 'WeldTeam', 0)
    assert p['otk'].get(f'/api/defects/{did}').get_json()['claims'][0]['photo'] is False        # шильдик УЗК не показываем
    det = p['prod'].get(f'/api/defects/{did}').get_json()
    assert det['stages'][0]['note'] == 'Причин не нашли' and det['stages'][0]['causes'] == []
    assert det['claims'][0]['photo'] is True


def test_all_found_fixed_closes_with_spot_photo(people, app):
    p = people
    did = _reg(p['otk'], 73003)
    claim(p['prod'], did)
    it = _items(p['prod'], did)[DIRT]
    assert it['fix'] == 'here' and it['choices'] == ['fixed'] and it['hint'] and it['why']
    r = _check(p['prod'], did, [{'id': it['id']}])                       # один вариант — можно не присылать
    assert r.status_code == 400 and r.get_json()['message'] == df.CLOSE_PHOTO_MISSING
    spot_photo(p['prod'], did)
    r = _check(p['prod'], did, [{'id': it['id']}], comment='зачистили')
    assert r.get_json()['message'].startswith('Закрыто отделом') and _state(app, did)[:2] == ('pending_otk', 'ОТК')
    with _db(app) as con:
        st = con.execute("SELECT cause, countermeasure FROM defect_stage WHERE defect_id=? AND dept='Производство'",
                         (did,)).fetchone()
        ans = con.execute('SELECT dept, grp, result, to_dept FROM defect_stage_cause WHERE defect_id=?', (did,)).fetchall()
    assert st['cause'] == it['text'] and st['countermeasure'] == f'Исправили: {it["text"]}\nзачистили'
    assert [tuple(a) for a in ans] == [('Производство', 'Material', 'fixed', None)]


def test_not_fixed_goes_straight_to_the_dept_of_the_cause(people, app):
    """Угол гана: Производство пробует на месте; не вышло → ИТО (эргономика) — мимо WeldTeam, не возврат."""
    p = people
    did = _reg(p['otk'], 73004, code='BT')                                # прожог: касание краем — да
    claim(p['prod'], did)
    items = _items(p['prod'], did)
    angle, dirty = items['Угол гана не 90° — касание краем наконечника'], items[DIRT]
    assert angle['fix'] == 'try' and angle['to_dept'] == 'ИТО' and angle['choices'] == ['fixed', 'handover']
    r = _check_plate(p['prod'], did, [{'id': angle['id']}])
    assert r.status_code == 400 and 'устранили или нет' in r.get_json()['message']        # у try — выбрать
    r = _check_plate(p['prod'], did, [{'id': angle['id'], 'result': 'handover'}, {'id': dirty['id']}])
    assert r.get_json()['message'] == 'Передано отделу «ИТО» — причина за ним'
    assert _state(app, did) == ('in_review', 'ИТО', 0)
    note = p['otk'].get(f'/api/defects/{did}').get_json()['stages'][0]['note']
    assert note == f'Передали «ИТО»: {angle["text"]}. Исправили: {dirty["text"]}'
    # ИТО — последний в маршруте: ничего не нашли → «не выявленные»
    claim(p['ito'], did)
    assert 'не выявленные' in _check_plate(p['ito'], did).get_json()['message']
    assert _state(app, did)[0] == 'unresolved'


def test_dept_outside_route_continues_after_sender(people, app):
    """MN: маршрут Производство → ИТО. Отдел вне маршрута (WeldTeam) встаёт после отправителя:
    его «Дальше» ведёт к ИТО, а не к началу маршрута."""
    p = people
    did = _reg(p['otk'], 73005, code='MN')
    with _db(app) as con:
        assert df.route_for(con, 'MN') == ['Производство', 'ИТО']
        df.act_handover(con, did, None, 'WeldTeam', 'причина у WeldTeam')
        assert con.execute('SELECT outcome FROM defect_stage WHERE defect_id=? ORDER BY UniqueID', (did,)).fetchall()[0][0] == 'handed'
        assert df.next_dept(con, did) == 'ИТО'
        assert df.act_pass(con, did, None, 'не наше') == 'ИТО'
        con.commit()


def _two_causes(p, did):
    """Производство нашло сразу две причины: соосность (→ ОТО) и угол гана (→ ИТО)."""
    claim(p['prod'], did)
    items = _items(p['prod'], did)
    coax, angle = items['Соосность колпаков нарушена'], items['Угол гана не 90° — касание краем наконечника']
    r = _check_plate(p['prod'], did, [{'id': angle['id'], 'result': 'handover'}, {'id': coax['id'], 'result': 'handover'}],
                     comment='колпак в сторону')
    assert r.get_json()['message'] == 'Передано в ОТО (оборудование)'
    return coax['text'], angle['text']


def _trail(c, did):
    return {t['text']: t['state'] for t in c.get(f'/api/defects/{did}').get_json()['cause_trail']}


def test_oto_only_does_the_job_and_returns_to_sender(people, app):
    """ОТО дефекты не рассматривает: чек-листа нет, закрыть или передать не может — пишет, что сделал."""
    p = people
    did = _reg(p['otk'], 73006, code='BT')
    coax, angle = _two_causes(p, did)
    assert _state(app, did)[:2] == ('at_oto', 'ОТО')
    claim(p['oto'], did)
    det = p['oto'].get(f'/api/defects/{did}').get_json()
    assert det['checklist'] is None
    assert (det['arrival']['kind'], det['arrival']['dept'], det['arrival']['text']) == ('to_oto', 'Производство', 'колпак в сторону')
    for action, data in (('close', {'countermeasure': 'x', 'vin': 'V'}), ('pass', {'note': 'x'}), ('checklist', {'causes': []})):
        r = p['oto'].post(f'/api/defects/{did}/act', json={'action': action, **data})
        assert r.status_code == 400 and r.get_json()['message'] == df.OTO_ONLY_DOES
    assert p['oto'].post(f'/api/defects/{did}/act', json={'action': 'oto'}).status_code == 400      # что сделали — обязательно
    r = p['oto'].post(f'/api/defects/{did}/act', json={'action': 'oto', 'countermeasure': 'Выставили соосность'})
    assert r.get_json()['message'] == 'Контрмера ОТО принята — возврат отделу «Производство»'
    # у отправителя: «вернулась из ОТО, контрмера выполнена», в списке — метка
    det = p['prod'].get(f'/api/defects/{did}').get_json()
    assert det['arrival']['kind'] == 'oto_done' and det['arrival']['text'] == 'Выставили соосность'
    assert det['checklist'] is None and det['back_from_oto'] is True
    row = next(d for d in p['prod'].get('/api/defects/all').get_json()['open'] if d['UniqueID'] == did)
    assert row['came'] == 'oto_done'


def test_second_cause_is_not_lost_after_oto(people, app):
    """Две причины для разных отделов ведутся отдельно: ОТО сделал своё, причина за ИТО осталась —
    закрыть нельзя, «Передать дальше» ведёт в ИТО мимо маршрута, и там видно, что проверять."""
    p = people
    did = _reg(p['otk'], 73007, code='BT')
    coax, angle = _two_causes(p, did)
    assert _trail(p['oto'], did) == {coax: 'now', angle: 'pending'}
    claim(p['oto'], did)
    p['oto'].post(f'/api/defects/{did}/act', json={'action': 'oto', 'countermeasure': 'Выставили соосность'})
    det = p['prod'].get(f'/api/defects/{did}').get_json()
    assert _trail(p['prod'], did) == {coax: 'oto_done', angle: 'pending'}
    assert det['pending'] == {'dept': 'ИТО', 'causes': [angle]}
    claim(p['prod'], did)
    spot_photo(p['prod'], did)
    r = p['prod'].post(f'/api/defects/{did}/act', json={'action': 'close', 'countermeasure': 'ок', 'vin': 'V1'})
    assert r.status_code == 400 and '«ИТО»' in r.get_json()['message'] and angle in r.get_json()['message']
    # комментарий не обязателен: причина уже записана
    r = p['prod'].post(f'/api/defects/{did}/plate-act', content_type='multipart/form-data',
                       data={'action': 'pass', 'note': '', 'photo': (io.BytesIO(NAMEPLATE_JPEG), 'n.jpg')})
    assert r.get_json()['message'] == 'Передано отделу «ИТО»' and _state(app, did) == ('in_review', 'ИТО', 0)
    det = p['ito'].get(f'/api/defects/{did}').get_json()
    assert _trail(p['ito'], did) == {coax: 'oto_done', angle: 'now'} and det['pending'] is None
    assert det['arrival']['kind'] == 'handed' and det['arrival']['text'] == ''       # причина — в списке, не дважды
    assert det['stages'][-2]['note'] == f'Передали «ИТО»: {angle}'                      # в истории запись целиком


def test_checklist_sends_to_the_dept_with_remaining_cause(people, app):
    """Причины за WeldTeam и ИТО: WeldTeam у себя ничего не нашёл или всё исправил — сайт не закрывает и не
    ведёт по маршруту, а отдаёт отделу, за которым осталась причина."""
    p = people
    did = _reg(p['otk'], 73013, code='SN')
    with _db(app) as con:
        sid = df.open_stage_id(con, did)
        for text, to in (('Параметры не те', 'WeldTeam'), ('Зазор между листами', 'ИТО')):
            con.execute("""INSERT INTO defect_stage_cause (defect_id, stage_id, dept, grp, text, result, to_dept, created_at)
                           VALUES (?,?,'Производство','Method',?,'handover',?,'2026-12-28')""", (did, sid, text, to))
        df.act_handover(con, did, None, 'WeldTeam', 'x')
        con.commit()
    claim(p['wt'], did)
    det = p['wt'].get(f'/api/defects/{did}').get_json()
    assert det['pending'] == {'dept': 'ИТО', 'causes': ['Зазор между листами']} and det['checklist']['next_dept'] == 'ИТО'
    own = next(i for i in det['checklist']['items'] if 'fixed' in i['choices'] and not i['other'])
    r = _check_plate(p['wt'], did, [{'id': own['id'], 'result': 'fixed'}])
    assert r.get_json()['message'] == 'Передано отделу «ИТО» — причина за ним' and _state(app, did)[1] == 'ИТО'
    assert _trail(p['ito'], did) == {'Параметры не те': 'checked', 'Зазор между листами': 'now', own['text']: 'fixed'}


def test_uzk_refusal_is_said_plainly(people, app):
    """УЗК отказал в закрытии: карточка так и говорит, с причиной; прошлая контрмера — «не помогло»."""
    p = people
    did = _reg(p['otk'], 73014)
    claim(p['prod'], did)
    it = _items(p['prod'], did)[DIRT]
    spot_photo(p['prod'], did)
    _check(p['prod'], did, [{'id': it['id']}], comment='зачистили')
    a = p['otk'].get(f'/api/defects/{did}').get_json()['arrival']
    assert (a['kind'], a['dept'], a['text']) == ('closed', 'Производство', 'зачистили')      # УЗК видит контрмеру
    assert _trail(p['otk'], did) == {it['text']: 'fixed'}
    claim(p['otk'], did)
    p['otk'].post(f'/api/defects/{did}/photo', data={'photo': (io.BytesIO(NAMEPLATE_JPEG), 'x.jpg')},
                  content_type='multipart/form-data')
    r = p['otk'].post(f'/api/defects/{did}/act', json={'action': 'otk_reject', 'reason': 'трещина осталась'})
    assert r.get_json()['message'] == 'Отказано в закрытии — возврат отделу «Производство»'
    a = p['prod'].get(f'/api/defects/{did}').get_json()['arrival']
    assert (a['kind'], a['text']) == ('otk_rejected', 'трещина осталась')
    assert _trail(p['prod'], did) == {it['text']: 'failed'}
    # в подписях отказа нет слова «согласовал»: на бегу его читали как согласование
    for const in ('const STAGE_LABEL = {', 'const ACT_LABEL = {'):
        block = DEFECTS[DEFECTS.index(const):]
        block = block[:block.index('};')]
        assert 'отказал в закрытии' in block[block.index('otk_rejected:'):].split(',')[0]


def test_bounce_to_oto_is_a_job_for_oto(people, app):
    """«Вернуть» в ОТО — то же, что передать в ОТО: после контрмеры дефект придёт обратно, ОТО его не закрывает."""
    p = people
    did = _reg(p['otk'], 73015)
    claim(p['prod'], did)
    p['prod'].post(f'/api/defects/{did}/act', json={'action': 'bounce', 'to_dept': 'ОТО', 'reason': 'не помогло'})
    assert _state(app, did) == ('at_oto', 'ОТО', 1)
    claim(p['oto'], did)
    p['oto'].post(f'/api/defects/{did}/act', json={'action': 'oto', 'countermeasure': 'сменили лезвие'})
    assert _state(app, did)[:2] == ('in_review', 'Производство')


def test_own_words_are_separate_from_site_text():
    from app.defect_handover import own_words
    c = [{'text': 'Лезвие', 'other_text': ''}, {'text': 'Другое', 'other_text': 'кабель'}]
    assert own_words('Нужен ОТО: Лезвие; Другое: кабель\nсрочно', c) == 'срочно'
    assert own_words('Нужен ОТО: Лезвие; Другое: кабель', c) == ''
    assert own_words('Нужен ОТО: Лезвие; Другое: кабель. срочно', c) == 'срочно'     # записи до 2026-12-28
    # строка для ОТО называет не все причины этапа, строка передачи — и чужую, что ждала раньше
    assert own_words('Нужен ОТО: Лезвие', c) == ''
    assert own_words('Передали «ИТО»: Лезвие; Угол гана', c) == ''
    assert own_words('переписали руками', c) == 'переписали руками'                  # правку не прячем
    assert own_words('переписали руками\nв две строки', c) == 'переписали руками\nв две строки'
    assert own_words('просто комментарий', []) == 'просто комментарий'


def test_answers_are_checked(people):
    p = people
    did = _reg(p['otk'], 73008)
    claim(p['prod'], did)
    items = _items(p['prod'], did)
    other, skipped = items['Другое'], _items(p['prod'], _reg(p['otk'], 73009, code='MN'))['Пропуск точки оператором']
    assert df.cause_choices({'fix': 'pass'}) == ('handover',)            # «Сразу передать» — вариант один
    msg = lambda r: r.get_json()['message']  # noqa: E731
    assert 'нет в чек-листе' in msg(_check_plate(p['prod'], did, [{'id': skipped['id']}]))    # пункт другого кода
    assert msg(_check_plate(p['prod'], did, [{'id': 'x'}])) == 'Неверный формат ответов чек-листа'
    assert 'Другое' in msg(_check_plate(p['prod'], did, [{'id': other['id'], 'result': 'handover'}]))
    fixed_only = items[DIRT]
    assert 'устранили или нет' in msg(_check_plate(p['prod'], did, [{'id': fixed_only['id'], 'result': 'handover'}]))
    # «Другое» не исправили — дальше по маршруту, текст — в ответе
    r = _check_plate(p['prod'], did, [{'id': other['id'], 'result': 'handover', 'text': 'кривой кронштейн'}])
    assert r.get_json()['message'] == 'Передано отделу «WeldTeam»'
    det = p['otk'].get(f'/api/defects/{did}').get_json()
    assert det['stages'][0]['causes'] == [{'text': 'Другое', 'other_text': 'кривой кронштейн', 'result': 'handover',
                                           'to_dept': None}]


def test_delete_defect_removes_answers(people, app):
    p = people
    admin = p['wt']
    did = _reg(p['otk'], 73010)
    claim(p['prod'], did)
    _check_plate(p['prod'], did, [{'id': _items(p['prod'], did)['Другое']['id'], 'result': 'handover', 'text': 'x'}])
    assert admin.delete(f'/api/defects/{did}').get_json()['status'] == 'success'
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_stage_cause WHERE defect_id=?', (did,)).fetchone()[0] == 0


def test_flag_off_brings_back_old_buttons(people, app):
    with _db(app) as con:
        con.execute("UPDATE defect_config SET value='0' WHERE key='require_cause_checklist'")
    p = people
    did = _reg(p['otk'], 73011)
    assert p['prod'].get(f'/api/defects/{did}').get_json()['checklist'] is None
    claim(p['prod'], did)
    r = p['prod'].post(f'/api/defects/{did}/act', json={'action': 'checklist', 'causes': []})
    assert r.status_code == 400


def test_page_has_checklist_panel():
    assert 'actions += checklistPanel(d, res) +' in DEFECTS and 'res.checklist.at_oto' not in DEFECTS   # у ОТО его нет
    # итог на странице — то же правило, что на сервере: ОТО первым, потом отдел причины, потом дальше
    body = DEFECTS[DEFECTS.index('function ckOutcome(id){'):]
    assert (body.index("['to_oto', 'ОТО']") < body.index("['handover', t[0]]") < body.index("['handover', st.wait]")
            < body.index("['pass', null]") < body.index("['close', null]"))
    # передают — шильдик одним запросом; закрывают — сначала фото точки на этап
    sub = DEFECTS[DEFECTS.index('window.submitChecklist = async function'):]
    assert "fd.append('causes', JSON.stringify(causes))" in sub and "`/api/defects/${id}/${plate ? 'plate-act' : 'act'}`" in sub
    assert sub.index('await uploadPhotos(id, spot.files)') < sub.index('const res = await fetch')
    # вернулось от ОТО — только «Закрыть / Дальше»: ни кнопки, ни формы «В ОТО»
    assert "${res.back_from_oto ? '' : `<button class=\"btn btn-ghost btn-sm\" onclick=\"toggleForm('oto-" in DEFECTS
    assert "${res.back_from_oto ? '' : `<div class=\"act-form\" id=\"oto-${d.UniqueID}\" hidden>" in DEFECTS
    # объяснение — под причиной и в карточке, и в группе кейса
    cases = (ROOT / 'app' / 'static' / 'defect-cases.js').read_text(encoding='utf-8')
    assert all('${ckWhy(it)}</button>' in x and '${CK_WHY_BTN}' in x for x in (DEFECTS, cases))
    assert '.ck-tog{display:block;width:100%;min-height:44px' in DEFECTS and '.ck-res button{flex:1 1 9rem;min-height:44px' in DEFECTS


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_photo_field_is_visible_before_any_mark():
    """Ничего не нашли — самый частый случай: чек-лист только открыт, а «Передать» уже просит шильдик.
    Поле обязано быть видно сразу, а не после первой отметки (ошибка найдена 2026-12-28)."""
    def cut(start, end):
        a = DEFECTS.index(start)
        return DEFECTS[a:DEFECTS.index(end, a)]
    js = cut('function ckOutcome(id){', 'function ckTexts(id){') + cut('const ckNeeds', 'function ckRender(id){') + """
const item = {id: 1, to_dept: 'ОТО'}, box = (marks, wait) => {
  CK[1] = {dept: 'WeldTeam', items: [item], marks, wait};
  return ['vin', 'spot', 'plate'].filter(w => ckHidden(1, w) === '').join('+');
};
console.log(JSON.stringify([box({}, null), box({}, 'ИТО'), box({1: {result: 'handover'}}, null),
                            box({1: {result: 'fixed'}}, null), box({1: {result: null}}, null)]));"""
    r = subprocess.run([shutil.which('node'), '-e', 'const CK = {};' + js], capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ['plate', 'plate', 'plate', 'vin+spot', '']
    for box, what in (('ckvinbox', 'vin'), ('ckphbox', 'spot'), ('ckplbox', 'plate')):
        assert f'id="{box}-${{id}}"${{ckHidden(id, \'{what}\')}}>' in DEFECTS


def test_card_leads_with_handover_and_causes():
    """Порядок карточки один на телефоне и компьютере: что случилось → причины → действия → история."""
    body = DEFECTS[DEFECTS.index('const lead = handoverBlock(d, res, canAct, photosOf) + causesBlock(res);'):]
    for line in [x for x in body[:4000].splitlines() if 'actions + alertBox + timeline' in x]:
        assert line.index('lead') < line.index('actions')
    assert body[:4000].count('actions + alertBox + timeline') == 2
    for kind in ('oto_done', 'otk_rejected', 'returned', 'handed', 'passed', 'to_oto', 'closed', 'otk_approved',
                 'serial_repeat', 'reopened'):
        assert f'    {kind}: [' in DEFECTS[DEFECTS.index('function handoverBlock('):], kind
    for state in ('now', 'pending', 'fixed', 'oto_done', 'done', 'failed', 'returned', 'checked'):
        assert f"case '{state}':" in DEFECTS[DEFECTS.index('function causeState('):], state


def test_bot_sends_checklist_to_site(register_client, app, monkeypatch):
    """В боте чек-листа пока нет: «Закрыть / Дальше / В ОТО» сразу ведут в карточку на сайте, без вопросов."""
    from app import tg_actions as ta
    monkeypatch.setenv('WELDTEAM_SITE_URL', 'http://shop.local:8090')
    otk = register_client(department='ОТК')
    register_client(department='WeldTeam', login='ck_bot@x.kz')
    did = _reg(otk, 73012)
    with _db(app) as con:
        wid = con.execute("SELECT UniqueID FROM worker WHERE login='ck_bot@x.kz'").fetchone()[0]
        con.execute("UPDATE worker SET tg_chat_id='975' WHERE UniqueID=?", (wid,))
        df.act_pass(con, did, None)                                       # Производство → WeldTeam
    con = sqlite3.connect(app.config['DB_PATH'])
    try:
        press = lambda data: ta.handle_callback(con, {'id': 'cb', 'data': data,  # noqa: E731
                                                     'message': {'chat': {'id': '975'}, 'message_id': 1}})
        assert press(f'act:claim:{did}')['toast'] == 'Взято в работу'
        for action in ('close', 'pass', 'delegate_oto'):
            out = press(f'act:{action}:{did}')
            assert out['toast'].startswith('Итог этапа — по чек-листу') and not ta._DIALOGS
            assert f'/defects#d{did}' in out['send'][0][2]
        out = press(f'act:bounce:{did}')                                  # «Вернуть» — как раньше
        assert 'inline_keyboard' in out['send'][0][2] and ta._DIALOGS
    finally:
        ta._DIALOGS.clear()
        con.close()
