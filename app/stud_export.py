"""«Шпильки → Журнал»: выгрузка в Excel в форме реестра цеха («Stud Defect Register»).

Вид книги не рисуется кодом, а берётся из пустой формы реестра app/forms/stud_register.xlsx: шапки, ширины,
шрифты, рамки, графики — из неё. Здесь форма только заполняется записями журнала. Поменялся вид реестра —
меняется файл формы.

Листы: «Реестр дефектов GA», «WEEKLY ANALYSIS GA», «DASHBOARD GA» — сборка (код участка в базе — TRIM) и такая
же тройка с «BS» — финальная линия (код FL). Записи, у чьего оператора участок не задан, не теряются: они идут отдельным листом
«Без участка» (листа нет, если таких записей нет). Лист «data» скрыт — в нём списки для выпадающих меню.

Выгружают весь журнал или выбранные недели (build: weeks) — тогда во всех листах только они.

Недельный анализ и дашборд — формулами по листу реестра. Готовые значения записаны вместе с формулами,
поэтому цифры и графики видны и в просмотре без пересчёта (телефон, «Защищённый просмотр»).

Объём производства — из окна «Объём производства» в «Журнале» (stud_volume); не введён — строка пустая, как и
время устранения: его на сайте нет, вписывают в файле. Предполагаемый источник — выбранный при разборе записи;
не выбран — обычный для вида дефекта (probable_source).
"""
import datetime as dt
import io
import re
import zipfile
from html import escape
from pathlib import Path

from PIL import Image, ImageOps

from app import studs as st

FORM = Path(__file__).with_name('forms') / 'stud_register.xlsx'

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
BODY_SHOP, SUPPLIER, ASSEMBLY = (st.PROBABLE_SOURCES[k] for k in ('body', 'supplier', 'assembly'))
# источник не выбран, запись с GA: сломать, сорвать и погнуть шпильку может сборка, остальное — сварка
SOURCE_BY_CATEGORY = {'broken': ASSEMBLY, 'torn': ASSEMBLY, 'bent': ASSEMBLY}

NO_LINE = 'Без участка'
MAX_WEEKS = 104                              # недель подряд в анализе — не больше двух лет
FORM_WEEKS = 23                              # столбцов с неделями в форме (дальше последней — пустые, на будущее)
STATION_WEEKS = 4                            # недель на графике «Дефекты по участкам»
PHOTO_SIDE = 480                             # фото в ячейке, px по длинной стороне
EXCEL_DAY0 = dt.date(1899, 12, 30)
WEEK_FORMULA = 'YEAR(D{0}-WEEKDAY(D{0},2)+4)&"-W"&TEXT(_xlfn.ISOWEEKNUM(D{0}),"00")'   # 01.01.2027 — это 2026-W53


class BadWeeks(ValueError):
    """Недели выгрузки не читаются."""


def week_key(day):
    year, week, _ = day.isocalendar()
    return f'{year}-W{week:02d}'


def _shift(week, n):
    """Неделя через n недель от этой (n < 0 — раньше)."""
    return week_key(dt.date.fromisocalendar(int(week[:4]), int(week[6:]), 1) + dt.timedelta(weeks=n))


def parse_weeks(text):
    """«2026-W51,2026-W49» → недели по порядку, без повторов; пусто — None, весь журнал."""
    if not text:
        return None
    try:
        weeks = sorted({_shift(w, 0) for w in text.split(',') if re.fullmatch(r'[0-9]{4}-W[0-9]{2}', w) or int('')})
    except ValueError as e:                   # не неделя или такой недели в году нет
        raise BadWeeks('Недели не читаются — откройте окно выгрузки ещё раз') from e
    if len(weeks) > MAX_WEEKS:
        raise BadWeeks(f'Не больше {MAX_WEEKS} недель за раз')
    return weeks


