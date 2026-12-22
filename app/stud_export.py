"""«Шпильки → Журнал»: выгрузка в Excel в форме реестра цеха («Stud Defect Register»).

Листы — как в реестре: «Реестр дефектов», «WEEKLY ANALYSIS», «DASHBOARD» — записи участка TRIM (сборка)
и такая же тройка с «FL» — финальная линия. Записи, у чьего оператора участок не задан, не теряются:
они идут отдельным листом «Без участка» (листа нет, если таких записей нет).

Недельный анализ и дашборд — формулами по листу реестра: поправили строку, дописали объём производства
или выбрали другую неделю — таблицы и графики пересчитались. Готовые значения записаны вместе с формулами,
поэтому цифры видны и в просмотре без пересчёта (телефон, «Защищённый просмотр»).

Чего на сайте нет, то остаётся пустым и заполняется в файле: объём производства, время устранения и
источник дефекта для TRIM (кузовной цех / поставщик / сборка — выпадающий список). На FL источник в
реестре цеха всегда «Кузовной цех» — так и пишем.
"""
import datetime as dt
import io

import xlsxwriter
from PIL import Image, ImageOps
from xlsxwriter.utility import xl_col_to_name

# вид дефекта (код записи) → подпись реестра цеха; порядок — как в WEEKLY ANALYSIS
CATEGORIES = {
    'broken': 'Сломана (по резьбе) / Broken (thread)',
    'missing': 'Отсутствует / Missing',
    'torn': 'Сорвана (сварка ок) / Torn off (weld ok)',
    'bent': 'Погнута / Bent',
    'shifted': 'Смещение шпильки / Displacement',
    'stick': 'Непровар',
}
MODELS = ('A13T', 'A01', 'P01', 'CS55p')
STATIONS = ('ENGINE COMP', 'FRONT FLOOR', 'REAR FLOOR', 'WHEEL HOUSE', 'FR WHEEL HOUSE', 'UB')
STATION_LABEL = {'UNDERBODY': 'UB'}          # станция записи → как она называется в реестре
BODY_SHOP, SUPPLIER, ASSEMBLY = 'Кузовной цех', 'Поставщик/Китай', 'Цех сборки'
SOURCES = (BODY_SHOP, SUPPLIER, ASSEMBLY, 'Цех окраски', 'Другое')

NO_LINE = 'Без участка'
MAX_WEEKS = 104                              # недель подряд в анализе — не больше двух лет
PHOTO_SIDE = 480                             # фото в ячейке, px по длинной стороне
PHOTO_ROW = 48                               # высота строки с фото, pt
BLUE, ORANGE, GREEN, CYAN = '#156082', '#E97132', '#196B24', '#0F9ED5'
SERIES = (BLUE, ORANGE, GREEN, CYAN, '#A02B93', '#4EA72E')

_COMMON_HEAD = ['№ ', 'VIN CODE \nкузова', 'Модель автомобиля', 'Дата выявления', 'Время выявления',
                'Время устранения', 'Потраченное время', 'Неделя', 'Категория дефекта']
_COMMON_WIDTH = [4.4, 11.25, 19.25, 16.75, 11.5, 11.75, 16, 10.5]


def week_key(day):
    year, week, _ = day.isocalendar()
    return f'{year}-W{week:02d}'


def weeks_between(first, today):
    """Недели подряд (2026-W50, …) от первой записи до текущей, в том числе без записей."""
    monday = max(first, today - dt.timedelta(weeks=MAX_WEEKS - 1))
    monday -= dt.timedelta(days=monday.weekday())
    out = []
    while monday <= today:
        out.append(week_key(monday))
        monday += dt.timedelta(weeks=1)
    return out


def week_labels(weeks):
    """2026-W50 → «W50»; недели двух лет — «W50'26», чтобы номера не совпали."""
    many = len({w[:4] for w in weeks}) > 1
    return [w[5:] + (f"'{w[2:4]}" if many else '') for w in weeks]


def report_week(weeks, today):
    """Неделя дашборда при открытии: с пятницы — текущая, раньше — прошлая (как готовится отчёт)."""
    want = week_key(today - dt.timedelta(days=4))
    return weeks.index(want) if want in weeks else len(weeks) - 1


