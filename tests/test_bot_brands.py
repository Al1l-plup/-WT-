"""WeldTeam сами выбирают бренды в боте («🏷 Мои бренды»): зона «весь бренд», переключатели под
сообщением, фильтр уведомлений этапа и «Актуальных». Специалистам — только этап их отдела."""
import json
import re
import sqlite3
from pathlib import Path

from app import defect_flow as df
from app.notifications import (
    ACTUAL_KEYBOARD,
    BRANDS_KEYBOARD,
    BTN_BRANDS,
    bot_callback,
    bot_reply,
    enqueue_stage_arrival,
)

ADMIN_EMAIL = 'al.galimov@astana-motors.kz'
CHERY, GWM = 1, 2
USERS_HTML = Path(__file__).resolve().parents[1] / 'app' / 'templates' / 'users.html'


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _link(db, login, chat):
    wid = db.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]
    db.execute('UPDATE worker SET tg_chat_id=? WHERE UniqueID=?', (chat, wid))
    db.commit()
    return wid


def _say(db, chat, text):
    return bot_reply(db, {'message': {'chat': {'id': chat}, 'text': text}})


def _press(db, chat, data):
    return bot_callback(db, {'id': 'cb1', 'data': data, 'message': {'chat': {'id': chat}, 'message_id': 7}})


def _zones(db, wid):
    return sorted(db.execute('SELECT brand_id, segment FROM worker_area WHERE worker_id=?', (wid,)).fetchall())


def test_brand_whole_zone():
    assert df.zone_covers(df.BRAND_WHOLE, 'MB') and df.zone_covers(df.BRAND_WHOLE, 'BS-L', 'BS L-20')
    assert df.in_zones({('GWM', '*')}, 'GWM', 'MB') and not df.in_zones({('GWM', '*')}, 'Chery', 'MB')


def test_clean_zone_map_keeps_brand_whole(app):
    db = _db(app)
    out, unknown = df.clean_zone_map(db, {str(GWM): ['*', 'MB'], str(CHERY): ['MB']})
    assert out[GWM] == ['*'] and out[CHERY] == ['MB'] and not unknown      # весь бренд — остальное лишнее
    assert df.clean_zone_map(db, {'99': ['*']})[1] == ['99']               # нет такого бренда
    db.close()


def test_weldteam_toggles_brands_in_bot(register_client, app):
    register_client(department='WeldTeam', login='b_wt@weldteam.kz', surname='Сварщиков', name='Ержан')
    register_client(department='Производство', login='b_pr@weldteam.kz')
    db = _db(app)
    wt, pr = _link(db, 'b_wt@weldteam.kz', '950'), _link(db, 'b_pr@weldteam.kz', '951')
    assert _say(db, '950', '/start')[2] == BRANDS_KEYBOARD and _say(db, '951', '/start')[2] == ACTUAL_KEYBOARD

    chat, text, markup = _say(db, '950', BTN_BRANDS)
    labels = [row[0]['text'] for row in json.loads(markup)['inline_keyboard']]
    assert 'Мои бренды' in text and '☐ GWM' in labels and '✅ Все бренды' in labels

    cid, chat, mid, text, markup, toast = _press(db, '950', f'brand:{GWM}')
    assert toast == 'Сохранено' and mid == 7 and _zones(db, wt) == [(GWM, '*')]
    assert 'GWM: весь бренд' in text and '✅ GWM' in markup
    author = db.execute('SELECT author FROM change_log WHERE table_name=? ORDER BY id DESC LIMIT 1',
                        ('worker_area',)).fetchone()[0]
    assert author == 'Сварщиков Ержан (Telegram)'                         # правка — в журнале, с автором

    _press(db, '950', f'brand:{CHERY}')
    assert _zones(db, wt) == [(CHERY, '*'), (GWM, '*')]
    _press(db, '950', f'brand:{GWM}')                                    # снять
    assert _zones(db, wt) == [(CHERY, '*')]
    _press(db, '950', 'brand:all')
    assert _zones(db, wt) == []

    # не WeldTeam — выбирать бренды сам не может
    assert 'для специалистов WeldTeam' in _press(db, '951', f'brand:{GWM}')[5] and _zones(db, pr) == []
    assert 'для специалистов WeldTeam' in _say(db, '951', '/brands')[1]
    assert _press(db, '950', 'brand:99')[5] == 'Такого бренда нет'
    db.close()


def test_weldteam_brand_filters_pings_and_actual(register_client, app):
    """WeldTeam «GWM»: уведомления этапа и «Актуальные» — только GWM и только на этапе WeldTeam."""
    otk = register_client(department='ОТК', login='f_otk@weldteam.kz')
    register_client(department='WeldTeam', login='f_wt@weldteam.kz')
    register_client(department='Производство', login='f_pr@weldteam.kz')
    db = _db(app)
    _link(db, 'f_wt@weldteam.kz', '960')
    pr = _link(db, 'f_pr@weldteam.kz', '961')
    _press(db, '960', f'brand:{GWM}')

    def defect(brand, station, g):
        did = otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': 'CR'}).get_json()['defect_id']
        db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', (brand, station, did))
        db.commit()
        return did
    gwm_wt, chery_wt, gwm_pr = defect('GWM', 'GW-MB-190', 98000), defect('Chery', 'CH-MB-180', 98001), \
        defect('GWM', 'GW-EC2-30', 98002)
    df.act_pass(db, gwm_wt, pr)
    df.act_pass(db, chery_wt, pr)                                       # оба — на этап WeldTeam
    db.execute('DELETE FROM notification_outbox')
    db.commit()

    for did in (gwm_wt, chery_wt):
        enqueue_stage_arrival(db, did, 'WeldTeam')
    db.commit()
    pinged = {r[0] for r in db.execute("SELECT defect_id FROM notification_outbox WHERE chat_id='960'")}
    assert pinged == {gwm_wt}                                            # Chery — не его бренд

    text = _say(db, '960', '/actual')[1]
    assert 'этап «WeldTeam» · GWM: весь бренд' in text
    # у WeldTeam номер — команда /d<номер> (карточка с действиями в боте)
    shown = set(re.findall(r'/d(\d+)', text))
    assert shown == {str(gwm_wt)} and str(chery_wt) not in shown and str(gwm_pr) not in shown   # Chery и GWM на Производстве — не его
    db.close()


def test_users_page_shows_and_keeps_brand_whole(register_client, app):
    """Администратор видит «весь бренд» из бота, и сохранение зон его не стирает: «Весь бренд» —
    галочка у бренда в общем выборе зон (zones.js), отмеченная, если зона '*' уже стоит."""
    src = USERS_HTML.read_text(encoding='utf-8')
    zones = (USERS_HTML.parent.parent / 'static' / 'zones.js').read_text(encoding='utf-8')
    assert "s === '*' ? 'весь бренд'" in src and 'ZonePicker.read(' in src
    assert "const WHOLE = '*'" in zones and "chip(b.id, WHOLE, 'Весь бренд', mine, name, 'brand')" in zones
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    register_client(department='WeldTeam', login='u_wt@weldteam.kz')
    uid = next(u['UniqueID'] for u in admin.get('/api/admin/users').get_json()['users'] if u['login'] == 'u_wt@weldteam.kz')
    r = admin.put(f'/api/admin/users/{uid}/areas', json={'areas': {str(GWM): ['*'], str(CHERY): ['MB']}})
    assert r.status_code == 200 and r.get_json()['areas'] == {str(GWM): ['*'], str(CHERY): ['MB']}