def weeks_name(weeks):
    """Недели в имени файла: «W49 W51-W52»."""
    runs = []
    for w in weeks:
        if runs and _shift(runs[-1][-1], 1) == w:
            runs[-1].append(w)
        else:
            runs.append([w])
    return ' '.join(r[0][5:] + (f'-{r[-1][5:]}' if len(r) > 1 else '') for r in runs)


def probable_source(category, line, chosen=None):
    """«Предполагаемый источник дефекта» записи — одно правило для выгрузки и «Журнала»: выбранный при разборе
    (chosen — код из st.PROBABLE_SOURCES), иначе на BS (FL) кузовной цех, на GA — обычный для вида дефекта."""
    if chosen in st.PROBABLE_SOURCES:
        return st.PROBABLE_SOURCES[chosen]
    return BODY_SHOP if line == 'FL' else SOURCE_BY_CATEGORY.get(category, BODY_SHOP)


def weeks_between(first, today):
    """Недели подряд (2026-W50, …) от первой записи до текущей, в том числе без записей."""
    monday = max(first, today - dt.timedelta(weeks=MAX_WEEKS - 1))
    monday -= dt.timedelta(days=monday.weekday())
    out = []
    while monday <= today:
        out.append(week_key(monday))
        monday += dt.timedelta(weeks=1)
    return out


def week_labels(weeks, chosen=False):
    """Подписи столбцов: «W50» и дальше до конца формы (у выбранных недель — только они). Номера совпали, потому что
    недель больше года, — «W50'26»."""
    keys = weeks if chosen else [_shift(weeks[0], i) for i in range(max(FORM_WEEKS, len(weeks)))]
    many = len({k[5:] for k in keys}) < len(keys)
    return [k[5:] + (f"'{k[2:4]}" if many else '') for k in keys]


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
    return out.getvalue()


# --- ячейки и листы формы (SpreadsheetML)

def _text(s):
    return escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', '', str(s)), quote=False)


def _col(n):
    """Номер столбца с нуля → буквы: 0 → A, 27 → AB."""
    s = ''
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(ref, style, value=None, formula=None, photo=None):
    """Ячейка: число, текст, формула с готовым значением или фото (номер фото в книге с единицы)."""
    head = f'<c r="{ref}"' + (f' s="{style}"' if style else '')
    if photo:
        return f'{head} t="e" vm="{photo}"><v>#VALUE!</v></c>'
    number = isinstance(value, int | float)
    if formula:
        body = f'<f>{_text(formula)}</f><v>{value!r}</v>' if number else f'<f>{_text(formula)}</f><v>{_text(value or "")}</v>'
        kind = '' if number else ' t="str"'
        return f'{head}{kind}>{body}</c>'
    if number:
        return f'{head}><v>{value!r}</v></c>'
    if value:
        return f'{head} t="inlineStr"><is><t xml:space="preserve">{_text(value)}</t></is></c>'
    return f'{head}/>'


def _form_rows(xml):
    """Строки листа формы: {номер: (атрибуты строки, {столбец: стиль}, {столбец: текст})}."""
    out = {}
    for m in re.finditer(r'<row r="(\d+)"([^>]*)>(.*?)</row>', xml, re.S):
        styles, texts = {}, {}
        for c in re.finditer(r'<c r="([A-Z]+)\d+"(?: s="(\d+)")?[^>]*?(?:/>|>(.*?)</c>)', m[3], re.S):
            styles[c[1]] = c[2]
            t = re.search(r'<t[^>]*>([^<]*)</t>', c[3] or '')
            if t:
                texts[c[1]] = t[1]
        out[int(m[1])] = (m[2], styles, texts)
    return out


def _with_rows(xml, rows):
    a, b = xml.index('<sheetData>'), xml.index('</sheetData>')
    return xml[:a] + '<sheetData>' + ''.join(rows) + xml[b:]


