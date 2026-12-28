"""Telegram-уведомления о событиях дефектов (outbox-паттерн).

Поток данных:
1. Смена этапа дефекта (defect_flow._open_stage) вызывает enqueue_stage_arrival(),
   которая в ТОЙ ЖЕ транзакции пишет строки в notification_outbox — по одной на
   получателя. Падение Telegram/сети здесь ни на что не влияет: это локальная запись.
2. Фоновый поток (start_sender) периодически берёт pending-строки и шлёт в Telegram
   с ретраями, помечая sent/failed. Доставка полностью отвязана от HTTP-запроса.

Кому слать — ровно «Мои входящие», но в виде уведомления: работник получает пинг,
когда дефект попадает в его «входящие» (его текущий этап согласования):
работникам отдела этапа, у кого дефект попадает в их участок (бренд+участок) или у кого
зоны не заданы. У ОТК и WeldTeam зон нет → пинг получает весь отдел (по всем станциям),
но только когда дефект на ИХ этапе. Так у ОТК: проверить закрытие может любой
контролёр — пинг тоже всем ОТК (а не только открывшему).
Шлём только тем, кто подключил Telegram (worker.tg_chat_id задан) и активен.

Роль на участке (worker.area_role, ставит администратор) меняет, что человек получает:
начальник участка — всё о своих зонах на любом этапе (новый дефект, повтор, закрытие, итог
дня); оператор — только новый дефект и повтор на своих станциях, без пингов этапа и
напоминаний; мастер и сотрудник без роли — пинги своего этапа, как описано выше.
Сотрудник может быть без входа на сайт: привязка — по ссылке-приглашению от администратора.

Без токена (config TG_BOT_TOKEN пуст) фоновый поток не стартует, а send_telegram
возвращает ошибку «no token» — очередь просто копится/спит, ничего не ломается.
"""
import html
import json
import logging
import os
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from datetime import time as dtime

from app.constants import dept_label
from app.defect_flow import (
    BRAND_WHOLE,
    OPEN_STATUSES,
    OTO,
    _now,
    defect_area,
    in_zones,
    station_zone,
    worker_areas,
)

log = logging.getLogger(__name__)

_MAX_ATTEMPTS = 5


# ── адресация ────────────────────────────────────────────────────────────────
def _compose_stage_card(conn, c, dept, reminder=False):
    """Пинг «Мои входящие» — карточка, как у начальника участка (оформление и кнопки — раздел
    «начальники участков» ниже): что за дефект, где, кто выявил и что сейчас ждут от человека."""
    outcome, handover = _handover(conn, c['id'])
    if reminder:
        head = f'⏰ <b>Напоминание: дефект #{c["id"]} ждёт во входящих</b>'
    elif dept == 'ОТК':                      # к УЗК дефект приходит только на проверку закрытия
        head = f'🔍 <b>Дефект #{c["id"]}: проверьте закрытие</b>'
    elif dept == OTO and outcome == 'to_oto':
        head = f'🔧 <b>Дефект #{c["id"]}: заявка в ОТО</b>'
    else:
        head = f'📥 <b>Дефект #{c["id"]} у вас во входящих</b>'
    lines = [head, f'<b>{_e(_code_title(conn, c["code"]))}</b>']
    if c['is_b']:
        lines.append('‼️ <b>Точка группы B — в первую очередь</b>')
    lines += [''] + _place_html(c)
    occ = conn.execute('SELECT registered_by, comment FROM defect_occurrence WHERE defect_id=? '
                       'ORDER BY UniqueID DESC LIMIT 1', (c['id'],)).fetchone()
    who = _person(conn, occ[0] if occ else c['registered_by'], with_dept=True)
    if who:
        lines.append(f'👤 Выявил: {_e(who)}')
    if occ and occ[1]:
        lines.append(f'💬 <i>{_e(_short(occ[1]))}</i>')
    n = conn.execute('SELECT COUNT(*) FROM defect_occurrence WHERE defect_id=?', (c['id'],)).fetchone()[0]
    if n > 1:
        lines.append(f'🔢 Выявлений на этой точке: <b>{n}</b>')
    if dept == 'ОТК':
        closer = ', '.join(x for x in (dept_label(c['closed_by_dept']) if c['closed_by_dept'] else '',
                                       _person(conn, c['solved_by'])) if x)
        if closer:
            lines.append(f'🛠 Закрыл: {_e(closer)}')
        if c['vin']:
            lines.append(f'🔖 VIN: <code>{_e(c["vin"])}</code>')
    if c['returns']:
        lines.append(f'↩️ Возвратов на доработку: <b>{c["returns"]}</b>')
    if reminder:
        lines.append('⏳ Никто ещё не взял в работу')
    lines += [''] + handover
    lines += ['', f'➡️ Этап: <b>{_e(dept_label(dept))}</b>']
    return _join(lines)


# Откуда дефект пришёл на этап: исход прошлого этапа (defect_stage.outcome) → (кто, подпись текста,
# писать ли отдел). 'closed' здесь нет: у УЗК своя строка «🛠 Закрыл».
_HANDOVER = {
    'passed': ('📨 Передал', '📝', True),
    'handed': ('📨 Передал', '📝', True),           # чек-лист 4M: отделу, который устраняет причину
    'to_oto': ('📨 Передал', '📝 Что сделать:', True),
    'returned': ('↩️ Вернул', '📝 Причина:', True),
    'otk_rejected': ('❌ УЗК не согласовал', '📝 Причина:', False),
    'oto_done': ('🔧 ОТО выполнил', '🧰 Контрмера ОТО:', False),
}
_HANDOVER_GAP = 60      # сек: передача = закрыть прошлый этап и открыть текущий одним действием


def _handover(conn, defect_id):
    """Кто передал дефект на текущий этап и что написал → (outcome, [строки HTML]); не передача
    (первый этап, переоткрытие, повтор на точке) — (None, [])."""
    cur = conn.execute('SELECT UniqueID, entered_at FROM defect_stage WHERE defect_id=? AND left_at IS NULL '
                       'ORDER BY UniqueID DESC LIMIT 1', (defect_id,)).fetchone()
    if not cur:
        return None, []
    prev = conn.execute('SELECT outcome, dept, actor_id, note, countermeasure, left_at FROM defect_stage '
                        'WHERE defect_id=? AND UniqueID<? AND left_at IS NOT NULL ORDER BY UniqueID DESC LIMIT 1',
                        (defect_id, cur[0])).fetchone()
    if not prev or prev[0] not in _HANDOVER:
        return None, []
    try:
        gap = abs((datetime.fromisoformat(cur[1]) - datetime.fromisoformat(prev[5])).total_seconds())
    except (TypeError, ValueError):
        return None, []
    if gap > _HANDOVER_GAP:                   # дефект стоял (не решён) и его открыли заново — не передача
        return None, []
    who_label, text_label, with_dept = _HANDOVER[prev[0]]
    who = ', '.join(x for x in (dept_label(prev[1]) if with_dept and prev[1] else '', _person(conn, prev[2])) if x)
    lines = [f'{who_label}: {_e(who)}'] if who else []
    text = prev[4] if prev[0] == 'oto_done' else prev[3]
    if text:
        lines.append(f'{text_label} <i>{_e(_short(text))}</i>')
    return prev[0], lines


def resolve_recipients(conn, defect_id, dept, brand_txt, seg, station=''):
    """{worker_id: chat_id} — кому слать уведомление о попадании дефекта на этап dept.
    = ровно те, у кого дефект сейчас в «Мои входящие» (та же логика, что mine на доске):
    работники этапа, у кого дефект попадает в их участок, или у кого зоны не заданы.
    Операторы (area_role='operator') дефекты не берут — пингов этапа и напоминаний им нет."""
    recipients = {}
    brand_name = {bid: name for bid, name in conn.execute('SELECT UniqueID, brand FROM brand')}
    for wid, chat in conn.execute("SELECT UniqueID, tg_chat_id FROM worker "
                                  "WHERE department=? AND is_active=1 AND tg_chat_id IS NOT NULL "
                                  "AND COALESCE(area_role, '') <> ?", (dept, ROLE_OPERATOR)).fetchall():
        zones = worker_areas(conn, wid)
        if not zones:
            recipients[wid] = chat                    # зоны не заданы → весь отдел по всем станциям
        else:
            pairs = {(brand_name.get(b), s) for (b, s) in zones}
            if in_zones(pairs, brand_txt, seg, station):   # та же проверка, что «Мои входящие» на доске
                recipients[wid] = chat
    return recipients