def thumbnail(path):
    """Уменьшенный JPEG фото записи; файла нет или он не читается — None (строка остаётся без фото)."""
    try:
        with Image.open(path) as img:
            img.draft('RGB', (PHOTO_SIDE * 2, PHOTO_SIDE * 2))
            img = ImageOps.exif_transpose(img).convert('RGB')
            img.thumbnail((PHOTO_SIDE, PHOTO_SIDE))
            out = io.BytesIO()
            img.save(out, 'JPEG', quality=80)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None
    out.seek(0)
    return out


class _Line:
    """Один участок: имена листов и чем листы TRIM и FL отличаются в реестре."""

    def __init__(self, suffix, table, fl):
        self.fl = fl
        self.reg, self.week, self.dash = (n + suffix for n in ('Реестр дефектов', 'WEEKLY ANALYSIS', 'DASHBOARD'))
        self.table = table
        tail = ['Предполагаемый источник дефекта', 'Расположение', 'Количество дефектных шпилек, шт.']
        if fl:
            self.head = _COMMON_HEAD + tail + ['Фотофиксация', 'Номер шпильки']
            self.width = _COMMON_WIDTH + [42, 27, 26, 21, 15, 22.25]
            self.hidden = {4, 5, 6, 12}
        else:
            self.head = _COMMON_HEAD + ['Изображение'] + tail + ['Исполнитель', 'Фотофиксация', 'Номер шпильки']
            self.width = _COMMON_WIDTH + [45.5, 19.25, 27, 26, 21, 16, 15, 22.25]
            self.hidden = {4, 5, 6, 14}

    def col(self, start):
        """Номер колонки по началу заголовка."""
        return next(i for i, h in enumerate(self.head) if h.startswith(start))

    def rng(self, start):
        """Колонка реестра целиком — для SUMIFS: 'Реестр дефектов'!$M:$M."""
        c = xl_col_to_name(self.col(start))
        return f"'{self.reg}'!${c}:${c}"


class _Formats:
    def __init__(self, wb):
        self._wb, self._cache = wb, {}

    def __call__(self, **props):
        key = tuple(sorted(props.items()))
        if key not in self._cache:
            self._cache[key] = self._wb.add_format(props)
        return self._cache[key]


