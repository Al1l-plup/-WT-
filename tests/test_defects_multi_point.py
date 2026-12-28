"""Фиксация нескольких точек за раз: контролёр видит много дефектов на одной детали.

Это только облегчение ввода, а не новый вид дефекта: каждая точка — обычный отдельный
дефект со своим кодом; фото и комментарий общие (у каждого дефекта своя копия файла).
Точка на другом гане, чем первая с известным ганом, и повтор точки в списке не дают
записать ни одной — форма подсвечивает их, сервер проверяет сам.
"""
import io
import json
import pathlib
import sqlite3

import pytest


def _png(name='reg.png'):
    return (io.BytesIO(b'\x89PNG\r\n\x1a\nmulti'), name)


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _guns(app):
    """(model_id, {gun_id: [№ точек]}) — модель, где у двух ганов хотя бы по 2 точки. Только
    точки с одним действующим ганом и номером без дублей в модели — ган определяется однозначно."""
    db = _db(app)
    try:
        rows = db.execute("""
            SELECT s.model_id, s.spot_number, MIN(ws.gun_id)
            FROM spot s JOIN welding_setup ws ON ws.spot_id = s.UniqueID AND ws.is_active = 1
            WHERE s.model_id IS NOT NULL
              AND (SELECT COUNT(*) FROM spot s2 WHERE s2.model_id = s.model_id AND s2.spot_number = s.spot_number) = 1
            GROUP BY s.UniqueID HAVING COUNT(DISTINCT ws.gun_id) = 1
            ORDER BY s.model_id, MIN(ws.gun_id), s.spot_number""").fetchall()
    finally:
        db.close()
    by_model = {}
    for model_id, num, gun in rows:
        by_model.setdefault(model_id, {}).setdefault(gun, []).append(str(num))
    for model_id, guns in by_model.items():
        big = {g: n for g, n in guns.items() if len(n) >= 3}
        if len(big) >= 2:
            return model_id, big
    pytest.skip('в тестовой базе нет модели с двумя ганами по 3 точки')


def _codes(app, n=2):
    db = _db(app)
    try:
        return [r[0] for r in db.execute('SELECT code FROM defect_code ORDER BY code LIMIT ?', (n,))]
    finally:
        db.close()


def _defect_count(app):
    db = _db(app)
    try:
        return db.execute('SELECT COUNT(*) FROM defects').fetchone()[0]
    finally:
        db.close()


def _register(c, model_id, points, photo=False, comment=''):
    data = {'model_id': str(model_id), 'points': json.dumps(points), 'comment': comment}
    if photo:
        data['photo'] = _png()
    r = c.post('/api/defects/register', data=data, content_type='multipart/form-data')
    return r.status_code, r.get_json()


def test_points_on_one_gun_become_separate_defects_with_own_photo_copies(register_client, app):
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    (gun, nums), = list(guns.items())[:1]
    a, b = _codes(app)
    pts = [{'spot_number': nums[0], 'problem_code': a}, {'spot_number': nums[1], 'problem_code': a},
           {'spot_number': nums[2], 'problem_code': b}]
    code, j = _register(otk, model_id, pts, photo=True, comment='вся деталь')
    assert code == 200 and j['status'] == 'success', j
    ids = [d['defect_id'] for d in j['defects']]
    assert len(set(ids)) == 3 and j['message'].startswith('Зафиксировано дефектов: 3')
    db = _db(app)
    try:
        got = db.execute(f'SELECT spot_id, gun_id, problem_code FROM defects WHERE UniqueID IN ({",".join("?" * 3)}) '
                         'ORDER BY UniqueID', ids).fetchall()
        assert [g[2] for g in got] == [a, a, b]                     # свой код у каждой точки
        assert {g[1] for g in got} == {gun}
        comments = [r[0] for r in db.execute(
            f'SELECT comment FROM defect_occurrence WHERE defect_id IN ({",".join("?" * 3)})', ids)]
        assert comments == ['вся деталь'] * 3                       # комментарий — у каждого выявления
        photos = db.execute(f'SELECT defect_id, path FROM defect_photo WHERE defect_id IN ({",".join("?" * 3)})',
                            ids).fetchall()
    finally:
        db.close()
    assert sorted(p[0] for p in photos) == sorted(ids)              # одно фото — к каждому дефекту
    assert len({p[1] for p in photos}) == 3                         # у каждого свой файл
    folder = pathlib.Path(app.config['DB_PATH']).parent / 'uploads' / 'defects'
    assert all((folder / p[1]).read_bytes() == b'\x89PNG\r\n\x1a\nmulti' for p in photos)


def test_deleting_photo_of_one_point_keeps_the_others(register_client, app):
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    nums = list(guns.values())[0]
    code = _codes(app, 1)[0]
    _c, j = _register(otk, model_id, [{'spot_number': n, 'problem_code': code} for n in nums[:2]], photo=True)
    first, second = (d['defect_id'] for d in j['defects'])
    db = _db(app)
    try:
        pid = db.execute('SELECT UniqueID FROM defect_photo WHERE defect_id=?', (first,)).fetchone()[0]
        other = db.execute('SELECT path FROM defect_photo WHERE defect_id=?', (second,)).fetchone()[0]
    finally:
        db.close()
    assert otk.delete(f'/api/defects/{first}/photo/{pid}').get_json()['status'] == 'success'
    assert (pathlib.Path(app.config['DB_PATH']).parent / 'uploads' / 'defects' / other).is_file()