class _Line:
    """Один участок: какие части формы его и в каких столбцах реестра что лежит. fl — финальная линия (BS)."""

    def __init__(self, fl):
        self.fl = fl
        suffix = ' BS' if fl else ' GA'      # как листы названы в форме
        self.reg, self.week, self.dash = (n + suffix for n in ('Реестр дефектов', 'WEEKLY ANALYSIS', 'DASHBOARD'))
        self.sheets = [f'xl/worksheets/sheet{n}.xml' for n in ((5, 6, 7) if fl else (2, 3, 4))]
        self.table = f'xl/tables/table{2 if fl else 1}.xml'
        self.cat, self.src, self.loc, self.qty = ('I', 'J', 'K', 'L') if fl else ('I', 'K', 'L', 'M')

    def rng(self, col):
        return f"'{self.reg}'!${col}:${col}"


def _register(book, ln, rows, sheet, table):
    """Лист реестра: шапка формы, строка — одна запись журнала; таблица Excel — по числу строк."""
    xml = book[sheet]
    head = re.search(r'<row r="1".*?</row>', xml, re.S)[0]
    attrs, styles, _ = _form_rows(xml)[2]
    out = [head]
    for i, r in enumerate(rows, 1):
        n = i + 1
        values = {'A': i, 'B': r['vin'], 'C': r['model'], 'D': (r['at'].date() - EXCEL_DAY0).days,
                  'E': round((r['at'].hour * 60 + r['at'].minute) / 1440, 6) if r['timed'] else '',
                  ln.cat: r['category_label'], ln.src: r['source'], ln.loc: r['station'], ln.qty: r['count'],
                  'N' if ln.fl else 'P': r['stud']}
        if not ln.fl:
            values['N'] = r['operator']
        cells = []
        for c, s in styles.items():
            if c == 'G':
                cells.append(_cell(f'G{n}', s, '', f'IF(OR(E{n}="",F{n}=""),"",F{n}-E{n})'))
            elif c == 'H':
                cells.append(_cell(f'H{n}', s, r['week'], WEEK_FORMULA.format(n)))
            else:
                photo = book.photo(r['photo']) if c == 'J' and not ln.fl and r['photo'] else None
                cells.append(_cell(f'{c}{n}', s, values.get(c), photo=photo))
        out.append(f'<row r="{n}"{attrs}>{"".join(cells)}</row>')
    if not rows:                              # таблице Excel нужна хотя бы одна строка
        out.append(f'<row r="2"{attrs}>{"".join(_cell(f"{c}2", s) for c, s in styles.items())}</row>')
    last = max(len(rows), 1) + 1
    book[sheet] = re.sub(r'sqref="([A-Z])2:\1(\d+)"', rf'sqref="\g<1>2:\g<1>{last}"', _with_rows(xml, out))
    book[table] = re.sub(r'ref="A1:([A-Z])\d+"', rf'ref="A1:\g<1>{last}"', book[table])


def _count(rows, week, **want):
    return sum(r['count'] for r in rows if r['week'] == week and all(r[k] == v for k, v in want.items()))


class _Grid(dict):
    """Значения листа {(строка, столбец с нуля): значение} — для готовых цифр графиков."""

    def __init__(self, name):
        super().__init__()
        self.name = name

    def ref(self, r1, c1, r2=None, c2=None):
        """Ссылка для графика и значения ячеек по ней."""
        r2, c2 = r2 or r1, c1 if c2 is None else c2
        q = self.name if ' ' not in self.name else f"'{self.name}'"
        f = f'{q}!${_col(c1)}${r1}' + (f':${_col(c2)}${r2}' if (r1, c1) != (r2, c2) else '')
        return f, [self.get((r, c)) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)]