def enqueue_stage_arrival(conn, defect_id, dept, reminder=False):
    """Поставить в очередь уведомления о попадании дефекта на этап dept (reminder — повторный
    пинг: дефект так никто и не взял). Пишет в ту же транзакцию, что и смена этапа. Возвращает
    число поставленных уведомлений."""
    if not dept:
        return 0
    card = _defect_card(conn, defect_id)      # место и бренд — из снимка дня дефекта
    if not card:
        return 0
    # анкор часового ритма напоминаний на текущем открытом этапе (ставится и при первом
    # пинге, и при каждом повторном — даже если подключённых получателей сейчас нет)
    conn.execute('UPDATE defect_stage SET last_notified_at=? WHERE defect_id=? AND left_at IS NULL',
                 (_now(), defect_id))
    recipients = resolve_recipients(conn, defect_id, dept, card['brand'], card['area'], card['station_zone'])
    if not recipients:
        return 0
    text = _compose_stage_card(conn, card, dept, reminder)
    from app.tg_actions import ACT_DEPTS, action_buttons  # WeldTeam действуют прямо из карточки
    buttons = action_buttons(defect_id) if dept in ACT_DEPTS else _defect_buttons(defect_id)
    for wid, chat in recipients.items():
        _queue(conn, wid, chat, text, defect_id, KIND_STAGE, parse_mode='HTML', buttons=buttons)
    return len(recipients)


# ── очередь ──────────────────────────────────────────────────────────────────
# Вид уведомления (notification_outbox.kind, миграция 0034). NULL у старых строк = пинг этапа.
KIND_STAGE = 'stage'                 # дефект попал в «Мои входящие»
KIND_AREA_NEW = 'area_new'           # начальнику участка: новый дефект / повтор на точке
KIND_AREA_CLOSED = 'area_closed'     # начальнику участка: дефект закрыт окончательно
KIND_AREA_SUMMARY = 'area_summary'   # начальнику участка: итог дня

_TG_TEXT_MAX = 4000                  # предел Telegram — 4096 символов


def _queue(conn, worker_id, chat_id, text, defect_id, kind, status='pending', created_at=None,
           parse_mode=None, buttons=None):
    """Поставить сообщение в очередь. status='skipped' — отметка без отправки (итог тихого дня).
    parse_mode='HTML' — текст с разметкой; buttons — JSON reply_markup (кнопки под сообщением)."""
    conn.execute("INSERT INTO notification_outbox "
                 "(created_at, worker_id, chat_id, text, defect_id, status, attempts, kind, parse_mode, buttons) "
                 "VALUES (?,?,?,?,?,?,0,?,?,?)",
                 (created_at or _now(), worker_id, str(chat_id), text[:_TG_TEXT_MAX], defect_id, status, kind,
                  parse_mode, buttons))


def _plain(html_text):
    """HTML-сообщение → простой текст (запасной путь, если Telegram не принял разметку)."""
    return html.unescape(re.sub(r'<[^>]+>', '', html_text))


# ── отправка ─────────────────────────────────────────────────────────────────
def send_telegram(token, chat_id, text, timeout=10, parse_mode=None, reply_markup=None):
    """Отправить сообщение в Telegram. Возвращает (ok, error). Сеть/ошибки не бросает.
    parse_mode — 'HTML' для разметки; reply_markup — JSON кнопок под сообщением."""
    if not token:
        return (False, 'no token')
    url = f'https://api.telegram.org/bot{token}/sendMessage'
    fields = {'chat_id': str(chat_id), 'text': text}
    if parse_mode:
        fields['parse_mode'] = parse_mode
    if reply_markup:
        fields['reply_markup'] = reply_markup
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode())
            return (True, None) if body.get('ok') else (False, str(body.get('description') or body)[:300])
    except urllib.error.HTTPError as e:
        try:
            desc = json.loads(e.read().decode()).get('description')
        except Exception:
            desc = None
        return (False, f'HTTP {e.code}: {desc or e.reason}'[:300])
    except Exception as e:                                        # noqa: BLE001 — сеть не должна бросать
        return (False, str(e)[:300])


def _tg_call(token, method, **fields):
    """Вызов метода Bot API (POST) → (ok, ошибка). Сеть и ошибки не бросает; адрес с токеном в текст
    ошибки не попадает. Поля None не передаются."""
    data = urllib.parse.urlencode({k: v for k, v in fields.items() if v is not None}).encode()
    req = urllib.request.Request(f'https://api.telegram.org/bot{token}/{method}', data=data, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode())
            return (True, None) if body.get('ok') else (False, str(body.get('description') or body)[:300])
    except urllib.error.HTTPError as e:
        return (False, f'HTTP {e.code}: {e.reason}'[:300])
    except Exception as e:                                        # noqa: BLE001 — сеть не должна бросать
        return (False, str(e)[:300])


def process_outbox(conn, token, limit=50, max_attempts=_MAX_ATTEMPTS, sender=None):
    """Разослать pending-уведомления. sender инъектируется в тестах. Возвращает число
    успешно отправленных."""
    sender = sender or send_telegram
    rows = conn.execute("SELECT id, chat_id, text, parse_mode, buttons FROM notification_outbox "
                        "WHERE status='pending' AND attempts < ? ORDER BY id LIMIT ?",
                        (max_attempts, limit)).fetchall()
    sent = 0
    for rid, chat, text, parse_mode, buttons in rows:
        if parse_mode or buttons:
            ok, err = sender(token, chat, text, parse_mode=parse_mode, reply_markup=buttons)
            # Telegram не принял кнопку (например, адрес сайта) или разметку — сообщение важнее
            # оформления: шлём без кнопок, а при ошибке разметки — простым текстом.
            if not ok and buttons and re.search(r'button|url', str(err), re.I):
                log.warning('Telegram не принял кнопки (%s) — сообщение %s ушло без них; проверьте '
                            'WELDTEAM_SITE_URL', err, rid)
                ok, err = sender(token, chat, text, parse_mode=parse_mode)
            if not ok and parse_mode and re.search(r'parse entities', str(err), re.I):
                log.warning('Telegram не принял разметку (%s) — сообщение %s ушло простым текстом', err, rid)
                ok, err = sender(token, chat, _plain(text))
        else:
            ok, err = sender(token, chat, text)
        if ok:
            conn.execute("UPDATE notification_outbox SET status='sent', sent_at=?, "
                         "attempts=attempts+1, last_error=NULL WHERE id=?", (_now(), rid))
            sent += 1
        else:
            conn.execute("UPDATE notification_outbox SET attempts=attempts+1, last_error=?, "
                         "status=CASE WHEN attempts+1 >= ? THEN 'failed' ELSE 'pending' END "
                         "WHERE id=?", (str(err)[:300], max_attempts, rid))
        conn.commit()
    return sent


# ── напоминания о непринятых дефектах ─────────────────────────────────────────
def _parse_hhmm(s):
    h, m = str(s).split(':')
    return dtime(int(h), int(m))


def _within_window(now_dt, remind_from, remind_to):
    """True, если локальное время now_dt попадает в окно [from, to] (одни сутки)."""
    return _parse_hhmm(remind_from) <= now_dt.time() <= _parse_hhmm(remind_to)


def process_reminders(conn, now_dt=None, remind_from='07:30', remind_to='16:30', interval_min=60):
    """Повторно пингануть этапы, где дефект не взят в работу (assigned_worker_id IS NULL),
    этап открыт и прошло >= interval_min с последнего пинга. Только в окне [from, to].
    Возвращает число напомненных этапов. now_dt — для тестов (по умолчанию локальное сейчас)."""
    now_dt = now_dt or datetime.now()
    if not _within_window(now_dt, remind_from, remind_to):
        return 0
    cutoff = (now_dt - timedelta(minutes=interval_min)).isoformat(timespec='seconds')
    placeholders = ','.join('?' * len(OPEN_STATUSES))
    rows = conn.execute(f"""
        SELECT d.UniqueID, d.current_stage_dept
        FROM defects d
        JOIN defect_stage s ON s.defect_id = d.UniqueID AND s.left_at IS NULL
        WHERE d.assigned_worker_id IS NULL
          AND COALESCE(d.status,'registered') IN ({placeholders})
          AND COALESCE(s.last_notified_at, s.entered_at) <= ?
    """, (*OPEN_STATUSES, cutoff)).fetchall()
    for did, dept in rows:
        enqueue_stage_arrival(conn, did, dept, reminder=True)   # повторный пинг + сдвиг last_notified_at
    conn.commit()
    return len(rows)