def test_points_on_different_guns_are_split_by_gun(register_client, app):
    """УЗК клещей не видит: точки разных ганов сервер сам делит, у каждого дефекта свой ган."""
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    (g1, n1), (g2, n2) = list(guns.items())[:2]
    code = _codes(app, 1)[0]
    pts = [{'spot_number': n, 'problem_code': code} for n in (n1[0], n1[1], n2[0])]
    status, j = _register(otk, model_id, pts)
    assert status == 200 and [d['spot_number'] for d in j['defects']] == [n1[0], n1[1], n2[0]]
    db = _db(app)
    try:
        got = [db.execute('SELECT gun_id FROM defects WHERE UniqueID=?', (d['defect_id'],)).fetchone()[0]
               for d in j['defects']]
    finally:
        db.close()
    assert got == [g1, g1, g2]


def test_same_point_twice_in_list_is_rejected(register_client, app):
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    num = list(guns.values())[0][0]
    code = _codes(app, 1)[0]
    before = _defect_count(app)
    status, j = _register(otk, model_id, [{'spot_number': num, 'problem_code': code},
                                          {'spot_number': num.zfill(4) if len(num) < 4 else '0' + num,
                                           'problem_code': code}])
    assert status == 400 and 'дважды' in j['message'] and j['bad']
    assert _defect_count(app) == before


def test_point_missing_from_base_does_not_block(register_client, app):
    """Точки нет в базе — ган неизвестен: как и одиночная фиксация, пишется вручную."""
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    num = list(guns.values())[0][0]
    code = _codes(app, 1)[0]
    status, j = _register(otk, model_id, [{'spot_number': num, 'problem_code': code},
                                          {'spot_number': '987654', 'problem_code': code}])
    assert status == 200 and j['found_in_db'] is False
    assert [d['found_in_db'] for d in j['defects']] == [True, False]
    assert 'не найдена в БД' in j['message']


def test_points_need_codes_and_model(register_client, app):
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    num = list(guns.values())[0][0]
    assert _register(otk, model_id, [{'spot_number': num, 'problem_code': ''}])[0] == 400
    assert _register(otk, 'мусор', [{'spot_number': num, 'problem_code': 'CR'}])[0] == 400   # не 500
    too_many = [{'spot_number': str(i), 'problem_code': 'CR'} for i in range(1, 32)]
    status, j = _register(otk, model_id, too_many)
    assert status == 400 and '30' in j['message']
    r = otk.post('/api/defects/register', data={'model_id': str(model_id), 'points': 'не json'},
                 content_type='multipart/form-data')
    assert r.status_code == 400


def test_only_uzk_registers_several_points(register_client, app):
    prod = register_client(department='Производство', login='mp_prod@x.kz')
    model_id, guns = _guns(app)
    num = list(guns.values())[0][0]
    assert _register(prod, model_id, [{'spot_number': num, 'problem_code': 'CR'}])[0] == 403


def test_spot_check_tells_gun_for_the_form(register_client, app):
    otk, ito = register_client(department='ОТК'), register_client(department='ИТО')
    model_id, guns = _guns(app)
    gun, nums = list(guns.items())[0]
    j = ito.get(f'/api/defects/spot_check?model_id={model_id}&spot={nums[0]}').get_json()
    assert j['found'] is True and j['gun_id'] == gun and j['gun'].startswith('G.')
    assert 'gun' not in otk.get(f'/api/defects/spot_check?model_id={model_id}&spot={nums[0]}').get_json()
    missing = ito.get(f'/api/defects/spot_check?model_id={model_id}&spot=987654').get_json()
    assert missing['found'] is False and missing['gun_id'] is None
    assert otk.get('/api/defects/spot_check?model_id=x&spot=1').status_code == 400
    assert otk.get(f'/api/defects/spot_check?model_id={model_id}&spot=').status_code == 400


DEFECTS = pathlib.Path('app/templates/defects.html').read_text(encoding='utf-8')


def test_form_sends_point_list_and_checks_gun_while_typing():
    """Форма: строки «точка + код», «＋ Ещё точка», подсказка гана — и та же одна отправка."""
    assert 'id="regAddPoint"' in DEFECTS and 'id="regPoints"' in DEFECTS
    assert 'points: JSON.stringify(points)' in DEFECTS
    assert '/api/defects/spot_check?model_id=' in DEFECTS
    assert 'id="regSpotInput"' not in DEFECTS, 'старое одиночное поле точки осталось в форме'
    # код новой строки — как у первой; поменяли код первой — идут за ним строки без своего кода
    assert "sel.dataset.want = first ? first.value : ''" in DEFECTS
    assert "if (!s.dataset.own) s.value = sel.value" in DEFECTS


def test_photo_stream_rewound_for_every_defect():
    src = pathlib.Path('app/blueprints/defects.py').read_text(encoding='utf-8')
    fn = src[src.index('def _save_photos'):src.index('def _registration_target')]
    assert fn.index('f.stream.seek(0)') < fn.index('f.save(')


def test_single_point_without_list_still_works(register_client, app):
    """Старый запрос (spot_number + problem_code без points) — как раньше."""
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    num = list(guns.values())[0][0]
    j = otk.post('/api/defects/register', json={'model_id': str(model_id), 'spot_number': num,
                                                'problem_code': _codes(app, 1)[0]}).get_json()
    assert j['status'] == 'success' and len(j['defects']) == 1
    assert j['message'].startswith('Дефект ') and 'зафиксирован' in j['message']