def _register(wb, fmt, ln, rows, name=None):
    """Лист реестра: таблица Excel с фильтром, строка — одна шпилька."""
    ws = wb.add_worksheet(name or ln.reg)
    ws.set_zoom(70)
    ws.freeze_panes(1, 0)
    font = {'font_name': 'Times New Roman', 'font_size': 12, 'border': 1, 'valign': 'vcenter'}
    text, mid = fmt(**font), fmt(**font, align='center')
    date = fmt(**font, align='center', num_format='dd\\.mm\\.yyyy')
    time = fmt(**font, align='center', num_format='hh:mm')
    for i, w in enumerate(ln.width):
        ws.set_column(i, i, w, None, {'hidden': i in ln.hidden})
    ws.set_row(0, 52)
    head = fmt(**{**font, 'bold': True, 'align': 'center', 'text_wrap': True, 'font_color': '#FFFFFF',
                  'bg_color': '#17365D'})
    last = max(len(rows), 1)
    wk = '=YEAR(D{0}-WEEKDAY(D{0},2)+4)&"-W"&TEXT(ISOWEEKNUM(D{0}),"00")'   # год недели, а не даты: 01.01.2027 — 2026-W53
    # формулы колонок пишем построчно вместе со значениями; таблица без записей — одна пустая строка
    ws.add_table(0, 0, last, len(ln.head) - 1, {
        'name': ln.table, 'style': 'Table Style Medium 2',
        'columns': [{'header': h, 'header_format': head} for h in ln.head]})
    c_cat, c_src, c_loc, c_n, c_no = (ln.col(h) for h in ('Категория', 'Предполагаемый', 'Расположение', 'Количество', 'Номер'))
    for i, r in enumerate(rows, 1):
        n = i + 1
        ws.write_number(i, 0, i, text)
        ws.write_string(i, 1, r['vin'], mid)
        ws.write_string(i, 2, r['model'], mid)
        ws.write_datetime(i, 3, dt.datetime.combine(r['at'].date(), dt.time()), date)
        ws.write_datetime(i, 4, r['at'].time().replace(microsecond=0), time)
        ws.write_blank(i, 5, None, time)
        ws.write_formula(i, 6, f'=IF(OR(E{n}="",F{n}=""),"",F{n}-E{n})', time, '')
        ws.write_formula(i, 7, wk.format(n), mid, r['week'])
        ws.write(i, c_cat, CATEGORIES.get(r['category'], ''), text)
        ws.write(i, c_src, r['source'], text)
        ws.write(i, c_loc, r['station'], text)
        ws.write_number(i, c_n, 1, mid)
        ws.write(i, c_no, r['stud'], mid)
        if not ln.fl:
            ws.write(i, ln.col('Исполнитель'), r['operator'], mid)
            ws.write_blank(i, ln.col('Изображение'), None, mid)
            img = thumbnail(r['photo']) if r.get('photo') else None
            if img:
                ws.set_row(i, PHOTO_ROW)
                ws.embed_image(i, ln.col('Изображение'), f'{r["id"]}.jpg',
                               {'image_data': img, 'cell_format': mid, 'description': f'Шпилька {r["stud"]}'})
        ws.write_blank(i, ln.col('Фотофиксация'), None, text)
    for col, values in ((2, MODELS), (c_cat, CATEGORIES.values()), (c_src, SOURCES)):
        ws.data_validation(1, col, last, col, {'validate': 'list', 'source': list(values), 'error_type': 'warning'})


def _count(rows, week, **want):
    return sum(r['week'] == week and all(r[k] == v for k, v in want.items()) for r in rows)


def _weekly(wb, fmt, ln, rows, weeks):
    """Лист WEEKLY ANALYSIS. Возвращает {имя блока: (строка заголовка, первая, последняя)} и значения строк."""
    ws = wb.add_worksheet(ln.week)
    ws.set_column(0, 0, 41)
    ws.set_column(1, max(len(weeks), 8), 9)
    labels = week_labels(weeks)
    left = fmt(border=1, left=2, valign='vcenter')
    head, cell = fmt(border=1, top=2, align='center'), fmt(border=1, align='center')
    dec = fmt(border=1, align='center', num_format='0.00')
    fill = fmt(border=1, align='center', bg_color='#FFF9DB')         # объём производства вписывают руками
    n_rng, h_rng = ln.rng('Количество'), ln.rng('Неделя')

    def header(row, title, **look):
        ws.write(row, 0, title, fmt(border=1, left=2, top=2, valign='vcenter', **look))
        for i, w in enumerate(labels, 1):
            ws.write(row, i, w, head)

    def sums(row, title, col=None, field=None, value=None):
        ws.write(row, 0, title, left)
        extra = f',{ln.rng(col)},$A{row + 1}' if value is None and col else f',{ln.rng(col)},"{value}"' if col else ''
        for i, w in enumerate(weeks, 1):
            want = {field: value if value is not None else title} if field else {}
            ws.write_formula(row, i, f'=SUMIFS({n_rng},{h_rng},"{w}"{extra})', cell, _count(rows, w, **want))

    ws.write(0, 0, 'ЕЖЕНЕДЕЛЬНЫЙ МОНИТОРИНГ', fmt(bold=True))
    header(1, 'Показатель')
    ws.write(2, 0, 'Объём производства', left)
    ws.write(4, 0, 'Дефектность, %', left)
    sums(3, 'Общее количество дефектов')
    sums(5, 'Дефекты поставщика', 'Предполагаемый', 'source', SUPPLIER)
    sums(6, 'Дефекты производства', 'Предполагаемый', 'source', BODY_SHOP)
    change = 7
    if not ln.fl:
        sums(7, 'Дефекты сборки', 'Предполагаемый', 'source', ASSEMBLY)
        change = 8
    ws.write(change, 0, 'Изменение к прошлой неделе, %', left)
    for i in range(1, len(weeks) + 1):
        c, p = xl_col_to_name(i), xl_col_to_name(i - 1)
        ws.write_blank(2, i, None, fill)
        ws.write_formula(4, i, f'=IF(N({c}3)=0,"",{c}4/{c}3*100)', dec, '')
        if i == 1:
            ws.write(change, i, '-', dec)
        else:                                 # формула реестра: прирост дефектов к объёму прошлой недели
            ws.write_formula(change, i, f'=IF(N({p}3)=0,"",({c}4-{p}4)/{p}3*100)', dec, '')
    ws.data_validation(2, 1, 2, len(weeks), {'validate': 'integer', 'criteria': '>=', 'value': 0,
                                             'error_message': 'Объём производства — целое число кузовов'})
    for crit, look in (('>', {'bg_color': '#FFC7CE', 'font_color': '#9C0006'}),
                       ('<', {'bg_color': '#C6EFCE', 'font_color': '#006100'})):
        ws.conditional_format(change, 2, change, max(len(weeks), 2), {
            'type': 'formula', 'criteria': f'=AND(ISNUMBER(C{change + 1}),C{change + 1}{crit}0)', 'format': fmt(**look)})

    blocks = {}

    def block(key, row, title, col, field, names, **look):
        header(row, title, **look)
        for k, name in enumerate(names, 1):
            sums(row + k, name, col, field)
        blocks[key] = (row, row + 1, row + len(names))
        return row + len(names)

    def with_others(names, field):            # модель или участок, которых в реестре ещё не было, не теряем
        return list(names) + sorted({r[field] for r in rows if r[field]} - set(names))

    end = block('cat', change + 2, 'Наименование дефекта', 'Категория', 'category_label', CATEGORIES.values(),
                bg_color='#FFFF00', bold=True)
    end = block('model', end + 3, 'Модель', 'Модель', 'model', with_others(MODELS, 'model'), bg_color='#92D050')
    if ln.fl:
        block('station', end + 2, 'Участок', 'Расположение', 'station', with_others(STATIONS, 'station'),
              bg_color='#9FD9F6')
    blocks['change'] = change
    return blocks