def _weekly(book, ln, rows, weeks, volumes, every=None):
    """Лист WEEKLY ANALYSIS. Возвращает значения листа и где лежат блоки «Модель» и «Участок».
    every — строки всех недель, если выгружают выбранные: с ними сравнивают неделю, чьей прошлой в файле нет."""
    sheet = ln.sheets[1]
    form = _form_rows(book[sheet])
    labels = week_labels(weeks, every is not None)
    grid, out = _Grid(ln.week), []

    def add(sample, title=None, cells=()):
        """Строка по образцу sample формы; cells — (значение, формула) по неделям."""
        n = len(out) + 1
        attrs, styles, texts = form.get(sample, ('', {}, {}))
        title = texts.get('A') if title is None else title
        first, rest = styles.get('B'), styles.get('C')
        body = _cell(f'A{n}', styles.get('A'), title) if title else ''
        grid[n, 0] = title
        for i, (value, formula) in enumerate(cells, 1):
            body += _cell(f'{_col(i)}{n}', first if i == 1 else rest, value, formula)
            grid[n, i] = value
        out.append(f'<row r="{n}"{attrs}>{body}</row>')
        return n

    def header(sample):
        return add(sample, cells=[(w, None) for w in labels])

    def sums(sample, title=None, col=None, field=None, value=None):
        extra = f',{ln.rng(col)},"{value}"' if col else ''
        return add(sample, title, [(_count(rows, w, **({field: value} if field else {})),
                                    f'SUMIFS({ln.rng(ln.qty)},{ln.rng("H")},"{w}"{extra})') for w in weeks])

    def block(head, last, names, col, field):
        """Блок «подпись — недели»; новая модель или участок — ещё одной строкой, нижняя рамка у последней."""
        top = header(head)
        for k, name in enumerate(names, 1):
            sums(last if k == len(names) else min(head + k, last - 1), name, col, field, name)
        return top, top + 1, top + len(names)

    def with_others(names, field):            # модель или участок, которых в реестре ещё не было, не теряем
        return list(names) + sorted({r[field] for r in rows if r[field]} - set(names))

    bodies = [volumes.get(w) for w in weeks]
    totals = [_count(rows, w) for w in weeks]
    add(1)
    header(2)
    add(3, cells=[(v, None) for v in bodies])
    sums(4)
    add(5, cells=[(t / v * 100 if v else '', f'IF(N({c}3)=0,"",{c}4/{c}3*100)')
                  for c, t, v in zip(map(_col, range(1, 999)), totals, bodies)])
    sums(6, None, ln.src, 'source', SUPPLIER)
    sums(7, None, ln.src, 'source', BODY_SHOP)
    if not ln.fl:
        sums(8, None, ln.src, 'source', ASSEMBLY)
    change = []                               # формула реестра: прирост дефектов к объёму прошлой недели
    for i, w in enumerate(weeks):
        p, c, last = _col(i), _col(i + 1), _shift(w, -1)
        if i and weeks[i - 1] == last:
            v = bodies[i - 1]
            change.append(((totals[i] - totals[i - 1]) / v * 100 if v else '', f'IF(N({p}3)=0,"",({c}4-{p}4)/{p}3*100)'))
        elif every is not None and volumes.get(last):       # прошлой недели в файле нет — её числа прямо в формуле
            was, v = _count(every, last), volumes[last]
            change.append(((totals[i] - was) / v * 100, f'({c}4-{was})/{v}*100'))
        else:
            change.append(('-', None))
    at = add(len(out) + 1, cells=change)
    add(at + 1)
    block(at + 2, at + 8, list(CATEGORIES.values()), ln.cat, 'category_label')
    add(at + 9)
    add(at + 10)
    blocks = {'model': block(at + 11, at + 15, with_others(MODELS, 'model'), 'C', 'model')}
    if ln.fl:
        add(24)
        blocks['station'] = block(25, 31, with_others(STATIONS, 'station'), ln.loc, 'station')
    book[sheet] = _with_rows(book[sheet], out)
    return grid, blocks


