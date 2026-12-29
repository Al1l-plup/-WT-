"""Кейсы по гану (идея и решения Алибека 2026-12-18).

Кейс — открытые карточки одного гана. У каждого отдела своя часть — карточки на его этапе;
передали дальше — карточки переходят в часть следующего отдела. На согласовании УЗК карточки в
кейсе, но не в части: УЗК согласует каждую отдельно, как раньше. Отдел отмечает в своей части
карточки с одной причиной и отрабатывает их одним действием — один чек-лист, одно фото точки, один
шильдик; карточки, к коду которых найденная причина не относится, остаются в кейсе.
"""
import io
import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from app import defect_flow as df
from app import nameplates, stage_photos
from tests.conftest import NAMEPLATE_JPEG, SPOT_JPEG, claim

NEAR = 'Точка рядом'                                          # только недогрев: SN есть, EO и CR нет
WATER = 'Кран воды не открыт — колпак перегревается'          # только перегрев
ANGLE = 'Угол гана не 90° — касание краем наконечника'


def _db(app):
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    return con


def _reg(otk, g_num, code):
    return otk.post('/api/defects/register_manual', json={'g_num': g_num, 'problem_code': code}).get_json()['defect_id']


def _state(app, did):
    with _db(app) as con:
        return tuple(con.execute('SELECT status, current_stage_dept FROM defects WHERE UniqueID=?', (did,)).fetchone())


def _cause_id(app, text):
    with _db(app) as con:
        return con.execute("SELECT UniqueID FROM defect_cause WHERE dept='Производство' AND text LIKE ?",
                           (text.split(' —')[0] + '%',)).fetchone()[0]


def _act(c, ids, action='checklist', causes=(), photo=False, plate=False, **extra):
    form = {'ids': json.dumps(ids), 'action': action, 'causes': json.dumps(list(causes)), **extra}
    if photo:
        form['photo'] = (io.BytesIO(SPOT_JPEG), 'spot.jpg')
    if plate:
        form['plate'] = (io.BytesIO(NAMEPLATE_JPEG), 'plate.jpg')
    return c.post('/api/cases/act', data=form, content_type='multipart/form-data')


@pytest.fixture()
def people(register_client):
    return {'otk': register_client(department='ОТК'),
            'prod': register_client(department='Производство', login='cs_prod@x.kz'),
            'prod2': register_client(department='Производство', login='cs_prod2@x.kz'),
            'ito': register_client(department='ИТО', login='cs_ito@x.kz')}


@pytest.fixture()
def case(people):
    """Ган 74001: два SN, EO и CR — все у Производства (часть кейса Производства)."""
    otk = people['otk']
    return {'sn1': _reg(otk, 74001, 'SN'), 'sn2': _reg(otk, 74001, 'SN'),
            'eo': _reg(otk, 74001, 'EO'), 'cr': _reg(otk, 74001, 'CR')}


def test_board_rows_carry_gun_for_cases(people, case):
    rows = {r['UniqueID']: r for r in people['prod'].get('/api/defects/all').get_json()['open']}
    guns = {rows[d]['gun_id'] for d in case.values()}
    assert len(guns) == 1 and None not in guns
    other = _reg(people['otk'], 74002, 'SN')
    rows = {r['UniqueID']: r for r in people['prod'].get('/api/defects/all').get_json()['open']}
    assert rows[other]['gun_id'] not in guns


def test_group_checklist_is_union_of_codes(people, case, app):
    r = people['prod'].post('/api/cases/checklist', json={'ids': [case['sn1'], case['eo']]}).get_json()
    assert r['status'] == 'success' and r['mode'] == 'checklist' and r['part'] == 'Производство'
    items = {i['text']: i for i in r['items']}
    assert items[NEAR]['codes'] == ['SN'] and items[NEAR]['ids'] == [case['sn1']]
    assert items[ANGLE]['codes'] == ['SN', 'EO'] and WATER not in items
    assert items['Другое']['codes'] == ['SN', 'EO']                      # «любой код» — у всех
    assert list(items)[-1] == 'Другое'                                   # порядок справочника


def test_claim_part_takes_free_cards_only(people, case, app):
    p = people
    claim(p['prod2'], case['cr'])                                       # одну уже взял коллега
    r = p['prod'].post('/api/cases/claim', json={'ids': list(case.values())})
    assert r.status_code == 200, r.get_json()
    assert (r.get_json()['taken'], r.get_json()['busy']) == (3, 1)
    with _db(app) as con:
        mine = con.execute("""SELECT COUNT(*) FROM defects WHERE assigned_worker_id=(SELECT UniqueID FROM worker
                              WHERE login='cs_prod@x.kz')""").fetchone()[0]
    assert mine == 3
    again = p['prod'].post('/api/cases/claim', json={'ids': list(case.values())}).get_json()
    assert again['taken'] == 0 and 'Свободных карточек нет' in again['message']
    assert p['ito'].post('/api/cases/claim', json={'ids': [case['sn1']]}).status_code == 403   # не его этап


