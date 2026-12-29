"""Прошлые недели «Шпилек» из реестра цеха (Excel, «Stud Defect Register»).

Цех вёл реестр до сайта и ещё несколько недель рядом с ним, поэтому часть дефектов есть и там, и там.
POST /api/studs/history добавляет только те записи реестра, которых на сайте нет:

1. read_register — строки листов «Реестр дефектов» (GA) и «Реестр дефектов FL» (BS), как в Excel, и объём
   производства из WEEKLY ANALYSIS;
2. compare — сверка каждой строки с записями сайта и с уже загруженным; одна запись сайта закрывает одну строку,
   поэтому дефектов за неделю на сайте столько же, сколько в Excel (повторы самого реестра — тоже записи);
3. photos — фото из столбца «Изображение» добавленных строк (и загруженных раньше без фото);
4. загруженное лежит отдельно (stud_history) словами реестра, рабочие коды выводятся при чтении (rows).

В реестре VIN — последние 3–6 цифр, а номер шпильки иногда записан с ошибкой: при сверке недели W51 у 17 записей
из 68 он отличался от сайта. Поэтому «та же машина, тот же день, но другой номер» — не новая запись, а «похожая»:
её показывают человеку и без него не добавляют.
"""
import datetime as dt
import hashlib
import posixpath
import re
import zipfile
import zlib
from collections import Counter, defaultdict
from xml.etree import ElementTree

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from app import studs as st

# столбец реестра → начало его заголовка
COLUMNS = {'reg_no': '№', 'vin': 'vin', 'model': 'модель', 'day': 'дата выявления', 'time': 'время выявления',
           'category': 'категория', 'source': 'предполагаемый источник', 'station': 'расположение',
           'qty': 'количество', 'operator': 'исполнитель', 'stud': 'номер шпильки', 'photo': 'изображение'}
NEEDED = ('vin', 'model', 'day', 'category', 'station', 'qty', 'stud')
LINE_OF = {'': 'TRIM', 'GA': 'TRIM', 'TRIM': 'TRIM', 'FL': 'FL', 'BS': 'FL'}        # хвост названия листа → участок
FIELDS = ('line', 'reg_no', 'day', 'time', 'vin', 'model', 'category', 'source', 'station', 'qty', 'operator', 'stud')
SAME_DAYS = 3              # та же шпилька той же машины: в Excel могли вписать после выходных
NEAR_DAYS = 1              # та же машина, но номер другой
IMAGE_KEY = '_rvRel:LocalImageIdentifier'       # так Excel называет картинку внутри ячейки
CATEGORY_WORDS = {'сломан': 'broken', 'отсутств': 'missing', 'сорван': 'torn', 'погнут': 'bent', 'смещ': 'shifted',
                  'непровар': 'stick'}


class BadRegister(ValueError):
    """Файл не похож на реестр цеха — текст для человека."""


# ── рабочие коды из слов реестра ────────────────────────────────────────────

def category_code(text):
    t = str(text or '').strip().lower()
    return next((code for word, code in CATEGORY_WORDS.items() if t.startswith(word)), None)


def source_code(text):
    t = str(text or '').strip().lower()
    return next((code for code, label in st.PROBABLE_SOURCES.items() if label.lower() == t), None)


def station_code(text):
    t = str(text or '').strip().upper()
    return 'UNDERBODY' if t == 'UB' else t or None


# ── чтение файла ────────────────────────────────────────────────────────────

def _text(v):
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return re.sub(r'\s+', ' ', str(v)).strip() if v is not None else ''


def _day(v):
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    m = re.fullmatch(r'(\d{1,2})\.(\d{1,2})\.(\d{4})', _text(v))
    try:
        return dt.date(int(m[3]), int(m[2]), int(m[1])).isoformat() if m else None
    except ValueError:
        return None