# ── роли на участке: начальник участка, оператор ─────────────────────────────
# Роль (worker.area_role) ставит администратор на «Пользователях».
# Начальник участка получает всё, что происходит в его зонах ответственности, — на любом этапе,
# а не только когда дефект в его «Моих входящих»:
#   • новый дефект и повтор на точке — сразу при регистрации (enqueue_area_event);
#   • окончательное закрытие — когда УЗК согласовал закрытие;
#   • итог дня — один раз, в первый тик не раньше WELDTEAM_AREA_SUMMARY_AT (process_area_summaries).
#   Зоны — те же worker_area и та же проверка in_zones, что у «Моих входящих»; зон нет — весь цех.
# Оператор получает только новый дефект и повтор на своих станциях; зон нет — ничего (оператор
# привязан к станции, весь цех ему не нужен). Кнопка «Открыть дефект» — если у него есть вход на сайт.
# Мастер — пинги этапа и напоминания (resolve_recipients), как сотрудник отдела без роли.
# Если по тому же дефекту человеку ещё ждёт отправки пинг этапа, подробное сообщение его заменяет:
# одно событие — одно сообщение.
ROLE_HEAD, ROLE_MASTER, ROLE_OPERATOR = 'head', 'master', 'operator'
AREA_ROLES = {ROLE_HEAD: 'Начальник участка', ROLE_MASTER: 'Мастер', ROLE_OPERATOR: 'Оператор'}
AREA_EVENTS = ('new', 'merged', 'reopened', 'closed')

_FIELD_MAX = 300           # комментарий, причина, контрмера в сообщении — не длиннее
_SUMMARY_LIST_MAX = 15     # сколько дефектов дня перечислять в итоге


def _short(text, limit=_FIELD_MAX):
    t = ' '.join(str(text or '').split())
    return t if len(t) <= limit else t[:limit - 1].rstrip() + '…'


def _cap(s):
    """Первая буква заглавная, остальное как есть ('станция GW-UB-90' → 'Станция GW-UB-90')."""
    return s[:1].upper() + s[1:]


def _person(conn, worker_id, with_dept=False):
    """'Иванов И.' (с отделом — 'Иванов И. (УЗК)') по id сотрудника; нет такого — ''."""
    if not worker_id:
        return ''
    r = conn.execute('SELECT surname, name, department FROM worker WHERE UniqueID=?', (worker_id,)).fetchone()
    if not r:
        return ''
    surname, name = (r[0] or '').strip(), (r[1] or '').strip()
    who = f'{surname} {name[:1]}.' if surname and name else (surname or name)
    return f'{who} ({dept_label(r[2])})' if with_dept and who and r[2] else who


def _code_title(conn, code):
    """'CR — Трещина': код и русская часть названия из справочника defect_code."""
    r = conn.execute('SELECT name FROM defect_code WHERE code=?', (code,)).fetchone()
    ru = str(r[0]).split(' / ', 1)[-1].strip() if r and r[0] else ''
    return f'{code} — {ru}' if code and ru else (code or 'код не указан')


def _defect_card(conn, defect_id):
    """Дефект для сообщения начальнику и для проверки зоны. Место и модель — из снимка дня
    дефекта, как на доске. Нет дефекта → None."""
    r = conn.execute("""
        SELECT d.problem_code, d.current_stage_dept, d.return_count, d.created_at, d.df_date,
               d.worker_register_id, d.closed_by_dept, d.worker_solve_id, d.root_cause, d.solution,
               d.vin, d.snap_station_name, d.status,
               COALESCE(d.snap_brand, b.brand, eb.brand)                          AS brand,
               COALESCE(d.snap_spot_number, s.spot_number, d.manual_spot_number)  AS spot,
               COALESCE(d.snap_model_name, m.model_name, em.model_name)           AS model,
               EXISTS(SELECT 1 FROM weld_point wp WHERE wp.spot_id=d.spot_id AND wp.important='B') AS is_b
        FROM defects d
        LEFT JOIN spot  s  ON d.spot_id = s.UniqueID
        LEFT JOIN model m  ON s.model_id = m.UniqueID
        LEFT JOIN brand b  ON m.brand_id = b.UniqueID
        LEFT JOIN model em ON d.manual_model_id = em.UniqueID
        LEFT JOIN brand eb ON em.brand_id = eb.UniqueID
        WHERE d.UniqueID=?""", (defect_id,)).fetchone()
    if not r:
        return None
    station = r[11] or ''
    return {'id': defect_id, 'code': (r[0] or '').strip().upper(), 'stage': r[1], 'returns': r[2] or 0,
            'created_at': r[3] or r[4], 'registered_by': r[5], 'closed_by_dept': r[6], 'solved_by': r[7],
            'cause': r[8], 'solution': r[9], 'vin': r[10], 'station': station, 'status': r[12],
            'brand': r[13], 'spot': r[14], 'model': r[15], 'is_b': bool(r[16]),
            'area': defect_area(station), 'station_zone': station_zone(station)}


# Сообщения начальнику — карточки с разметкой Telegram (parse_mode=HTML): всё, что пришло из
# базы, экранируется (_e), иначе «<» в комментарии сломал бы сообщение. Под сообщением — кнопки
# на сайт; адрес сайта — WELDTEAM_SITE_URL, без него сообщение уходит без кнопок.
def _e(value):
    """Текст из базы — в HTML-сообщение: <, > и & экранируются."""
    return html.escape(str(value), quote=False)


def _join(lines):
    """Строки сообщения: без пустых строк подряд и по краям."""
    out = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    while out and not out[-1]:
        out.pop()
    return '\n'.join(out)


def _car(c):
    """'Chery Tiggo2'; модель уже начинается с бренда — бренд не повторяем."""
    brand = c['brand'] if c['brand'] not in (None, '', '—') else ''
    model = str(c['model'] or '').strip()
    return model if brand and model.lower().startswith(brand.lower()) else ' '.join(x for x in (brand, model) if x)


def _place_html(c):
    """Строки «где»: точка и участок, станция, машина. Пустые части пропускаются."""
    where = []
    if c['spot'] not in (None, '', '—'):
        where.append(f'точка <b>{_e(c["spot"])}</b>')
    if c['area']:
        where.append(f'участок <b>{_e(c["area"])}</b>')
    lines = ['📍 ' + _cap(' · '.join(where))] if where else []
    if c['station']:
        lines.append(f'🏭 Станция <code>{_e(c["station"])}</code>')
    if _car(c):
        lines.append(f'🚗 {_e(_car(c))}')
    return lines


def _site_base():
    """Адрес сайта из WELDTEAM_SITE_URL без «/» и «/defects» в конце (адрес можно скопировать прямо
    из браузера); не задан — ''."""
    site = os.environ.get('WELDTEAM_SITE_URL', '').strip().rstrip('/')
    return site[:-len('/defects')] if site.endswith('/defects') else site


def _buttons(*pairs):
    """Кнопки-ссылки под сообщением в один ряд: _buttons(('Открыть дефект', '/defects#d5'), …) →
    JSON reply_markup. Адрес сайта не задан — None (сообщение без кнопок)."""
    site = _site_base()
    if not site or not pairs:
        return None
    return json.dumps({'inline_keyboard': [[{'text': t, 'url': site + path} for t, path in pairs]]},
                      ensure_ascii=False)


def _defect_buttons(defect_id, inbox=True):
    """«Открыть дефект» — карточка дефекта (#d<id>: на телефоне сайт открывает её сразу);
    «Мои входящие» — доска на вкладке входящих (#mine)."""
    pairs = [('Открыть дефект', f'/defects#d{defect_id}')]
    if inbox:
        pairs.append(('Мои входящие', '/defects#mine'))
    return _buttons(*pairs)


