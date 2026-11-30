"""«Аналитика» → «Шпильки»: дефекты шпилек из журнала «Шпильки» (stud_defect) за период — сводка
(недели, виды дефекта, станции, модели, шпильки с наибольшим числом записей) и 3D-карта по CAD, где
шпильки раскрашены по числу дефектов (/studs/3d?ctx=analytics — app/blueprints/stud_map3d.py).

Данные — только записи сайта: прежняя 3D-карта (схемы data/stud_map, Excel-реестр цеха) убрана.
Старый адрес /studs/map ведёт сюда. Доступ — как у раздела «Шпильки» (app/permissions.py).
"""
from collections import Counter

from flask import Blueprint, redirect, render_template, request

from app.blueprints import stud_map3d as sm3
from app.db import get_db

bp = Blueprint('stud_map', __name__)

PERIODS = ((4, '4 недели'), (12, '12 недель'), (0, 'Всё время'))
DEFAULT_WEEKS = 12
TOP_STUDS = 10


def summary(rows, titles):
    """Сводка записей журнала за период: итоги и разбивки (по убыванию; недели — по порядку)."""
    def count(key):
        return Counter(r[key] or 'не указано' for r in rows).most_common()

    studs = Counter((titles.get(r['scheme_code'], r['scheme_code']), str(r['label']), r['station'] or '')
                    for r in rows).most_common(TOP_STUDS)
    return {
        'total': len(rows),
        'unreviewed': sum(1 for r in rows if not r['reviewed_at']),
        'cars': len({r['vin_key'] for r in rows}),
        'weeks': sorted(Counter(r['week'] for r in rows).items()),
        'categories': count('category_label'),
        'stations': count('station'),
        'models': Counter(titles.get(r['scheme_code'], r['scheme_code']) for r in rows).most_common(),
        'studs': [{'model': m, 'no': no, 'station': stn, 'n': n} for (m, no, stn), n in studs if n > 1],
    }


@bp.route('/studs/map')
def old_page():
    return redirect('/analytics/studs', 301)


@bp.route('/analytics/studs')
def page():
    weeks = sm3.weeks_arg() if 'weeks' in request.args else DEFAULT_WEEKS
    rows = sm3.journal_rows(weeks)
    titles = {r['code']: r['title'] for r in get_db().execute('SELECT code, title FROM stud_scheme')}
    installed = sm3.scheme_models()
    # карта открывается на модели, у которой за период больше всего записей (и есть 3D)
    by_model = Counter(installed[r['scheme_code']] for r in rows if r['scheme_code'] in installed)
    order = sm3._index()['order']
    map_model = by_model.most_common(1)[0][0] if by_model else (order[0] if order else '')
    return render_template('stud_map.html', s=summary(rows, titles), weeks=weeks, periods=PERIODS,
                           since=sm3.period_start(weeks), map_model=map_model)
