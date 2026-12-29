"""Действия с дефектом из Telegram для WeldTeam: взять в работу, закрыть, передать дальше, вернуть,
передать в ОТО — кнопками под карточкой дефекта, без сайта.

Правила те же, что на сайте: действие выполняет defect_flow.perform_action (её же вызывает
POST /api/defects/<id>/act), поэтому проверки не расходятся. Сверху бот проверяет своё: человек —
WeldTeam, дефект открыт и СЕЙЧАС на этапе WeldTeam (кнопки остаются на старых сообщениях — дефект
мог уйти дальше). Всё, что нужно ввести (контрмера, причина, VIN, комментарий), бот спрашивает по
одному вопросу, потом показывает итог с «Подтвердить / Отмена». Правка — в Журнал с автором
«Фамилия Имя (Telegram)».

«✋ Взять» — сразу, без фото. Фото — при сохранении этапа, как на сайте (решение 2026-12-15):
«✓ Закрыть» — фото точки после контрмеры (defect_flow.close_photo_required; ложится к фото этапа,
app/stage_photos.py), «→ Дальше» и «🔧 В ОТО» — фото шильдика сварочного пистолета
(defect_flow.plate_needed; к снимкам шильдиков, app/nameplates.py). Бот просит снимок последним
вопросом, человек присылает фото в чат, бот скачивает его у Telegram и держит в памяти до
«Подтвердить» — отмена не оставляет файлов. Закрыть, передать, вернуть, в ОТО — только взявшему
(как на сайте; админов бот не различает — у них полный доступ на сайте). Остальные фото — на сайте.

Диалог живёт в памяти процесса (бот — один поток сервера), 15 минут; команда или кнопка внизу
чата его отменяет. Копия — в таблице bot_dialog (remember/restore): после перезапуска сервера
человек продолжает с того же вопроса. Снимок в копию не попадает — его бот попросит ещё раз.
"""
import json
import time

from app import defect_flow as df
from app import nameplates, stage_photos
from app.constants import dept_label

ACT_DEPTS = ('WeldTeam',)            # кто действует с дефектом из бота — на этапе своего отдела
ACTIONS = {'claim': '✋ Взять', 'close': '✓ Закрыть', 'pass': '→ Дальше', 'bounce': '↩ Вернуть',
           'delegate_oto': '🔧 В ОТО'}
_TTL = 15 * 60
_DIALOGS = {}                         # chat_id → {'did', 'action', 'data', 'steps', 'i', 'ts', 'mid'}

_STEPS = {
    'close': [('countermeasure', 'Что сделали? Напишите <b>контрмеру</b>:'),
              ('cause', 'Причина дефекта (если не выявили — «-»):'),
              ('vin', 'Станция MB/UB — <b>VIN</b> авто, на котором проверили (полностью или последние 4):')],
    'pass': [('note', 'Что проверили и почему передаёте дальше? Напишите <b>комментарий</b>:')],
    'bounce': [('reason', 'Напишите <b>причину возврата</b>:')],
    'delegate_oto': [('reason', 'Что проверить или отрегулировать <b>ОТО</b>?')],
}
_FIELD_NAMES = {'countermeasure': 'Контрмера', 'cause': 'Причина', 'vin': 'VIN', 'note': 'Комментарий',
                'reason': 'Причина', 'to_dept': 'Вернуть отделу', 'nameplate': 'Фото шильдика',
                'spot_photo': 'Фото точки'}
NEED_PLATE_PHOTO = 'Нужна фотография шильдика: нажмите 📎 → Камера и отправьте снимок (или /cancel).'
NEED_SPOT_PHOTO = 'Нужна фотография точки после контрмеры: нажмите 📎 → Камера и отправьте снимок (или /cancel).'
_NEED_PHOTO = {'nameplate': NEED_PLATE_PHOTO, 'spot_photo': NEED_SPOT_PHOTO}   # вопросы-снимки диалога
PHOTO_NOT_EXPECTED = ('Фото принимаю, когда бот его просит: «✓ Закрыть» — фото точки, «→ Дальше» и '
                      '«🔧 В ОТО» — фото шильдика. Остальные фото — на сайте, в карточке дефекта.')


def _e(v):
    from app.notifications import _e as esc
    return esc(v)


def _worker(conn, chat):
    return conn.execute('SELECT UniqueID, surname, name, department FROM worker WHERE tg_chat_id=? AND is_active=1 '
                        'ORDER BY UniqueID LIMIT 1', (str(chat),)).fetchone()