def _ref_xml(tag, ref, numbers=False):
    """Ссылка графика с готовыми значениями: <c:cat><c:strRef>…"""
    f, values = ref
    kind = 'num' if numbers else 'str'
    pts = ''.join(f'<c:pt idx="{i}"><c:v>{_text(v)}</c:v></c:pt>' for i, v in enumerate(values) if v not in (None, ''))
    code = '<c:formatCode>General</c:formatCode>' if numbers else ''
    return (f'<c:{tag}><c:{kind}Ref><c:f>{_text(f)}</c:f><c:{kind}Cache>{code}<c:ptCount val="{len(values)}"/>{pts}'
            f'</c:{kind}Cache></c:{kind}Ref></c:{tag}>')


def _chart(book, number, series):
    """Ряды графика формы: series — [(имя или None, категории, значения)]; новые ряды — по образцу первого."""
    name = f'xl/charts/chart{number}.xml'
    xml = book[name]
    old = re.findall(r'<c:ser>.*?</c:ser>', xml, re.S)
    new = []
    for i, (title, cats, vals) in enumerate(series):
        s = old[i] if i < len(old) else old[0].replace('"accent1"', f'"accent{i % 6 + 1}"')
        s = re.sub(r'<c:idx val="\d+"/><c:order val="\d+"/>', f'<c:idx val="{i}"/><c:order val="{i}"/>', s, count=1)
        s = re.sub(r'\{\d{8}-', f'{{{i:08X}-', s)                          # номер ряда в его uniqueId
        for tag, ref, numbers in (('tx', title, False), ('cat', cats, False), ('val', vals, True)):
            if ref:
                part = _ref_xml(tag, ref, numbers)
                s = re.sub(rf'<c:{tag}><c:\w+Ref>.*?</c:{tag}>', lambda _, p=part: p, s, count=1, flags=re.S)
        new.append(s)
    a, b = xml.index('<c:ser>'), xml.rindex('</c:ser>') + len('</c:ser>')
    book[name] = xml[:a] + ''.join(new) + xml[b:]


def _dashboard(book, ln, weeks, grid, blocks, today):
    """Лист DASHBOARD: неделя выбирается в B4, плитки и «вид дефекта» — по ней, графики — по всем неделям."""
    at = report_week(weeks, today) + 1
    change = 8 if ln.fl else 9
    values = {'B4': grid[2, at], 'A6': grid[3, at] or '', 'C6': grid[4, at], 'E6': grid[5, at], 'G6': grid[change, at]}
    dash = _Grid(ln.dash)
    for k, name in enumerate(CATEGORIES.values()):
        dash[3 + k, 9], dash[3 + k, 10] = name, grid[change + 3 + k, at]
        values[f'K{3 + k}'] = dash[3 + k, 10]
    xml = book[ln.sheets[2]]
    for ref, value in values.items():
        def fill(m, ref=ref, value=value):
            f = re.search(r'<f>([^<]*)</f>', m[2] or '')
            formula = f[1].replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&') if f else None
            return _cell(ref, m[1], value, formula)
        xml = re.sub(rf'<c r="{ref}"(?: s="(\d+)")?(?:/>|>(.*?)</c>)', fill, xml, count=1, flags=re.S)
    last = _col(max(c for r, c in grid if r == 2))          # до последней подписанной недели
    book[ln.sheets[2]] = re.sub(r'(<formula1>.*?\$B\$2:\$)[A-Z]+(\$2</formula1>)', rf'\g<1>{last}\g<2>', xml)

    n = len(weeks)

    def by_week(row, head=2):
        return grid.ref(row, 0), grid.ref(head, 1, head, n), grid.ref(row, 1, row, n)

    trend, kinds, source = (5, 4, 7) if ln.fl else (1, 2, 3)               # номера графиков в форме
    _chart(book, trend, [by_week(4)])
    _chart(book, kinds, [(None, dash.ref(3, 9, 8, 9), dash.ref(3, 10, 8, 10))])
    _chart(book, source, [by_week(r) for r in range(6, change)])
    if ln.fl:
        head, first, end = blocks['model']
        _chart(book, 6, [by_week(r, head) for r in range(first, end + 1)])
        head, first, end = blocks['station']
        _chart(book, 8, [(grid.ref(head, i), grid.ref(first, 0, end, 0), grid.ref(first, i, end, i))
                         for i in range(max(1, n - STATION_WEEKS + 1), n + 1)])


