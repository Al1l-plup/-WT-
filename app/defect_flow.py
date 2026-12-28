"""Движок процесса дефектов 4M: цепочка согласования, этапы, серийность, ОТО.

Чистая логика над соединением sqlite (работает и с get_db(), и с обычным connection —
используется и из эндпоинтов, и из тестов). Снимок нового дефекта (snapshot_defect)
делает register_occurrence — ДО входа в цепочку, чтобы маршрут, уведомления и VIN сразу
видели зафиксированную станцию; commit делает вызывающий эндпоинт.

Статусы defects.status:
  registered — только что создан (транзиентно), сразу входит в цепочку;
  in_review  — на рассмотрении у отдела current_stage_dept;
  at_oto      — передан в ОТО (оборудование); delegated_from_dept — кому вернуть;
  pending_otk — закрыт отделом, ждёт перепроверки точки в ОТК (closed_by_dept — кто закрыл, vin — на чём);
  unresolved  — дошёл до конца цепочки без решения (на недельный разбор);
  closed      — закрыт окончательно (ОТК согласовал закрытие).

Серийность: повтор на той же точке в той же ГРУППЕ кодов в пределах окна (дней).
Группы: {MN}, {EO}, {все остальные вместе}. Пример (точка 124): BT→LP→BN = серия;
BT→MN = не серия. Достаточно 2-й фиксации.
"""
import json
import re
from datetime import date, datetime, timedelta

from app.normalize import code_key, station_key
from app.snapshots import SNAP_REGISTRATION, snapshot_defect

OTO = 'ОТО'
OTK = 'ОТК'

# Статусы «открытого» дефекта: вкладка «Все открытые» на доске и плитка «Открытых»
# на Главной считают именно их. Единый источник правды — не дублировать список строк
# по эндпоинтам (иначе он разъезжается: см. баг «плитка Открытых = 0»).
OPEN_STATUSES = ('registered', 'in_work', 'in_review', 'at_oto', 'pending_otk')

# Исходы этапа, которые ставит ДЕЙСТВИЕ сотрудника (defect_stage.actor_id = он): закрыл,
# передал дальше, вернул, передал в ОТО, контрмера ОТО, УЗК согласовал / не согласовал.
# Не входит serial_repeat — этап закрывает система при повторе на точке (actor_id там —
# тот, кто этап открыл). По ним вкладка «Отработанные мной».
ACTION_OUTCOMES = ('closed', 'passed', 'handed', 'returned', 'to_oto', 'oto_done', 'otk_approved', 'otk_rejected')


def _now():
    return datetime.now().isoformat(timespec='seconds')


def series_group(code):
    c = (code or '').strip().upper()
    if c == 'MN':
        return 'MN'
    if c == 'EO':
        return 'EO'
    return 'OTHER'


def _days_between(d1, d2):
    try:
        return abs((date.fromisoformat(str(d2)[:10]) - date.fromisoformat(str(d1)[:10])).days)
    except (TypeError, ValueError):
        return 10 ** 9


# ── конфиг маршрута / параметров ─────────────────────────────────────────────
def route_for(conn, code):
    """Упорядоченный список отделов цепочки для кода дефекта (иначе '*')."""
    code = (code or '').strip().upper()
    rows = conn.execute('SELECT dept FROM defect_route WHERE code=? ORDER BY position', (code,)).fetchall()
    if not rows:
        rows = conn.execute("SELECT dept FROM defect_route WHERE code='*' ORDER BY position").fetchall()
    return [r[0] for r in rows]


def serial_window_days(conn):
    r = conn.execute("SELECT value FROM defect_config WHERE key='serial_window_days'").fetchone()
    try:
        return int(r[0]) if r else 2
    except (TypeError, ValueError):
        return 2


# ── VIN по типу станции ──────────────────────────────────────────────────────
def station_segment(name):
    """Сегмент-токен имени станции: 'GW-MB-150'→'MB', 'GW-BS R-40'→'BS'. Пусто → ''."""
    if not name:
        return ''
    parts = str(name).split('-')
    if len(parts) < 2:
        return ''
    toks = parts[1].split()
    return toks[0].strip().upper() if toks else ''          # 'GW--10' / 'GW- -10' — участка нет


def vin_required_segments(conn):
    """Множество сегментов станций, при которых закрытие требует VIN (по умолчанию MB/UB).
    Редактируется в «Редакторе» → «Параметры дефектов» (defect_config.vin_required_segments)."""
    r = conn.execute("SELECT value FROM defect_config WHERE key='vin_required_segments'").fetchone()
    raw = r[0] if r and r[0] else 'MB,UB'
    return {s.strip().upper() for s in raw.split(',') if s.strip()}


