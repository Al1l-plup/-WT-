"""Чек-лист причин из Excel цеха → migrations/data/0046_defect_causes.json.

    python scripts/causes_from_excel.py "<файл.xlsx>"            # проверить и показать отличия
    python scripts/causes_from_excel.py "<файл.xlsx>" --write    # записать JSON

Лист «Причины»: № | Отдел | 4M | Причина | Объяснение | Что сделать | Кто устраняет | Куда | коды ✔…
№ — id причины на сайте: по нему строка сопоставляется со справочником, ответы прошлых карточек не
теряются. Пустой № — новая причина, получает следующий номер; номера убранных заново не выдаются.
Столбец NA не читаем: это не дефект (у УЗК нет доступа к точке). Причина только с NA пропускается.
Ошибка в любой строке — ничего не пишем. Сам Excel в репозиторий не кладём (он публичный).
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.constants import NOT_DEFECT_CODES  # noqa: E402

DATA = ROOT / 'migrations' / 'data' / '0046_defect_causes.json'
FIELDS = ['no', 'dept', 'grp', 'position', 'text', 'codes', 'fix', 'to_dept', 'hint', 'why', 'other']
HEAD, FIRST_CODE = 6, 9                          # строка заголовков; столбец первого кода
DEPTS = ('Производство', 'WeldTeam', 'ИТО')      # ОТО причины не рассматривает
TARGETS = (*DEPTS, 'ОТО')
GROUPS = ('Man', 'Machine', 'Method', 'Material')
FIX = {'На месте': 'here', 'Сначала на месте': 'try', 'Сразу передать': 'pass'}
OTHER, BY_ROUTE, LAST_DRAFT_NO = 'Другое', 'Дальше по маршруту', 53


def _s(v):
    return ' '.join(str(v).split()) if v is not None else ''


def parse(ws, last_no=LAST_DRAFT_NO):
    """Лист «Причины» → (строки по FIELDS, ошибки)."""
    codes = [_s(ws.cell(HEAD, c).value) for c in range(FIRST_CODE, ws.max_column + 1)]
    codes = codes[:next((i for i, c in enumerate(codes) if not (c.isascii() and c.isupper())), len(codes))]
    defects = [c for c in codes if c not in NOT_DEFECT_CODES]
    rows, errors, seen, position = [], [], set(), {}
    for r in range(HEAD + 1, ws.max_row + 1):
        no, dept, grp, text, why, hint, fix_txt, to = (_s(ws.cell(r, c).value) for c in range(1, 9))
        marks = [c for i, c in enumerate(codes) if _s(ws.cell(r, FIRST_CODE + i).value)]
        if not (text or marks) or (marks and NOT_DEFECT_CODES.issuperset(marks)):
            continue
        marks = [c for c in marks if c not in NOT_DEFECT_CODES]
        def bad(msg, row=r):
            errors.append(f'строка {row}: {msg}')
        if no:
            no = int(float(no))
        else:
            last_no += 1
            no = last_no
        fix = next((v for k, v in FIX.items() if fix_txt.startswith(k)), None)
        target = None if to in ('', '—', '-', BY_ROUTE) else to
        if no in seen:
            bad(f'№{no} повторяется')
        if not text:
            bad('нет текста причины')
        if dept not in DEPTS:
            bad(f'отдел «{dept}» — нужен один из: {", ".join(DEPTS)}')
        if grp not in GROUPS:
            bad(f'4M «{grp}»')
        if not marks:
            bad('нет ни одной ✔')
        if not fix:
            bad(f'кто устраняет — «{fix_txt}»')
        if target and target not in TARGETS:
            bad(f'куда — «{to}»')
        if fix == 'here' and target:
            bad(f'«На месте», но указано куда: {to}')
        if fix == 'try' and not target and to != BY_ROUTE:
            bad('не указано, куда передать')
        if fix == 'pass' and target in (None, 'ОТО'):
            bad('«Сразу передать» — нужен отдел; для ОТО всегда есть «Исправили»')
        if target == dept:
            bad('передаёт сам себе')
        seen.add(no)
        position[dept] = position.get(dept, 0) + 1
        rows.append([no, dept, grp, position[dept], text, '*' if marks == defects else ','.join(marks),
                     fix, target, hint or None, why or None, int(text == OTHER)])
    for d in DEPTS:
        own = [x for x in rows if x[1] == d]
        if not own or not own[-1][10] or own[-1][5] != '*':
            errors.append(f'{d}: последним должно быть «{OTHER}» со всеми кодами')
    return rows, errors


def diff(old, new):
    a, b = ({x[0]: dict(zip(FIELDS, x, strict=True)) for x in rows} for rows in (old, new))
    out = [f'− №{n} {a[n]["dept"]}: {a[n]["text"]}' for n in a if n not in b]
    for n, x in b.items():
        if n not in a:
            out.append(f'+ №{n} {x["dept"]}: {x["text"]}')
        else:
            out += [f'~ №{n} {k}: {a[n][k]!r} → {x[k]!r}' for k in FIELDS if a[n][k] != x[k]]
    return out


def main():
    from openpyxl import load_workbook
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('xlsx')
    ap.add_argument('--write', action='store_true')
    args = ap.parse_args()
    data = json.loads(DATA.read_text(encoding='utf-8'))
    old = data['causes'] if data['fields'] == FIELDS else []
    rows, errors = parse(load_workbook(args.xlsx, data_only=True)['Причины'],
                         max([LAST_DRAFT_NO, *(x[0] for x in old)]))
    if errors:
        sys.exit('Не записано:\n' + '\n'.join(errors))
    print('\n'.join(diff(old, rows)) or 'Отличий от сайта нет')
    print(f'Причин: {len(rows)} — ' + ', '.join(f'{d} {sum(x[1] == d for x in rows)}' for d in DEPTS))
    if args.write:
        body = ',\n'.join('  ' + json.dumps(x, ensure_ascii=False) for x in rows)
        head = json.dumps({'source': data['source'], 'fields': FIELDS}, ensure_ascii=False, indent=1)[:-2]
        DATA.write_text(f'{head},\n "causes": [\n{body}\n ]\n}}\n', encoding='utf-8', newline='\n')
        print('Записано:', DATA.name)


if __name__ == '__main__':
    main()