def _bottom(conn, worker):
    """Кнопки внизу чата («📋 Актуальные», «🏷 Мои бренды»): после вопроса с полем ответа Telegram их
    прячет — итоговое сообщение возвращает их на место."""
    from app.notifications import _keyboard
    return _keyboard(conn, worker[0])


def action_buttons(defect_id):
    """Кнопки действий под карточкой (JSON reply_markup) + ссылки на сайт, если адрес задан."""
    from app.notifications import _defect_buttons
    rows = [[{'text': ACTIONS[a], 'callback_data': f'act:{a}:{defect_id}'} for a in ('claim', 'close')],
            [{'text': ACTIONS[a], 'callback_data': f'act:{a}:{defect_id}'} for a in ('pass', 'bounce', 'delegate_oto')]]
    site = _defect_buttons(defect_id)
    if site:
        rows += json.loads(site)['inline_keyboard']
    return json.dumps({'inline_keyboard': rows}, ensure_ascii=False)


def _check(conn, worker, defect_id):
    """Ошибка (текст), если действовать нельзя: не WeldTeam, дефекта нет, он не на этапе WeldTeam."""
    if worker is None:
        return 'Этот чат не подключён к уведомлениям'
    if worker[3] not in ACT_DEPTS:
        return 'Действия с дефектом из Telegram — для специалистов WeldTeam'
    d = conn.execute('SELECT status, current_stage_dept FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()
    if not d:
        return 'Дефект не найден'
    if d[1] != worker[3] or (d[0] or 'registered') not in df.OPEN_STATUSES:
        where = f'у «{dept_label(d[1])}»' if d[1] else ('закрыт' if d[0] == 'closed' else 'не на этапе')
        return f'Дефект #{defect_id} уже {where} — действовать отсюда нельзя'
    return None


def _db_path(conn):
    return conn.execute('PRAGMA database_list').fetchone()[2]   # та же база, что у сайта → те же папки


def _perform(conn, worker, defect_id, action, data, photos=None):
    """Выполнить через общую точку действий сайта; правка — в Журнал с автором «… (Telegram)».
    photos — присланные снимки (байты): 'spot_photo' — к фото этапа, 'nameplate' — шильдик. Файлы
    пишем перед действием и убираем, если оно не прошло (или шильдик не понадобился)."""
    from app.audit import max_change_id, stamp_audit
    photos, db_path = photos or {}, _db_path(conn)
    since = max_change_id(conn)
    spot = plate = None

    def cleanup():
        stage_photos.remove_file(db_path, spot)
        nameplates.remove(db_path, plate)
    try:
        if photos.get('spot_photo'):
            spot = stage_photos.save_bytes(conn, db_path, defect_id, worker[0], photos['spot_photo'])
        if photos.get('nameplate'):
            plate = nameplates.save_bytes(db_path, defect_id, photos['nameplate'])
        # priv: WeldTeam на сайте — «аварийный клапан» (без «Взять в работу»); этап проверен в _check
        code, msg = df.perform_action(conn, defect_id, worker[0], worker[3], False, True, action, data,
                                      nameplate=plate)
    except Exception:                                            # noqa: BLE001 — ответить человеку, не уронить бота
        conn.rollback()
        cleanup()
        return False, 'Не получилось — попробуйте ещё раз или на сайте'
    if code != 200:
        conn.rollback()                                          # снимок точки — вместе с отказом
        cleanup()
        return False, msg
    stamp_audit(conn, f'{worker[1]} {worker[2]} (Telegram)', None, since)
    conn.commit()
    if plate:
        if not conn.execute('SELECT 1 FROM defect_claim WHERE nameplate_path=?', (plate,)).fetchone():
            nameplates.remove(db_path, plate)                    # не понадобился — файл не оставляем
        try:
            nameplates.purge_expired(conn, db_path)              # срок хранения старых шильдиков
        except Exception:                                        # noqa: BLE001 — уборка не отменяет действие
            conn.rollback()
    return True, msg


def defect_view(conn, chat, defect_id):
    """Карточка дефекта по команде /d<номер>: WeldTeam на их этапе — с кнопками действий."""
    from app.notifications import _compose_stage_card, _defect_buttons, _defect_card
    worker = _worker(conn, chat)
    card = _defect_card(conn, defect_id)
    if not worker or not card:
        return 'Дефект не найден' if worker else 'Этот чат не подключён к уведомлениям', None
    text = _compose_stage_card(conn, card, card['stage'] or worker[3])
    if not card['stage']:
        text = text.replace(f'📥 <b>Дефект #{defect_id} у вас во входящих</b>', f'📄 <b>Дефект #{defect_id}</b>')
    can = _check(conn, worker, defect_id) is None
    return text, action_buttons(defect_id) if can else _defect_buttons(defect_id)


def _next_prompt(conn, chat):
    """Следующий вопрос диалога или итог с «Подтвердить / Отмена» → (текст, кнопки)."""
    dlg = _DIALOGS[chat]
    if dlg['i'] < len(dlg['steps']):
        field, question = dlg['steps'][dlg['i']]
        return (f'{ACTIONS[dlg["action"]]} · дефект #{dlg["did"]}\n{question}\n<i>Отменить — /cancel</i>',
                json.dumps({'force_reply': True, 'input_field_placeholder': _FIELD_NAMES[field]}, ensure_ascii=False))
    lines = [f'<b>Подтвердите:</b> {ACTIONS[dlg["action"]]} · дефект #{dlg["did"]}']
    for field, value in dlg['data'].items():
        shown = dept_label(value) if field == 'to_dept' else value
        lines.append(f'{_FIELD_NAMES[field]}: <i>{_e(shown or "—")}</i>')
    buttons = [[{'text': '✅ Подтвердить', 'callback_data': f'ok:{dlg["did"]}'},
                {'text': '✖ Отмена', 'callback_data': f'no:{dlg["did"]}'}]]
    return '\n'.join(lines), json.dumps({'inline_keyboard': buttons}, ensure_ascii=False)


def _plate_question(conn, defect_id):
    g = conn.execute("""SELECT COALESCE(NULLIF(d.snap_g_num, 0), g.g_num), COALESCE(d.snap_gun_type, g.gun_type)
                        FROM defects d LEFT JOIN gun g ON g.UniqueID = d.gun_id WHERE d.UniqueID=?""",
                     (defect_id,)).fetchone()
    gun = (f' G.{g[0]}' + (f' ({_e(g[1])})' if g[1] else '')) if g and g[0] else ''
    return (f'Сфотографируйте <b>шильдик сварочного пистолета{gun}</b> и пришлите фото сюда: 📎 → Камера.\n'
            'Без фото передать дальше нельзя.')


SPOT_QUESTION = ('Сфотографируйте <b>точку после контрмеры</b> и пришлите фото сюда: 📎 → Камера.\n'
                 'Без фото закрыть нельзя.')


CHECKLIST_ACTIONS = ('close', 'pass', 'delegate_oto')
CHECKLIST_ON_SITE = ('Итог этапа — по чек-листу причин: отметьте найденное в карточке дефекта на сайте, '
                     'куда дефект пойдёт — решит сайт.')


def _checklist_on(conn, defect_id, dept):
    """Итог этапа — только через чек-лист причин (то же правило, что у perform_action)."""
    d = conn.execute('SELECT status, current_stage_dept, problem_code FROM defects WHERE UniqueID=?',
                     (defect_id,)).fetchone()
    return bool(d) and df.checklist_required(conn, defect_id, d[2], df.checklist_dept(d[1], dept), d[0])


def remember(conn):
    """Сохранить начатые диалоги: поллер зовёт после каждого сообщения."""
    rows = [(str(chat), json.dumps({k: v for k, v in dlg.items() if k != 'photos'}, ensure_ascii=False))
            for chat, dlg in _DIALOGS.items()]
    if rows == [tuple(r) for r in conn.execute('SELECT chat, dialog FROM bot_dialog ORDER BY rowid')]:
        return
    conn.execute('DELETE FROM bot_dialog')
    conn.executemany('INSERT INTO bot_dialog (chat, dialog) VALUES (?,?)', rows)
    conn.commit()


def restore(conn):
    """Вернуть диалоги после перезапуска сервера. Истёкшие не нужны; снимок просим заново."""
    for chat, raw in conn.execute('SELECT chat, dialog FROM bot_dialog').fetchall():
        dlg = json.loads(raw)
        if time.time() - dlg['ts'] > _TTL:
            continue
        for i, (field, _question) in enumerate(dlg['steps'][:dlg['i']]):
            if field in _NEED_PHOTO:
                dlg['i'] = i
                dlg['data'].pop(field, None)
                break
        _DIALOGS.setdefault(int(chat), dlg)


def _start(conn, chat, worker, action, defect_id, mid):
    """Начать действие: claim — сразу; bounce — сначала выбрать отдел; остальное — вопросы
    (последним — снимок, если правило его требует)."""
    if action == 'claim':
        ok, msg = _perform(conn, worker, defect_id, 'claim', {})
        return {'toast': msg, 'send': [(chat, f'✋ Дефект #{defect_id}: {_e(msg)}', _bottom(conn, worker))] if ok else []}
    held = conn.execute('SELECT assigned_worker_id FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()
    if not held or held[0] != worker[0]:             # спросить до вопросов, а не после ответов
        msg = (f'Сначала возьмите дефект #{defect_id} в работу: «{ACTIONS["claim"]}»'
               if not held or held[0] is None else f'Дефект #{defect_id} в работе у другого сотрудника')
        return {'toast': msg[:190], 'send': [(chat, _e(msg), None)]}
    if action in CHECKLIST_ACTIONS and _checklist_on(conn, defect_id, worker[3]):
        # итог этапа — по чек-листу причин 4M; в боте его пока нет — карточка на сайте
        from app.notifications import _buttons
        return {'toast': CHECKLIST_ON_SITE[:190],
                'send': [(chat, _e(CHECKLIST_ON_SITE), _buttons(('Открыть дефект', f'/defects#d{defect_id}')))]}
    steps = list(_STEPS[action])
    if action == 'close' and not df.vin_required(conn, defect_id):
        steps = [s for s in steps if s[0] != 'vin']
    if action == 'close' and df.close_photo_required(conn, worker[3]) and not df.stage_has_photo(conn, defect_id):
        steps.append(('spot_photo', SPOT_QUESTION))
    if action in df.PLATE_ACTIONS and df.plate_needed(conn, defect_id, worker[3]):
        steps.append(('nameplate', _plate_question(conn, defect_id)))
    _DIALOGS[chat] = {'did': defect_id, 'action': action, 'data': {}, 'steps': steps, 'i': 0, 'ts': time.time(), 'mid': mid}
    if action == 'bounce':
        code, cur = conn.execute('SELECT problem_code, current_stage_dept FROM defects WHERE UniqueID=?',
                                 (defect_id,)).fetchone()
        depts = [d for d in df.route_for(conn, code) if d != cur]
        if not depts:
            _DIALOGS.pop(chat, None)
            return {'toast': 'Вернуть некому — в маршруте нет других отделов', 'send': []}
        rows = [[{'text': dept_label(d), 'callback_data': f'bto:{defect_id}:{i}'}] for i, d in enumerate(depts)]
        rows.append([{'text': '✖ Отмена', 'callback_data': f'no:{defect_id}'}])
        return {'toast': '', 'send': [(chat, f'{ACTIONS["bounce"]} · дефект #{defect_id}\nКакому отделу вернуть?',
                                       json.dumps({'inline_keyboard': rows}, ensure_ascii=False))]}
    return {'toast': '', 'send': [(chat, *_next_prompt(conn, chat))]}


def cancel(chat):
    """Отменить начатое действие (команда, кнопка внизу чата, «Отмена»). → было ли что отменять."""
    return _DIALOGS.pop(chat, None) is not None


def answer_text(conn, chat, text):
    """Ответ на вопрос диалога → (chat, текст, кнопки) или None, если диалога нет (или он истёк)."""
    dlg = _DIALOGS.get(chat)
    if not dlg or time.time() - dlg['ts'] > _TTL:
        _DIALOGS.pop(chat, None)
        return None
    if dlg['i'] >= len(dlg['steps']):
        return (chat, 'Нажмите «✅ Подтвердить» или «✖ Отмена» под сообщением выше.', None)
    field, _q = dlg['steps'][dlg['i']]
    if field in _NEED_PHOTO:
        return (chat, _NEED_PHOTO[field], None)
    value = ' '.join(str(text).split())[:500]
    if field == 'cause' and value in ('-', '—'):
        value = ''
    elif not value or value in ('-', '—'):
        return (chat, f'{_FIELD_NAMES[field]} обязательно. Напишите, пожалуйста, или /cancel.', None)
    dlg['data'][field] = value
    dlg['i'] += 1
    dlg['ts'] = time.time()
    return (chat, *_next_prompt(conn, chat))


def _photo_file_id(msg):
    """file_id снимка из сообщения: фото (берём самый крупный размер) или картинка, отправленная файлом."""
    sizes = msg.get('photo') or []
    if sizes:
        return max(sizes, key=lambda p: (p.get('width') or 0) * (p.get('height') or 0)).get('file_id')
    doc = msg.get('document') or {}
    return doc.get('file_id') if str(doc.get('mime_type') or '').startswith('image/') else None


def answer_photo(conn, chat, msg, fetch_file):
    """Фото в чате. Бот ждёт снимок (точка при «✓ Закрыть», шильдик при «→ Дальше» / «🔧 В ОТО») →
    скачать (fetch_file(file_id) → байты), проверить, что это картинка, и держать в диалоге до
    «Подтвердить». → (chat, текст, кнопки)."""
    dlg = _DIALOGS.get(chat)
    if dlg and time.time() - dlg['ts'] > _TTL:
        _DIALOGS.pop(chat, None)
        dlg = None
    field = dlg['steps'][dlg['i']][0] if dlg and dlg['i'] < len(dlg['steps']) else None
    if field not in _NEED_PHOTO:
        return (chat, PHOTO_NOT_EXPECTED, None)
    worker, did = _worker(conn, chat), dlg['did']
    err = _check(conn, worker, did)
    if err:
        cancel(chat)
        return (chat, _e(err), None)
    file_id = _photo_file_id(msg)
    data = fetch_file(file_id) if file_id and fetch_file else None
    if not data or not nameplates.image_ext(data):
        return (chat, 'Фото не получилось принять. ' + _NEED_PHOTO[field], None)
    dlg.setdefault('photos', {})[field] = data
    dlg['data'][field] = '📷 получено'
    dlg['i'] += 1
    dlg['ts'] = time.time()
    return (chat, *_next_prompt(conn, chat))


def handle_callback(conn, cq):
    """Нажатие кнопки действий → {'toast': всплывашка, 'send': [(chat, текст, кнопки)], 'edit': (chat,
    message_id, кнопки) — заменить кнопки нажатого сообщения (None — убрать), 'edit_origin': то же для
    карточки, с которой начали действие}."""
    msg = cq.get('message') or {}
    chat, mid, data = (msg.get('chat') or {}).get('id'), msg.get('message_id'), cq.get('data') or ''
    worker = _worker(conn, chat) if chat else None
    parts = data.split(':')
    try:
        did = int(parts[-1] if parts[0] != 'bto' else parts[1])
    except (ValueError, IndexError):
        return {'toast': '', 'send': []}
    if parts[0] == 'no':
        cancel(chat)
        return {'toast': 'Отменено', 'edit': (chat, mid, None),
                'send': [(chat, 'Действие отменено.', _bottom(conn, worker))] if worker else []}
    err = _check(conn, worker, did)
    if err:
        cancel(chat)
        return {'toast': err[:190], 'send': [(chat, _e(err), None)] if parts[0] == 'ok' else []}
    if parts[0] == 'act' and len(parts) == 3 and parts[1] in ACTIONS:
        return _start(conn, chat, worker, parts[1], did, mid)
    dlg = _DIALOGS.get(chat)
    if not dlg or dlg['did'] != did or time.time() - dlg['ts'] > _TTL:
        cancel(chat)
        return {'toast': 'Время вышло — начните заново кнопкой под дефектом', 'send': []}
    if parts[0] == 'bto' and len(parts) == 3 and dlg['action'] == 'bounce':
        code, cur = conn.execute('SELECT problem_code, current_stage_dept FROM defects WHERE UniqueID=?',
                                 (did,)).fetchone()
        depts = [d for d in df.route_for(conn, code) if d != cur]
        idx = int(parts[2]) if parts[2].isdigit() else -1
        if not 0 <= idx < len(depts):
            return {'toast': 'Нет такого отдела', 'send': []}
        dlg['data']['to_dept'] = depts[idx]
        dlg['ts'] = time.time()
        return {'toast': '', 'send': [(chat, *_next_prompt(conn, chat))], 'edit': (chat, mid, None)}
    if parts[0] == 'ok':
        if dlg['i'] < len(dlg['steps']):
            return {'toast': 'Сначала ответьте на вопрос', 'send': []}
        action, photos = dlg['action'], dlg.get('photos') or {}
        fields = {k: v for k, v in dlg['data'].items() if k not in _NEED_PHOTO}
        origin = dlg.get('mid')
        cancel(chat)
        ok, result = _perform(conn, worker, did, action, fields, photos=photos)
        out = {'toast': 'Готово' if ok else result[:190], 'edit': (chat, mid, None),
               'send': [(chat, ('✅ ' if ok else '⚠️ ') + f'Дефект #{did}: {_e(result)}', _bottom(conn, worker))]}
        if ok and origin:                                # с карточки — убрать кнопки действий, ссылки оставить
            from app.notifications import _defect_buttons
            out['edit_origin'] = (chat, origin, _defect_buttons(did))
        return out
    return {'toast': '', 'send': []}