def _chart(wb, kind, title, series, size, axes=None, legend=True, **opts):
    """График в стиле реестра: светлая сетка, без рамок у столбцов."""
    ch = wb.add_chart({'type': kind})
    grey = {'color': '#595959', 'size': 9}
    for s in series:
        ch.add_series({**s, **opts})
    ch.set_title({'name': title, 'name_font': {'size': 14, 'bold': False, 'color': '#595959'}, 'overlay': False})
    line, grid = {'color': '#D9D9D9'}, {'visible': True, 'line': {'color': '#D9D9D9', 'width': 0.75}}
    x = {'num_font': grey, 'line': line, 'major_tick_mark': 'none'}
    y = {'num_font': grey, 'line': {'none': True}, 'major_gridlines': grid, 'min': 0, 'major_tick_mark': 'none',
         'num_format': '0'}
    if axes:
        name = {'size': 10, 'bold': False, 'color': '#595959'}
        x.update(name=axes[0], name_font=name)
        y.update(name=axes[1], name_font=name)
    if kind == 'bar':                         # столбцы лежат: ось категорий — вертикальная
        x, y = {**y}, {**x, 'major_gridlines': {'visible': False}}
    ch.set_x_axis(x)
    ch.set_y_axis(y)
    ch.set_legend({'position': 'bottom', 'font': grey} if legend else {'none': True})
    ch.set_chartarea({'border': {'color': '#D9D9D9'}})
    ch.set_size({'width': size[0], 'height': size[1]})
    return ch