class _Book(dict):
    """Части книги {имя: текст}; в конце — фото, если они есть."""

    def __init__(self):
        with zipfile.ZipFile(FORM) as z:
            super().__init__((n, z.read(n).decode('utf-8')) for n in z.namelist())
        self.images = []

    def photo(self, path):
        img = thumbnail(path)
        if not img:
            return None
        self.images.append(img)
        return len(self.images)

    def add_register(self, name):
        """Ещё один лист реестра — копия пустого листа GA (до заполнения). Возвращает имена его частей."""
        sheet, table = 'xl/worksheets/sheet8.xml', 'xl/tables/table3.xml'
        self[sheet] = self['xl/worksheets/sheet2.xml'].replace(' tabSelected="1"', '')
        self[table] = self['xl/tables/table1.xml'].replace(' id="1" name="DefectRegister" displayName="DefectRegister"',
                                                           ' id="3" name="DefectRegisterNoLine" displayName="DefectRegisterNoLine"')
        rels = 'xl/worksheets/_rels/sheet{}.xml.rels'
        self[rels.format(8)] = self[rels.format(2)].replace('table1.xml', 'table3.xml')
        self._put('xl/workbook.xml', '</sheets>', f'<sheet name="{name}" sheetId="8" r:id="rId99"/>')
        self._put('xl/_rels/workbook.xml.rels', '</Relationships>',
                  '<Relationship Id="rId99" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"'
                  ' Target="worksheets/sheet8.xml"/>')
        for part, like in ((sheet, 'xl/worksheets/sheet2.xml'), (table, 'xl/tables/table1.xml')):
            same = re.search(rf'<Override PartName="/{like}"[^>]*>', self['[Content_Types].xml'])[0]
            self._put('[Content_Types].xml', '</Types>', same.replace(like, part))
        return sheet, table

    def _put(self, part, before, xml):
        self[part] = self[part].replace(before, xml + before)

    def _photo_parts(self):
        """Фото в ячейках (Excel 365: «Поместить в ячейку»): значение ячейки → запись → связь → файл."""
        head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        ms, n = 'http://schemas.microsoft.com/office/spreadsheetml', len(self.images)
        office = 'http://schemas.openxmlformats.org'
        if not n:                             # фото нет — и служебных частей для них быть не должно
            for part in [p for p in self if p.startswith('xl/richData/')]:
                del self[part]
            for part in ('[Content_Types].xml', 'xl/_rels/workbook.xml.rels'):
                self[part] = re.sub(r'<(?:Override|Relationship) [^>]*(?:richData/|metadata\.xml)[^>]*>', '', self[part])
            return
        self['xl/richData/rdrichvalue.xml'] = (
            f'{head}<rvData xmlns="{ms}/2017/richdata" count="{n}">'
            + ''.join(f'<rv s="0"><v>{i}</v><v>5</v></rv>' for i in range(n)) + '</rvData>')
        self['xl/richData/richValueRel.xml'] = (
            f'{head}<richValueRels xmlns="{ms}/2022/richvaluerel" xmlns:r="{office}/officeDocument/2006/relationships">'
            + ''.join(f'<rel r:id="rId{i}"/>' for i in range(1, n + 1)) + '</richValueRels>')
        self['xl/richData/_rels/richValueRel.xml.rels'] = (
            f'{head}<Relationships xmlns="{office}/package/2006/relationships">' + ''.join(
                f'<Relationship Id="rId{i}" Type="{office}/officeDocument/2006/relationships/image" Target="../media/image{i}.jpeg"/>'
                for i in range(1, n + 1)) + '</Relationships>')
        self['xl/metadata.xml'] = (
            f'{head}<metadata xmlns="{office}/spreadsheetml/2006/main" xmlns:xlrd="{ms}/2017/richdata"><metadataTypes count="1">'
            '<metadataType name="XLRICHVALUE" minSupportedVersion="120000" copy="1" pasteAll="1" pasteValues="1" merge="1"'
            ' splitFirst="1" rowColShift="1" clearFormats="1" clearComments="1" assign="1" coerce="1"/></metadataTypes>'
            f'<futureMetadata name="XLRICHVALUE" count="{n}">' + ''.join(
                '<bk><extLst><ext uri="{3e2802c4-a4d2-4d8b-9148-e3be6c30e623}">' f'<xlrd:rvb i="{i}"/></ext></extLst></bk>'
                for i in range(n))
            + f'</futureMetadata><valueMetadata count="{n}">' + ''.join(f'<bk><rc t="1" v="{i}"/></bk>' for i in range(n))
            + '</valueMetadata></metadata>')

    def data(self):
        self._photo_parts()
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, xml in self.items():
                z.writestr(name, xml)
            for i, img in enumerate(self.images, 1):
                z.writestr(f'xl/media/image{i}.jpeg', img, zipfile.ZIP_STORED)
        return out.getvalue()


