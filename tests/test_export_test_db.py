"""Срез дефектов с сервера (scripts/export_test_db.py) и песочница из него (qa_server --paste / --from).

С сервера уходит срез: открытые карточки самых нагруженных ганов со всей историей, сотрудники —
только фамилия, имя, отдел; без файлов фото. Переносится текстом через буфер обмена удалённого
рабочего стола. Дома песочница заменяет им дефекты копии локальной базы, а вместо каждого фото
рисует заглушку — какое фото там должно быть.
"""
import io
import json
import mimetypes
import shutil
import sqlite3

import pytest

from scripts import export_test_db, qa_server
from tests.conftest import SPOT_JPEG


@pytest.fixture()
def server_db(app, register_client):
    """База «сервера»: дефект с фото УЗК при фиксации, взятие с шильдиком, Telegram."""
    otk = register_client(department='ОТК', login='otk.real@zavod.kz')
    did = otk.post('/api/defects/register_manual', json={'g_num': 77001, 'problem_code': 'SN'}).get_json()['defect_id']
    otk.post(f'/api/defects/{did}/photo', data={'photo': (io.BytesIO(SPOT_JPEG), 'p.jpg')},
             content_type='multipart/form-data')
    path = app.config['DB_PATH']
    con = sqlite3.connect(path)
    con.execute("UPDATE worker SET tg_chat_id='TGCHAT9931', tg_link_code='TGLINK7713'")
    wid = con.execute("SELECT UniqueID FROM worker WHERE login='otk.real@zavod.kz'").fetchone()[0]
    con.execute("""INSERT INTO defect_claim (defect_id, stage_id, dept, worker_id, claimed_at, nameplate_path)
                   VALUES (?, NULL, 'Производство', ?, '2026-12-18T09:00:00', 'real_plate.jpg')""", (did, wid))
    con.commit()
    con.close()
    return {'path': path, 'defect': did}


def test_placeholder_text_is_escaped():
    svg = qa_server.placeholder_svg('<b>"x"</b>', ['a & b', '<script>'])
    assert '<b>' not in svg and '<script>' not in svg and '&amp;' in svg


@pytest.fixture()
def sample_db(server_db, register_client):
    """К «серверу» — ещё три открытые карточки на G.77002 (самый нагруженный ган)."""
    otk = register_client(department='ОТК', login='otk2.real@zavod.kz')
    ids = [otk.post('/api/defects/register_manual', json={'g_num': 77002, 'problem_code': c}).get_json()['defect_id']
           for c in ('SN', 'EO', 'CR')]
    return {**server_db, 'top': ids}


def _sample(path, guns):
    con = sqlite3.connect(path)
    try:
        return export_test_db.build_sample(con, guns)
    finally:
        con.close()


def test_sample_is_top_guns_with_history_and_no_secrets(sample_db):
    data = _sample(sample_db['path'], 1)
    t = data['tables']
    assert sorted(r[0] for r in t['defects']['rows']) == sorted(sample_db['top'])     # только G.77002
    assert len(t['defect_stage']['rows']) >= 3 and len(t['defect_occurrence']['rows']) == 3
    assert [g[1] for g in data['guns']] == [77002]
    assert data['workers'] and all(len(w) == 5 for w in data['workers'])              # id, фамилия, имя, отдел, активен
    text = json.dumps(data, ensure_ascii=False)
    assert 'zavod.kz' not in text and 'scrypt' not in text and 'pbkdf2' not in text and 'TGCHAT9931' not in text and 'TGLINK7713' not in text
    both = _sample(sample_db['path'], None)
    assert len(both['tables']['defects']['rows']) == 4


def test_sample_text_survives_clipboard_and_rejects_damage(sample_db):
    data = _sample(sample_db['path'], 2)
    text = export_test_db.encode_sample(data)
    assert text.isascii() and max(len(x) for x in text.splitlines()) <= 120
    assert export_test_db.decode_sample('мусор вокруг\r\n' + text.replace('\n', '\r\n') + '\r\nхвост') == data
    lines = text.splitlines()
    with pytest.raises(ValueError, match='не целиком'):
        export_test_db.decode_sample('\n'.join(lines[:len(lines) // 2] + ['END']))
    broken = lines[1][:10] + ('A' if lines[1][10] != 'A' else 'B') + lines[1][11:]
    with pytest.raises(ValueError):
        export_test_db.decode_sample('\n'.join([lines[0], broken] + lines[2:]))
    with pytest.raises(ValueError, match='нет среза'):
        export_test_db.decode_sample('просто текст')


def test_sandbox_from_sample_maps_to_local_refs(sample_db, tmp_path):
    data = _sample(sample_db['path'], None)
    text = export_test_db.encode_sample(data)
    local = tmp_path / 'local' / 'welding_shop.db'                    # «локальная база»: свои номера ганов
    local.parent.mkdir()
    shutil.copyfile(sample_db['path'], local)
    con = sqlite3.connect(local)
    con.execute('UPDATE gun SET UniqueID = UniqueID + 500 WHERE g_num = 77002')
    con.execute('DELETE FROM gun WHERE g_num = 77001')
    con.execute('DELETE FROM defects')
    con.commit()
    con.close()
    box = tmp_path / 'box'
    db, done = qa_server.make_sandbox_from_sample(text, local, box)
    assert done['defects'] == 4 and done['заглушки фото']['фото дефектов'] == 1
    con = sqlite3.connect(db)
    g2 = con.execute('SELECT UniqueID FROM gun WHERE g_num=77002').fetchone()[0]
    assert {r[0] for r in con.execute('SELECT gun_id FROM defects WHERE UniqueID IN (%s)'
                                      % ','.join(map(str, sample_db['top'])))} == {g2}
    assert con.execute('SELECT COUNT(*) FROM gun WHERE g_num=77001').fetchone()[0] == 1   # гана не было — заведён
    reg = con.execute("""SELECT w.login, w.password FROM defects d JOIN worker w ON w.UniqueID = d.worker_register_id
                         WHERE d.UniqueID=?""", (sample_db['defect'],)).fetchone()
    assert reg[0].startswith('srv') and reg[0].endswith('@test.local') and reg[1] == '!'
    assert con.execute('SELECT path FROM defect_photo').fetchone()[0].endswith('.svg')
    plate = con.execute('SELECT nameplate_path FROM defect_claim').fetchone()[0]
    svg = (box / 'uploads' / 'nameplates' / plate).read_text(encoding='utf-8')
    assert 'ФОТО-ЗАГЛУШКА' in svg and 'Фото шильдика сварочного пистолета G.77001' in svg
    photo = con.execute('SELECT path FROM defect_photo').fetchone()[0]
    svg = (box / 'uploads' / 'defects' / photo).read_text(encoding='utf-8')
    assert 'Фото дефекта при фиксации (УЗК)' in svg and f'Дефект #{sample_db["defect"]} · код SN' in svg
    assert mimetypes.guess_type(photo)[0] == 'image/svg+xml'                        # сайт отдаст как картинку
    assert con.execute('SELECT COUNT(*) FROM change_log WHERE table_name LIKE ?', ('defect%',)).fetchone()[0] == \
        sqlite3.connect(local).execute('SELECT COUNT(*) FROM change_log WHERE table_name LIKE ?', ('defect%',)).fetchone()[0]
    assert sqlite3.connect(local).execute('SELECT COUNT(*) FROM defects').fetchone()[0] == 0   # локальная не тронута
    with pytest.raises(ValueError):
        qa_server.make_sandbox_from_sample(text[:200], local, tmp_path / 'box2')
    assert not (tmp_path / 'box2').exists()                                 # неполный срез — песочницу не трогаем