def _sheets(wb, name):
    """Листы участков: «Реестр дефектов», «… FL» и как их зовёт выгрузка сайта — «… GA», «… BS»."""
    for ws in wb.worksheets:
        title = ws.title.strip()
        tail = title[len(name):].strip().upper()
        if title.lower().startswith(name.lower()) and tail in LINE_OF:
            yield LINE_OF[tail], ws


def _register_rows(line, ws):
    it = ws.iter_rows(values_only=True)
    head = [_text(h).lower() for h in next(it, ())]
    col = {k: next((i for i, h in enumerate(head) if h.startswith(start)), None) for k, start in COLUMNS.items()}
    if any(col[k] is None for k in NEEDED):
        raise BadRegister(f'На листе «{ws.title}» другие столбцы — нужен реестр цеха (Stud Defect Register)')
    for n, cells in enumerate(it, 2):
        v = {k: cells[i] if i is not None and i < len(cells) else None for k, i in col.items()}
        if not (_text(v['vin']) or _text(v['model']) or v['day']):
            continue                                          # заготовленная пустая строка таблицы
        row = {k: _text(v[k]) or None for k in FIELDS if k not in ('line', 'day', 'time', 'qty')}
        qty = v['qty'] if isinstance(v['qty'], int | float) else 1
        cell = f'{get_column_letter(col["photo"] + 1)}{n}' if col['photo'] is not None else None
        yield {**row, 'line': line, 'ref': f'{line}:{n}', 'photo_cell': cell and (ws.title, cell), 'day': _day(v['day']), 'qty': int(qty),
               'time': v['time'].strftime('%H:%M') if isinstance(v['time'], dt.time | dt.datetime) else None}


def _volumes(line, ws, weeks):
    """Объём производства листа WEEKLY ANALYSIS: {'2026-W50': 548}. В шапке недели без года — год по записям."""
    head, out = {}, {}
    for cells in ws.iter_rows(values_only=True, max_row=10):
        if not cells:
            continue
        name = _text(cells[0]).lower().replace('ё', 'е')
        if name == 'показатель':
            head = {i: m[1] for i, c in enumerate(cells) if (m := re.match(r'W(\d\d)\b', _text(c)))}
        elif name.startswith('объем производства'):
            for i, w in head.items():
                week = next((k for k in sorted(weeks, reverse=True) if k.endswith('-W' + w)), None)
                v = cells[i] if i < len(cells) else None
                if week and isinstance(v, int | float) and 0 < v <= st.VOLUME_MAX:
                    out[week] = int(v)
    return {(line, w): v for w, v in out.items()}


def week_key(day):
    y, w, _ = dt.date.fromisoformat(day[:10]).isocalendar()
    return f'{y}-W{w:02d}'


def read_register(file):
    """(строки, объём {(участок, неделя): кузовов}, пропущенные [(строка, почему)]) из файла реестра."""
    try:
        wb = load_workbook(file, read_only=True, data_only=True)
    except BadRegister:
        raise                                                 # файл по ссылке (stud_link): что случилось, уже сказано
    except Exception as e:  # noqa: BLE001 — битый, защищённый или не тот файл: openpyxl бросает что угодно
        raise BadRegister('Файл не открывается — нужен реестр цеха в формате .xlsx без пароля') from e
    try:
        sheets = list(_sheets(wb, 'Реестр дефектов'))
        if not sheets:
            raise BadRegister('В файле нет листа «Реестр дефектов» — выберите реестр цеха (Stud Defect Register)')
        rows, skipped = [], []
        for line, ws in sheets:
            for r in _register_rows(line, ws):
                why = 'нет даты' if not r['day'] else 'количество — 0' if r['qty'] < 1 else None
                if why:
                    skipped.append((r, why))
                else:
                    rows.append(r)
        volumes = {}
        for line, ws in _sheets(wb, 'WEEKLY ANALYSIS'):
            volumes |= _volumes(line, ws, {week_key(r['day']) for r in rows if r['line'] == line})
        return rows, volumes, skipped
    finally:
        wb.close()