def _dashboard(wb, fmt, ln, rows, weeks, blocks, today):
    """Лист DASHBOARD: неделя выбирается в B4, плитки и «вид дефекта» — по ней, графики — по всем неделям."""
    ws = wb.add_worksheet(ln.dash)
    ws.set_column(0, 7, 10.5)
    ws.set_column(8, 8, 3)
    ws.set_column(9, 9, 41)
    labels, at = week_labels(weeks), report_week(weeks, today)
    last = xl_col_to_name(len(weeks))
    sheet = f"'{ln.week}'!"
    pick = f'MATCH($B$4,{sheet}$B$2:${last}$2,0)'
    ws.set_row(0, 24.6)
    ws.set_row(1, 24.6)
    ws.merge_range(0, 0, 1, 7, 'STUD DEFECT ANALYSIS', fmt(
        bold=True, font_size=20, font_color='#FFFFFF', bg_color='#0B76A0', align='center', valign='vcenter', border=2))
    ws.merge_range(2, 0, 2, 7, 'Еженедельный мониторинг и сравнительный анализ дефектов шпилек.', fmt(
        bg_color='#D9D9D9', font_color='#3A3A3A', align='center', border=1, left=2, right=2))
    ws.set_row(3, 26)
    ws.write(3, 0, 'ВЫБРАННАЯ НЕДЕЛЯ', fmt(font_size=8, text_wrap=True, border=1, left=2, valign='vcenter'))
    ws.write(3, 1, labels[at], fmt(border=1, bold=True, align='center', valign='vcenter'))
    ws.merge_range(3, 2, 3, 7, '', fmt(right=2))
    ws.data_validation(3, 1, 3, 1, {'validate': 'list', 'source': f'={sheet}$B$2:${last}$2'})
    ws.set_row(4, 23.5)
    total = _count(rows, weeks[at])
    tiles = (('ОБЪЁМ ПРОИЗВОДСТВА', 3, '0', ''), ('ВСЕГО ДЕФЕКТОВ', 4, '0', total), ('ДЕФЕКТНОСТЬ, %', 5, '0.00', ''),
             ('ИЗМЕНЕНИЕ К ПРОШЛОЙ НЕДЕЛЕ', blocks['change'] + 1, '0.00', '' if at else '-'))
    for k, (title, row, num, value) in enumerate(tiles):
        c = 2 * k
        edge = {'border': 1, **({'left': 2} if k == 0 else {}), **({'right': 2} if k == 3 else {})}
        ws.merge_range(4, c, 4, c + 1, title, fmt(font_size=8, text_wrap=True, align='center', valign='vcenter', **edge))
        big = fmt(font_size=22, align='center', valign='vcenter', num_format=num, **{**edge, 'bottom': 2})
        ws.merge_range(5, c, 7, c + 1, '', big)
        look = f'INDEX({sheet}$B${row}:${last}${row},1,{pick})'
        ws.write_formula(5, c, f'=IF({look}="","",{look})', big, value)
    for crit, look in (('>', {'bg_color': '#FF7C80'}), ('<', {'bg_color': '#C6EFCE'})):
        ws.conditional_format(5, 6, 7, 7, {'type': 'formula', 'criteria': f'=AND(ISNUMBER($G$6),$G$6{crit}0)',
                                           'format': fmt(**look)})
    _, first, _end = blocks['cat']
    ws.write(1, 9, 'Вид дефекта')
    for k, name in enumerate(CATEGORIES.values()):
        r = first + k + 1
        ws.write(2 + k, 9, name)
        ws.write_formula(2 + k, 10, f'=INDEX({sheet}$B${r}:${last}${r},1,{pick})', None,
                         _count(rows, weeks[at], category_label=name))

    n = len(weeks)

    def by_week(row, colour, head=1, **more):
        return {'name': [ln.week, row, 0], 'categories': [ln.week, head, 1, head, n],
                'values': [ln.week, row, 1, row, n], 'fill': {'color': colour}, **more}

    left, mid, right = (620, 330), (520, 330), (640, 330)
    trend = _chart(wb, 'line', 'WEEKLY DEFECT TREND', [
        {**by_week(3, BLUE), 'fill': None, 'line': {'color': BLUE, 'width': 2.25}, 'data_labels': {'value': True, 'position': 'above'},
         'marker': {'type': 'circle', 'size': 5, 'fill': {'color': BLUE}, 'border': {'color': BLUE}}}],
        left, ('НЕДЕЛЯ', 'КОЛИЧЕСТВО ДЕФЕКТОВ'), legend=False)
    kinds = _chart(wb, 'bar', 'STUD DEFECT DISTRIBUTION', [
        {'categories': [ln.dash, 2, 9, 7, 9], 'values': [ln.dash, 2, 10, 7, 10], 'fill': {'color': BLUE},
         'data_labels': {'value': True}, 'gap': 80}], mid, legend=False)
    source_rows = (5, 6) if ln.fl else (5, 6, 7)
    source = _chart(wb, 'column', 'DEFECTS BY SOURCE',
                    [by_week(r, SERIES[k], gap=100) for k, r in enumerate(source_rows)], left)
    m_head, m1, m2 = blocks['model']
    models = _chart(wb, 'column', 'ДЕФЕКТЫ ПО МОДЕЛЯМ',
                    [by_week(r, SERIES[k % len(SERIES)], m_head, gap=100) for k, r in enumerate(range(m1, m2 + 1))],
                    right, ('НЕДЕЛЯ', 'КОЛИЧЕСТВО ДЕФЕКТОВ'))
    ws.insert_chart(9, 0, trend, {'x_offset': 4})
    ws.insert_chart(9, 9, kinds)
    if not ln.fl:                             # в реестре на DASHBOARD (TRIM) графиков три
        ws.insert_chart(27, 0, source, {'x_offset': 4})
        return
    s_head, s1, s2 = blocks['station']
    stations = _chart(wb, 'column', 'ДЕФЕКТЫ ПО УЧАСТКАМ', [
        {'name': [ln.week, s_head, i], 'categories': [ln.week, s1, 0, s2, 0], 'values': [ln.week, s1, i, s2, i],
         'fill': {'color': SERIES[k]}, 'gap': 100} for k, i in enumerate(range(max(1, n - 2), n + 1))], mid)
    ws.insert_chart(9, 14, models, {'x_offset': 30})
    ws.insert_chart(27, 0, source, {'x_offset': 4})
    ws.insert_chart(27, 9, stations)


