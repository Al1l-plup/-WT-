"""Парты УЗК: точки бренда поделены на парты, каждый день специалисты разбирают их между собой.

За неделю каждый парт бренда должен быть проверен хотя бы раз. Какие точки входят в парт, знает
3D-карта (parts в points.json, app/blueprints/weld_map3d.py); здесь — только номера партов.
"""
import json
from datetime import date, datetime

from app.weeks import week_key

PARTS = {'Chery': 6, 'Changan': 6, 'GWM': 9}       # бренд (brand.brand) → сколько партов


def brands(db):
    """Бренды, у которых есть парты: [{id, brand, count, models: [id моделей]}] в порядке PARTS."""
    ids = {r['brand']: r['UniqueID'] for r in db.execute('SELECT UniqueID, brand FROM brand')}
    models = {}
    for r in db.execute('SELECT UniqueID, brand_id FROM model ORDER BY UniqueID'):
        models.setdefault(r['brand_id'], []).append(r['UniqueID'])
    return [{'id': ids[b], 'brand': b, 'count': n, 'models': models.get(ids[b], [])} for b, n in PARTS.items() if b in ids]


def board(db, uid, today=None):
    """Парты на сегодня и за неделю. today: кто взял; week: последний день этой недели, когда парт проверили."""
    today = today or date.today()
    day, week = today.isoformat(), week_key(today)
    taken, done = {}, {}
    for r in db.execute("""SELECT p.day, p.brand_id, p.part, p.worker_id, p.done_at, w.surname, w.name
                           FROM uzk_part p LEFT JOIN worker w ON w.UniqueID = p.worker_id
                           WHERE p.week = ? ORDER BY p.day""", (week,)):
        key = (r['brand_id'], r['part'])
        if r['done_at']:
            done[key] = r['day']
        if r['day'] == day:
            taken[key] = {'who': r['surname'] or r['name'] or '', 'mine': r['worker_id'] == uid, 'done': bool(r['done_at'])}
    out = []
    for b in brands(db):
        parts = [{'part': n, 'today': taken.get((b['id'], n)), 'week': done.get((b['id'], n))} for n in range(1, b.pop('count') + 1)]
        out.append({**b, 'parts': parts})
    return {'day': day, 'week': week, 'brands': out}


def came_back(db, worker_id, today):
    """Снять «Не вышел» и вернуть человеку его парты: свободные и те, что отдали другому, но ещё не проверили.
    Парт, который другой взял сам, остаётся у него. → номера вернувшихся партов."""
    day = today.isoformat()
    row = db.execute('SELECT parts FROM uzk_absent WHERE day=? AND worker_id=?', (day, worker_id)).fetchone()
    if row is None:
        return []
    db.execute('DELETE FROM uzk_absent WHERE day=? AND worker_id=?', (day, worker_id))
    back = []
    for brand_id, part in json.loads(row[0]):
        n = db.execute("""INSERT INTO uzk_part (day, brand_id, part, week, worker_id, taken_at) VALUES (?,?,?,?,?,?)
                          ON CONFLICT (day, brand_id, part) DO UPDATE SET worker_id = excluded.worker_id, taken_at = excluded.taken_at, given = 0
                          WHERE given = 1 AND done_at IS NULL""",
                       (day, brand_id, part, week_key(today), worker_id, datetime.now().strftime('%Y-%m-%d %H:%M:%S'))).rowcount
        if n:
            back.append(part)
    return back


def change(db, uid, brand_id, part, action, today=None):
    """Взять парт на сегодня, отметить проверенным или отказаться. → текст ошибки либо None.
    Меняет человек только своё; проверенный парт сначала возвращают в работу."""
    count = next((b['count'] for b in brands(db) if b['id'] == brand_id), 0)
    if not 1 <= part <= count:
        return 'Такого парта у бренда нет'
    today = today or date.today()
    now, key = datetime.now().strftime('%Y-%m-%d %H:%M:%S'), (today.isoformat(), brand_id, part)
    if action in ('take', 'undone'):
        came_back(db, uid, today)                                                                      # взял парт — значит вышел
    if action == 'take':
        db.execute('INSERT INTO uzk_part (day, brand_id, part, week, worker_id, taken_at) VALUES (?,?,?,?,?,?) '
                   'ON CONFLICT (day, brand_id, part) DO NOTHING', (*key, week_key(today), uid, now))
    row = db.execute("""SELECT p.worker_id, p.done_at, COALESCE(w.surname, w.name, '') AS who
                        FROM uzk_part p LEFT JOIN worker w ON w.UniqueID = p.worker_id
                        WHERE p.day=? AND p.brand_id=? AND p.part=?""", key).fetchone()
    if row is None:
        return 'Этот парт сегодня никто не брал'
    if row['worker_id'] != uid:
        return f"Парт {part} сегодня уже взял(а) {row['who']}"
    if action == 'drop':
        if row['done_at']:
            return 'Парт отмечен проверенным: сначала верните его в работу'
        db.execute('DELETE FROM uzk_part WHERE day=? AND brand_id=? AND part=?', key)
    elif action in ('done', 'undone'):
        db.execute('UPDATE uzk_part SET done_at=? WHERE day=? AND brand_id=? AND part=?', (now if action == 'done' else None, *key))
    return None
