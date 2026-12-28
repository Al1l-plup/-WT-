"""УЗК: отметки «проверено» по точкам парта на 3D-карте (таблица uzk_point).

Отмечает точки тот, кто сегодня взял парт. Счёт парта идёт по неделе, поэтому начатое вчера не теряется;
если парт на этой неделе уже закрывали, счёт начинается заново со следующего дня.
Точка, которая входит в несколько партов, проверяется в каждом: отметка ставится во все свои парты.
"""
from datetime import date, datetime

from app.weeks import week_key


def ready(db):
    """Таблица есть (база обновлена) — иначе карта работает без отметок."""
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='uzk_point'").fetchone() is not None


def my_parts(db, uid, brand_id, today):
    return [r[0] for r in db.execute('SELECT part FROM uzk_part WHERE day=? AND brand_id=? AND worker_id=? ORDER BY part',
                                     (today.isoformat(), brand_id, uid))]


# последний день этой недели до сегодняшнего, когда парт закрыли: более ранние отметки — прошлый проход
_FRESH = """u.week = :week AND u.model = :model AND u.brand_id = :brand AND u.day > COALESCE((
    SELECT MAX(p.day) FROM uzk_part p WHERE p.brand_id = u.brand_id AND p.part = u.part AND p.week = u.week
      AND p.done_at IS NOT NULL AND p.day < :day), '')"""


def _args(brand_id, model, today):
    return {'week': week_key(today), 'day': today.isoformat(), 'model': model, 'brand': brand_id}


def board(db, uid, brand_id, model, today=None):
    """{'mine': [мои парты сегодня], 'done': [[№, станция, парт], …]}"""
    today = today or date.today()
    rows = db.execute(f'SELECT DISTINCT u.spot, u.station, u.part FROM uzk_point u WHERE {_FRESH}', _args(brand_id, model, today))
    return {'mine': my_parts(db, uid, brand_id, today), 'done': [[r[0], r[1], r[2]] for r in rows]}


def mark(db, uid, brand_id, model, spot, station, parts, on, today=None):
    """Отметить точку или снять отметку в своих партах. → текст ошибки либо None."""
    today = today or date.today()
    own = [k for k in my_parts(db, uid, brand_id, today) if k in parts]
    if not own:
        return 'Точка не из вашего парта на сегодня'
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for part in own:
        if on:
            db.execute('INSERT INTO uzk_point (day, week, brand_id, part, model, spot, station, worker_id, checked_at) '
                       'VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT (day, model, part, spot, station) '
                       'DO UPDATE SET worker_id = excluded.worker_id, checked_at = excluded.checked_at',
                       (today.isoformat(), week_key(today), brand_id, part, model, spot, station, uid, now))
        else:
            db.execute(f'DELETE FROM uzk_point WHERE UniqueID IN (SELECT u.UniqueID FROM uzk_point u WHERE {_FRESH} '
                       'AND u.part = :part AND u.spot = :spot AND u.station = :station)',
                       {**_args(brand_id, model, today), 'part': part, 'spot': spot, 'station': station})
    return None