def test_mixed_group_closes_matching_codes_and_keeps_the_rest(people, case, app):
    p = people
    ids = [case['sn1'], case['sn2'], case['eo']]
    p['prod'].post('/api/cases/claim', json={'ids': ids})
    near = {'id': _cause_id(app, NEAR), 'result': 'fixed'}
    plan = p['prod'].post('/api/cases/plan', json={'ids': ids, 'action': 'checklist', 'causes': [near]}).get_json()
    assert {x['id']: x['outcome'] for x in plan['plan']} == {case['sn1']: 'close', case['sn2']: 'close', case['eo']: None}
    assert plan['need_photo'] and not plan['need_plate']
    r = _act(p['prod'], ids, causes=[near], photo=True)
    assert r.status_code == 200, r.get_json()
    assert 'остались в кейсе: 1' in r.get_json()['message']
    assert _state(app, case['sn1']) == ('pending_otk', 'ОТК') and _state(app, case['sn2']) == ('pending_otk', 'ОТК')
    assert _state(app, case['eo']) == ('in_review', 'Производство')        # причина не к её коду — в кейсе
    with _db(app) as con:
        eo_owner = con.execute('SELECT assigned_worker_id FROM defects WHERE UniqueID=?', (case['eo'],)).fetchone()[0]
        assert eo_owner is not None                                      # взятие оставшейся карточки не снято
        g = con.execute('SELECT UniqueID, size, dept, action FROM defect_group').fetchall()
        assert [(x['size'], x['dept'], x['action']) for x in g] == [(2, 'Производство', 'checklist')]
        st = con.execute("""SELECT defect_id FROM defect_stage WHERE group_id=? ORDER BY defect_id""",
                         (g[0]['UniqueID'],)).fetchall()
        assert [x[0] for x in st] == [case['sn1'], case['sn2']]
        photos = con.execute("""SELECT defect_id, path, stage_id FROM defect_photo
                                WHERE defect_id IN (?, ?)""", (case['sn1'], case['sn2'])).fetchall()
        causes = con.execute('SELECT defect_id, text, result FROM defect_stage_cause ORDER BY defect_id').fetchall()
    # одно фото на группу — у каждой карточки своя копия файла на её этапе
    assert len(photos) == 2 and photos[0]['path'] != photos[1]['path'] and all(x['stage_id'] for x in photos)
    folder = stage_photos.folder(app.config['DB_PATH'])
    assert all(os.path.isfile(os.path.join(folder, x['path'])) for x in photos)
    assert [(x['defect_id'], x['result']) for x in causes] == [(case['sn1'], 'fixed'), (case['sn2'], 'fixed')]
    # в истории карточки видно, что отработана группой
    stages = p['prod'].get(f'/api/defects/{case["sn1"]}').get_json()['stages']
    assert [s['group_size'] for s in stages if s['outcome'] == 'closed'] == [2]


def test_group_close_needs_one_spot_photo(people, case, app):
    p = people
    ids = [case['sn1'], case['sn2']]
    p['prod'].post('/api/cases/claim', json={'ids': ids})
    r = _act(p['prod'], ids, causes=[{'id': _cause_id(app, NEAR), 'result': 'fixed'}])
    assert r.status_code == 400 and r.get_json()['message'] == df.CLOSE_PHOTO_MISSING
    assert _state(app, case['sn1']) == ('in_review', 'Производство')