def _row(rec, fl):
    """Запись журнала → строка реестра."""
    at = dt.datetime.fromisoformat(rec['created_at'])
    stud = str(rec['stud'] or '')
    station = rec['station'] or ''
    return {'at': at, 'timed': len(rec['created_at']) > 10,        # у прошлых недель из Excel времени может не быть
            'week': week_key(at.date()), 'vin': str(rec['vin_key'] or '')[-4:], 'model': rec['model'] or '',
            'category_label': CATEGORIES.get(rec['category'], ''),
            'source': probable_source(rec['category'], 'FL' if fl else None, rec.get('probable_source')),
            'station': STATION_LABEL.get(station, station), 'stud': int(stud) if stud.isdigit() else stud, 'count': rec.get('qty', 1),
            'operator': (rec['operator'] or '').split(' ')[0], 'photo': rec['photo']}     # в реестре — только фамилия


def build(records, today=None, volumes=None, weeks=None):
    """Книга Excel (bytes). records — записи журнала: id, created_at, vin_key, model, category, line
    (FL / TRIM / None), probable_source (код или None), station, stud, operator, photo (путь к файлу или None),
    qty — сколько шпилек в записи (нет — одна; больше бывает у прошлых недель из Excel).
    volumes — объём производства, если известен: {'TRIM': {'2026-W50': 548}, 'FL': {…}}.
    weeks — выгрузить только эти недели (parse_weeks), можно вразбивку; None — весь журнал."""
    today = today or dt.date.today()
    records = sorted(records, key=lambda r: (r['created_at'], r['id']))
    book = _Book()

    def chosen(rows):
        return rows if weeks is None else [r for r in rows if r['week'] in weeks]

    lost = chosen([_row(r, False) for r in records if r['line'] not in ('TRIM', 'FL')])
    if lost:
        _register(book, _Line(False), lost, *book.add_register(NO_LINE))
    for code in ('TRIM', 'FL'):
        ln = _Line(code == 'FL')
        every = [_row(r, ln.fl) for r in records if r['line'] == code]
        rows = chosen(every)
        _register(book, ln, rows, ln.sheets[0], ln.table)
        cols = weeks or weeks_between(min((r['at'].date() for r in rows), default=today), today)
        grid, blocks = _weekly(book, ln, rows, cols, (volumes or {}).get(code, {}), every if weeks else None)
        _dashboard(book, ln, cols, grid, blocks, today)
    return book.data()
