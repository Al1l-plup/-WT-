"""УЗК: кто не вышел, раздача партов, настройки и итог смены (таблицы uzk_absent, uzk_part).

Настройки лежат в defect_config:
* uzk_absent_by    — кто отмечает «Не вышел» и раздаёт парты: any — любой УЗК, senior — только старшие;
* uzk_seniors      — старшие, номера сотрудников через запятую;
* uzk_split        — auto: сайт сам делит парты поровну; manual: каждый парт отдают человеку вручную.
Парты видит только УЗК, настройки меняет только старший УЗК. Старшего назначает администратор галочкой на
«Пользователях»; сам старший меняет список в «Настройке».
"""
import json
from datetime import date, datetime

from app import uzk_parts
from app.permissions import sees_uzk_parts
from app.weeks import week_key

ABSENT_BY, SPLIT = ('any', 'senior'), ('auto', 'manual')


def ready(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='uzk_absent'").fetchone() is not None


def rules(db):
    raw = dict(db.execute("SELECT key, value FROM defect_config WHERE key LIKE 'uzk_%'").fetchall())
    return {'by': 'senior' if raw.get('uzk_absent_by') == 'senior' else 'any',
            'split': 'manual' if raw.get('uzk_split') == 'manual' else 'auto',
            'seniors': [int(x) for x in str(raw.get('uzk_seniors') or '').split(',') if x.strip().isdigit()]}


def save_rules(db, data):
    """Сохранить настройки. → текст ошибки либо None."""
    seniors = data.get('seniors')
    if data.get('by') not in ABSENT_BY or data.get('split') not in SPLIT \
            or not isinstance(seniors, list) or any(type(x) is not int for x in seniors):
        return 'Проверьте настройки'
    uzk = {r[0] for r in db.execute("SELECT UniqueID FROM worker WHERE department = 'ОТК' AND is_active = 1")}
    if not uzk.intersection(seniors):                        # иначе настройки не откроет никто
        return 'Выберите хотя бы одного старшего'
    for key, value in (('uzk_absent_by', data['by']), ('uzk_split', data['split']),
                       ('uzk_seniors', ','.join(str(x) for x in sorted(set(seniors))))):
        db.execute('INSERT INTO defect_config (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
                   (key, str(value)))
    return None


def set_senior(db, uid, on):
    """Галочка «Старший УЗК» на «Пользователях»."""
    ids = set(rules(db)['seniors']) - {uid} | ({uid} if on else set())
    db.execute("INSERT INTO defect_config (key, value) VALUES ('uzk_seniors', ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
               (','.join(str(x) for x in sorted(ids)),))


def is_senior(db, uid, dept):
    """Старший УЗК: меняет настройки партов."""
    return sees_uzk_parts(dept) and uid in rules(db)['seniors']


def can_manage(db, uid, dept):
    """Отмечать «Не вышел» и раздавать парты другим."""
    return is_senior(db, uid, dept) or (sees_uzk_parts(dept) and rules(db)['by'] == 'any')


def people(db, today):
    """Специалисты УЗК и те, у кого сегодня есть парты: [{id, name, absent, parts: [{brand_id, part, done}]}]"""
    day, parts = today.isoformat(), {}
    for r in db.execute('SELECT worker_id, brand_id, part, done_at FROM uzk_part WHERE day=? ORDER BY brand_id, part', (day,)):
        parts.setdefault(r['worker_id'], []).append({'brand_id': r['brand_id'], 'part': r['part'], 'done': bool(r['done_at'])})
    away = {r[0] for r in db.execute('SELECT worker_id FROM uzk_absent WHERE day=?', (day,))}
    rows = db.execute("SELECT UniqueID, surname, name, department, is_active FROM worker ORDER BY surname, name").fetchall()
    return [{'id': r['UniqueID'], 'name': ' '.join(x for x in (r['surname'], (r['name'] or '')[:1] + '.' if r['name'] else '') if x),
             'absent': r['UniqueID'] in away, 'parts': parts.get(r['UniqueID'], [])}
            for r in rows if (r['department'] == 'ОТК' and r['is_active']) or r['UniqueID'] in parts]


def board(db, uid, dept, today=None):
    if not ready(db):
        return {}
    today = today or date.today()
    return {'people': people(db, today), 'rules': rules(db), 'manage': can_manage(db, uid, dept),
            'setup': is_senior(db, uid, dept)}


def _names(team, ids):
    return {p['id']: p['name'] for p in team if p['id'] in ids}


def _put(db, today, brand_id, part, worker_id):
    """Парт отдали человеку (given = 1): снимут «Не вышел» — вернётся прежнему, если его ещё не проверили."""
    db.execute("""INSERT INTO uzk_part (day, brand_id, part, week, worker_id, taken_at, given) VALUES (?,?,?,?,?,?,1)
                  ON CONFLICT (day, brand_id, part) DO UPDATE SET worker_id = excluded.worker_id, taken_at = excluded.taken_at, given = 1""",
               (today.isoformat(), brand_id, part, week_key(today), worker_id, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))


def _brand(db, brand_id):
    return next((b for b in uzk_parts.brands(db) if b['id'] == brand_id), None)


def absent(db, uid, worker_id, on, today=None):
    """Отметить «Не вышел» или вернуть человека. → (ошибка | None, что получилось)."""
    today = today or date.today()
    team = people(db, today)
    who = next((p for p in team if p['id'] == worker_id), None)
    if who is None:
        return 'Такого специалиста УЗК нет', ''
    day = today.isoformat()
    if not on:
        back = uzk_parts.came_back(db, worker_id, today)
        return None, f"{who['name']}: сегодня работает" + (f". Парты вернулись: {', '.join(map(str, back))}" if back else '')
    if who['absent']:
        return None, f"{who['name']}: не вышел(а)"
    todo = [p for p in who['parts'] if not p['done']]
    # чужой парт, отданный ему сегодня, ждёт своего хозяина, а не его
    others = {tuple(x) for r in db.execute('SELECT parts FROM uzk_absent WHERE day=?', (day,)) for x in json.loads(r[0])}
    own = [[p['brand_id'], p['part']] for p in todo if (p['brand_id'], p['part']) not in others]
    db.execute('INSERT INTO uzk_absent (day, worker_id, marked_by, marked_at, parts) VALUES (?,?,?,?,?)',
               (day, worker_id, uid, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), json.dumps(own)))
    if not todo:
        return None, f"{who['name']}: не вышел(а)"
    load = {p['id']: list(p['parts']) for p in team if not p['absent'] and p['id'] != worker_id and p['parts']}
    auto, said = rules(db)['split'] == 'auto', []
    for p in todo:
        same = [i for i, own in load.items() if any(x['brand_id'] == p['brand_id'] for x in own)] or list(load)
        if auto and same:                                    # поровну: тому, у кого сегодня меньше партов
            to = min(same, key=lambda i: len(load[i]))
            load[to].append(p)
            _put(db, today, p['brand_id'], p['part'], to)
            said.append(f"парт {p['part']} у {_names(team, [to])[to]}")
        else:
            db.execute('DELETE FROM uzk_part WHERE day=? AND brand_id=? AND part=?', (day, p['brand_id'], p['part']))
            said.append(f"парт {p['part']} свободен")
    return None, f"{who['name']}: не вышел(а). Теперь " + '; '.join(said)