def station_name_for(conn, defect_id):
    """Имя станции дефекта — ТОЛЬКО из снимка (как было в день дефекта). Не зафиксирована
    → None: сегодняшний WB историю дефекта не переписывает (он — station_now_for)."""
    r = conn.execute('SELECT snap_station_name FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()
    return r[0] if r and r[0] else None


def station_now_for(conn, defect_id):
    """Станция точки/пистолета дефекта по СЕГОДНЯШНЕМУ Weld Balance — подсказка в карточке,
    когда станция дефекта не зафиксирована. Нет в WB / неоднозначно → None."""
    from app.wb_source import defect_station
    sid = defect_station(conn, defect_id)
    r = conn.execute('SELECT station_name FROM station WHERE UniqueID=?', (sid,)).fetchone() if sid else None
    return r[0] if r else None


def vin_required(conn, defect_id):
    """Нужен ли VIN при закрытии этого дефекта: True только для станций MB/UB (по конфигу).
    Подсборка и неизвестная станция → False (хватит контрмеры/комментария; время — автоматом)."""
    return station_segment(station_name_for(conn, defect_id)) in vin_required_segments(conn)


def config_flag(conn, key, default=True):
    """Булев флаг из defect_config (редактируется в Редакторе). '0'/'false'/'no'/'off'/'' → False."""
    r = conn.execute('SELECT value FROM defect_config WHERE key=?', (key,)).fetchone()
    if not r or r[0] is None:
        return bool(default)
    return str(r[0]).strip().lower() not in ('0', 'false', 'no', 'off', '')


# ── зоны ответственности (бренд + участок) ───────────────────────────────────
def base_segment(seg):
    """Базовый код участка: 'EC2'→'EC', 'RF1'→'RF', 'MB'→'MB', 'INR+WH'→'INR+WH' (хвостовые цифры отбрасываем)."""
    return re.sub(r'\d+$', '', seg or '').strip()


_SIDES = ('L', 'R')


def station_side(name):
    """Сторона станции: 'GW-BS L-10' → 'L', 'GW-BS-R-10' → 'R', 'GW-MB-150' → ''.
    Имя сначала приводится рабочим ключом (normalize.code_key): регистр, двойные пробелы,
    кириллические двойники и разные тире не влияют."""
    k = code_key(name)
    if not k:
        return ''
    parts = k.split('-')
    if len(parts) < 2:
        return ''
    toks = parts[1].split()
    if len(toks) > 1 and toks[1] in _SIDES:
        return toks[1]
    if len(toks) == 1 and len(parts) > 3 and parts[2] in _SIDES:
        return parts[2]
    return ''


def defect_area(station_name):
    """Участок дефекта по имени станции: базовый код и сторона, если она есть.
    'GW-BS L-10'→'BS-L', 'CH-WH2 R-20'→'WH-R', 'GW-EC2-10'→'EC', 'GW-MB-150'→'MB'.
    Левая и правая стороны — разные участки (решение 2026-11-09)."""
    base = base_segment(station_segment(code_key(station_name) or ''))
    side = station_side(station_name)
    return f'{base}-{side}' if base and side else base


def area_covered(zone, area):
    """Зона-участок покрывает участок дефекта: 'BS' — обе стороны (BS-L и BS-R),
    'BS-L' — только левую. 'INR' не покрывает 'INR+WH-L': это другой участок."""
    return bool(zone and area) and (area == zone or area.startswith(zone + '-'))


# Зона сотрудника — одно из трёх: участок целиком ('EC', 'BS'), сторона ('BS-L') или станция —
# рабочий ключ станции из normalize.station_key ('EC1-10', 'BS L-10', 'MB-150'). У станции
# в конце номер через дефис, у участка и стороны — никогда: так их и различаем.
_STATION_ZONE_RE = re.compile(r'-\d+$')


def is_station_zone(zone):
    return bool(zone and _STATION_ZONE_RE.search(zone))


def station_zone(station_name):
    """Станция дефекта как зона: 'GW-EC1-10' → 'EC1-10', 'GW-BS L-10' → 'BS L-10'; нет станции → ''."""
    k = station_key(station_name)
    return k if is_station_zone(k) else ''


def area_base(area):
    """Участок без стороны: 'BS-L' → 'BS', 'INR+WH-R' → 'INR+WH', 'EC' → 'EC'."""
    return area[:-2] if area and area[-2:] in ('-L', '-R') else (area or '')


# Зона «весь бренд»: все участки и станции бренда, в том числе те, что появятся позже. Её ставит
# специалист WeldTeam в боте («🏷 Мои бренды»); бренд сверяется в in_zones, здесь — любой участок.
BRAND_WHOLE = '*'


def zone_covers(zone, area, station=''):
    """Зона покрывает дефект с этим участком и станцией."""
    if zone == BRAND_WHOLE:
        return True
    if is_station_zone(zone):
        return bool(station) and zone == station
    return area_covered(zone, area)


def in_zones(zone_pairs, brand_txt, area, station=''):
    """Попадает ли дефект (бренд, участок, станция) в зоны сотрудника. zone_pairs = {(имя бренда, зона)}.
    Одна проверка для «Моих входящих» и для уведомлений. Дефект без участка виден всем;
    бренд не известен — сравниваем только участок и станцию."""
    if not area:
        return True
    unknown_brand = not brand_txt or brand_txt == '—'
    return any((unknown_brand or b == brand_txt) and zone_covers(z, area, station) for b, z in zone_pairs)


def segments_by_brand(conn):
    """{brand_id: [участки дефектов]} — из станций: 'BS-L', 'BS-R', 'EC', …"""
    out = {}
    for bid, name in conn.execute('SELECT brand_id, station_name FROM station'):
        seg = defect_area(name)
        if seg:
            out.setdefault(bid, set()).add(seg)
    return {bid: sorted(v) for bid, v in out.items()}


def _natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', s)]


def zone_tree(conn):
    """Выбор зон по брендам: участок → стороны → станции (из справочника станций).
    {brand_id: [{'code': 'EC', 'stations': ['EC1-10', …], 'sides': []},
                {'code': 'BS', 'stations': [], 'sides': [{'code': 'BS-L', 'stations': ['BS L-10', …]}, …]}]}"""
    raw = {}
    for bid, name in conn.execute('SELECT brand_id, station_name FROM station'):
        area = defect_area(name)
        if not area:
            continue
        node = raw.setdefault(bid, {}).setdefault(area_base(area), {'stations': set(), 'sides': {}})
        bucket = node['stations'] if area == area_base(area) else node['sides'].setdefault(area, set())
        st = station_zone(name)
        if st:
            bucket.add(st)
    return {bid: [{'code': base,
                   'stations': sorted(n['stations'], key=_natural),
                   'sides': [{'code': s, 'stations': sorted(n['sides'][s], key=_natural)} for s in sorted(n['sides'])]}
                  for base, n in sorted(areas.items())]
            for bid, areas in raw.items()}


def _zone_parents(tree):
    """{brand_id: {зона: родитель}}: станция → сторона или участок, сторона → участок."""
    out = {}
    for bid, areas in tree.items():
        p = out.setdefault(bid, {})
        for a in areas:
            p[a['code']] = None
            for st in a['stations']:
                p[st] = a['code']
            for side in a['sides']:
                p[side['code']] = a['code']
                for st in side['stations']:
                    p[st] = side['code']
    return out


def zone_choices(conn):
    """{brand_id: [все допустимые зоны]}: участки, стороны и станции."""
    return {bid: sorted(p, key=_natural) for bid, p in _zone_parents(zone_tree(conn)).items()}


def clean_zone_map(conn, areas_map):
    """Проверить и упростить выбор зон {brand_id: [зоны]} → (map, неизвестные).
    Выбран участок или сторона целиком — станции внутри лишние; выбран весь бренд (BRAND_WHOLE) —
    лишнее всё остальное по бренду. Неизвестный бренд или зона — в ошибки.
    Ввод приводится рабочим ключом; старая запись вида 'EC2' понимается как участок 'EC'."""
    parents = _zone_parents(zone_tree(conn))
    out, unknown = {}, []
    for bid, segs in (areas_map or {}).items():
        try:
            bid = int(bid)
        except (TypeError, ValueError):
            unknown.append(str(bid))
            continue
        par = parents.get(bid, {})
        if any(str(s).strip() == BRAND_WHOLE for s in segs or []):
            if par:
                out[bid] = [BRAND_WHOLE]
            else:
                unknown.append(str(bid))
            continue
        codes = set()
        for s in segs or []:
            c = code_key(s)
            if not c:
                continue
            if c not in par and base_segment(c) in par and not is_station_zone(c):
                c = base_segment(c)
            if c in par:
                codes.add(c)
            else:
                unknown.append(c)

        def covered(c):
            p = par.get(c)
            while p:
                if p in codes:
                    return True
                p = par.get(p)
            return False
        codes = {c for c in codes if not covered(c)}
        if codes:
            out[bid] = sorted(codes, key=_natural)
    return out, unknown


def worker_areas(conn, worker_id):
    """Множество (brand_id, segment) — зоны ответственности сотрудника (пусто = нет ограничений)."""
    return {(r[0], r[1]) for r in conn.execute(
        'SELECT brand_id, segment FROM worker_area WHERE worker_id=?', (worker_id,))}


def brands_with_areas(conn):
    """Для формы выбора зон: {'brands': [{id, name}], 'tree': участок → стороны → станции,
    'areas': {brand_id: [все допустимые зоны]}}."""
    brands = [{'id': r[0], 'name': r[1]} for r in conn.execute('SELECT UniqueID, brand FROM brand ORDER BY UniqueID')]
    tree = zone_tree(conn)
    return {'brands': brands, 'tree': tree,
            'areas': {bid: sorted(p, key=_natural) for bid, p in _zone_parents(tree).items()}}


def worker_areas_map(conn, worker_id):
    """{brand_id: [участки]} сотрудника — для отображения/редактирования."""
    out = {}
    for bid, seg in conn.execute('SELECT brand_id, segment FROM worker_area WHERE worker_id=? ORDER BY segment', (worker_id,)):
        out.setdefault(bid, []).append(seg)
    return out


def set_worker_areas(conn, worker_id, areas_map):
    """Переписать зоны сотрудника: areas_map = {brand_id: [зоны]}. Удаляет старые, вставляет новые.
    Неизвестные участки не сохраняет; проверить выбор заранее — clean_zone_map."""
    clean, _unknown = clean_zone_map(conn, areas_map)
    conn.execute('DELETE FROM worker_area WHERE worker_id=?', (worker_id,))
    for bid, segs in clean.items():
        for seg in segs:
            conn.execute('INSERT OR IGNORE INTO worker_area (worker_id, brand_id, segment) VALUES (?,?,?)',
                         (worker_id, bid, seg))


# ── этапы (defect_stage) ─────────────────────────────────────────────────────
def _open_stage(conn, defect_id, dept, actor_id=None, note=None):
    conn.execute('INSERT INTO defect_stage (defect_id, dept, entered_at, actor_id, note) VALUES (?,?,?,?,?)',
                 (defect_id, dept, _now(), actor_id, note))
    # Уведомления (outbox) — кому дефект прилетел в «Мои входящие». Пишется в ту же
    # транзакцию. Доставка — фоном. Уведомления НИКОГДА не ломают рабочий процесс:
    # любые ошибки (нет таблицы/колонок и т.п.) гасим и логируем.
    try:
        from app.notifications import enqueue_stage_arrival
        enqueue_stage_arrival(conn, defect_id, dept)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning('enqueue уведомления не удался', exc_info=True)


def _notify_area_heads(conn, defect_id, event, **kw):
    """Сообщения начальникам участков (Telegram): новый дефект, повтор, закрытие. Как и пинги
    этапов — в той же транзакции, доставка фоном, и процесс дефектов они не ломают никогда."""
    try:
        from app.notifications import enqueue_area_event
        enqueue_area_event(conn, defect_id, event, **kw)
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning('сообщение начальникам участков не поставлено', exc_info=True)


def _close_open_stage(conn, defect_id, outcome, actor_id=None, cause=None, countermeasure=None, note=None):
    row = conn.execute(
        'SELECT UniqueID FROM defect_stage WHERE defect_id=? AND left_at IS NULL ORDER BY UniqueID DESC LIMIT 1',
        (defect_id,)).fetchone()
    if not row:
        return
    conn.execute("""UPDATE defect_stage
                      SET left_at=?, outcome=?, actor_id=COALESCE(?,actor_id),
                          cause=COALESCE(?,cause), countermeasure=COALESCE(?,countermeasure), note=COALESCE(?,note)
                    WHERE UniqueID=?""",
                 (_now(), outcome, actor_id, cause, countermeasure, note, row[0]))


def _code_and_current(conn, defect_id):
    r = conn.execute('SELECT problem_code, current_stage_dept FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()
    return (r[0], r[1]) if r else (None, None)


# ── вход в цепочку ───────────────────────────────────────────────────────────
def enter_chain(conn, defect_id, actor_id=None):
    code = conn.execute('SELECT problem_code FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()[0]
    chain = route_for(conn, code)
    if not chain:
        conn.execute("UPDATE defects SET status='unresolved', current_stage_dept=NULL WHERE UniqueID=?", (defect_id,))
        return None
    first = chain[0]
    conn.execute("""UPDATE defects SET status='in_review', current_stage_dept=?, stage_index=0, stage_entered_at=?
                    WHERE UniqueID=?""", (first, _now(), defect_id))
    _open_stage(conn, defect_id, first, actor_id)
    return first


# ── действия на этапе ────────────────────────────────────────────────────────
def act_close(conn, defect_id, dept, actor_id, cause, countermeasure, vin):
    """Контрмера принята → закрытие отделом. Закрытие НЕ финальное: дефект уходит на
    перепроверку точки в ОТК (статус pending_otk). vin — на каком авто отдел проверил и
    решил закрыть («с какого решено»). Пишем и в legacy-поля root_cause/solution."""
    _close_open_stage(conn, defect_id, 'closed', actor_id, cause=cause, countermeasure=countermeasure)
    conn.execute("""UPDATE defects SET status='pending_otk', closed_by_dept=?, worker_solve_id=?,
                      root_cause=?, solution=?, vin=?, current_stage_dept=?, stage_entered_at=?
                    WHERE UniqueID=?""",
                 (dept, actor_id, cause or '', countermeasure or '', vin or '', OTK, _now(), defect_id))
    _open_stage(conn, defect_id, OTK, None)


def act_otk_approve(conn, defect_id, actor_id, note=None):
    """ОТК перепроверил точку и согласовал закрытие → дефект закрыт окончательно."""
    _close_open_stage(conn, defect_id, 'otk_approved', actor_id, note=note)
    conn.execute("UPDATE defects SET status='closed', current_stage_dept=NULL WHERE UniqueID=?", (defect_id,))
    _notify_area_heads(conn, defect_id, 'closed', actor_id=actor_id)


def act_otk_reject(conn, defect_id, actor_id, reason):
    """ОТК не согласовал закрытие → возврат отделу, который закрывал (как доработка, +возврат)."""
    _close_open_stage(conn, defect_id, 'otk_rejected', actor_id, note=reason)
    back = conn.execute('SELECT closed_by_dept FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()[0]
    if not back:
        code = conn.execute('SELECT problem_code FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()[0]
        chain = route_for(conn, code)
        back = chain[0] if chain else None
    conn.execute("""UPDATE defects SET status='in_review', current_stage_dept=?, stage_entered_at=?,
                      return_count=return_count+1 WHERE UniqueID=?""", (back, _now(), defect_id))
    _open_stage(conn, defect_id, back, None)
    return back


def act_pass(conn, defect_id, actor_id, note=None):
    """Причина не выявлена → следующий отдел цепочки; если цепочка кончилась → unresolved."""
    code, curdept = _code_and_current(conn, defect_id)
    chain = route_for(conn, code)
    idx = chain.index(curdept) if curdept in chain else _outside_route_index(conn, defect_id)   # до закрытия этапа
    _close_open_stage(conn, defect_id, 'passed', actor_id, note=note)
    nxt = idx + 1
    if 0 <= nxt < len(chain):
        conn.execute("UPDATE defects SET current_stage_dept=?, stage_index=?, stage_entered_at=? WHERE UniqueID=?",
                     (chain[nxt], nxt, _now(), defect_id))
        _open_stage(conn, defect_id, chain[nxt], None)
        return chain[nxt]
    conn.execute("UPDATE defects SET status='unresolved', current_stage_dept=NULL WHERE UniqueID=?", (defect_id,))
    return None


def _outside_route_index(conn, defect_id):
    """Откуда продолжить маршрут, если отдела текущего этапа в маршруте нет. Пришёл передачей по
    причине (act_handover, исход прошлого этапа 'handed') — после отправителя (stage_index); иначе
    (возврат в УЗК на исправление данных и т.п.) — как всегда, с начала маршрута (-1)."""
    last = conn.execute("""SELECT outcome FROM defect_stage WHERE defect_id=? AND left_at IS NOT NULL
                           ORDER BY UniqueID DESC LIMIT 1""", (defect_id,)).fetchone()
    if not last or last[0] != 'handed':
        return -1
    r = conn.execute('SELECT stage_index FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()
    return r[0] if r and r[0] is not None else -1


def act_handover(conn, defect_id, actor_id, to_dept, note=None):
    """Передать дефект отделу, который устраняет найденную причину (чек-лист 4M), — сразу ему, мимо
    маршрута. Отдел из маршрута встаёт на своё место; отдел вне маршрута — после отправителя
    (его «Дальше» продолжит маршрут). Это не возврат на доработку: return_count не растёт."""
    code, cur = _code_and_current(conn, defect_id)
    chain = route_for(conn, code)
    idx = chain.index(to_dept) if to_dept in chain else (chain.index(cur) if cur in chain else -1)
    _close_open_stage(conn, defect_id, 'handed', actor_id, note=note)
    conn.execute("""UPDATE defects SET status='in_review', current_stage_dept=?, stage_index=?, stage_entered_at=?
                    WHERE UniqueID=?""", (to_dept, idx, _now(), defect_id))
    _open_stage(conn, defect_id, to_dept, None)
    return to_dept


def act_bounce(conn, defect_id, actor_id, to_dept, reason):
    """Вернуть на доработку к ВЫБРАННОМУ отделу (возврат → в статистику). ОТО дефекты не рассматривает:
    «вернуть в ОТО» = снова отдать ему в работу (at_oto), после контрмеры дефект придёт обратно сюда."""
    code, cur = _code_and_current(conn, defect_id)
    _close_open_stage(conn, defect_id, 'returned', actor_id, note=reason)
    if to_dept == OTO:
        conn.execute("""UPDATE defects SET status='at_oto', current_stage_dept=?, stage_entered_at=?,
                          delegated_from_dept=CASE WHEN ?=? THEN delegated_from_dept ELSE ? END,
                          return_count=return_count+1
                        WHERE UniqueID=?""", (OTO, _now(), cur, OTO, cur, defect_id))
        _open_stage(conn, defect_id, OTO, None)
        return
    chain = route_for(conn, code)
    idx = chain.index(to_dept) if to_dept in chain else 0
    conn.execute("""UPDATE defects SET status='in_review', current_stage_dept=?, stage_index=?,
                      stage_entered_at=?, return_count=return_count+1
                    WHERE UniqueID=?""", (to_dept, idx, _now(), defect_id))
    _open_stage(conn, defect_id, to_dept, None)


def act_delegate_oto(conn, defect_id, dept, actor_id, reason):
    """Передать заявку в ОТО (оборудование). Запоминаем, кому вернуть после контрмеры ОТО."""
    _close_open_stage(conn, defect_id, 'to_oto', actor_id, note=reason)
    conn.execute("""UPDATE defects SET status='at_oto', delegated_from_dept=?, current_stage_dept=?, stage_entered_at=?
                    WHERE UniqueID=?""", (dept, OTO, _now(), defect_id))
    _open_stage(conn, defect_id, OTO, None)


def act_oto_countermeasure(conn, defect_id, actor_id, countermeasure):
    """ОТО дал контрмеру → управление возвращается отделу-отправителю."""
    _close_open_stage(conn, defect_id, 'oto_done', actor_id, countermeasure=countermeasure)
    back = conn.execute('SELECT delegated_from_dept FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()[0]
    if not back:
        code = conn.execute('SELECT problem_code FROM defects WHERE UniqueID=?', (defect_id,)).fetchone()[0]
        chain = route_for(conn, code)
        back = chain[0] if chain else None
    conn.execute("UPDATE defects SET status='in_review', current_stage_dept=?, stage_entered_at=? WHERE UniqueID=?",
                 (back, _now(), defect_id))
    _open_stage(conn, defect_id, back, None)
    return back


# ── серийность / регистрация ─────────────────────────────────────────────────
def find_serial_parent(conn, spot_id, code, when):
    """Недавний дефект на ТОЙ ЖЕ точке в ТОЙ ЖЕ группе в пределах окна — иначе None.
    Недельное правило: повтор на точке = серия ВСЕГДА, независимо от статуса прежнего
    (открыт он или уже закрыт). Берём самый свежий подходящий дефект на точке."""
    if not spot_id:
        return None
    grp = series_group(code)
    win = serial_window_days(conn)
    rows = conn.execute("""SELECT UniqueID, problem_code, df_date FROM defects
                           WHERE spot_id=?
                           ORDER BY df_date DESC, UniqueID DESC LIMIT 30""", (spot_id,)).fetchall()
    for did, pcode, ddate in rows:
        if series_group(pcode) != grp:
            continue
        last = conn.execute('SELECT MAX(occ_date) FROM defect_occurrence WHERE defect_id=?', (did,)).fetchone()[0]
        if _days_between(last or ddate, when) <= win:
            return did
    return None


COMMENT_MAX = 500   # комментарий контролёра к выявлению (символов)


def clean_comment(raw):
    """Комментарий контролёра: обрезать пробелы и длину; пустой → None (поле необязательное)."""
    text = str(raw or '').strip()[:COMMENT_MAX].strip()
    return text or None


def add_occurrence(conn, defect_id, when, registered_by, comment=None):
    """Выявление дефекта: дата, контролёр, его комментарий. Каждое выявление — отдельная
    запись (первое и каждый повтор серии): по ним контролёр видит «что нашёл я за день».
    Возвращает id выявления — к нему цепляются фото регистрации."""
    return conn.execute('INSERT INTO defect_occurrence (defect_id, occ_date, registered_by, comment) VALUES (?,?,?,?)',
                        (defect_id, when, registered_by, clean_comment(comment))).lastrowid


def merge_into_open(conn, parent_id, when, registered_by, comment=None):
    """Повтор на ещё ОТКРЫТОМ дефекте: доливаем появление и помечаем серийным, этап/статус
    не трогаем (дефект уже у кого-то на рассмотрении) — новую карточку не плодим.
    Возвращает id нового выявления."""
    conn.execute('UPDATE defects SET is_serial=1 WHERE UniqueID=?', (parent_id,))
    return add_occurrence(conn, parent_id, when, registered_by, comment)


def reopen_as_serial(conn, parent_id, when, registered_by, comment=None):
    """Переоткрыть родителя как серийный: вернуть отделу-закрывшему (для ОТО-кейса — отделу,
    что передавал в ОТО). Считается возвратом + серией; добавляем новое появление.
    Родитель на согласовании ОТК ещё держит открытый этап ОТК — он закрывается повтором
    (serial_repeat), иначе у дефекта два открытых этапа. Этап сменился → «в работе» снимается.
    Возвращает id нового выявления (отдел возврата — defects.current_stage_dept)."""
    row = conn.execute('SELECT closed_by_dept, delegated_from_dept, problem_code FROM defects WHERE UniqueID=?',
                        (parent_id,)).fetchone()
    closed_by, deleg, code = row[0], row[1], row[2]
    chain = route_for(conn, code)
    back = closed_by or deleg or (chain[0] if chain else None)
    _close_open_stage(conn, parent_id, 'serial_repeat', note='Повтор на точке — возврат отделу, закрывшему дефект')
    conn.execute("""UPDATE defects SET status='in_review', is_serial=1, current_stage_dept=?,
                      return_count=return_count+1, stage_entered_at=?, assigned_worker_id=NULL
                    WHERE UniqueID=?""", (back, _now(), parent_id))
    _end_claims(conn, parent_id)
    _open_stage(conn, parent_id, back, None)
    return add_occurrence(conn, parent_id, when, registered_by, comment)


def register_occurrence(conn, *, problem_code, spot_id=None, gun_id=None, registered_by=None,
                        when=None, manual_spot_number=None, manual_model_id=None, comment=None):
    """Зафиксировать дефект. Серийный повтор на той же точке (в окне, та же группа):
    — если прежний дефект уже закрыт/не выявлен → переоткрыть его как серийный;
    — если он ещё открыт → долить появление в него (не плодя карточку).
    Иначе — создать новый и завести в цепочку. Возвращает {defect_id, serial, stage, repeat,
    occurrence_id}: repeat — 'reopened' (переоткрыт) / 'merged' (долит в открытый) / None (новый
    дефект); occurrence_id — это выявление (к нему ложатся фото регистрации).
    comment — необязательный комментарий контролёра, хранится у этого выявления."""
    when = when or date.today().isoformat()
    code = (problem_code or '').strip().upper()
    parent = find_serial_parent(conn, spot_id, code, when)
    if parent:
        pstatus, pcode = conn.execute('SELECT COALESCE(status,""), problem_code FROM defects WHERE UniqueID=?',
                                      (parent,)).fetchone()
        if code != pcode:   # повтор другого вида: у выявления своего кода нет — вид остаётся в комментарии
            comment = clean_comment(f'Вид: {code}. {comment or ""}')
        if pstatus in ('closed', 'pending_otk', 'unresolved'):
            occ = reopen_as_serial(conn, parent, when, registered_by, comment)   # закрытый/не выявленный → переоткрыть
            repeat = 'reopened'
        else:
            occ = merge_into_open(conn, parent, when, registered_by, comment)    # ещё открыт → долить в него
            repeat = 'merged'
        back = conn.execute('SELECT current_stage_dept FROM defects WHERE UniqueID=?', (parent,)).fetchone()[0]
        _notify_area_heads(conn, parent, repeat, occurrence_id=occ)
        return {'defect_id': parent, 'serial': True, 'stage': back, 'repeat': repeat, 'occurrence_id': occ}
    cur = conn.execute("""INSERT INTO defects
            (problem_code, root_cause, solution, df_date, created_at, spot_id, gun_id, status,
             manual_spot_number, manual_model_id, worker_register_id)
            VALUES (?, '', '', ?, ?, ?, ?, 'registered', ?, ?, ?)""",
                       (code, when, _now(), spot_id, gun_id, manual_spot_number, manual_model_id, registered_by))
    did = cur.lastrowid
    occ = add_occurrence(conn, did, when, registered_by, comment)
    # Снимок — один раз, до цепочки: уведомления/VIN сразу видят станцию. Серийный повтор
    # (выше) снимок прежней карточки не трогает — у неё история своего дня.
    snapshot_defect(conn, did, SNAP_REGISTRATION)
    stage = enter_chain(conn, did, registered_by)
    _notify_area_heads(conn, did, 'new', occurrence_id=occ)
    return {'defect_id': did, 'serial': False, 'stage': stage, 'repeat': None, 'occurrence_id': occ}


def reopen(conn, defect_id, actor_id=None, note=None):
    """Переоткрыть закрытый дефект (аварийный клапан WeldTeam) — вернуть отделу, что
    закрывал (для ОТО-кейса — отделу, передававшему в ОТО). note — причина переоткрытия."""
    row = conn.execute('SELECT closed_by_dept, delegated_from_dept, problem_code FROM defects WHERE UniqueID=?',
                        (defect_id,)).fetchone()
    chain = route_for(conn, row[2])
    back = row[0] or row[1] or (chain[0] if chain else None)
    conn.execute("UPDATE defects SET status='in_review', current_stage_dept=?, stage_entered_at=? WHERE UniqueID=?",
                 (back, _now(), defect_id))
    _open_stage(conn, defect_id, back, actor_id, note=note)
    return back


# ── права на действие (владение этапом) ──────────────────────────────────────
def can_act_stage(current_stage_dept, dept, is_admin=False):
    """Действовать на этапе может отдел текущего этапа; админ и WeldTeam — на любом (аварийный
    клапан). Взять в работу всё равно нужно всем, кроме админа (perform_action)."""
    if is_admin:
        return True
    return bool(current_stage_dept) and dept == current_stage_dept


def open_stage_id(conn, defect_id, dept=None):
    """UniqueID открытого этапа дефекта (left_at IS NULL); dept — только этап этого отдела."""
    r = conn.execute("""SELECT UniqueID FROM defect_stage
                        WHERE defect_id=? AND left_at IS NULL AND (? IS NULL OR dept=?)
                        ORDER BY UniqueID DESC LIMIT 1""", (defect_id, dept, dept)).fetchone()
    return r[0] if r else None


# ── Фото при сохранении этапа (решение Алибека 2026-12-15) ───────────────────
# «Взять в работу» — без фото. Фото просим, когда отдел сохраняет итог своего этапа:
# * не устранили — «Передать дальше» / «В ОТО» — фото шильдика сварочного пистолета: человек был
#   у пистолета, прежде чем сказать «причина не у нас». Файл — в uploads/nameplates (кладёт
#   вызывающий: сайт или бот), запись — в defect_claim взявшего (срок хранения — nameplates.py);
# * устранили — «Закрыть» — фото точки после контрмеры: обычное фото дефекта на этапе отдела.
# УЗК не касается: УЗК не закрывает и не передаёт этап, к пистолету не ходит.
NAMEPLATE_MISSING = 'Сфотографируйте шильдик сварочного пистолета — без фото передать дальше нельзя'
CLOSE_PHOTO_MISSING = 'Сфотографируйте точку после контрмеры — без фото закрыть нельзя'
PLATE_ACTIONS = ('pass', 'delegate_oto')          # «не устранили — передаём дальше»


def nameplate_required(conn, dept):
    """Нужно ли фото шильдика при «Передать дальше» / «В ОТО»: флаг require_nameplate_photo
    (Редактор), кроме УЗК."""
    return dept != OTK and config_flag(conn, 'require_nameplate_photo', True)


def close_photo_required(conn, dept):
    """Нужно ли фото точки при «Закрыть»: флаг require_close_photo (Редактор), кроме УЗК."""
    return dept != OTK and config_flag(conn, 'require_close_photo', True)


def _active_claim(conn, defect_id):
    """(UniqueID, nameplate_path) текущего взятия в работу или None."""
    return conn.execute("""SELECT UniqueID, nameplate_path FROM defect_claim
                           WHERE defect_id=? AND released_at IS NULL ORDER BY UniqueID DESC LIMIT 1""",
                        (defect_id,)).fetchone()


def stage_has_photo(conn, defect_id):
    """Есть ли фото у открытого этапа дефекта (снято на этапе, который сейчас сохраняют)."""
    sid = open_stage_id(conn, defect_id)
    return bool(sid and conn.execute('SELECT 1 FROM defect_photo WHERE defect_id=? AND stage_id=? LIMIT 1',
                                     (defect_id, sid)).fetchone())


def plate_needed(conn, defect_id, dept, is_admin=False):
    """Попросить шильдик при «Передать дальше» / «В ОТО»: правило включено, это не админ (аварийный
    клапан, действует без взятия) и у текущего взятия снимка ещё нет (сняли при взятии — до
    2026-12-15 шильдик просили тогда; второй раз не просим)."""
    if is_admin or not nameplate_required(conn, dept):
        return False
    claim = _active_claim(conn, defect_id)
    return not (claim and claim[1])


def _end_claims(conn, defect_id):
    """Дефект отпустили или этап сменился — взятие в работу закончилось."""
    conn.execute('UPDATE defect_claim SET released_at=? WHERE defect_id=? AND released_at IS NULL',
                 (_now(), defect_id))


def nameplates_to_purge(conn, now=None):
    """[(claim_id, файл)] — шильдики, которые пора удалить: дефект закрыт, и после закрытия
    прошло окно серийности (повтор на точке переоткрыл бы его — тогда фото ещё нужно).
    Отметка «шильдик подтверждён» остаётся (mark_nameplate_purged)."""
    now = now or datetime.now()
    cutoff = (now - timedelta(days=serial_window_days(conn))).isoformat(timespec='seconds')
    return [tuple(r) for r in conn.execute("""
        SELECT c.UniqueID, c.nameplate_path FROM defect_claim c JOIN defects d ON d.UniqueID = c.defect_id
        WHERE c.nameplate_path IS NOT NULL AND d.status = 'closed'
          AND (SELECT MAX(s.left_at) FROM defect_stage s WHERE s.defect_id = d.UniqueID) <= ?""",
                                         (cutoff,)).fetchall()]


def mark_nameplate_purged(conn, claim_id):
    conn.execute('UPDATE defect_claim SET nameplate_path=NULL, nameplate_purged_at=? WHERE UniqueID=?',
                 (_now(), claim_id))


def _taken_message(conn, defect_id):
    who = conn.execute("""SELECT TRIM(w.surname || ' ' || substr(w.name, 1, 1) || '.') FROM defects dd
                          JOIN worker w ON w.UniqueID = dd.assigned_worker_id WHERE dd.UniqueID=?""",
                       (defect_id,)).fetchone()
    return f'Уже в работе у «{who[0]}»' if who and who[0] else 'Дефект уже в работе'


# ── чек-лист причин по 4M ────────────────────────────────────────────────────
# Справочник defect_cause (миграция 0046) — матрица «Причина × код» с галочками: у кода дефекта отдел
# видит только причины, которые по физике дают этот дефект. Отдел отмечает только НАЙДЕННОЕ; куда
# дефект пойдёт, решает сайт по причине (checklist_outcome): у причины записано, кто её устраняет —
# here (на месте), try (сначала на месте, не вышло → to_dept), pass (сразу to_dept).
# ОТО дефекты не рассматривает (решение Алибека 2026-12-25): чек-листа у него нет — делает то, что
# попросили, пишет контрмеру, и дефект возвращается отправителю; тот перепроверяет и закрывает.
CAUSE_GROUPS = ('Man', 'Machine', 'Method', 'Material')
CAUSE_FIX = ('here', 'try', 'pass')
CAUSE_RESULTS = {'fixed': 'исправили', 'handover': 'передали'}
CHECKLIST_REQUIRED = 'Отметьте найденные причины в чек-листе — куда дефект пойдёт дальше, решит сайт'
CHECKLIST_STATUSES = ('registered', 'in_review', 'unresolved')
ALL_CODES = '*'
OTHER_TEXT_MAX = 200


def cause_codes(raw):
    """Коды с галочкой из defect_cause.codes ('SN,LP,SW', 'SN; LP', '*') → множество кодов.
    Одна функция разбора: справочник правят в Редакторе руками — разделители и регистр любые."""
    return {c.strip().upper() for c in re.split(r'[,;\s]+', raw or '') if c.strip()}


def cause_checklist(conn, code, dept):
    """Пункты чек-листа отдела для кода дефекта: [{id, grp, text, fix, to_dept, hint, why, other}] —
    активные, с галочкой у кода (или '*'), по порядку."""
    code = (code or '').strip().upper()
    rows = conn.execute("""SELECT UniqueID, grp, text, codes, fix, to_dept, hint, other, why FROM defect_cause
                           WHERE dept=? AND active=1 ORDER BY position, UniqueID""", (dept,)).fetchall()
    out = []
    for r in rows:
        codes = cause_codes(r[3])
        if not (ALL_CODES in codes or code in codes):
            continue
        to = (r[5] or '').strip() or None
        fix = r[4] if r[4] in CAUSE_FIX else 'here'
        if fix == 'pass' and not to:            # некому передать — значит, «не вышло → дальше по маршруту»
            fix = 'try'
        out.append({'id': r[0], 'grp': r[1], 'text': r[2], 'fix': fix, 'to_dept': to,
                    'hint': (r[6] or '').strip(), 'why': (r[8] or '').strip(), 'other': bool(r[7])})
    return out


def checklist_dept(current_stage_dept, dept):
    """Чей чек-лист заполняется: отдела текущего этапа (без этапа — свой)."""
    return current_stage_dept or dept


def back_from_oto(conn, defect_id):
    """Открытый этап — возврат от ОТО (прошлый этап закрыт контрмерой ОТО). Тогда отдел жмёт только
    итог — «Закрыть» или «Дальше», чек-лист заново не заполняет (решение Алибека 2026-12-15)."""
    r = conn.execute("""SELECT outcome FROM defect_stage WHERE defect_id=? AND left_at IS NOT NULL
                        ORDER BY UniqueID DESC LIMIT 1""", (defect_id,)).fetchone()
    return bool(r and r[0] == 'oto_done')


def checklist_required(conn, defect_id, code, cdept, status):
    """Итог этапа — только через чек-лист: флаг require_cause_checklist, у отдела есть пункты по коду,
    это не ОТО (он причины не рассматривает) и не возврат от ОТО."""
    if status == 'at_oto' or cdept == OTO or not config_flag(conn, 'require_cause_checklist', True):
        return False
    return bool(cause_checklist(conn, code, cdept)) and not back_from_oto(conn, defect_id)


# ── возможные причины: что стало с каждой ────────────────────────────────────
# Отдел может отметить сразу несколько причин для разных отделов («лезвие заточника» → ОТО и «зазор
# между листами» → ИТО). Карточка одна и идёт по очереди, поэтому каждая причина ведётся отдельно:
# пока отдел, за которым она записана, карточку не видел, причина «ждёт» (pending) — закрыть нельзя,
# сайт сам передаёт дефект этому отделу. Отдельно ничего не хранится: судьба причины видна по этапам.
_VISIT_STATE = {None: 'now', 'oto_done': 'oto_done', 'closed': 'done', 'returned': 'returned'}
_FAILED_BY = ('otk_rejected', 'serial_repeat', 'otk_approved')   # после них дефект снова открыт


def cause_trail(conn, defect_id):
    """Найденные по чек-листу причины дефекта, каждая отдельно и один раз (отмечали повторно — берём
    последний ответ) → [{text, other_text, dept, by, to_dept, state, stage_id}] в порядке отметок. dept/by —
    кто указал; state:
      now      — сейчас у отдела, за которым причина;      pending  — этот отдел карточку ещё не видел;
      fixed    — исправили на месте;                       oto_done — ОТО выполнил контрмеру;
      done     — отдел причины отработал и закрыл;         checked  — проверил и передал дальше;
      returned — отдел причины вернул карточку;            unfixed  — не исправили, адресата нет;
      failed   — делали, но не помогло: потом УЗК отказал, дефект повторился или его переоткрыли.
    Отмеченное до исправления данных в УЗК (сменили код или точку) не показываем: дефект уже другой."""
    stages = conn.execute('SELECT UniqueID, dept, outcome FROM defect_stage WHERE defect_id=? ORDER BY UniqueID',
                          (defect_id,)).fetchall()
    last_id = stages[-1][0] if stages else 0
    refit = max((s[0] for s in stages if s[1] == OTK and s[2] == 'passed'), default=0)
    failed = max((s[0] for s in stages if s[2] in _FAILED_BY and s[0] != last_id), default=0)
    found = {}
    for r in conn.execute("""SELECT c.stage_id, c.cause_id, c.dept, c.text, COALESCE(c.other_text, ''), c.result, c.to_dept,
                                    TRIM(COALESCE(w.surname, '') || ' ' || COALESCE(substr(w.name, 1, 1) || '.', ''))
                             FROM defect_stage_cause c LEFT JOIN worker w ON w.UniqueID = c.worker_id
                             WHERE c.defect_id=? ORDER BY c.UniqueID""", (defect_id,)):
        if r[0] < refit:
            continue
        key = (r[1] or r[3], r[4])
        found.pop(key, None)
        found[key] = r
    out = []
    for sid, _cid, dept, text, other, result, to, by in found.values():
        old = sid < failed
        if result == 'fixed':
            state = 'fixed'
        elif not to or to == dept:
            state = 'unfixed'
        else:
            visits = [s[2] for s in stages if s[0] > sid and s[1] == to and not (old and s[0] >= failed)]
            # ОТО делает то, что попросили, за один заход; у отдела решает последний его этап
            state = _VISIT_STATE.get(visits[0 if to == OTO else -1], 'checked') if visits else \
                ('unfixed' if old else 'pending')
        if old and state in ('fixed', 'done', 'oto_done'):
            state = 'failed'
        out.append({'text': text, 'other_text': other, 'dept': dept, 'by': by, 'to_dept': to, 'state': state,
                    'stage_id': sid})
    return out


def pending_handover(conn, defect_id):
    """Причина, которую отдел-адресат ещё не видел → (отдел, [причины за ним]) или (None, []). На этапе
    УЗК не действует: там исправляют данные дефекта или решают о закрытии."""
    cur = _code_and_current(conn, defect_id)[1]
    if cur == OTK or not config_flag(conn, 'require_cause_checklist', True):
        return None, []
    waiting = [c for c in cause_trail(conn, defect_id) if c['state'] == 'pending' and c['to_dept'] != cur]
    if not waiting:
        return None, []
    to = waiting[0]['to_dept']
    return to, [cause_label(c) for c in waiting if c['to_dept'] == to]


def pending_message(to, labels):
    from app.constants import dept_label
    return (f'Закрыть пока нельзя: осталась причина за отделом «{dept_label(to)}» — {"; ".join(labels)}. '
            'Передайте дефект ему')


def next_dept(conn, defect_id):
    """Кому уйдёт дефект «дальше»: отдел, за которым осталась причина, иначе следующий по маршруту
    (None — маршрут кончился)."""
    waiting = pending_handover(conn, defect_id)[0]
    if waiting:
        return waiting
    code, cur = _code_and_current(conn, defect_id)
    chain = route_for(conn, code)
    idx = chain.index(cur) if cur in chain else _outside_route_index(conn, defect_id)
    return chain[idx + 1] if 0 <= idx + 1 < len(chain) else None


def cause_choices(item):
    """Что можно ответить про найденную причину — по тому, кто её устраняет: here — исправили,
    try — исправили / передали, pass — передали."""
    return {'here': ('fixed',), 'try': ('fixed', 'handover'), 'pass': ('handover',)}[item['fix']]


def parse_causes(raw, items):
    """Ответы чек-листа [{id, result, text}] → ([{id, grp, text, other_text, result, to_dept}], ошибка).
    Только пункты этого кода и отдела (items — {id: пункт} в порядке чек-листа); ответ — из
    cause_choices (один вариант можно не присылать); «Другое» — с текстом."""
    if raw in (None, ''):
        raw = []
    if not isinstance(raw, list):
        return None, 'Неверный формат ответов чек-листа'
    out, seen = [], set()
    for a in raw:
        try:
            cid = int(a.get('id'))
        except (AttributeError, TypeError, ValueError):
            return None, 'Неверный формат ответов чек-листа'
        item = items.get(cid)
        if not item:
            return None, 'Причины нет в чек-листе этого кода и отдела — обновите страницу'
        if cid in seen:
            continue
        choices = cause_choices(item)
        result = a.get('result') or (choices[0] if len(choices) == 1 else None)
        if result not in choices:
            return None, f'Отметьте, что с причиной «{item["text"]}»: устранили или нет'
        other = ' '.join(str(a.get('text') or '').split())[:OTHER_TEXT_MAX]
        if item['other'] and not other:
            return None, '«Другое» — коротко напишите, что нашли'
        seen.add(cid)
        out.append({'id': cid, 'grp': item['grp'], 'text': item['text'], 'result': result,
                    'other_text': other if item['other'] else None,
                    'to_dept': item['to_dept'] if result == 'handover' else None})
    order = {cid: n for n, cid in enumerate(items)}          # порядок чек-листа, а не порядок нажатий
    out.sort(key=lambda c: order[c['id']])
    return out, None


def checklist_outcome(causes, dept=None, waiting=None):
    """Итог этапа по ответам (решает сайт) → (итог, кому): передали в ОТО → to_oto; передали отделу →
    handover (первому по списку причин); осталась причина за другим отделом (waiting, см.
    pending_handover) → handover ему; «не исправили» без адресата → pass (дальше по маршруту); всё
    найденное исправили → close; ничего не нашли → pass."""
    handed = [c for c in causes if c['result'] == 'handover']
    if any(c['to_dept'] == OTO for c in handed):
        return 'to_oto', OTO
    targets = [c['to_dept'] for c in handed if c['to_dept'] and c['to_dept'] != dept]
    if targets:
        return 'handover', targets[0]
    if waiting:
        return 'handover', waiting
    if handed or not causes:
        return 'pass', None
    return 'close', None


def cause_label(c):
    return f'{c["text"]}: {c["other_text"]}' if c.get('other_text') else c['text']


def _cause_list(causes, result=None, to=None):
    return '; '.join(cause_label(c) for c in causes
                     if (result is None or c['result'] == result) and (to is None or c['to_dept'] == to))


def _join(*parts):
    return '. '.join(p for p in parts if p)


def _with_comment(auto, comment):
    """Запись этапа: первой строкой — итог, который составил сайт, со второй — слова сотрудника.
    Карточка показывает их раздельно (defect_handover.own_words)."""
    return '\n'.join(p for p in (auto, comment) if p)


def apply_checklist(conn, defect_id, uid, dept, causes, comment, vin):
    """Записать ответы чек-листа на открытый этап и выполнить итог. → (итог, отдел, куда ушёл дефект)."""
    from app.constants import dept_label
    waiting, waiting_causes = pending_handover(conn, defect_id)
    outcome, target = checklist_outcome(causes, dept, waiting)
    sid = open_stage_id(conn, defect_id)
    now = _now()
    for c in causes:
        conn.execute("""INSERT INTO defect_stage_cause (defect_id, stage_id, cause_id, dept, grp, text, other_text,
                                                        result, to_dept, worker_id, created_at)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                     (defect_id, sid, c['id'], dept, c['grp'], c['text'], c['other_text'], c['result'],
                      c['to_dept'], uid, now))
    found = _cause_list(causes)
    if sid and found:                              # «Причина» этапа — найденное, для старых отчётов и Excel
        conn.execute('UPDATE defect_stage SET cause=? WHERE UniqueID=?', (found, sid))
    fixed = _cause_list(causes, 'fixed')
    fixed_txt = fixed and 'Исправили: ' + fixed
    if outcome == 'close':
        act_close(conn, defect_id, dept, uid, found, _with_comment(fixed_txt, comment), vin)
        return outcome, OTK
    if outcome == 'to_oto':
        act_delegate_oto(conn, defect_id, dept, uid,
                         _with_comment(_join('Нужен ОТО: ' + _cause_list(causes, 'handover', OTO), fixed_txt), comment))
        return outcome, OTO
    if outcome == 'handover':
        why = '; '.join(p for p in (_cause_list(causes, 'handover', target),
                                    '; '.join(waiting_causes) if waiting == target else '') if p)
        act_handover(conn, defect_id, uid, target, _with_comment(
            _join(f'Передали «{dept_label(target)}»: {why}', fixed_txt, not causes and 'У себя причин не нашли'), comment))
        return outcome, target
    opened = _cause_list(causes, 'handover')
    note = _join('Причин не нашли' if not causes else 'Не исправили: ' + opened, fixed_txt)
    return outcome, act_pass(conn, defect_id, uid, _with_comment(note, comment))


def checklist_message(outcome, to):
    from app.constants import dept_label
    return {'close': 'Закрыто отделом — отправлено на согласование в УЗК',
            'to_oto': 'Передано в ОТО (оборудование)',
            'handover': f'Передано отделу «{dept_label(to)}» — причина за ним',
            'pass': (f'Передано отделу «{dept_label(to)}»' if to else
                     'Маршрут кончился — дефект в списке «не выявленные» (на недельный разбор)')}[outcome]


# ── действия на этапе: одна точка для сайта и бота ───────────────────────────
DENIED = 'Нет прав: дефект сейчас не на вашем этапе'
OTO_ONLY_DOES = 'Дефект в ОТО: напишите, что сделали, — он вернётся отделу, который передал, и тот его закроет'


def perform_action(conn, defect_id, uid, dept, is_admin, priv, action, data, nameplate=None, commit=True):
    """Действие сотрудника с дефектом → (HTTP-код, сообщение): claim | release | checklist | close |
    otk_approve | otk_reject | pass | bounce | delegate_oto | oto | reopen. checklist — ответы чек-листа
    причин {causes: [{id, result, text}], comment, vin}: итог (закрыть / передать отделу причины / в ОТО /
    дальше) решает сайт; пока чек-лист нужен (checklist_required), close / pass / delegate_oto
    напрямую не принимаются. Осталась причина за другим отделом (pending_handover) — close не
    принимается, pass уходит этому отделу. ОТО (at_oto) — только oto. Одни и те же проверки для сайта
    (POST /api/defects/<id>/act) и Telegram-бота, чтобы правила не разошлись. Успех — код 200 и
    commit; не прошла проверка — 4xx, база не тронута. Исключение — пробрасывается (откат — у
    вызывающего). priv — админ или WeldTeam: действуют на любом этапе (аварийный клапан).
    Без «Взять в работу» действует только админ (is_admin); WeldTeam, как и все, сначала берёт
    дефект в работу (решение Алибека 2026-12-10).
    Фото — при сохранении этапа (2026-12-15): «Передать дальше» / «В ОТО» — шильдик (plate_needed),
    «Закрыть» — фото точки на этапе (stage_has_photo). Админ — без фото.
    nameplate — имя уже сохранённого файла фото шильдика (pass / delegate_oto; claim — от старых
    страниц, ещё открытых у людей). Отдельным параметром, а не в data: data приходит от клиента,
    и имя чужого файла не должно засчитаться за снимок.
    commit=False — внутри транзакции вызывающего (группа карточек кейса, group_act: всё или ничего)."""
    data = data or {}
    from app.constants import dept_label
    d = conn.execute('SELECT status, current_stage_dept, assigned_worker_id, problem_code FROM defects WHERE UniqueID=?',
                     (defect_id,)).fetchone()
    if not d:
        return 404, 'Дефект не найден'
    status, cur_dept, assignee, code = d[0], d[1], d[2], d[3]
    acting = cur_dept or dept
    # ── взять в работу / отпустить ───────────────────────────────────────
    if action == 'claim':
        if not can_act_stage(cur_dept, dept, priv):
            return 403, DENIED
        if assignee is not None:
            return 400, _taken_message(conn, defect_id)
        taken = conn.execute('UPDATE defects SET assigned_worker_id=? WHERE UniqueID=? AND assigned_worker_id IS NULL',
                             (uid, defect_id)).rowcount
        if not taken:                                   # успели взять между чтением и записью
            return 400, _taken_message(conn, defect_id)
        conn.execute("""INSERT INTO defect_claim (defect_id, stage_id, dept, worker_id, claimed_at, nameplate_path)
                        VALUES (?,?,?,?,?,?)""", (defect_id, open_stage_id(conn, defect_id), acting, uid, _now(), nameplate))
        if commit:
            conn.commit()
        return 200, 'Взято в работу'
    if action == 'release':
        if not (is_admin or assignee == uid):
            return 403, 'Отпустить может только тот, кто взял (или админ)'
        conn.execute('UPDATE defects SET assigned_worker_id=NULL WHERE UniqueID=?', (defect_id,))
        _end_claims(conn, defect_id)
        if commit:
            conn.commit()
        return 200, 'Отпущено'

    # ── СТРОГО: действовать может только тот, кто ВЗЯЛ дефект в работу; без взятия — только админ ──
    if action != 'reopen':
        if not can_act_stage(cur_dept, dept, priv):
            return 403, DENIED
        if not is_admin and assignee != uid:
            if assignee is None:
                return 400, 'Сначала возьмите дефект в работу («Взять в работу»)'
            return 403, 'Дефект в работе у другого сотрудника'
    cdept = checklist_dept(cur_dept, dept)
    if status == 'at_oto' and action in ('close', 'pass', 'delegate_oto', 'checklist'):
        return 400, OTO_ONLY_DOES
    if action in ('close', 'pass', 'delegate_oto') and checklist_required(conn, defect_id, code, cdept, status):
        return 400, CHECKLIST_REQUIRED
    waiting, waiting_causes = pending_handover(conn, defect_id) if action in ('close', 'pass', 'checklist') else (None, [])
    if action == 'close' and waiting:
        return 400, pending_message(waiting, waiting_causes)
    plate_claim = plate_stage = None           # взятие и этап, к которым ляжет снимок шильдика
    outcome = None
    if action == 'checklist':
        if (status or 'registered') not in CHECKLIST_STATUSES:
            return 400, 'Дефект сейчас не на отработке отдела'
        items = {i['id']: i for i in cause_checklist(conn, code, cdept)}
        if not items:
            return 400, f'Для кода {code or "—"} у отдела «{dept_label(cdept)}» нет чек-листа причин'
        causes, err = parse_causes(data.get('causes'), items)
        if err:
            return 400, err
        outcome, _to = checklist_outcome(causes, cdept, waiting)
        vin = (data.get('vin') or '').strip()
        if outcome == 'close':
            if vin_required(conn, defect_id) and not vin:
                return 400, 'Станция MB/UB — укажите VIN (на каком авто проверили и решили закрыть)'
            if not is_admin and close_photo_required(conn, dept) and not stage_has_photo(conn, defect_id):
                return 400, CLOSE_PHOTO_MISSING
    plate_act = action in PLATE_ACTIONS or outcome in ('to_oto', 'handover', 'pass')   # не устранили — передают
    if plate_act and cur_dept != OTK:
        if not nameplate and plate_needed(conn, defect_id, dept, is_admin):
            return 400, NAMEPLATE_MISSING
        if nameplate:
            plate_claim, plate_stage = _active_claim(conn, defect_id), open_stage_id(conn, defect_id)

    if action == 'checklist':
        comment = ' '.join(str(data.get('comment') or '').split())[:COMMENT_MAX]
        outcome, to = apply_checklist(conn, defect_id, uid, cdept, causes, comment, vin)
        msg = checklist_message(outcome, to)
    elif action == 'close':
        cm = (data.get('countermeasure') or '').strip()
        if not cm:
            return 400, 'Укажите контрмеру'
        vin = (data.get('vin') or '').strip()
        if vin_required(conn, defect_id) and not vin:
            return 400, 'Станция MB/UB — укажите VIN (на каком авто проверили и решили закрыть)'
        if not is_admin and close_photo_required(conn, dept) and not stage_has_photo(conn, defect_id):
            return 400, CLOSE_PHOTO_MISSING
        act_close(conn, defect_id, acting, uid, (data.get('cause') or '').strip(), cm, vin)
        msg = 'Закрыто отделом — отправлено на согласование в УЗК'
    elif action == 'otk_approve':
        if status != 'pending_otk':
            return 400, 'Дефект не на согласовании УЗК'
        act_otk_approve(conn, defect_id, uid, (data.get('note') or '').strip() or None)
        msg = 'УЗК согласовал закрытие — дефект закрыт'
    elif action == 'otk_reject':
        if status != 'pending_otk':
            return 400, 'Дефект не на согласовании УЗК'
        reason = (data.get('reason') or '').strip()
        if not reason:
            return 400, 'Добавьте комментарий — почему отказали в закрытии'
        if config_flag(conn, 'require_reject_photo', True):
            sid = open_stage_id(conn, defect_id, OTK)      # открытый этап согласования УЗК
            has_photo = sid and conn.execute('SELECT 1 FROM defect_photo WHERE defect_id=? AND stage_id=? LIMIT 1',
                                             (defect_id, sid)).fetchone()
            if not has_photo:
                return 400, 'Приложите фото — подтвердите, что точка не закрыта'
        back = act_otk_reject(conn, defect_id, uid, reason)
        msg = f'Отказано в закрытии — возврат отделу «{dept_label(back)}»'
    elif action == 'pass':
        note = (data.get('note') or '').strip()
        if not note and not waiting:                    # причина уже записана — комментарий по желанию
            return 400, 'Добавьте комментарий — что проверили и почему передаёте дальше'
        if waiting:
            nxt = act_handover(conn, defect_id, uid, waiting, _with_comment(
                f'Передали «{dept_label(waiting)}»: ' + '; '.join(waiting_causes), note))
        else:
            nxt = act_pass(conn, defect_id, uid, note)
        msg = (f'Передано отделу «{dept_label(nxt)}»' if nxt
               else 'Причина не выявлена — дефект в списке «не выявленные» (на недельный разбор)')
    elif action == 'bounce':
        to = (data.get('to_dept') or '').strip()
        if not to:
            return 400, 'Выберите отдел для возврата'
        reason = (data.get('reason') or '').strip()
        if not reason:
            return 400, 'Добавьте комментарий — причину возврата'
        act_bounce(conn, defect_id, uid, to, reason)
        msg = f'Возвращено отделу «{dept_label(to)}» на доработку'
    elif action == 'delegate_oto':
        reason = (data.get('reason') or '').strip()
        if not reason:
            return 400, 'Добавьте комментарий для ОТО — что проверить/отрегулировать'
        act_delegate_oto(conn, defect_id, acting, uid, reason)
        msg = 'Заявка передана в ОТО (оборудование)'
    elif action == 'oto':
        if status != 'at_oto':
            return 400, 'Дефект не передан в ОТО'
        cm = (data.get('countermeasure') or '').strip()
        if not cm:
            return 400, 'Укажите контрмеру ОТО'
        back = act_oto_countermeasure(conn, defect_id, uid, cm)
        msg = f'Контрмера ОТО принята — возврат отделу «{dept_label(back)}»'
    elif action == 'reopen':
        if not priv:
            return 403, 'Переоткрывать дефекты может только WeldTeam'
        if status != 'closed':
            return 400, 'Переоткрыть можно только закрытый дефект'
        reason = (data.get('reason') or '').strip()
        if not reason:
            return 400, 'Добавьте комментарий — причину переоткрытия'
        back = reopen(conn, defect_id, uid, reason)
        msg = f'Дефект переоткрыт → отдел «{dept_label(back)}»'
    else:
        return 400, 'Неизвестное действие'
    if nameplate and plate_stage:
        if plate_claim and not plate_claim[1]:  # снимок — к взятию того, кто передаёт
            conn.execute('UPDATE defect_claim SET nameplate_path=? WHERE UniqueID=?', (nameplate, plate_claim[0]))
        else:                                   # админ без взятия / снимок уже был — своя запись, файл не теряется
            conn.execute("""INSERT INTO defect_claim (defect_id, stage_id, dept, worker_id, claimed_at, nameplate_path)
                            VALUES (?,?,?,?,?,?)""", (defect_id, plate_stage, acting, uid, _now(), nameplate))
    # передача/закрытие/возврат → этап сменился, снимаем «в работе» (следующий возьмёт заново).
    # Снимок (станция и пр.) здесь НЕ переснимаем: он фиксируется при регистрации и при
    # исправлении ОТК — иначе станция на дефекте «плыла» вслед за справочниками.
    conn.execute('UPDATE defects SET assigned_worker_id=NULL WHERE UniqueID=?', (defect_id,))
    _end_claims(conn, defect_id)
    if commit:
        conn.commit()
    return 200, msg


# ── Кейсы по гану (решения Алибека 2026-12-18) ───────────────────────────────
# Кейс — открытые карточки одного гана. У каждого отдела своя часть кейса — карточки на его этапе;
# передали дальше — карточки сами переходят в часть следующего отдела и сливаются с тем, что там
# уже было. Кейс отдельно не хранится (группировка по defects.gun_id): новые дефекты гана сразу в
# кейсе, последний закрытый — кейса нет. На согласовании УЗК карточки в кейсе, но не в части: УЗК
# согласует каждую отдельно, как раньше. Отдел отмечает в своей части карточки с одной причиной и
# отрабатывает их одним действием: один чек-лист, одно фото точки, один шильдик (у каждой карточки
# своя копия файла); остальные карточки остаются в кейсе.
CASE_PART_STATUSES = ('registered', 'in_work', 'in_review', 'at_oto')
GROUP_ACTIONS = ('checklist', 'close', 'pass', 'delegate_oto', 'oto', 'bounce')
GROUP_MAX = 200
GROUP_PLATE_OUTCOMES = ('to_oto', 'handover', 'pass', 'delegate_oto')   # «не устранили — передают»: шильдик
GROUP_NONE_APPLY = 'Ни одна отмеченная причина не относится к кодам выбранных карточек'
GROUP_ALL_PENDING = 'Закрыть пока нельзя: у этих карточек осталась причина за другим отделом — передайте их дальше'


def _group_ids(ids):
    """Номера карточек группы: целые, без повторов, в порядке выбора; ошибка — None."""
    out = []
    for x in ids if isinstance(ids, list) else []:
        try:
            i = int(x)
        except (TypeError, ValueError):
            return None
        if i not in out:
            out.append(i)
    return out


def group_cards(conn, ids, dept, priv):
    """Карточки группы → (cards, отдел части, ошибка). Группа — карточки ОДНОЙ части кейса: один ган,
    один отдел этапа, на отработке (не на согласовании УЗК). Часть УЗК группой не отрабатывается."""
    ids = _group_ids(ids)
    if not ids:
        return None, None, 'Отметьте карточки кейса'
    if len(ids) > GROUP_MAX:
        return None, None, f'Не больше {GROUP_MAX} карточек за раз'
    rows = conn.execute("""SELECT UniqueID, gun_id, COALESCE(status, 'registered'), current_stage_dept, problem_code,
                                  assigned_worker_id
                           FROM defects WHERE UniqueID IN (SELECT value FROM json_each(?))""",
                        (json.dumps(ids),)).fetchall()
    by_id = {r[0]: {'id': r[0], 'gun_id': r[1], 'status': r[2], 'dept': r[3],
                    'code': (r[4] or '').strip().upper(), 'assignee': r[5]} for r in rows}
    missing = [i for i in ids if i not in by_id]
    if missing:
        return None, None, f'Карточка #{missing[0]} не найдена — обновите страницу'
    cards = [by_id[i] for i in ids]
    if any(c['gun_id'] is None for c in cards) or len({c['gun_id'] for c in cards}) > 1:
        return None, None, 'В группе — карточки одного гана'
    out = [c for c in cards if c['status'] not in CASE_PART_STATUSES]
    if out:
        return None, None, f'Карточка #{out[0]["id"]} уже не на отработке отдела — обновите страницу'
    depts = {c['dept'] for c in cards}
    if len(depts) > 1 or None in depts:
        return None, None, 'В группе — карточки одной части кейса (одного отдела)'
    part = cards[0]['dept']
    if part == OTK:
        return None, None, 'У УЗК карточки отрабатываются по одной, как раньше'
    if not can_act_stage(part, dept, priv):
        return None, None, DENIED
    if len({c['status'] == 'at_oto' for c in cards}) > 1:
        return None, None, 'Карточки «в ОТО» и на этапе отдела отработайте разными группами'
    return cards, part, None


def group_checklist(conn, cards, part):
    """Чек-лист группы → (режим, пункты). Режим: 'checklist' — у всех карточек итог только через
    чек-лист; 'plain' — у всех без чек-листа (вернулись от ОТО / правило выключено); 'oto' — карточки в
    ОТО: чек-листа нет, одна контрмера на всех и возврат отправителям; 'mixed' — вперемешку
    (такую группу не принимаем). Пункты — объединение по кодам карточек, порядок справочника; у пункта
    codes — коды группы с галочкой, ids — карточки, к которым он относится."""
    status = cards[0]['status']
    if status == 'at_oto':
        return 'oto', []
    cdept = checklist_dept(part, part)
    req = {checklist_required(conn, c['id'], c['code'], cdept, status) for c in cards}
    mode = 'mixed' if len(req) > 1 else ('checklist' if req.pop() else 'plain')
    union = {}
    for c in cards:
        for it in cause_checklist(conn, c['code'], cdept):
            u = union.setdefault(it['id'], dict(it, codes=[], ids=[]))
            if c['code'] not in u['codes']:
                u['codes'].append(c['code'])
            u['ids'].append(c['id'])
    order = {r[0]: n for n, r in enumerate(conn.execute(
        'SELECT UniqueID FROM defect_cause WHERE dept=? ORDER BY position, UniqueID', (cdept,)))}
    items = sorted(union.values(), key=lambda it: order.get(it['id'], 0))
    for it in items:
        it['choices'] = list(cause_choices(it))
    return mode, items


def _cause_id(a):
    try:
        return int(a.get('id'))
    except (AttributeError, TypeError, ValueError):
        return None


def group_plan(conn, cards, part, action, data):
    """Что будет с каждой карточкой группы → (план, ошибка). План — [{id, code, outcome, to, causes, stay}]:
    чек-лист — итог по причинам, отмеченным у кода карточки (галочка у кода или «любой»). Остаётся в
    кейсе (outcome None): stay='code' — ни одна отмеченная причина не относится к коду карточки;
    stay='pending' — закрыть нельзя, осталась причина за отделом to. Ничего не отмечено — «причин не
    нашли» у всех (дальше: отделу с оставшейся причиной или по маршруту). Остальные действия — одно на всех."""
    if action not in GROUP_ACTIONS:
        return None, 'Неизвестное действие'
    card = lambda c, outcome, to=None, causes=None, stay=None: {  # noqa: E731
        'id': c['id'], 'code': c['code'], 'outcome': outcome, 'to': to, 'causes': causes, 'stay': stay}
    if action != 'checklist':
        plan = []
        for c in cards:
            waiting = pending_handover(conn, c['id'])[0]
            if action == 'close':
                plan.append(card(c, None, waiting, stay='pending') if waiting else card(c, 'close', OTK))
            elif action == 'pass':
                plan.append(card(c, 'handover', waiting) if waiting else card(c, 'pass', next_dept(conn, c['id'])))
            elif action == 'oto':
                plan.append(card(c, 'oto', conn.execute('SELECT delegated_from_dept FROM defects WHERE UniqueID=?',
                                                        (c['id'],)).fetchone()[0]))
            else:
                plan.append(card(c, action))
        return plan, None
    raw = data.get('causes')
    raw = [] if raw in (None, '') else raw
    if not isinstance(raw, list):
        return None, 'Неверный формат ответов чек-листа'
    cdept = checklist_dept(part, part)
    known = set()
    plan = []
    for c in cards:
        items = {i['id']: i for i in cause_checklist(conn, c['code'], cdept)}
        known |= set(items)
        mine = [a for a in raw if _cause_id(a) in items]
        if raw and not mine:
            plan.append(card(c, None, causes=[], stay='code'))
            continue
        causes, err = parse_causes(mine, items)
        if err:
            return None, err
        outcome, to = checklist_outcome(causes, cdept, pending_handover(conn, c['id'])[0])
        if outcome == 'pass':
            to = next_dept(conn, c['id'])
        elif outcome == 'close':
            to = OTK
        plan.append(card(c, outcome, to, causes))
    unknown = [a for a in raw if _cause_id(a) not in known]
    if unknown:
        return None, 'Причины нет в чек-листе этой группы — обновите страницу'
    return plan, None


def _plan_photos(conn, plan, part, dept, is_admin):
    """Какие фото нужны группе → (закрываемые без фото точки, передаваемые без шильдика): списки id."""
    closing = [p['id'] for p in plan if p['outcome'] == 'close']
    no_photo = [] if is_admin or not close_photo_required(conn, dept) else \
        [i for i in closing if not stage_has_photo(conn, i)]
    plating = [p['id'] for p in plan if p['outcome'] in GROUP_PLATE_OUTCOMES]
    no_plate = [] if part == OTK else [i for i in plating if plate_needed(conn, i, dept, is_admin)]
    return no_photo, no_plate


def group_preview(conn, ids, dept, is_admin, priv, action, data):
    """План группы для страницы (до отправки): что закроется, что уйдёт и куда, что останется в кейсе,
    какие фото понадобятся. → (код, ответ)."""
    cards, part, err = group_cards(conn, ids, dept, priv)
    if err:
        return (403 if err == DENIED else 400), {'message': err}
    plan, err = group_plan(conn, cards, part, action, data or {})
    if err:
        return 400, {'message': err}
    no_photo, no_plate = _plan_photos(conn, plan, part, dept, is_admin)
    vin = any(p['outcome'] == 'close' and vin_required(conn, p['id']) for p in plan)
    return 200, {'plan': [{k: p[k] for k in ('id', 'code', 'outcome', 'to', 'stay')} for p in plan],
                 'need_photo': bool(no_photo), 'need_plate': bool(no_plate), 'need_vin': vin}


def group_claim(conn, ids, uid, dept, is_admin, priv):
    """«Взять часть кейса»: взять в работу все свободные карточки группы одним нажатием. Взятые другим
    сотрудником пропускаем (их видно в части). → (код, сообщение, {taken, busy})."""
    cards, _part, err = group_cards(conn, ids, dept, priv)
    if err:
        return (403 if err == DENIED else 400), err, {}
    taken = busy = 0
    for c in cards:
        if c['assignee'] == uid:
            continue
        if c['assignee'] is not None:
            busy += 1
            continue
        code, msg = perform_action(conn, c['id'], uid, dept, is_admin, priv, 'claim', {}, commit=False)
        if code != 200:
            conn.rollback()
            return code, f'Карточка #{c["id"]}: {msg}', {}
        taken += 1
    conn.commit()
    msg = f'Взято в работу: {taken}' if taken else 'Свободных карточек нет — все уже в работе'
    if busy:
        msg += f' · {busy} в работе у других сотрудников'
    return 200, msg, {'taken': taken, 'busy': busy}


def group_act(conn, ids, uid, dept, is_admin, priv, action, data, spot_photo=None, plate=None):
    """Отработать отмеченные карточки части кейса одним действием → (код, сообщение, результаты).
    Правила — те же, что у одной карточки (perform_action по каждой): каждую должен взять в работу
    тот, кто действует (кроме админа). Чек-лист: каждой карточке — только причины её кода
    (group_plan), карточки без своих причин остаются в кейсе. Всё или ничего: не прошла одна
    карточка — откат всей группы, база не тронута.
    Фото — одно на группу: spot_photo(defect_id, stage_id) кладёт копию фото точки на этап каждой
    закрываемой карточки; plate(defect_id) → имя копии фото шильдика для каждой передаваемой.
    Файлы пишет вызывающий (сайт) и сам убирает их, если группа не сохранилась."""
    data = data or {}
    cards, part, err = group_cards(conn, ids, dept, priv)
    if err:
        return (403 if err == DENIED else 400), err, []
    mode, _items = group_checklist(conn, cards, part)
    if mode == 'mixed':
        return 400, ('Часть карточек вернулась от ОТО (у них только «Закрыть» / «Дальше»), часть — через '
                     'чек-лист: отработайте их разными группами'), []
    if mode == 'oto' and action != 'oto':
        return 400, OTO_ONLY_DOES, []
    if action == 'checklist' and mode != 'checklist':
        return 400, 'У этих карточек чек-лист не нужен — только «Закрыть» / «Дальше»', []
    if action in ('close', 'pass', 'delegate_oto') and mode == 'checklist':
        return 400, CHECKLIST_REQUIRED, []
    plan, err = group_plan(conn, cards, part, action, data)
    if err:
        return 400, err, []
    acting = [p for p in plan if p['outcome']]
    if not acting:
        return 400, (GROUP_ALL_PENDING if any(p['stay'] == 'pending' for p in plan) else GROUP_NONE_APPLY), []
    no_photo, no_plate = _plan_photos(conn, acting, part, dept, is_admin)
    if no_photo and spot_photo is None:
        return 400, CLOSE_PHOTO_MISSING, []
    if no_plate and plate is None:
        return 400, NAMEPLATE_MISSING, []
    gun_id = cards[0]['gun_id']
    try:
        gid = conn.execute("""INSERT INTO defect_group (gun_id, dept, action, worker_id, size, created_at)
                              VALUES (?,?,?,?,?,?)""",
                           (gun_id, part, action, uid, len(acting), _now())).lastrowid
        results = []
        for p in acting:
            did = p['id']
            sid = open_stage_id(conn, did)
            if p['outcome'] == 'close' and spot_photo is not None and sid:
                spot_photo(did, sid)
            np = plate(did) if (plate is not None and p['outcome'] in GROUP_PLATE_OUTCOMES and part != OTK) else None
            d = dict(data)
            if action == 'checklist':
                d['causes'] = [{'id': c['id'], 'result': c['result'], 'text': c['other_text'] or ''}
                               for c in p['causes']]
            code, msg = perform_action(conn, did, uid, dept, is_admin, priv, action, d, nameplate=np, commit=False)
            if code != 200:
                conn.rollback()
                return code, f'Карточка #{did}: {msg} — группа не сохранена', []
            if sid:
                conn.execute('UPDATE defect_stage SET group_id=? WHERE UniqueID=?', (gid, sid))
            results.append({'id': did, 'outcome': p['outcome'], 'message': msg})
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    msg = f'Отработано карточек: {len(results)}'
    for stay, why in (('code', 'причина не относится к их коду'), ('pending', 'осталась причина за другим отделом')):
        n = sum(1 for p in plan if p['stay'] == stay)
        if n:
            msg += f' · остались в кейсе: {n} ({why})'
    return 200, msg, results


# ── приоритет для сортировки списка (0 — выше всех) ──────────────────────────
def defect_priority(is_b_point, is_serial):
    if is_b_point:
        return 0        # точки группы B — немедленно, первыми
    if is_serial:
        return 1        # серийные — вторыми
    return 2