def _row(rec, fl):
    """Запись журнала → строка реестра."""
    at = dt.datetime.fromisoformat(rec['created_at'])
    stud = str(rec['stud'] or '')
    station = rec['station'] or ''
    return {'id': rec['id'], 'at': at, 'week': week_key(at.date()), 'vin': str(rec['vin_key'] or '')[-4:],
            'model': rec['model'] or '', 'category': rec['category'],
            'category_label': CATEGORIES.get(rec['category'], ''), 'source': BODY_SHOP if fl else '',
            'station': STATION_LABEL.get(station, station), 'stud': int(stud) if stud.isdigit() else stud,
            'operator': rec['operator'] or '', 'photo': rec['photo']}


def build(records, today=None):
    """Книга Excel (bytes). records — записи журнала: id, created_at, vin_key, model, category, line
    (FL / TRIM / None), station, stud, operator, photo (путь к файлу или None)."""
    today = today or dt.date.today()
    records = sorted(records, key=lambda r: (r['created_at'], r['id']))
    out = io.BytesIO()
    # без in_memory: с ним XlsxWriter кладёт связи фото в архив под именем «/xl/…», и файл с фото не открывается
    wb = xlsxwriter.Workbook(out, {'use_future_functions': True})
    fmt = _Formats(wb)
    for ln, code in ((_Line('', 'DefectRegister', False), 'TRIM'), (_Line(' FL', 'DefectRegisterFL', True), 'FL')):
        rows = [_row(r, ln.fl) for r in records if r['line'] == code]
        _register(wb, fmt, ln, rows)
        weeks = weeks_between(min((r['at'].date() for r in rows), default=today), today)
        blocks = _weekly(wb, fmt, ln, rows, weeks)
        _dashboard(wb, fmt, ln, rows, weeks, blocks, today)
    lost = [_row(r, False) for r in records if r['line'] not in ('TRIM', 'FL')]
    if lost:
        _register(wb, fmt, _Line('', 'DefectRegisterNoLine', False), lost, NO_LINE)
    wb.close()
    return out.getvalue()
