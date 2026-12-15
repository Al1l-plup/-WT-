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
ACTION_OUTCOMES = ('closed', 'passed', 'returned', 'to_oto', 'oto_done', 'otk_approved', 'otk_rejected')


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
    _close_open_stage(conn, defect_id, 'passed', actor_id, note=note)
    chain = route_for(conn, code)
    idx = chain.index(curdept) if curdept in chain else -1
    nxt = idx + 1
    if 0 <= nxt < len(chain):
        conn.execute("UPDATE defects SET current_stage_dept=?, stage_index=?, stage_entered_at=? WHERE UniqueID=?",
                     (chain[nxt], nxt, _now(), defect_id))
        _open_stage(conn, defect_id, chain[nxt], None)
        return chain[nxt]
    conn.execute("UPDATE defects SET status='unresolved', current_stage_dept=NULL WHERE UniqueID=?", (defect_id,))
    return None


def act_bounce(conn, defect_id, actor_id, to_dept, reason):
    """Вернуть на доработку к ВЫБРАННОМУ отделу (возврат → в статистику)."""
    code, _ = _code_and_current(conn, defect_id)
    _close_open_stage(conn, defect_id, 'returned', actor_id, note=reason)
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
        pstatus = conn.execute('SELECT COALESCE(status,"") FROM defects WHERE UniqueID=?', (parent,)).fetchone()[0]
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


# ── действия на этапе: одна точка для сайта и бота ───────────────────────────
DENIED = 'Нет прав: дефект сейчас не на вашем этапе'


def perform_action(conn, defect_id, uid, dept, is_admin, priv, action, data, nameplate=None):
    """Действие сотрудника с дефектом → (HTTP-код, сообщение): claim | release | close | otk_approve |
    otk_reject | pass | bounce | delegate_oto | oto | reopen. Одни и те же проверки для сайта
    (POST /api/defects/<id>/act) и Telegram-бота, чтобы правила не разошлись. Успех — код 200 и
    commit; не прошла проверка — 4xx, база не тронута. Исключение — пробрасывается (откат — у
    вызывающего). priv — админ или WeldTeam: действуют на любом этапе (аварийный клапан).
    Без «Взять в работу» действует только админ (is_admin); WeldTeam, как и все, сначала берёт
    дефект в работу (решение Алибека 2026-12-10).
    Фото — при сохранении этапа (2026-12-15): «Передать дальше» / «В ОТО» — шильдик (plate_needed),
    «Закрыть» — фото точки на этапе (stage_has_photo). Админ — без фото.
    nameplate — имя уже сохранённого файла фото шильдика (pass / delegate_oto; claim — от старых
    страниц, ещё открытых у людей). Отдельным параметром, а не в data: data приходит от клиента,
    и имя чужого файла не должно засчитаться за снимок."""
    data = data or {}
    from app.constants import dept_label
    d = conn.execute('SELECT status, current_stage_dept, assigned_worker_id FROM defects WHERE UniqueID=?',
                     (defect_id,)).fetchone()
    if not d:
        return 404, 'Дефект не найден'
    status, cur_dept, assignee = d[0], d[1], d[2]
    acting = cur_dept or dept
    # ── взять в работу / отпустить ───────────────────────────────────────
    if action == 'claim':
        if not can_act_stage(cur_dept, dept, priv):
            return 403, DENIED
        if assignee is not None:
            return 400, _taken_message(conn, defect_id)
        taken =conn.execute('UPDATE defects SET assigned_worker_id=? WHERE UniqueID=? AND assigned_worker_id IS NULL',
                             (uid, defect_id)).rowcount
        if not taken:                                   # успели взять между чтением и записью
            return 400, _taken_message(conn, defect_id)
        conn.execute("""INSERT INTO defect_claim (defect_id, stage_id, dept, worker_id, claimed_at, nameplate_path)
                        VALUES (?,?,?,?,?,?)""", (defect_id, open_stage_id(conn, defect_id), acting, uid, _now(), nameplate))
        conn.commit()
        return 200, 'Взято в работу'
    if action == 'release':
        if not (is_admin or assignee == uid):
            return 403, 'Отпустить может только тот, кто взял (или админ)'
        conn.execute('UPDATE defects SET assigned_worker_id=NULL WHERE UniqueID=?', (defect_id,))
        _end_claims(conn, defect_id)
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
    plate_claim = plate_stage = None           # взятие и этап, к которым ляжет снимок шильдика
    if action in PLATE_ACTIONS and cur_dept != OTK:
        if not nameplate and plate_needed(conn, defect_id, dept, is_admin):
            return 400, NAMEPLATE_MISSING
        if nameplate:
            plate_claim, plate_stage = _active_claim(conn, defect_id), open_stage_id(conn, defect_id)

    if action == 'close':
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
            return 400, 'Добавьте комментарий — почему закрытие не согласовано'
        if config_flag(conn, 'require_reject_photo', True):
            sid = open_stage_id(conn, defect_id, OTK)      # открытый этап согласования УЗК
            has_photo = sid and conn.execute('SELECT 1 FROM defect_photo WHERE defect_id=? AND stage_id=? LIMIT 1',
                                             (defect_id, sid)).fetchone()
            if not has_photo:
                return 400, 'Приложите фото — подтвердите, что точка не закрыта'
        back = act_otk_reject(conn, defect_id, uid, reason)
        msg = f'Закрытие не согласовано — возврат отделу «{dept_label(back)}»'
    elif action == 'pass':
        note = (data.get('note') or '').strip()
        if not note:
            return 400, 'Добавьте комментарий — что проверили и почему передаёте дальше'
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
    conn.commit()
    return 200, msg


# ── приоритет для сортировки списка (0 — выше всех) ──────────────────────────
def defect_priority(is_b_point, is_serial):
    if is_b_point:
        return 0        # точки группы B — немедленно, первыми
    if is_serial:
        return 1        # серийные — вторыми
    return 2