def give(db, brand_id, part, worker_id, today=None):
    """Отдать свободный парт человеку (ручная раздача)."""
    today = today or date.today()
    brand = _brand(db, brand_id)
    who = next((p for p in people(db, today) if p['id'] == worker_id), None)
    if not brand or not 1 <= part <= brand['count'] or who is None:
        return 'Укажите парт и специалиста', ''
    if who['absent']:
        return f"{who['name']} сегодня не вышел(а)", ''
    if db.execute('SELECT 1 FROM uzk_part WHERE day=? AND brand_id=? AND part=?', (today.isoformat(), brand_id, part)).fetchone():
        return f'Парт {part} уже взяли', ''
    _put(db, today, brand_id, part, worker_id)
    return None, f"{brand['brand']}, парт {part}: {who['name']}"


def share(db, brand_id, ids, today=None):
    """Раздать свободные парты бренда, не проверенные на этой неделе, выбранным людям поровну."""
    today = today or date.today()
    brand = _brand(db, brand_id)
    team = [p for p in people(db, today) if p['id'] in ids and not p['absent']]
    if not brand or not team:
        return 'Выберите, кто сегодня проверяет этот бренд', ''
    busy = {r[0] for r in db.execute('SELECT part FROM uzk_part WHERE brand_id=? AND (day=? OR (week=? AND done_at IS NOT NULL))',
                                     (brand_id, today.isoformat(), week_key(today)))}
    free = [n for n in range(1, brand['count'] + 1) if n not in busy]
    if not free:
        return 'Свободных партов нет', ''
    load, got = {p['id']: len(p['parts']) for p in team}, {p['id']: 0 for p in team}
    for _ in free:                                           # сколько каждому, потом подряд идущие парты одному человеку
        to = min(load, key=load.get)
        load[to] += 1
        got[to] += 1
    said, k = [], 0
    for p in team:
        mine = free[k:k + got[p['id']]]
        k += got[p['id']]
        for part in mine:
            _put(db, today, brand_id, part, p['id'])
        if mine:
            said.append(f"{p['name']}: {', '.join(map(str, mine))}")
    return None, f"{brand['brand']}. " + '; '.join(said)