def test_one_group_different_outcomes_one_nameplate(people, case, app):
    p = people
    ids = [case['sn1'], case['cr']]
    p['prod'].post('/api/cases/claim', json={'ids': ids})
    causes = [{'id': _cause_id(app, NEAR), 'result': 'fixed'}, {'id': _cause_id(app, WATER), 'result': 'handover'}]
    plan = p['prod'].post('/api/cases/plan', json={'ids': ids, 'action': 'checklist', 'causes': causes}).get_json()
    assert {x['id']: (x['outcome'], x['to']) for x in plan['plan']} == {
        case['sn1']: ('close', 'ОТК'), case['cr']: ('to_oto', 'ОТО')}
    assert plan['need_photo'] and plan['need_plate']
    r = _act(p['prod'], ids, causes=causes, photo=True)
    assert r.status_code == 400 and r.get_json()['message'] == df.NAMEPLATE_MISSING
    r = _act(p['prod'], ids, causes=causes, photo=True, plate=True)
    assert r.status_code == 200, r.get_json()
    assert _state(app, case['sn1']) == ('pending_otk', 'ОТК') and _state(app, case['cr']) == ('at_oto', 'ОТО')
    with _db(app) as con:
        plates = [x[0] for x in con.execute('SELECT nameplate_path FROM defect_claim WHERE nameplate_path IS NOT NULL')]
        spot_on_cr = con.execute('SELECT COUNT(*) FROM defect_photo WHERE defect_id=?', (case['cr'],)).fetchone()[0]
    assert len(plates) == 1                                  # шильдик — только переданной карточке
    assert os.path.isfile(os.path.join(nameplates.folder(app.config['DB_PATH']), plates[0]))
    assert spot_on_cr == 0                                   # фото точки — только закрытой


def test_nothing_found_passes_whole_group_by_route(people, case, app):
    p = people
    ids = [case['sn1'], case['cr'], case['eo']]
    p['prod'].post('/api/cases/claim', json={'ids': ids})
    plan = p['prod'].post('/api/cases/plan', json={'ids': ids, 'action': 'checklist', 'causes': []}).get_json()
    assert {x['id']: (x['outcome'], x['to']) for x in plan['plan']} == {
        case['sn1']: ('pass', 'WeldTeam'), case['cr']: ('pass', 'WeldTeam'), case['eo']: ('pass', 'ИТО')}
    r = _act(p['prod'], ids, plate=True, comment='Всё проверили на гане')
    assert r.status_code == 200, r.get_json()
    assert [_state(app, d)[1] for d in ids] == ['WeldTeam', 'WeldTeam', 'ИТО']
    with _db(app) as con:
        plates = [x[0] for x in con.execute('SELECT nameplate_path FROM defect_claim WHERE nameplate_path IS NOT NULL')]
    assert len(set(plates)) == 3                             # у каждой карточки своя копия шильдика


def test_group_is_all_or_nothing(people, case, app):
    p = people
    claim(p['prod'], case['sn1'])
    claim(p['prod2'], case['sn2'])                           # вторую карточку взял коллега
    folder = stage_photos.folder(app.config['DB_PATH'])
    before = set(os.listdir(folder))
    r = _act(p['prod'], [case['sn1'], case['sn2']], causes=[{'id': _cause_id(app, NEAR), 'result': 'fixed'}],
             photo=True)
    assert r.status_code == 403 and 'группа не сохранена' in r.get_json()['message']
    assert _state(app, case['sn1']) == ('in_review', 'Производство')
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_photo').fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM defect_group').fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM defect_stage_cause').fetchone()[0] == 0
    assert set(os.listdir(folder)) == before                 # файлы несохранённой группы убраны


def test_group_must_be_one_part_of_one_case(people, case, app):
    p = people
    other_gun = _reg(p['otk'], 74002, 'SN')
    r = p['prod'].post('/api/cases/checklist', json={'ids': [case['sn1'], other_gun]})
    assert r.status_code == 400 and 'одного гана' in r.get_json()['message']
    assert p['prod'].post('/api/cases/checklist', json={'ids': []}).status_code == 400
    assert p['prod'].post('/api/cases/checklist', json={'ids': ['x']}).status_code == 400
    assert p['ito'].post('/api/cases/checklist', json={'ids': [case['sn1']]}).status_code == 403
    # карточка ушла дальше по маршруту — она в части другого отдела
    p['prod'].post('/api/cases/claim', json={'ids': [case['cr']]})
    assert _act(p['prod'], [case['cr']], plate=True).status_code == 200
    r = p['prod'].post('/api/cases/checklist', json={'ids': [case['sn1'], case['cr']]})
    assert r.status_code == 400 and 'одной части' in r.get_json()['message']


def test_pending_otk_is_out_of_parts_and_reject_returns_card(people, case, app):
    p = people
    p['prod'].post('/api/cases/claim', json={'ids': [case['sn1']]})
    near = {'id': _cause_id(app, NEAR), 'result': 'fixed'}
    assert _act(p['prod'], [case['sn1']], causes=[near], photo=True).status_code == 200
    r = p['prod'].post('/api/cases/checklist', json={'ids': [case['sn1'], case['sn2']]})
    assert r.status_code == 400 and 'не на отработке' in r.get_json()['message']
    # УЗК — по одной карточке, как раньше: не согласовал → карточка вернулась в часть отдела
    claim(p['otk'], case['sn1'])
    p['otk'].post(f'/api/defects/{case["sn1"]}/photo', data={'photo': (io.BytesIO(SPOT_JPEG), 'x.jpg')},
                  content_type='multipart/form-data')
    r = p['otk'].post(f'/api/defects/{case["sn1"]}/act', json={'action': 'otk_reject', 'reason': 'Точка не та'})
    assert r.status_code == 200, r.get_json()
    assert _state(app, case['sn1']) == ('in_review', 'Производство')
    r = p['prod'].post('/api/cases/checklist', json={'ids': [case['sn1'], case['sn2']]})
    assert r.status_code == 200