def _duration(start_iso, end_dt):
    """'2 дн 3 ч' / '5 ч 10 мин' / '15 мин' / 'меньше минуты' между отметкой ISO и end_dt;
    не разобрать — ''."""
    try:
        start = datetime.fromisoformat(str(start_iso))
    except (TypeError, ValueError):
        return ''
    mins = max(0, int((end_dt - start).total_seconds() // 60))
    d, rest = divmod(mins, 1440)
    h, m = divmod(rest, 60)
    if d:
        return f'{d} дн {h} ч' if h else f'{d} дн'
    if h:
        return f'{h} ч {m} мин' if m else f'{h} ч'
    return f'{m} мин' if m else 'меньше минуты'


def _compose_area_found(conn, c, event, occurrence_id=None):
    """Новый дефект или повтор на точке — карточка: что, где, кто выявил, у кого сейчас."""
    head = {'new': f'🆕 <b>Новый дефект #{c["id"]}</b>',
            'merged': f'🔁 <b>Повтор на точке · дефект #{c["id"]}</b>',
            'reopened': f'🔁 <b>Повтор на точке: дефект #{c["id"]} снова открыт</b>'}[event]
    lines = [head, f'<b>{_e(_code_title(conn, c["code"]))}</b>']
    if c['is_b']:
        lines.append('‼️ <b>Точка группы B — в первую очередь</b>')
    lines += [''] + _place_html(c)
    occ = conn.execute('SELECT registered_by, comment FROM defect_occurrence WHERE UniqueID=?',
                       (occurrence_id,)).fetchone() if occurrence_id else None
    who = _person(conn, occ[0] if occ else c['registered_by'], with_dept=True)
    if who:
        lines.append(f'👤 Выявил: {_e(who)}')
    if occ and occ[1]:
        lines.append(f'💬 <i>{_e(_short(occ[1]))}</i>')
    if event != 'new':
        n = conn.execute('SELECT COUNT(*) FROM defect_occurrence WHERE defect_id=?', (c['id'],)).fetchone()[0]
        lines.append(f'🔢 Выявлений на этой точке: <b>{n}</b>')
    if c['stage']:
        lines += ['', f'➡️ Сейчас у отдела: <b>{_e(dept_label(c["stage"]))}</b>']
    return _join(lines)


def _compose_area_closed(conn, c, approver_id=None, now_dt=None):
    """Дефект закрыт окончательно (УЗК согласовал) — карточка: кто закрыл, причина, контрмера, сроки."""
    lines = [f'✅ <b>Дефект #{c["id"]} закрыт</b>', f'<b>{_e(_code_title(conn, c["code"]))}</b>', '']
    lines += _place_html(c) + ['']
    closer = ', '.join(x for x in (dept_label(c['closed_by_dept']) if c['closed_by_dept'] else '',
                                   _person(conn, c['solved_by'])) if x)
    if closer:
        lines.append(f'🛠 Закрыл: {_e(closer)}')
    if c['cause']:
        lines.append(f'🔎 Причина: <i>{_e(_short(c["cause"]))}</i>')
    if c['solution']:
        lines.append(f'🧰 Контрмера: <i>{_e(_short(c["solution"]))}</i>')
    if c['vin']:
        lines.append(f'🔖 VIN: <code>{_e(c["vin"])}</code>')
    approver = _person(conn, approver_id)
    if approver:
        lines.append(f'☑️ Согласовал УЗК: {_e(approver)}')
    took = _duration(c['created_at'], now_dt or datetime.now())
    tail = [f'от регистрации до закрытия <b>{took}</b>'] if took else []
    if c['returns']:
        tail.append(f'возвратов: <b>{c["returns"]}</b>')
    if tail:
        lines += ['', '⏱ ' + _cap(' · '.join(tail))]
    return _join(lines)


def _with_role(conn, role):
    """[(worker_id, chat_id, есть ли вход на сайт)] активных сотрудников с этой ролью на участке и
    подключённым Telegram."""
    return conn.execute("SELECT UniqueID, tg_chat_id, COALESCE(login, '') <> '' FROM worker "
                        "WHERE area_role=? AND is_active=1 AND tg_chat_id IS NOT NULL AND tg_chat_id <> '' "
                        "ORDER BY UniqueID", (role,)).fetchall()


def _area_heads(conn):
    """[(worker_id, chat_id)] активных начальников участков с подключённым Telegram."""
    return [(wid, chat) for wid, chat, _site in _with_role(conn, ROLE_HEAD)]


def _zone_test(conn, worker_id, brand_name, whole_shop=True):
    """Функция «дефект в зоне этого сотрудника» (карточка _defect_card → bool). Зон нет — весь
    цех (whole_shop) или ничего (оператору: он привязан к станции)."""
    zones = worker_areas(conn, worker_id)
    if not zones:
        return (lambda c: True) if whole_shop else (lambda c: False)
    pairs = {(brand_name.get(b), z) for (b, z) in zones}
    return lambda c: in_zones(pairs, c['brand'], c['area'], c['station_zone'])


def area_heads_for(conn, card):
    """{worker_id: chat_id} — начальники участков, в чьи зоны попадает дефект."""
    brand_name = {bid: name for bid, name in conn.execute('SELECT UniqueID, brand FROM brand')}
    return {wid: chat for wid, chat in _area_heads(conn) if _zone_test(conn, wid, brand_name)(card)}


def operators_for(conn, card):
    """{worker_id: (chat_id, есть ли вход на сайт)} — операторы, на чьих станциях дефект. Зон нет —
    никому: без станции оператор дефектов не получает."""
    brand_name = {bid: name for bid, name in conn.execute('SELECT UniqueID, brand FROM brand')}
    return {wid: (chat, site) for wid, chat, site in _with_role(conn, ROLE_OPERATOR)
            if _zone_test(conn, wid, brand_name, whole_shop=False)(card)}


def _queue_for_head(conn, worker_id, chat_id, body, defect_id, kind, buttons=None):
    """Сообщение начальнику. Ждёт отправки пинг этапа по этому дефекту этому же человеку (он ещё и
    адресат «Моих входящих») — карточка встаёт на его место, с пометкой про входящие."""
    row = conn.execute("SELECT id FROM notification_outbox WHERE status='pending' AND worker_id=? "
                       "AND defect_id=? AND COALESCE(kind, ?)=? ORDER BY id DESC LIMIT 1",
                       (worker_id, defect_id, KIND_STAGE, KIND_STAGE)).fetchone()
    if row and kind == KIND_AREA_NEW:
        text = body + ('\n📥 Дефект у вас во входящих' if buttons else
                       '\n📥 Дефект у вас во входящих: Дефекты → Мои входящие')
        conn.execute('UPDATE notification_outbox SET text=?, kind=?, parse_mode=?, buttons=? WHERE id=?',
                     (text[:_TG_TEXT_MAX], kind, 'HTML', buttons, row[0]))
        return
    if row:                                  # дефект закрыт — пинг этапа по нему уже не нужен
        conn.execute('DELETE FROM notification_outbox WHERE id=?', (row[0],))
    _queue(conn, worker_id, chat_id, body, defect_id, kind, parse_mode='HTML', buttons=buttons)


def enqueue_area_event(conn, defect_id, event, occurrence_id=None, actor_id=None):
    """Поставить сообщения о событии дефекта начальникам участков и операторам. event: 'new' —
    новый дефект, 'merged' — повтор долит в открытый, 'reopened' — повтор переоткрыл закрытый,
    'closed' — УЗК согласовал закрытие (actor_id — кто; операторам не шлём). Пишет в ту же
    транзакцию. Возвращает число сообщений."""
    if event not in AREA_EVENTS:
        raise ValueError(f'неизвестное событие: {event}')
    card = _defect_card(conn, defect_id)
    if not card:
        return 0
    heads = area_heads_for(conn, card)
    operators = operators_for(conn, card) if event != 'closed' else {}
    if not heads and not operators:
        return 0
    if event == 'closed':
        body, kind = _compose_area_closed(conn, card, actor_id), KIND_AREA_CLOSED
    else:
        body, kind = _compose_area_found(conn, card, event, occurrence_id), KIND_AREA_NEW
    buttons = _defect_buttons(defect_id, inbox=event != 'closed')   # закрытый — уже не во входящих
    for wid, chat in heads.items():
        _queue_for_head(conn, wid, chat, body, defect_id, kind, buttons)
    site_button = _defect_buttons(defect_id, inbox=False)   # «Мои входящие» оператору не нужны
    for wid, (chat, has_site) in operators.items():
        _queue(conn, wid, chat, body, defect_id, kind, parse_mode='HTML', buttons=site_button if has_site else None)
    return len(heads) + len(operators)


def _summary_time(value):
    """Время итога дня из настройки: '16:30' → time; пусто, 'off' или не время → None (итог выключен)."""
    v = str(value or '').strip()
    if not v or v.lower() in ('off', 'no', 'false', '0'):
        return None
    try:
        return _parse_hhmm(v)
    except ValueError:
        return None


def _day_facts(conn, day):
    """Что было за день day (ISO-дата) по всему цеху; фильтр по зонам — у каждого начальника свой.
    found — выявления дня [(defect_id, первое ли выявление дефекта)]; closed — согласованные УЗК
    закрытия; unresolved — ушли без решения на разбор; open — открытые сейчас {id: взят ли в работу}."""
    found = conn.execute("""
        SELECT o.defect_id,
               o.UniqueID = (SELECT MIN(o2.UniqueID) FROM defect_occurrence o2 WHERE o2.defect_id = o.defect_id)
        FROM defect_occurrence o WHERE o.occ_date = ? ORDER BY o.UniqueID""", (day,)).fetchall()
    closed = [r[0] for r in conn.execute(
        "SELECT DISTINCT defect_id FROM defect_stage WHERE outcome='otk_approved' AND substr(left_at,1,10)=?", (day,))]
    unresolved = [r[0] for r in conn.execute("""
        SELECT d.UniqueID FROM defects d
        WHERE d.status='unresolved'
          AND (SELECT substr(MAX(s.left_at),1,10) FROM defect_stage s WHERE s.defect_id=d.UniqueID) = ?""", (day,))]
    placeholders = ','.join('?' * len(OPEN_STATUSES))
    open_now = {r[0]: bool(r[1]) for r in conn.execute(
        f"SELECT UniqueID, assigned_worker_id FROM defects WHERE COALESCE(status,'registered') IN ({placeholders})",
        OPEN_STATUSES)}
    ids = {d for d, _ in found} | set(closed) | set(unresolved) | set(open_now)
    cards = {did: c for did in ids if (c := _defect_card(conn, did))}
    return {'found': found, 'closed': closed, 'unresolved': unresolved, 'open': open_now, 'cards': cards}


def _zones_label(conn, worker_id):
    """'GWM: UB, MB · Chery: BS-L' — зоны начальника для заголовка итога; зон нет — 'весь цех'."""
    brand_name = {bid: name for bid, name in conn.execute('SELECT UniqueID, brand FROM brand')}
    by_brand = {}
    for bid, seg in conn.execute('SELECT brand_id, segment FROM worker_area WHERE worker_id=? ORDER BY segment',
                                 (worker_id,)):
        by_brand.setdefault(brand_name.get(bid, '?'), []).append('весь бренд' if seg == BRAND_WHOLE else seg)
    return ' · '.join(f'{b}: {", ".join(s)}' for b, s in by_brand.items()) or 'весь цех'


def _compose_summary(day, facts, mine, zones_label):
    """Итог дня одного начальника — карточка с цифрами и списком дефектов дня; в его зонах за день
    ничего не было → None (не отправляем)."""
    cards = facts['cards']
    found = [(d, first) for d, first in facts['found'] if d in cards and mine(cards[d])]
    closed = [d for d in facts['closed'] if d in cards and mine(cards[d])]
    unresolved = [d for d in facts['unresolved'] if d in cards and mine(cards[d])]
    if not (found or closed or unresolved):
        return None
    open_mine = {d: taken for d, taken in facts['open'].items() if d in cards and mine(cards[d])}
    new = sum(1 for _, first in found if first)
    lines = [f'📋 <b>Итог дня · {date.fromisoformat(day).strftime("%d.%m.%Y")}</b>', f'<i>{_e(zones_label)}</i>', '',
             f'🔍 Выявлено: <b>{len(found)}</b> (новых {new}, повторов {len(found) - new})',
             f'✅ Закрыто: <b>{len(closed)}</b>']
    if unresolved:
        lines.append(f'🗂 Ушли на недельный разбор: <b>{len(unresolved)}</b>')
    idle = sum(1 for taken in open_mine.values() if not taken)
    lines.append(f'⏳ Открыто: <b>{len(open_mine)}</b>' + (f' · никто не взял: <b>{idle}</b>' if idle else ''))
    by_stage = Counter(dept_label(cards[d]['stage']) for d in open_mine if cards[d]['stage'])
    if by_stage:
        lines.append('     ↳ ' + ' · '.join(f'{_e(k)} {v}' for k, v in by_stage.most_common()))
    if found:
        codes = Counter(cards[d]['code'] or '?' for d, _ in found)
        lines += ['', '<b>По кодам:</b> ' + ' · '.join(f'{_e(k)} {v}' for k, v in codes.most_common())]
    order = list(dict.fromkeys(d for d, _ in found))           # по разу, в порядке выявления
    day_ids = sorted(order, key=lambda d: (not cards[d]['is_b'], order.index(d)))   # точки B — первыми
    if day_ids:
        lines.append('<b>Дефекты дня:</b>')
        for did in day_ids[:_SUMMARY_LIST_MAX]:
            c = cards[did]
            where = ' · '.join(_e(x) for x in (f'т.{c["spot"]}' if c['spot'] not in (None, '', '—') else '',
                                                 c['station']) if x)
            # состояние — на сейчас: закрытый днём и открытый повтором снова — у отдела, а не «закрыт»
            now = ('✅ закрыт' if c['status'] == 'closed' else 'без решения' if c['status'] == 'unresolved' else
                   f'у «{_e(dept_label(c["stage"]))}»' if c['stage'] else '')
            lines.append(f'{"‼️" if c["is_b"] else "•"} #{did} {_e(c["code"])}'
                         + (f' · {where}' if where else '') + (f' — {now}' if now else ''))
        if len(day_ids) > _SUMMARY_LIST_MAX:
            lines.append(f'… и ещё {len(day_ids) - _SUMMARY_LIST_MAX} — на сайте')
    return _join(lines)


def process_area_summaries(conn, now_dt=None, at='16:30'):
    """Итог дня начальникам участков — один раз в день, в первый тик не раньше `at` (и до полуночи).
    Тихий день (в зонах ничего не выявлено, не закрыто, не ушло на разбор) не отправляется — в
    очереди остаётся отметка status='skipped', чтобы не пересчитывать каждую минуту.
    Возвращает число поставленных итогов. now_dt — для тестов."""
    now_dt = now_dt or datetime.now()
    at_time = _summary_time(at)
    if at_time is None or now_dt.time() < at_time:
        return 0
    day = now_dt.date().isoformat()
    stamp = now_dt.isoformat(timespec='seconds')
    todo = [(wid, chat) for wid, chat in _area_heads(conn) if not conn.execute(
        'SELECT 1 FROM notification_outbox WHERE worker_id=? AND kind=? AND substr(created_at,1,10)=?',
        (wid, KIND_AREA_SUMMARY, day)).fetchone()]
    if not todo:
        return 0
    facts = _day_facts(conn, day)
    brand_name = {bid: name for bid, name in conn.execute('SELECT UniqueID, brand FROM brand')}
    buttons = _buttons(('Дефекты на сайте', '/defects'))
    sent = 0
    for wid, chat in todo:
        body = _compose_summary(day, facts, _zone_test(conn, wid, brand_name), _zones_label(conn, wid))
        if body:
            _queue(conn, wid, chat, body, None, KIND_AREA_SUMMARY, created_at=stamp, parse_mode='HTML',
                   buttons=buttons)
            sent += 1
        else:
            _queue(conn, wid, chat, f'Итог дня {day}: в зонах ничего не было — не отправлялся', None,
                   KIND_AREA_SUMMARY, status='skipped', created_at=stamp)
    conn.commit()
    return sent


_reminder_started = False


def start_reminder_scheduler(app, tick=60):
    """Фоновый тик напоминаний и итога дня начальникам (раз в tick секунд). Без токена и в
    тестах — no-op."""
    global _reminder_started
    token = app.config.get('TG_BOT_TOKEN')
    if not token or app.config.get('TESTING') or _reminder_started:
        return
    _reminder_started = True
    db_path = app.config['DB_PATH']
    frm = app.config.get('TG_REMIND_FROM', '07:30')
    to = app.config.get('TG_REMIND_TO', '16:30')
    interval = app.config.get('TG_REMIND_INTERVAL_MIN', 60)
    summary_at = app.config.get('TG_AREA_SUMMARY_AT', '16:30')
    if str(summary_at or '').strip() and _summary_time(summary_at) is None \
            and str(summary_at).strip().lower() not in ('off', 'no', 'false', '0'):
        log.warning('WELDTEAM_AREA_SUMMARY_AT=%r — не время ЧЧ:ММ; итог дня начальникам выключен', summary_at)

    def loop():
        while True:
            try:
                conn = sqlite3.connect(db_path)
                try:
                    process_reminders(conn, remind_from=frm, remind_to=to, interval_min=interval)
                finally:
                    conn.close()
            except Exception:                                    # noqa: BLE001
                log.warning('Тик напоминаний упал', exc_info=True)
            try:
                conn = sqlite3.connect(db_path)
                try:
                    process_area_summaries(conn, at=summary_at)
                finally:
                    conn.close()
            except Exception:                                    # noqa: BLE001
                log.warning('Итог дня начальникам участков не собрался', exc_info=True)
            time.sleep(tick)

    threading.Thread(target=loop, name='tg-reminders', daemon=True).start()
    log.info('Планировщик напоминаний запущен (окно %s–%s, интервал %s мин; итог дня начальникам — %s)',
             frm, to, interval, summary_at or 'выключен')


# ── бот: привязка, «Актуальные», /stop (long-polling, без вебхука/HTTPS) ──────
# Внизу чата у подключённого — постоянная кнопка «📋 Актуальные» (и команда /actual в меню бота):
# список открытых дефектов, за которые человек отвечает, по две строки: тип дефекта, точка,
# станция; контролёр, дата, номер-ссылка. Зона — в заголовке, поэтому участка и модели в строках нет.
BTN_ACTUAL = '📋 Актуальные'
# Специалисты WeldTeam сами выбирают бренды, по которым им приходят дефекты (кнопка «🏷 Мои бренды»):
# выбор хранится зоной «весь бренд» (defect_flow.BRAND_WHOLE) — её видит и администратор на «Пользователях».
BTN_BRANDS = '🏷 Мои бренды'
BRAND_SELF_DEPTS = ('WeldTeam',)
ACTUAL_KEYBOARD = json.dumps({'keyboard': [[{'text': BTN_ACTUAL}]], 'resize_keyboard': True, 'is_persistent': True},
                             ensure_ascii=False)
BRANDS_KEYBOARD = json.dumps({'keyboard': [[{'text': BTN_ACTUAL}, {'text': BTN_BRANDS}]], 'resize_keyboard': True,
                              'is_persistent': True}, ensure_ascii=False)
NO_KEYBOARD = json.dumps({'remove_keyboard': True})
BOT_COMMANDS = [{'command': 'actual', 'description': 'Актуальные дефекты — мои станции'},
                {'command': 'brands', 'description': 'Мои бренды (для WeldTeam)'},
                {'command': 'stop', 'description': 'Отключить уведомления'}]
_ACTUAL_TEXT_MAX = 3600          # список режется по длине, остальное — «и ещё N на сайте»


def _dept(conn, worker_id):
    return conn.execute('SELECT department FROM worker WHERE UniqueID=?', (worker_id,)).fetchone()[0]


def _keyboard(conn, worker_id):
    """Кнопки внизу чата: «Актуальные» всем, «Мои бренды» — тем, кто выбирает бренды сам (WeldTeam)."""
    return BRANDS_KEYBOARD if _dept(conn, worker_id) in BRAND_SELF_DEPTS else ACTUAL_KEYBOARD


def _brands_view(conn, worker_id):
    """Сообщение «Мои бренды» (HTML) и кнопки-переключатели: ✅ — бренд выбран целиком."""
    zones = worker_areas(conn, worker_id)
    chosen = {b for b, z in zones if z == BRAND_WHOLE}
    rows = [[{'text': ('✅ ' if bid in chosen else '☐ ') + name, 'callback_data': f'brand:{bid}'}]
            for bid, name in conn.execute('SELECT UniqueID, brand FROM brand ORDER BY UniqueID')]
    rows.append([{'text': ('✅ ' if not zones else '') + 'Все бренды', 'callback_data': 'brand:all'}])
    text = (f'🏷 <b>Мои бренды</b>\nСейчас: <b>{_e(_zones_label(conn, worker_id))}</b>\n\n'
            f'Дефекты на этапе «{_e(dept_label(_dept(conn, worker_id)))}» приходят только по отмеченным брендам — '
            'и в уведомлениях, и в «Актуальных». Нажмите на бренд, чтобы отметить или снять.')
    return text, json.dumps({'inline_keyboard': rows}, ensure_ascii=False)


def toggle_brand(conn, worker_id, data, author=''):
    """Переключить бренд из кнопки бота: 'brand:<id>' — весь бренд вкл/выкл, 'brand:all' — все бренды
    (зон нет). Правка — в журнал, с автором «Фамилия Имя (Telegram)»."""
    from app.audit import max_change_id, stamp_audit
    since = max_change_id(conn)
    if data == 'brand:all':
        conn.execute('DELETE FROM worker_area WHERE worker_id=?', (worker_id,))
    else:
        bid = int(data.split(':', 1)[1])
        had = conn.execute('SELECT 1 FROM worker_area WHERE worker_id=? AND brand_id=? AND segment=?',
                           (worker_id, bid, BRAND_WHOLE)).fetchone()
        conn.execute('DELETE FROM worker_area WHERE worker_id=? AND brand_id=?', (worker_id, bid))
        if not had:
            conn.execute('INSERT INTO worker_area (worker_id, brand_id, segment) VALUES (?,?,?)',
                         (worker_id, bid, BRAND_WHOLE))
    stamp_audit(conn, f'{author} (Telegram)'.strip(), None, since)
    conn.commit()


def bot_callback(conn, cq):
    """Нажатие на кнопку под сообщением бота → (callback_id, chat, message_id, текст, кнопки, всплывашка);
    текст None — сообщение не меняем. Сейчас это только «Мои бренды» у WeldTeam."""
    msg = cq.get('message') or {}
    chat, mid, data = (msg.get('chat') or {}).get('id'), msg.get('message_id'), cq.get('data') or ''
    linked = _linked_worker(conn, chat) if chat else None
    if not linked:
        return (cq.get('id'), chat, mid, None, None, 'Этот чат не подключён к уведомлениям')
    if not re.fullmatch(r'brand:(all|\d+)', data):
        return (cq.get('id'), chat, mid, None, None, '')
    if _dept(conn, linked[0]) not in BRAND_SELF_DEPTS:
        return (cq.get('id'), chat, mid, None, None, 'Выбор брендов — для специалистов WeldTeam')
    if data != 'brand:all' and not conn.execute('SELECT 1 FROM brand WHERE UniqueID=?', (int(data[6:]),)).fetchone():
        return (cq.get('id'), chat, mid, None, None, 'Такого бренда нет')
    toggle_brand(conn, linked[0], data, f'{linked[1]} {linked[2]}')
    text, markup = _brands_view(conn, linked[0])
    return (cq.get('id'), chat, mid, text, markup, 'Сохранено')


def _who_text(conn, worker_id):
    """Что человек будет получать: роль, зоны и смысл — ответ бота после подключения (HTML)."""
    role, dept = conn.execute('SELECT area_role, department FROM worker WHERE UniqueID=?', (worker_id,)).fetchone()
    has_zones = bool(worker_areas(conn, worker_id))
    if role == ROLE_HEAD:
        what = 'все дефекты ваших зон: новые, повторы, закрытия и итог дня'
    elif role == ROLE_OPERATOR:
        what = ('новые дефекты и повторы на ваших станциях' if has_zones else
                'станции пока не назначены — сообщений не будет, обратитесь к администратору')
    else:
        what = f'дефекты, которые приходят к вам во входящие (отдел «{dept_label(dept)}»), и напоминания'
    who = AREA_ROLES.get(role) or f'сотрудник отдела «{dept_label(dept)}»'
    brands = (f'\nКнопка «{BTN_BRANDS}» — выбрать бренды, по которым получать дефекты.'
              if dept in BRAND_SELF_DEPTS else '')
    return (f'Роль: {_e(who)}\nЗоны: {_e(_zones_label(conn, worker_id))}\nБудете получать: {_e(what)}.\n'
            f'Кнопка «{BTN_ACTUAL}» внизу — список ваших открытых дефектов.{brands} Отключить — /stop.')


def _open_rows(conn):
    """Открытые дефекты для «Актуальных»: тип, точка или G-№, станция, контролёр, дата (место — из
    снимка дня дефекта; бренд, участок и станция — ещё и для проверки зон)."""
    placeholders = ','.join('?' * len(OPEN_STATUSES))
    rows = conn.execute(f"""
        SELECT d.UniqueID, d.problem_code, d.current_stage_dept,
               COALESCE(d.snap_brand, b.brand, eb.brand)                          AS brand,
               COALESCE(d.snap_spot_number, s.spot_number, d.manual_spot_number)  AS spot,
               COALESCE(d.snap_g_num, g.g_num)                                    AS g_num,
               d.snap_station_name,
               COALESCE((SELECT MAX(o.occ_date) FROM defect_occurrence o WHERE o.defect_id = d.UniqueID),
                        d.df_date)                                                AS last_date,
               COALESCE((SELECT o.registered_by FROM defect_occurrence o WHERE o.defect_id = d.UniqueID
                         ORDER BY o.UniqueID DESC LIMIT 1), d.worker_register_id)  AS last_by,
               EXISTS(SELECT 1 FROM weld_point wp WHERE wp.spot_id = d.spot_id AND wp.important = 'B') AS is_b
        FROM defects d
        LEFT JOIN spot  s  ON d.spot_id = s.UniqueID
        LEFT JOIN model m  ON s.model_id = m.UniqueID
        LEFT JOIN brand b  ON m.brand_id = b.UniqueID
        LEFT JOIN model em ON d.manual_model_id = em.UniqueID
        LEFT JOIN brand eb ON em.brand_id = eb.UniqueID
        LEFT JOIN gun   g  ON d.gun_id = g.UniqueID
        WHERE COALESCE(d.status, 'registered') IN ({placeholders})""", OPEN_STATUSES).fetchall()
    # контролёр — фамилия и инициал («Сапаргали А.»): короче, список держит две строки на дефект
    names = {wid: (f'{(sur or "").strip()} {(nm or "").strip()[:1]}.' if (sur or '').strip() and (nm or '').strip()
                   else (sur or nm or '').strip())
             for wid, sur, nm in conn.execute('SELECT UniqueID, surname, name FROM worker')}
    out = []
    for r in rows:
        station = r[6] or ''
        out.append({'id': r[0], 'code': (r[1] or '').strip().upper(), 'stage': r[2], 'brand': r[3], 'spot': r[4],
                    'g': r[5], 'station': station, 'date': r[7], 'by': names.get(r[8], ''), 'is_b': bool(r[9]),
                    'area': defect_area(station), 'station_zone': station_zone(station)})
    return out


def actual_for(conn, worker_id):
    """(чьё это, [дефекты]) — открытые дефекты, за которые человек отвечает.
    Специалисты (WeldTeam, ИТО, ОТО, УЗК — не Производство и без роли на участке) — дефекты на этапе
    их отдела, а если заданы зоны или бренды — только по ним. Остальные: есть зоны — дефекты их
    участков и станций на любом этапе; зон нет — начальнику весь цех, оператору ничего, мастеру —
    этап его отдела (как «Мои входящие»)."""
    role, dept = conn.execute('SELECT area_role, department FROM worker WHERE UniqueID=?', (worker_id,)).fetchone()
    rows = _open_rows(conn)
    zones = worker_areas(conn, worker_id)
    brand_name = {bid: name for bid, name in conn.execute('SELECT UniqueID, brand FROM brand')}
    if dept != 'Производство' and not role:
        mine = _zone_test(conn, worker_id, brand_name)
        label = f'этап «{dept_label(dept)}»' + (f' · {_zones_label(conn, worker_id)}' if zones else '')
        return label, [r for r in rows if r['stage'] == dept and mine(r)]
    if zones:
        mine = _zone_test(conn, worker_id, brand_name)
        return f'ваши зоны: {_zones_label(conn, worker_id)}', [r for r in rows if mine(r)]
    if role == ROLE_HEAD:
        return 'весь цех', rows
    if role == ROLE_OPERATOR:
        return 'станции не назначены — обратитесь к администратору', []
    return f'этап «{dept_label(dept)}»', [r for r in rows if r['stage'] == dept]


def _compose_actual(conn, worker_id):
    """Список «Актуальные» для бота (HTML), ровно две строки на дефект — чтобы влезало в ширину
    телефона: 1) тип дефекта, точка (нет точки — G-№), станция; 2) контролёр (фамилия и инициал),
    дата, номер-ссылка на карточку. Участок, бренд и модель не пишем — зона уже в заголовке.
    Точки группы B — первыми (‼️), затем свежие. Не влезает в сообщение — «и ещё N — на сайте»."""
    scope, rows = actual_for(conn, worker_id)
    site = _site_base()
    from app.tg_actions import ACT_DEPTS
    if _dept(conn, worker_id) == 'ОТК':                  # УЗК клещи не показываем (permissions.can_see_guns)
        rows = [{**r, 'g': None} for r in rows]
    act = _dept(conn, worker_id) in ACT_DEPTS            # WeldTeam: /d<номер> — карточка с действиями в боте
    if not rows:
        return f'✅ <b>Актуальных дефектов нет</b>\n<i>{_e(scope)}</i>'
    rows.sort(key=lambda r: (r['id'],), reverse=True)
    rows.sort(key=lambda r: str(r['date'] or ''), reverse=True)
    rows.sort(key=lambda r: not r['is_b'])
    head = [f'📋 <b>Актуальные дефекты · {len(rows)}</b>', f'<i>{_e(scope)}</i>', '']
    body, size = [], sum(len(x) + 1 for x in head)
    for i, r in enumerate(rows, 1):
        point = (f'📍 т.{_e(r["spot"])}' if r['spot'] not in (None, '', '—') else
                 f'📍 G-{_e(r["g"])}' if r['g'] else '')
        station = f'🏭 <code>{_e(r["station"])}</code>' if r['station'] else ''
        num = (f'/d{r["id"]}' if act else
               f'<a href="{_e(site)}/defects#d{r["id"]}">#{r["id"]}</a>' if site else f'#{r["id"]}')
        try:
            day = date.fromisoformat(str(r['date'])[:10]).strftime('%d.%m.%Y')
        except ValueError:
            day = ''
        line1 = f'{i}. {"‼️ " if r["is_b"] else ""}<b>{_e(r["code"] or "?")}</b>' + ''.join(
            f' · {x}' for x in (point, station) if x)
        line2 = '   ' + ' · '.join(x for x in (f'👤 {_e(r["by"])}' if r['by'] else '', day, num) if x)
        block = f'{line1}\n{line2}'
        if size + len(block) + 1 > _ACTUAL_TEXT_MAX:
            body.append(f'… и ещё {len(rows) - i + 1} — на сайте'
                        + (f': <a href="{_e(site)}/defects#mine">открыть</a>' if site else ''))
            break
        body.append(block)
        size += len(block) + 1
    return '\n'.join(head + body)


def _linked_worker(conn, chat):
    return conn.execute('SELECT UniqueID, surname, name FROM worker WHERE tg_chat_id=? AND is_active=1 '
                        'ORDER BY UniqueID LIMIT 1', (str(chat),)).fetchone()


_NEED_LINK = ('Нужна ссылка с кодом: на сайте «Дефекты» → «Подключить Telegram» '
              'или приглашение от администратора.')


def bot_reply(conn, update, fetch_file=None):
    """Ответ бота на одно обновление Telegram → (chat_id, текст HTML, reply_markup) или None.
    `/start <код>` — привязать чат к сотруднику по tg_link_code (код даёт сайт: «Подключить
    Telegram» или приглашение администратора; вход на сайт не нужен); `/actual` и кнопка
    «📋 Актуальные» — список открытых дефектов по зонам; `/stop` — отключить. Фото — снимок,
    который просит диалог действия: точка при «✓ Закрыть», шильдик при «→ Дальше» / «🔧 В ОТО»
    (tg_actions.answer_photo); fetch_file(file_id) → байты файла из Telegram."""
    msg = (update or {}).get('message') or {}
    chat = (msg.get('chat') or {}).get('id')
    text = (msg.get('text') or '').strip()
    if chat and not text and (msg.get('photo') or msg.get('document')):
        if not _linked_worker(conn, chat):
            return (chat, _NEED_LINK, None)
        from app import tg_actions
        return tg_actions.answer_photo(conn, chat, msg, fetch_file)
    if not chat or not text:
        return None
    cmd = text.split(maxsplit=1)[0].split('@', 1)[0].lower()
    if cmd == '/stop':
        n = conn.execute('UPDATE worker SET tg_chat_id=NULL WHERE tg_chat_id=?', (str(chat),)).rowcount
        conn.commit()
        return (chat, 'Уведомления о дефектах отключены. Подключить снова — по новой ссылке на сайте '
                      'или у администратора.' if n else 'Этот чат не подключён к уведомлениям.', NO_KEYBOARD)
    if cmd == '/start':
        parts = text.split(maxsplit=1)
        code = parts[1].strip() if len(parts) > 1 else ''
        if not code:
            linked = _linked_worker(conn, chat)
            if linked:
                return (chat, f'Вы уже подключены: {_e(linked[1])} {_e(linked[2])}.\n' + _who_text(conn, linked[0]),
                        _keyboard(conn, linked[0]))
            return (chat, _NEED_LINK, None)
        row = conn.execute('SELECT UniqueID, surname, name FROM worker '
                           'WHERE tg_link_code=? AND is_active=1', (code,)).fetchone()
        if not row:
            return (chat, 'Ссылка не найдена или устарела. Попросите новую: на сайте «Подключить Telegram» '
                          'или у администратора.', None)
        conn.execute('UPDATE worker SET tg_chat_id=?, tg_link_code=NULL WHERE UniqueID=?', (str(chat), row[0]))
        conn.commit()
        return (chat, f'✅ Готово, {_e(row[1])} {_e(row[2])}! Уведомления о дефектах подключены.\n'
                      + _who_text(conn, row[0]), _keyboard(conn, row[0]))
    linked = _linked_worker(conn, chat)
    if not linked:
        return (chat, _NEED_LINK, None)
    keyboard = _keyboard(conn, linked[0])
    from app import tg_actions
    if not text.startswith('/') and text not in (BTN_ACTUAL, BTN_BRANDS):
        answered = tg_actions.answer_text(conn, chat, text)   # идёт диалог действия — это ответ
        if answered:
            return answered
    elif tg_actions.cancel(chat) and cmd == '/cancel':
        return (chat, 'Действие отменено.', keyboard)
    if cmd == '/cancel':
        return (chat, 'Отменять нечего.', keyboard)
    m = re.fullmatch(r'/d(\d+)', cmd)
    if m:
        return (chat, *tg_actions.defect_view(conn, chat, int(m.group(1))))
    if cmd == '/actual' or text == BTN_ACTUAL or text.lower().strip('📋 ') in ('актуальные', 'актуальные дефекты'):
        return (chat, _compose_actual(conn, linked[0]), keyboard)
    if cmd == '/brands' or text == BTN_BRANDS or text.lower().strip('🏷 ') in ('мои бренды', 'бренды'):
        if _dept(conn, linked[0]) not in BRAND_SELF_DEPTS:
            return (chat, 'Выбор брендов — для специалистов WeldTeam. Ваши зоны настраивает администратор сайта.',
                    keyboard)
        return (chat, *_brands_view(conn, linked[0]))          # кнопки-переключатели под сообщением
    return (chat, f'Нажмите «{BTN_ACTUAL}» внизу — пришлю список ваших открытых дефектов.', keyboard)


def link_from_update(conn, update):
    """Совместимость: (chat_id, текст ответа) или (None, None) — см. bot_reply."""
    r = bot_reply(conn, update)
    return (r[0], r[1]) if r else (None, None)


def _get_updates(token, offset, timeout):
    url = f'https://api.telegram.org/bot{token}/getUpdates?timeout={timeout}'
    if offset is not None:
        url += f'&offset={offset}'
    with urllib.request.urlopen(urllib.request.Request(url), timeout=timeout + 10) as resp:
        body = json.loads(resp.read().decode())
    return body.get('result', []) if body.get('ok') else []


TG_FILE_MAX = 10 * 1024 * 1024     # фото из чата Telegram сжимает до ~0,3 МБ; файлом — до 10 МБ


def _download_tg_file(token, file_id, max_bytes=TG_FILE_MAX):
    """Файл из Telegram (фото точки или шильдика) → байты или None: getFile → адрес файла → скачать.
    Ошибку пишем без адреса: в нём токен бота."""
    try:
        q = urllib.parse.urlencode({'file_id': file_id})
        with urllib.request.urlopen(f'https://api.telegram.org/bot{token}/getFile?{q}', timeout=20) as resp:
            body = json.loads(resp.read().decode())
        path = (body.get('result') or {}).get('file_path') if body.get('ok') else None
        if not path:
            return None
        with urllib.request.urlopen(f'https://api.telegram.org/file/bot{token}/{path}', timeout=30) as resp:
            data = resp.read(max_bytes + 1)
        return data if 0 < len(data) <= max_bytes else None
    except Exception as e:                                        # noqa: BLE001 — сеть не должна ронять бота
        log.warning('Фото из Telegram не скачалось: %s', type(e).__name__)
        return None


def _run_ops(token, callback_id, ops):
    """Выполнить ответ на нажатие кнопки действий (tg_actions.handle_callback): всплывашка, правка
    кнопок у сообщений, новые сообщения."""
    _tg_call(token, 'answerCallbackQuery', callback_query_id=callback_id, text=ops.get('toast') or '')
    for key in ('edit', 'edit_origin'):
        if ops.get(key):
            chat, mid, *markup = ops[key]
            _tg_call(token, 'editMessageReplyMarkup', chat_id=chat, message_id=mid,
                     reply_markup=(markup[0] if markup and markup[0] else json.dumps({'inline_keyboard': []})))
    for chat, text, markup in ops.get('send') or []:
        ok, _err = send_telegram(token, chat, text, parse_mode='HTML', reply_markup=markup)
        if not ok:
            send_telegram(token, chat, _plain(text), reply_markup=markup)


_poller_started = False


def start_poller(app, timeout=25):
    """Фоновый long-polling бота: привязка (/start <код>), «Актуальные», /stop. Без токена и в
    тестах — no-op. При старте ставит меню команд бота (/actual, /stop)."""
    global _poller_started
    token = app.config.get('TG_BOT_TOKEN')
    if not token or app.config.get('TESTING') or _poller_started:
        return
    _poller_started = True
    db_path = app.config['DB_PATH']

    def loop():
        ok, err = _tg_call(token, 'setMyCommands', commands=json.dumps(BOT_COMMANDS, ensure_ascii=False))
        if not ok:                                               # меню команд не обязательно
            log.warning('Меню команд бота не установлено: %s', err)
        from app import tg_actions
        try:
            with closing(sqlite3.connect(db_path)) as conn:
                tg_actions.restore(conn)                         # диалоги, начатые до перезапуска сервера
        except Exception:                                        # noqa: BLE001
            log.warning('Начатые диалоги бота не восстановлены', exc_info=True)
        offset = None
        while True:
            try:
                for upd in _get_updates(token, offset, timeout):
                    offset = upd.get('update_id', 0) + 1
                    conn = sqlite3.connect(db_path)
                    try:
                        cq = upd.get('callback_query')
                        cb = bot_callback(conn, cq) if cq and str(cq.get('data', '')).startswith('brand:') else None
                        ops = None
                        if cq and not cb:
                            ops = tg_actions.handle_callback(conn, cq)             # кнопки действий с дефектом
                        reply = None if cq else bot_reply(conn, upd,
                                                          fetch_file=lambda fid: _download_tg_file(token, fid))
                        try:
                            tg_actions.remember(conn)
                        except sqlite3.Error:                    # копия не записалась — человеку всё равно отвечаем
                            log.warning('Начатые диалоги бота не сохранены', exc_info=True)
                    finally:
                        conn.close()
                    if ops is not None:
                        _run_ops(token, cq.get('id'), ops)
                        continue
                    if cb:                                       # нажали кнопку под сообщением
                        cid, chat, mid, text, markup, toast = cb
                        _tg_call(token, 'answerCallbackQuery', callback_query_id=cid, text=toast)
                        if text:
                            _tg_call(token, 'editMessageText', chat_id=chat, message_id=mid, text=text,
                                     parse_mode='HTML', reply_markup=markup)
                        continue
                    if reply and reply[1]:
                        chat, text, markup = reply
                        ok, _err = send_telegram(token, chat, text, parse_mode='HTML', reply_markup=markup)
                        if not ok:                               # разметка не прошла — простым текстом
                            send_telegram(token, chat, _plain(text), reply_markup=markup)
            except Exception:                                    # noqa: BLE001
                log.warning('Telegram getUpdates/ответ бота упали', exc_info=True)
                time.sleep(3)

    threading.Thread(target=loop, name='tg-poller', daemon=True).start()
    log.info('Telegram-поллер привязки запущен')


# ── фоновый отправитель ────────────────────────────────────────────────────────
_sender_started = False


def start_sender(app, interval=5):
    """Запустить фоновый поток-отправитель (один раз). Без токена и в тестах — no-op."""
    global _sender_started
    token = app.config.get('TG_BOT_TOKEN')
    if not token or app.config.get('TESTING') or _sender_started:
        return
    _sender_started = True
    db_path = app.config['DB_PATH']

    def loop():
        while True:
            try:
                conn = sqlite3.connect(db_path)
                try:
                    process_outbox(conn, token)
                finally:
                    conn.close()
            except Exception:                                    # noqa: BLE001
                log.warning('Цикл отправки уведомлений упал', exc_info=True)
            time.sleep(interval)

    threading.Thread(target=loop, name='tg-outbox-sender', daemon=True).start()
    log.info('Telegram-отправитель запущен (интервал %ss)', interval)