# ── итог смены ───────────────────────────────────────────────────────────────
def summary(db, day, defects):
    """Готовый текст итога за день. defects — строки «№ …»."""
    iso, week = day.isoformat(), week_key(day)
    rows = db.execute("""SELECT p.brand_id, p.part, p.done_at, COALESCE(w.surname, w.name, '') AS who FROM uzk_part p
                         LEFT JOIN worker w ON w.UniqueID = p.worker_id WHERE p.day = ? ORDER BY p.brand_id, p.part""", (iso,)).fetchall()
    done = {(r[0], r[1]) for r in db.execute(
        'SELECT brand_id, part FROM uzk_part WHERE week=? AND day<=? AND done_at IS NOT NULL', (week, iso))}
    out, undone = [f'Итог смены УЗК, {day:%d.%m.%Y}'], []
    for b in uzk_parts.brands(db):
        mine = [r for r in rows if r['brand_id'] == b['id']]
        if not mine:
            continue
        out += ['', b['brand']]
        for r in mine:
            out.append(f"Парт {r['part']}: {r['who']}, {'проверен' if r['done_at'] else 'не закончен'}")
            if not r['done_at']:
                undone.append(f"{b['brand']} парт {r['part']}")
        left = [str(n) for n in range(1, b['count'] + 1) if (b['id'], n) not in done]
        out.append(f"На неделю осталось: {'парты ' + ', '.join(left) if left else 'всё проверено'}")
    if not rows:
        out += ['', 'Парты в этот день не брали']
    out += ['', f'Дефекты: {len(defects)}' if defects else 'Дефектов не нашли', *defects]
    if undone:
        out += ['', 'Не закончено: ' + ', '.join(undone)]
    if ready(db):
        away = [r[0] for r in db.execute("""SELECT COALESCE(w.surname, w.name) FROM uzk_absent a JOIN worker w ON w.UniqueID = a.worker_id
                                            WHERE a.day = ? ORDER BY 1""", (iso,))]
        if away:
            out += ['', 'Не вышли: ' + ', '.join(away)]
    return '\n'.join(out)