def test_otk_part_is_not_grouped(people, app):
    p = people
    did = _reg(p['otk'], 74003, 'SN')
    with _db(app) as con:                                    # возврат в УЗК на исправление данных
        con.execute("UPDATE defects SET current_stage_dept='ОТК' WHERE UniqueID=?", (did,))
    r = p['otk'].post('/api/cases/checklist', json={'ids': [did]})
    assert r.status_code == 400 and 'по одной' in r.get_json()['message']


def test_back_from_oto_cards_group_with_plain_actions(people, case, app, register_client):
    """Вернулись от ОТО — у них только «Закрыть» / «Дальше»: группой так же, без чек-листа; вперемешку с
    картами под чек-лист — нельзя."""
    p = people
    with _db(app) as con:                                    # обе SN — после контрмеры ОТО
        for did in (case['sn1'], case['sn2']):
            sid = df.open_stage_id(con, did)
            con.execute("UPDATE defect_stage SET left_at='2026-12-18 08:00', outcome='oto_done' WHERE UniqueID=?", (sid,))
            df._open_stage(con, did, 'Производство', None)
        con.commit()
    ids = [case['sn1'], case['sn2']]
    p['prod'].post('/api/cases/claim', json={'ids': ids + [case['cr']]})
    assert p['prod'].post('/api/cases/checklist', json={'ids': ids}).get_json()['mode'] == 'plain'
    assert p['prod'].post('/api/cases/checklist', json={'ids': ids + [case['cr']]}).get_json()['mode'] == 'mixed'
    r = _act(p['prod'], ids + [case['cr']], action='close', countermeasure='Заменили колпаки', photo=True)
    assert r.status_code == 400 and 'разными группами' in r.get_json()['message']
    r = _act(p['prod'], ids, action='checklist', causes=[])
    assert r.status_code == 400 and 'чек-лист не нужен' in r.get_json()['message']
    r = _act(p['prod'], ids, action='close', countermeasure='Заменили колпаки', photo=True)
    assert r.status_code == 200, r.get_json()
    assert [_state(app, d) for d in ids] == [('pending_otk', 'ОТК')] * 2


def test_oto_group_is_one_countermeasure_back_to_sender(people, case, app, register_client):
    """Карточки кейса в ОТО: без чек-листа, видно, что просят, — одна контрмера, все вернулись отправителю."""
    p = people
    oto = register_client(department='ОТО', login='cs_oto@x.kz')
    ids = [case['sn1'], case['sn2']]
    with _db(app) as con:
        for did in ids:
            con.execute("""INSERT INTO defect_stage_cause (defect_id, stage_id, dept, grp, text, result, to_dept, created_at)
                           VALUES (?,?,'Производство','Machine','Лезвие заточника','handover','ОТО','2026-12-28')""",
                        (did, df.open_stage_id(con, did)))
            df.act_delegate_oto(con, did, 'Производство', None, 'Нужен ОТО: Лезвие заточника')
        con.commit()
    oto.post('/api/cases/claim', json={'ids': ids})
    r = oto.post('/api/cases/checklist', json={'ids': ids}).get_json()
    assert r['mode'] == 'oto' and r['items'] == [] and r['brief'] == [{'text': 'Лезвие заточника', 'n': 2}]
    assert _act(oto, ids, action='checklist').get_json()['message'] == df.OTO_ONLY_DOES
    plan = oto.post('/api/cases/plan', json={'ids': ids, 'action': 'oto'}).get_json()['plan']
    assert {(x['outcome'], x['to']) for x in plan} == {('oto', 'Производство')}
    assert _act(oto, ids, action='oto', countermeasure='Заменили лезвие').status_code == 200
    assert [_state(app, d) for d in ids] == [('in_review', 'Производство')] * 2
    r = p['prod'].post('/api/cases/checklist', json={'ids': ids}).get_json()
    assert r['mode'] == 'plain' and r['brief'] == [{'text': 'Заменили лезвие', 'n': 2}]


