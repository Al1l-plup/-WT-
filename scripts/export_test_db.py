"""Срез дефектов с сервера цеха — проверить новое на настоящих дефектах, без фото.

Запуск на сервере (только стандартная библиотека Python, рабочую базу только читает):

    C:\\WeldTeam\\.venv\\Scripts\\python.exe export_test_db.py            # 20 ганов
    C:\\WeldTeam\\.venv\\Scripts\\python.exe export_test_db.py --guns 40  # ганов побольше

Срез: открытые карточки N самых нагруженных ганов (по умолчанию 20) со всей историей — этапы,
выявления, записи о фото, взятия в работу. Сотрудники — только фамилия, имя и отдел. Срез — текст:
кладётся в буфер обмена (переносится через Ctrl+C / Ctrl+V удалённого рабочего стола, файл не нужен)
и на рабочий стол (.txt). Дома песочница забирает его из буфера:
    python scripts/qa_server.py --paste
— копия локальной базы, где дефекты заменены срезом, фото — заглушками «какое фото здесь должно быть».

Не коммитить: срез — данные цеха (репозиторий публичный).
"""
import argparse
import base64
import hashlib
import json
import lzma
import re
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_DB = Path(r'C:\WeldTeam\data\welding_shop.db')

# ── срез: открытые карточки самых нагруженных ганов ──────────────────────────
OPEN = ('registered', 'in_work', 'in_review', 'at_oto', 'pending_otk', 'unresolved')
SAMPLE_TABLES = ('defects', 'defect_stage', 'defect_occurrence', 'defect_photo', 'defect_claim', 'defect_stage_cause')
WORKER_COLS = {'defects': ('worker_register_id', 'assigned_worker_id', 'worker_solve_id'),
               'defect_stage': ('actor_id',), 'defect_occurrence': ('registered_by',),
               'defect_photo': ('uploaded_by',), 'defect_claim': ('worker_id',), 'defect_stage_cause': ('worker_id',)}
HEADER = 'WELDTEAM-TEST-SAMPLE'
_HEAD_RE = re.compile(HEADER + r' v1 bytes=(\d+) sha256=([0-9a-f]{64})')


def _tables(con):
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _in(con, sql, ids, *params):
    return con.execute(sql, (json.dumps(sorted(ids)), *params)).fetchall()


def build_sample(con, guns=20):
    """Срез: открытые карточки `guns` ганов с наибольшим числом открытых (None — всех) + вся история
    этих карточек и справочные ключи (сотрудники, ганы, модели, точки, станции) для сверки дома."""
    tables = _tables(con)
    ph = ','.join('?' * len(OPEN))
    lim = '' if guns is None else ' LIMIT ?'
    top = [r[0] for r in con.execute(
        f"""SELECT gun_id FROM defects WHERE gun_id IS NOT NULL AND COALESCE(status, 'registered') IN ({ph})
            GROUP BY gun_id ORDER BY COUNT(*) DESC, gun_id{lim}""", (*OPEN, *(() if guns is None else (guns,))))]
    ids = [r[0] for r in _in(con, f"""SELECT UniqueID FROM defects WHERE gun_id IN (SELECT value FROM json_each(?))
                                      AND COALESCE(status, 'registered') IN ({ph})""", top, *OPEN)]
    ver = con.execute('SELECT version_num FROM alembic_version').fetchone() if 'alembic_version' in tables else None
    out = {'version': 1, 'created': datetime.now().isoformat(timespec='seconds'), 'alembic': ver and ver[0],
           'guns_top': len(top), 'tables': {}}
    for t in SAMPLE_TABLES:
        if t not in tables:
            continue
        key = 'UniqueID' if t == 'defects' else 'defect_id'
        cur = con.execute(f'SELECT * FROM "{t}" WHERE "{key}" IN (SELECT value FROM json_each(?)) ORDER BY UniqueID',
                          (json.dumps(ids),))
        out['tables'][t] = {'columns': [d[0] for d in cur.description], 'rows': [list(r) for r in cur]}

    def ref(table, col):
        t = out['tables'].get(table)
        if not t or col not in t['columns']:
            return set()
        i = t['columns'].index(col)
        return {r[i] for r in t['rows'] if r[i] is not None}

    wids = set().union(*(ref(t, c) for t, cs in WORKER_COLS.items() for c in cs))
    out['workers'] = [list(r) for r in _in(con, """SELECT UniqueID, surname, name, department, is_active FROM worker
                                                  WHERE UniqueID IN (SELECT value FROM json_each(?))""", wids)]
    out['guns'] = [list(r) for r in _in(con, """SELECT UniqueID, g_num, gun_type FROM gun
                                               WHERE UniqueID IN (SELECT value FROM json_each(?))""", ref('defects', 'gun_id'))]
    mids = ref('defects', 'snap_model_id') | ref('defects', 'manual_model_id')
    out['models'] = [list(r) for r in _in(con, """SELECT UniqueID, model_code FROM model
                                                 WHERE UniqueID IN (SELECT value FROM json_each(?))""", mids)]
    sids = ref('defects', 'spot_id') | ref('defects', 'auto_created_spot_id')
    out['spots'] = [list(r) for r in _in(con, """SELECT s.UniqueID, s.spot_number, m.model_code FROM spot s
                                                LEFT JOIN model m ON m.UniqueID = s.model_id
                                                WHERE s.UniqueID IN (SELECT value FROM json_each(?))""", sids)]
    out['stations'] = [list(r) for r in _in(con, """SELECT UniqueID, station_name FROM station
                                                   WHERE UniqueID IN (SELECT value FROM json_each(?))""",
                                            ref('defects', 'snap_station_id'))] if 'station' in tables else []
    return out


