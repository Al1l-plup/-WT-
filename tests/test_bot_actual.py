"""Бот: кнопка «📋 Актуальные» — открытые дефекты, за которые человек отвечает (по зонам и роли),
с полями доски кроме этапа. И приглашение на сайте: «Копировать ссылку», без «✕»."""
import json
import sqlite3
from pathlib import Path

from app import defect_flow as df
from app import notifications as n
from app.notifications import ACTUAL_KEYBOARD, BTN_ACTUAL, NO_KEYBOARD, bot_reply

CHERY = 1
DEFECTS_HTML = Path(__file__).resolve().parents[1] / 'app' / 'templates' / 'defects.html'


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _person(db, login, chat, role=None, zones=()):
    wid = db.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]
    db.execute('UPDATE worker SET area_role=?, tg_chat_id=? WHERE UniqueID=?', (role, chat, wid))
    for brand_id, seg in zones:
        db.execute('INSERT INTO worker_area (worker_id, brand_id, segment) VALUES (?,?,?)', (wid, brand_id, seg))
    db.commit()
    return wid


def _defect(db, otk, station, g):
    did = otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': 'CR'}).get_json()['defect_id']
    db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', ('Chery', station, did))
    db.commit()
    return did


def _ask(db, chat, text=BTN_ACTUAL):
    return bot_reply(db, {'message': {'chat': {'id': chat}, 'text': text}})


def _setup(app, register_client):
    otk = register_client(department='ОТК', login='a_otk@weldteam.kz', surname='Контролёров', name='Олег')
    for key in ('master', 'head', 'op', 'wt'):
        register_client(department='WeldTeam' if key == 'wt' else 'Производство', login=f'a_{key}@weldteam.kz')
    db = _db(app)
    ids = {'otk': db.execute("SELECT UniqueID FROM worker WHERE login='a_otk@weldteam.kz'").fetchone()[0],
           'master': _person(db, 'a_master@weldteam.kz', '901', 'master', [(CHERY, 'BS L-20')]),
           'head': _person(db, 'a_head@weldteam.kz', '902', 'head'),
           'op': _person(db, 'a_op@weldteam.kz', '903', 'operator'),
           'wt': _person(db, 'a_wt@weldteam.kz', '904')}
    d = {'mine': _defect(db, otk, 'CH-BS L-20', 97900), 'other': _defect(db, otk, 'CH-BS L-40', 97901),
         'closed': _defect(db, otk, 'CH-BS L-20', 97902)}
    df.act_close(db, d['closed'], 'Производство', ids['master'], 'п', 'к', '1')
    df.act_otk_approve(db, d['closed'], ids['otk'])
    df.act_pass(db, d['other'], ids['head'])              # «other» ушёл на этап WeldTeam
    db.commit()
    return ids, d, db


def test_actual_lists_only_my_open_defects(register_client, app):
    """Мастер станции BS L-20: только открытый дефект своей станции, с полями доски кроме этапа."""
    _ids, d, db = _setup(app, register_client)
    chat, text, markup = _ask(db, '901')
    assert chat == '901' and markup == ACTUAL_KEYBOARD
    assert 'Актуальные дефекты · 1' in text and 'Chery: BS L-20' in text
    assert f'#{d["mine"]}' in text and f'#{d["other"]}' not in text and f'#{d["closed"]}' not in text
    # две строки на дефект: тип · точка (нет точки — G-№) · станция; контролёр · дата · номер
    body = text.split('\n\n', 1)[1]
    assert body.count('\n') == 1
    assert '<b>CR</b> · 📍 G-97900 · 🏭 <code>CH-BS L-20</code>' in body
    assert '👤 Контролёров О. · ' in body and body.rstrip().endswith(f'#{d["mine"]}')
    assert 'Chery' not in body and 'WeldTeam' not in text and 'Производство' not in text   # ни модели, ни этапа
    for ask in ('/actual', '/actual@defects_bs_bot', 'актуальные'):
        assert _ask(db, '901', ask)[1] == text
    db.close()


def test_actual_without_zones_by_role(register_client, app):
    """Зон нет: начальнику — весь цех, оператору — ничего, остальным — этап их отдела."""
    _ids, d, db = _setup(app, register_client)
    head = _ask(db, '902')[1]
    assert 'весь цех' in head and f'#{d["mine"]}' in head and f'#{d["other"]}' in head
    op = _ask(db, '903')[1]
    assert 'Актуальных дефектов нет' in op and 'станции не назначены' in op
    wt = _ask(db, '904')[1]
    assert 'этап «WeldTeam»' in wt and f'/d{d["other"]}' in wt and f'/d{d["mine"]}' not in wt   # WeldTeam: /d<номер>
    db.close()


def test_actual_links_and_cut(register_client, app, monkeypatch):
    """Номер дефекта — ссылка на его карточку; длинный список режется: «и ещё N — на сайте»."""
    monkeypatch.setenv('WELDTEAM_SITE_URL', 'http://10.0.0.5:8090')
    _ids, d, db = _setup(app, register_client)
    text = _ask(db, '902')[1]
    assert f'<a href="http://10.0.0.5:8090/defects#d{d["mine"]}">#{d["mine"]}</a>' in text
    monkeypatch.setattr(n, '_ACTUAL_TEXT_MAX', 200)
    text = _ask(db, '902')[1]
    assert '… и ещё' in text and 'defects#mine' in text
    db.close()


def test_bot_keyboard_and_unlinked(register_client, app):
    """Подключение и любое сообщение подключённого — с кнопкой «Актуальные»; /stop её убирает;
    чужому чату — как подключиться."""
    _ids, _d, db = _setup(app, register_client)
    assert json.loads(ACTUAL_KEYBOARD)['keyboard'][0][0]['text'] == BTN_ACTUAL
    chat, text, markup = _ask(db, '901', 'привет')
    assert markup == ACTUAL_KEYBOARD and BTN_ACTUAL in text
    assert _ask(db, '901', '/start')[2] == ACTUAL_KEYBOARD                      # уже подключён
    chat, text, markup = _ask(db, '555', BTN_ACTUAL)
    assert 'Нужна ссылка' in text and markup is None                            # не подключён — списка нет
    chat, text, markup = _ask(db, '901', '/stop')
    assert 'отключены' in text and markup == NO_KEYBOARD
    db.close()


def test_invite_banner_has_copy_and_no_close():
    """Приглашение подключить Telegram: есть «Копировать ссылку», убрать его нельзя (нет «✕»);
    окно Telegram открывается сразу по нажатию — иначе телефон его блокирует."""
    src = DEFECTS_HTML.read_text(encoding='utf-8')
    assert 'id="tgCopyBtn"' in src and 'id="tgLinkCopy"' in src and 'id="tgLinkInput"' in src
    assert 'tgHideBtn' not in src and 'tgDismiss' not in src
    assert "window.open('', '_blank')" in src
    assert "document.execCommand('copy')" in src          # сайт по http — без буфера обмена браузера