def test_group_keeps_cards_with_a_cause_left_for_another_dept(people, case, app):
    """Вернулись от ОТО группой, у одной осталась причина за ИТО: «Закрыть» закроет остальные, а она
    останется в кейсе; «Передать дальше» отправит её в ИТО."""
    p = people
    ids = [case['sn1'], case['sn2']]
    with _db(app) as con:
        for did in ids:
            sid = df.open_stage_id(con, did)
            todo = [('Лезвие заточника', 'ОТО')] + ([('Зазор между листами', 'ИТО')] if did == case['sn2'] else [])
            for text, to in todo:
                con.execute("""INSERT INTO defect_stage_cause (defect_id, stage_id, dept, grp, text, result, to_dept, created_at)
                               VALUES (?,?,'Производство','Machine',?,'handover',?,'2026-12-28')""", (did, sid, text, to))
            df.act_delegate_oto(con, did, 'Производство', None, 'x')
            df.act_oto_countermeasure(con, did, None, 'Заменили лезвие')
        con.commit()
    p['prod'].post('/api/cases/claim', json={'ids': ids})
    ask = lambda x: p['prod'].post('/api/cases/checklist', json={'ids': x}).get_json()['pass_only']  # noqa: E731
    assert ask(ids) is False and ask([case['sn2']]) is True             # форма сразу открывается на «Передать»
    plan = p['prod'].post('/api/cases/plan', json={'ids': ids, 'action': 'close'}).get_json()['plan']
    assert [(x['outcome'], x['to'], x['stay']) for x in plan] == [('close', 'ОТК', None), (None, 'ИТО', 'pending')]
    r = _act(p['prod'], [case['sn2']], action='close', countermeasure='ок', photo=True)
    assert r.status_code == 400 and r.get_json()['message'] == df.GROUP_ALL_PENDING
    r = _act(p['prod'], ids, action='close', countermeasure='ок', photo=True)
    assert r.status_code == 200 and 'остались в кейсе: 1 (осталась причина за другим отделом)' in r.get_json()['message']
    assert [_state(app, d) for d in ids] == [('pending_otk', 'ОТК'), ('in_review', 'Производство')]
    r = _act(p['prod'], [case['sn2']], action='pass', plate=True)
    assert r.status_code == 200 and _state(app, case['sn2']) == ('in_review', 'ИТО')


def test_page_has_cases_view():
    root = Path(__file__).resolve().parents[1]
    page = (root / 'app' / 'templates' / 'defects.html').read_text(encoding='utf-8')
    assert 'data-tab="cases"' in page and '/static/defect-cases.js?v=' in page
    assert "$('dfilters').classList.toggle('off', TAB === 'cases')" in page      # один период на экране: даты таблицы на кейсы не действуют
    js = (root / 'app' / 'static' / 'defect-cases.js').read_text(encoding='utf-8')
    for api in ('/api/cases/checklist', '/api/cases/plan', '/api/cases/claim', '/api/cases/act'):
        assert api in js


def test_work_only_fresh_cards_of_a_gun(people, case, app):
    """Период в кейсе (просьба Алибека 2026-12-29): взяли и отработали только сегодняшние — старые карточки гана не тронуты."""
    p, old, fresh = people, [case['sn1'], case['eo']], [case['sn2'], case['cr']]
    with _db(app) as con:
        for d in old:
            con.execute("UPDATE defects SET df_date='2026-01-10' WHERE UniqueID=?", (d,))
            con.execute("UPDATE defect_occurrence SET occ_date='2026-01-10' WHERE defect_id=?", (d,))
    rows = {r['UniqueID']: r for r in p['prod'].get('/api/defects/all').get_json()['open']}
    assert {rows[d]['last_date'][:10] for d in old} == {'2026-01-10'}      # по этой дате страница и собирает период
    assert all(rows[d]['last_date'][:10] > '2026-01-10' for d in fresh)
    assert p['prod'].post('/api/cases/claim', json={'ids': fresh}).status_code == 200
    r = _act(p['prod'], fresh, plate=True)                                 # причин не нашли — дальше по маршруту
    assert r.status_code == 200, r.get_json()
    assert [_state(app, d) for d in fresh] == [('in_review', 'WeldTeam')] * 2
    with _db(app) as con:
        for d in old:
            assert tuple(con.execute('SELECT current_stage_dept, assigned_worker_id FROM defects WHERE UniqueID=?',
                                     (d,)).fetchone()) == ('Производство', None)


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_period_of_a_case():
    """Период: какие карточки попадают в кейс, в «Взять часть» и в группу — tests/js/defect_cases.check.js."""
    r = subprocess.run([shutil.which('node'), str(Path(__file__).parent / 'js' / 'defect_cases.check.js')],
                       capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, f'{r.stdout}\n{r.stderr}'