def encode_sample(data):
    """Срез → текст для буфера обмена: заголовок (размер, SHA-256) + base64 сжатого JSON + END."""
    payload = lzma.compress(json.dumps(data, ensure_ascii=False).encode('utf-8'), preset=9)
    b64 = base64.b64encode(payload).decode('ascii')
    lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]
    return (f'{HEADER} v1 bytes={len(payload)} sha256={hashlib.sha256(payload).hexdigest()}\n'
            + '\n'.join(lines) + '\nEND\n')


def decode_sample(text):
    """Текст из буфера обмена → срез. Неполный или чужой текст — ValueError с понятной причиной."""
    text = text or ''
    m = _HEAD_RE.search(text)
    if not m:
        raise ValueError('В буфере обмена нет среза WeldTeam — на сервере выполните команду выгрузки ещё раз')
    body = text[m.end():]
    end = body.find('END')
    if end < 0:
        raise ValueError('Срез скопирован не целиком (нет конца) — скопируйте ещё раз')
    raw = re.sub(r'[^A-Za-z0-9+/=]', '', body[:end])
    try:
        payload = base64.b64decode(raw, validate=True)
    except ValueError:
        raise ValueError('Срез повреждён при копировании — скопируйте ещё раз') from None
    size, sha = int(m.group(1)), m.group(2)
    if len(payload) != size or hashlib.sha256(payload).hexdigest() != sha:
        raise ValueError(f'Срез скопирован не целиком: получено {len(payload)} из {size} байт — скопируйте ещё раз')
    return json.loads(lzma.decompress(payload).decode('utf-8'))


def to_clipboard(text):
    """Положить текст в буфер обмена Windows (clip.exe). → True, если получилось."""
    try:
        subprocess.run(['clip'], input=text.encode('ascii'), check=True, timeout=60)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _desktop():
    d = Path.home() / 'Desktop'
    return d if d.is_dir() else Path.home()


def main(argv=None):
    p = argparse.ArgumentParser(description='Срез открытых дефектов с сервера — в буфер обмена и в файл')
    p.add_argument('--db', default=str(DEFAULT_DB), help=f'рабочая база (по умолчанию {DEFAULT_DB})')
    p.add_argument('--out', default=None, help='куда положить файл (по умолчанию — рабочий стол)')
    p.add_argument('--guns', type=int, default=20, help='сколько самых нагруженных ганов взять (по умолчанию 20)')
    p.add_argument('--all-open', action='store_true', help='все открытые карточки всех ганов')
    p.add_argument('--no-clipboard', action='store_true', help='срез только в файл, буфер обмена не трогать')
    args = p.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:  # noqa: BLE001 — старый поток: не критично
        pass
    out_dir = Path(args.out) if args.out else _desktop()
    db = Path(args.db)
    if not db.is_file():
        raise SystemExit(f'Нет базы: {db}')
    con = sqlite3.connect(f'{db.resolve().as_uri()}?mode=ro', uri=True)
    try:
        data = build_sample(con, None if args.all_open else args.guns)
    finally:
        con.close()
    text = encode_sample(data)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f'WeldTeam_test_sample_{datetime.now():%Y-%m-%d_%H%M}.txt'
    path.write_text(text, encoding='ascii')
    n = {t: len(v['rows']) for t, v in data['tables'].items()}
    print(f'Срез: ганов {data["guns_top"]}, карточек {n.get("defects", 0)}, этапов {n.get("defect_stage", 0)}, '
          f'фото {n.get("defect_photo", 0)} (без файлов), сотрудников {len(data["workers"])}')
    print('Размер текста: %.0f КБ · файл: %s' % (len(text) / 1024, path))
    if args.no_clipboard:
        print('Буфер обмена не тронут (--no-clipboard).')
    elif to_clipboard(text):
        print('СКОПИРОВАНО В БУФЕР ОБМЕНА. Ничего больше не копируйте — переходите на ноутбук.')
    else:
        print('В буфер скопировать не вышло: откройте файл выше в Блокноте, Ctrl+A, Ctrl+C.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
