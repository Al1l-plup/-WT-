"""Отчёт «Журнала» шпилек за день или за неделю (просьба 2026-12-22: одна кнопка, выбрать дату и дни).

Здесь — только числа. Страницы PDF (1920×1080, вид сменных отчётов качества завода) рисует браузер:
app/static/studs-report.js. Строки — записи сайта и прошлые недели из Excel теми же полями, что в «Журнале».
Процент дефектности — только за целую неделю: объём производства вводят по неделям.
"""
import datetime as dt

from app import stud_export
from app import studs as st

TOP = 10                    # строк в «ТОП-10»
PHOTOS = 8                  # фото — по одному на вид дефекта, 4 на странице
LINES = ('TRIM', 'FL')      # GA, BS — порядок как в «Журнале»


class BadDays(ValueError):
    """Дни отчёта выбраны неверно; текст — для человека."""


def parse_days(text, today):
    """«2026-12-14,2026-12-15» → дни по порядку: от одного до семи, все из одной недели, не из будущего."""
    try:
        days = sorted({dt.date.fromisoformat(p) for p in str(text or '').split(',')})
    except ValueError:
        raise BadDays('Выберите дату отчёта') from None
    if len({stud_export.week_key(d) for d in days}) > 1:
        raise BadDays('Дни отчёта — из одной недели')
    if days[0] > today:
        raise BadDays('Этот день ещё не наступил')
    return days


def period(days):
    """Подпись и имя файла: «08.12.2026», «W51 · 14.12–20.12.2026», «W51 · 14.12, 16.12.2026»."""
    if len(days) == 1:
        return f'{days[0]:%d.%m.%Y}', f'Шпильки_{days[0]:%Y-%m-%d}.pdf'
    week = stud_export.week_key(days[0])
    solid = (days[-1] - days[0]).days == len(days) - 1
    shown = f'{days[0]:%d.%m}–{days[-1]:%d.%m.%Y}' if solid else ', '.join(f'{d:%d.%m}' for d in days) + f'.{days[-1]:%Y}'
    part = '' if len(days) == 7 else f'_{days[0]:%d.%m}-{days[-1]:%d.%m}' if solid else '_' + '_'.join(f'{d:%d.%m}' for d in days)
    return f'{week[5:]} · {shown}', f'Шпильки_{week}{part}.pdf'


def _car(r):
    """Машина записи: в Excel VIN — последние 4 знака, на сайте полный. Нет VIN — не считаем."""
    return (r['model'], r['vin_key'][-4:]) if r['vin_key'] else None


def _category(r):
    return (r['category_label'] or 'Не указана').split(' (')[0]


def build(rows, days, volumes):
    """rows — записи «Журнала», новые сверху; volumes — {'TRIM': {'2026-W50': 548}, …}."""
    wanted = {d.isoformat() for d in days}
    rows = [r for r in rows if r['created_at'][:10] in wanted]
    qty = lambda rs: sum(r.get('qty') or 1 for r in rs)                       # noqa: E731
    cars = lambda rs: len({_car(r) for r in rs} - {None})                     # noqa: E731
    week, full = stud_export.week_key(days[0]), len(days) == 7
    title, name = period(days)
    lines = [*LINES, *([None] if any(r['line'] not in LINES for r in rows) else [])]
    split = lambda rs: [qty([r for r in rs if (r['line'] if r['line'] in LINES else None) == ln]) for ln in lines]  # noqa: E731

    def table(key):
        """По значению поля: дефектов всего, по GA / BS и машин — больше дефектов выше."""
        groups = {}
        for r in rows:
            groups.setdefault(key(r) or 'Не указан', []).append(r)
        return sorted(({'name': k, 'count': qty(rs), 'split': split(rs), 'cars': cars(rs)} for k, rs in groups.items()),
                      key=lambda g: (-g['count'], g['name']))

    heads = []
    for ln in lines:
        rs = [r for r in rows if (r['line'] if r['line'] in LINES else None) == ln]
        bodies = volumes.get(ln, {}).get(week) if full else None
        heads.append({'label': st.SOURCES.get(ln, 'Без GA / BS'), 'defects': qty(rs), 'cars': cars(rs), 'bodies': bodies,
                      'supplier': qty([r for r in rs if r['probable_source_label'] == st.PROBABLE_SOURCES['supplier']]),
                      'rate': round(qty(rs) / bodies * 100, 2) if bodies else None})

    kinds = {}
    for r in rows:
        key = r['model'], r['station_label'], r['stud_label'], r['category'], r['line'], bool(r.get('supplier'))
        kinds.setdefault(key, []).append(r)
    kinds = sorted(kinds.values(), key=lambda rs: -qty(rs))                   # при равном числе выше свежие
    kind = lambda rs: {'model': rs[0]['model'] or '—', 'station': rs[0]['station_label'] or '—',  # noqa: E731
                       'stud': rs[0]['stud_label'] or '', 'category': _category(rs[0]),
                       'line': st.SOURCES.get(rs[0]['line'], ''), 'supplier': bool(rs[0].get('supplier')),
                       'count': qty(rs)}
    photos = []
    for rs in kinds:
        shot = next((r for r in rs if r['has_photo']), None)
        if shot and len(photos) < PHOTOS:
            photos.append({**kind(rs), 'id': shot['id'], 'china': bool(shot.get('china')), 'excel': bool(shot.get('excel')), 'vin': shot['vin'],
                           'at': shot['created_at'], 'operator': shot['operator']})

    order = [c.split(' (')[0] for c in st.CATEGORIES.values()]
    cats = {g['name']: g for g in table(_category)}
    by_day = [{'day': d.isoformat(), 'split': split([r for r in rows if r['created_at'][:10] == d.isoformat()])} for d in days]
    return {'title': title, 'file': name, 'days': len(days), 'full': full, 'week': week, 'lines': heads,
            'total': {'defects': qty(rows), 'cars': cars(rows), 'records': len(rows)},
            'categories': [cats.get(c) or {'name': c, 'count': 0, 'split': [0] * len(lines), 'cars': 0} for c in order]
            + [g for c, g in cats.items() if c not in order],
            'top': [kind(rs) for rs in kinds[:TOP]], 'photos': photos, 'by_day': by_day if len(days) > 1 else [],
            'models': table(lambda r: r['model']), 'stations': table(lambda r: r['station_label']),
            'sources': table(lambda r: r['probable_source_label'])}