def stamp(rows):
    """Отпечаток строк реестра с их местом в файле: другой — файл между сверкой и записью изменили."""
    return hashlib.sha256(repr([(r['ref'], *(r[k] for k in FIELDS)) for r in rows]).encode()).hexdigest()[:16]


# ── фото ────────────────────────────────────────────────────────────────────

_MAIN = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_RID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'


def _tag(el):
    return el.tag.rsplit('}', 1)[-1]


def _find(root, tag):
    return [el for el in root.iter() if _tag(el) == tag]


def _rels(z, part):
    """Связи части файла: {id: путь другой части}."""
    folder, name = posixpath.split(part)
    root = ElementTree.fromstring(z.read(f'{folder}/_rels/{name}.rels'))
    return {r.get('Id'): posixpath.normpath(posixpath.join('/' + folder, r.get('Target'))).lstrip('/') for r in root}


def _cell_images(z):
    """Картинка по номеру значения ячейки (vm, с единицы) — Excel 365, «Поместить в ячейку»: номер → вид значения и его
    место (metadata.xml) → запись (rdrichvalue) → связь (richValueRel) → файл. Не картинка — None."""
    meta = ElementTree.fromstring(z.read('xl/metadata.xml'))
    types = [t.get('name') for t in _find(meta, 'metadataType')]
    blocks = next(f for f in _find(meta, 'futureMetadata') if f.get('name') == 'XLRICHVALUE')
    records = [int(_find(b, 'rvb')[0].get('i')) for b in blocks if _tag(b) == 'bk']
    values = _find(ElementTree.fromstring(z.read('xl/richData/rdrichvalue.xml')), 'rv')
    keys = [[k.get('n') for k in _find(s, 'k')]
            for s in _find(ElementTree.fromstring(z.read('xl/richData/rdrichvaluestructure.xml')), 's')]
    links = _find(ElementTree.fromstring(z.read('xl/richData/richValueRel.xml')), 'rel')
    files = _rels(z, 'xl/richData/richValueRel.xml')
    out = []
    for block in next((b for b in meta if _tag(b) == 'valueMetadata'), ()):
        kind, place = (int(block[0].get(k)) for k in ('t', 'v'))
        value = values[records[place]] if types[kind - 1] == 'XLRICHVALUE' else None
        names = keys[int(value.get('s'))] if value is not None else []
        if IMAGE_KEY in names:
            out.append(files.get(links[int(value[names.index(IMAGE_KEY)].text)].get(_RID)))
        else:
            out.append(None)
    return out


def photos(file, rows, read=True):
    """{ref: картинка (bytes)} — фото строк rows из столбца «Изображение»; read=False — только их места, сами фото не
    читаем: для сверки нужно их число. Фото — дополнение к записи: части файла с ними устроены не так, как мы знаем, —
    записи загружаются без фото."""
    wanted = defaultdict(dict)
    for r in rows:
        if r['photo_cell']:
            sheet, cell = r['photo_cell']
            wanted[sheet][cell] = r['ref']
    out = {}
    if not wanted:
        return out
    try:
        with zipfile.ZipFile(file) as z:
            if 'xl/richData/rdrichvalue.xml' not in z.namelist():
                return out
            images, parts = _cell_images(z), _rels(z, 'xl/workbook.xml')
            for sheet in _find(ElementTree.fromstring(z.read('xl/workbook.xml')), 'sheet'):
                refs = wanted.get(sheet.get('name'))
                if not refs:
                    continue
                with z.open(parts[sheet.get(_RID)]) as part:
                    for _, c in ElementTree.iterparse(part):
                        if c.tag == _MAIN + 'c':
                            image = images[int(c.get('vm')) - 1] if c.get('vm') and c.get('r') in refs else None
                            if image:
                                out[refs[c.get('r')]] = image
                        elif c.tag == _MAIN + 'row':
                            c.clear()
            if read:
                if hasattr(file, 'prefetch'):                 # файл по ссылке: фото — все разом, а не по одному
                    places = [z.getinfo(name) for name in set(out.values())]
                    file.prefetch([(i.header_offset, i.header_offset + i.compress_size + 512) for i in places])
                out = {ref: z.read(name) for ref, name in out.items()}
    except BadRegister:
        raise
    except (zipfile.BadZipFile, zlib.error, ElementTree.ParseError, KeyError, IndexError, ValueError, TypeError, StopIteration):
        return {}
    return out


# ── сверка с сайтом ─────────────────────────────────────────────────────────

def _stud(v):
    return str(v or '').strip().rstrip('?*')


def _raw(r):
    """Строка реестра целиком, без «№»: его меняет любая вставленная выше строка. Вид дефекта — кодом: подпись в
    Excel правят («Отсутствует / Missing» → «Отсутствует / Missing / Missing»), а запись та же."""
    return (*(r[k] for k in FIELDS if k not in ('reg_no', 'category')), category_code(r['category']) or r['category'])


def compare(rows, known, today):
    """Каждой строке реестра — status:
    later   — текущая неделя, её ведёт сайт;
    loaded  — уже загружена из Excel (match — загруженная запись);
    same    — есть на сайте: та же машина и шпилька (или номера в Excel нет, а вид дефекта тот же);
    similar — решает человек (match — запись сайта): та же машина в тот же день, но номер шпильки другой;
    new     — на сайте нет. Повтор (та же шпилька ещё раз — второй строкой или на другом листе, GA и BS) — тоже new:
              иначе дефектов за неделю на сайте меньше, чем в Excel.
    known — записи сайта и загруженное: vin, day, stud, category, model, station, line (None — участок не задан),
    excel (загружено из Excel). Одна запись закрывает одну строку: пять дефектов машины — пять записей."""
    monday = (today - dt.timedelta(days=today.weekday())).isoformat()
    by_vin, by_day, raw = defaultdict(list), defaultdict(list), defaultdict(list)
    for k in known:
        k = {**k, 'vin': st.vin_key(k['vin']), 'stud': _stud(k['stud']), 'date': dt.date.fromisoformat(k['day']), 'free': True}
        by_vin[k['vin'][-3:]].append(k)
        by_day[k['day']].append(k)
        if k.get('excel'):
            raw[_raw(k['excel'])].append(k)
    out = []
    for r in rows:
        r = {**r, 'status': 'later' if r['day'] >= monday else None, 'match': None}
        r['_'] = {'vin': st.vin_key(r['vin']), 'stud': _stud(r['stud']), 'date': dt.date.fromisoformat(r['day']),
                  'category': category_code(r['category']), 'station': station_code(r['station'])}
        out.append(r)

    def days(k, w):
        return abs((k['date'] - w['date']).days)

    def car(r, k, w):
        """Та же машина и участок: VIN в реестре — последние цифры полного."""
        return bool(w['vin']) and k['vin'].endswith(w['vin']) and k['line'] in (None, r['line'])

    def model(r, k):
        return not r['model'] or not k['model'] or r['model'] == k['model']

    # от точного совпадения к похожему: точная пара не должна достаться похожей строке
    rules = [
        ('same', lambda r, k, w: car(r, k, w) and w['stud'] and k['stud'] == w['stud'] and not days(k, w)),
        ('same', lambda r, k, w: car(r, k, w) and w['stud'] and k['stud'] == w['stud'] and days(k, w) <= SAME_DAYS),
        ('same', lambda r, k, w: car(r, k, w) and not w['stud'] and k['category'] == w['category'] and days(k, w) <= NEAR_DAYS),
        ('similar', lambda r, k, w: car(r, k, w) and model(r, k) and days(k, w) <= NEAR_DAYS),
        ('similar', lambda r, k, w: not w['vin'] and w['stud'] and k['stud'] == w['stud'] and model(r, k)
         and k['line'] in (None, r['line']) and not days(k, w)),
    ]
    for own in (True, False):                                 # одинаковые строки (повторы) — сначала каждая со своим «№»
        for r in out:
            hit = next((k for k in raw[_raw(r)] if k['free'] and (not own or k['excel']['reg_no'] == r['reg_no'])), None) \
                if not r['status'] else None
            if hit:
                hit['free'], r['status'], r['match'] = False, 'loaded', hit
    for status, fits in rules:
        for r in out:
            if r['status']:
                continue
            w = r['_']
            pool = by_vin[w['vin'][-3:]] if w['vin'] else by_day[r['day']]
            hits = [k for k in pool if k['free'] and fits(r, k, w)]
            if hits:
                k = min(hits, key=lambda k: (days(k, w), k['category'] != w['category'], k['station'] != w['station']))
                k['free'] = False
                # в строке реестра несколько шпилек, а запись сайта — одна: сколько лишних, решает человек
                r['status'], r['match'] = 'similar' if r['qty'] > 1 else status, k
    for r in out:
        del r['_']
        r['status'] = r['status'] or 'new'
    return out


def by_week(rows):
    """Итог сверки по неделям: [{week, line, total, new, same, loaded, similar}] — в дефектах (сумма количества)."""
    sums = defaultdict(Counter)
    for r in rows:
        if r['status'] != 'later':
            sums[week_key(r['day']), r['line']][r['status']] += r['qty']
    return [{'week': w, 'line': line, 'total': sum(c.values()), **{s: c[s] for s in ('new', 'same', 'loaded', 'similar')}}
            for (w, line), c in sorted(sums.items(), key=lambda x: (x[0][0], x[0][1] == 'FL'), reverse=True)]


# ── база ────────────────────────────────────────────────────────────────────

def save(db, rows, loaded_at, uid, names):
    """names — {ref: имя файла фото}; у строк без фото его нет."""
    cols = (*FIELDS, 'photo', 'loaded_at', 'loaded_by')
    db.executemany(f'INSERT INTO stud_history ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
                   [(*(r[k] for k in FIELDS), names.get(r['ref']), loaded_at, uid) for r in rows])


def rows(db, date_from=None, date_to=None):
    """Загруженные записи с рабочими кодами — теми же, что у записей сайта. created_at без времени, если его нет
    в реестре: «2026-12-18»; raw — строка, как она лежит в базе. supplier — строка листа GA без номера шпильки с
    источником «Поставщик/Китай» (решение 2026-12-22): в «Журнале» она на вкладке «Шпильки поставщика». Одного «номера
    нет» мало: в W43–W45 номера не записывали совсем."""
    where, args = [], []
    for cond, value in (('h.day >= ?', date_from), ('h.day <= ?', date_to)):
        if value:
            where.append(cond)
            args.append(value)
    out = []
    for r in db.execute('SELECT h.* FROM stud_history h' + (' WHERE ' + ' AND '.join(where) if where else '')
                        + ' ORDER BY h.day, h.id', args):
        raw = dict(r)
        source = source_code(raw['source'])
        out.append({'id': raw['id'], 'raw': raw, 'line': raw['line'], 'day': raw['day'], 'qty': raw['qty'],
                    'created_at': raw['day'] + (f'T{raw["time"]}:00' if raw['time'] else ''),
                    'vin': raw['vin'] or '', 'vin_key': st.vin_key(raw['vin']), 'model': raw['model'],
                    'stud': raw['stud'] or '', 'station': station_code(raw['station']),
                    'category': category_code(raw['category']), 'probable_source': source,
                    'supplier': raw['line'] == 'TRIM' and not raw['stud'] and source == 'supplier',
                    'operator': raw['operator'] or ''})
    return out
