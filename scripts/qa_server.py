"""Песочница для живой проверки сайта: сервер на КОПИИ базы (агенты tester и qa, превью).

Реальная data/welding_shop.db только читается: снимок берётся через sqlite backup (корректно
и при работающем сервере), фото копируются рядом — всё, что проверка создаст или удалит,
остаётся в песочнице и выбрасывается вместе с ней. При старте копия мигрирует, как
настоящий сервер, — так проверяются и новые миграции. Telegram выключен, сервер слушает
только 127.0.0.1. Тестовый админ песочницы — логин qa-admin@x.kz (ADMIN_EMAIL).

Запуск:
    python scripts/qa_server.py            # свежая копия и сервер (порт — PORT, иначе 5000)
    python scripts/qa_server.py --keep     # сервер на уже созданной копии
    python scripts/qa_server.py --clean    # удалить песочницу
    python scripts/qa_server.py --telegram # то же, но с Telegram через ТЕСТОВОГО бота
    python scripts/qa_server.py --paste    # дефекты — срез с сервера из буфера обмена
    python scripts/qa_server.py --from WeldTeam_test_sample_….txt  # тот же срез из файла
    python scripts/qa_server.py --paste --no-serve                  # только собрать песочницу

--paste / --from .txt: срез с сервера (scripts/export_test_db.py — открытые карточки самых
нагруженных ганов со всей историей). Песочница = копия локальной базы, где дефекты заменены срезом
(номера карточек — как на сервере); ганы, точки, модели и станции сверяются с локальной базой по
номеру/коду, сотрудники среза добавляются отдельными записями (без входа: пароля нет).
Вместо каждого фото песочница рисует заглушку — какое фото там должно быть (фото дефекта при
фиксации, фото точки после контрмеры, шильдик гана, шпилька) — и пишет её имя в запись фото копии.

--telegram: токен и имя тестового бота — WELDTEAM_QA_TG_BOT_TOKEN / WELDTEAM_QA_TG_BOT_USERNAME
(в окружении или в .env). Боевой бот цеха нельзя: два сервера на одном токене перехватывают
друг у друга сообщения привязки, а сотрудники получили бы уведомления о тестовых дефектах.
В свежей копии у всех снимается привязка Telegram и удаляются неотправленные уведомления —
сообщения песочницы получат только те, кто подключит тестового бота сам. Кнопки «Открыть дефект»
и «Мои входящие» в сообщениях песочницы — только если задан WELDTEAM_QA_SITE_URL.
"""
import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REAL_DB = ROOT / 'data' / 'welding_shop.db'
SANDBOX = Path(os.environ.get('WELDTEAM_QA_SANDBOX') or Path(tempfile.gettempdir()) / 'weldteam-qa')
MARKER = '.qa-sandbox'          # удаляем только папку, которую создали сами
QA_ADMIN = 'qa-admin@x.kz'
BANNER = 'QA-SANDBOX DB:'       # агент ищет эту строку в логах, прежде чем что-то делать
QA_TG_TOKEN = 'WELDTEAM_QA_TG_BOT_TOKEN'         # тестовый бот песочницы — не боевой бот цеха
QA_TG_USERNAME = 'WELDTEAM_QA_TG_BOT_USERNAME'
QA_TG_SITE_URL = 'WELDTEAM_QA_SITE_URL'          # адрес для кнопок в сообщениях песочницы (необязательно)


def telegram_env(environ):
    """Окружение Telegram для --telegram: тестовый бот из WELDTEAM_QA_TG_BOT_*. Нет его или это
    токен боевого бота (WELDTEAM_TG_BOT_TOKEN) → ValueError с подсказкой."""
    token = (environ.get(QA_TG_TOKEN) or '').strip()
    username = (environ.get(QA_TG_USERNAME) or '').strip().lstrip('@')
    if not token or not username:
        raise ValueError(f'Для --telegram задайте {QA_TG_TOKEN} и {QA_TG_USERNAME} — '
                         'токен и имя тестового бота от @BotFather (в окружении или в .env).')
    if token == (environ.get('WELDTEAM_TG_BOT_TOKEN') or '').strip():
        raise ValueError('Это токен боевого бота цеха. Для песочницы создайте отдельного тестового бота.')
    # Кнопки в сообщениях — только если адрес задан явно для песочницы (WELDTEAM_QA_SITE_URL): адрес
    # из боевого .env повёл бы на боевой сайт, где дефектов песочницы нет.
    return {'WELDTEAM_TG_BOT_TOKEN': token, 'WELDTEAM_TG_BOT_USERNAME': username,
            'WELDTEAM_SITE_URL': (environ.get(QA_TG_SITE_URL) or '').strip()}


def reset_telegram(db_path):
    """В копии БД снять у всех привязку Telegram и удалить неотправленные уведомления, чтобы
    песочница не писала сотрудникам. → (снято привязок, удалено уведомлений)."""
    c = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in c.execute('PRAGMA table_info(worker)')}
        if 'tg_chat_id' not in cols:                 # база старше Telegram (миграция 0020)
            return (0, 0)
        links = c.execute('UPDATE worker SET tg_chat_id=NULL, tg_link_code=NULL '
                          'WHERE tg_chat_id IS NOT NULL OR tg_link_code IS NOT NULL').rowcount
        pending = c.execute("DELETE FROM notification_outbox WHERE status='pending'").rowcount
        c.commit()
        return (links, pending)
    finally:
        c.close()


def make_sandbox(src_db=REAL_DB, sandbox=SANDBOX):
    """Свежая копия БД и фото в папке песочницы. → путь к копии БД."""
    src_db, sandbox = Path(src_db).resolve(), Path(sandbox).resolve()
    if sandbox == src_db.parent or sandbox in src_db.parents:
        raise ValueError(f'Песочница не может быть папкой реальной БД: {sandbox}')
    clean(sandbox)
    sandbox.mkdir(parents=True, exist_ok=True)
    (sandbox / MARKER).write_text(str(src_db), encoding='utf-8')
    db = sandbox / src_db.name
    src = sqlite3.connect(f'{src_db.as_uri()}?mode=ro', uri=True)
    dst = sqlite3.connect(db)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    uploads = src_db.parent / 'uploads'
    if uploads.is_dir():
        shutil.copytree(uploads, sandbox / 'uploads', dirs_exist_ok=True)
    return db


def _etd():
    """scripts/export_test_db.py — и при запуске скриптом, и при импорте из тестов."""
    try:
        from scripts import export_test_db
    except ImportError:
        import export_test_db
    return export_test_db


def read_clipboard():
    """Текст из буфера обмена Windows (туда его положил удалённый рабочий стол)."""
    r = subprocess.run(['powershell', '-NoProfile', '-Command', 'Get-Clipboard -Raw'],
                       capture_output=True, timeout=120)
    return r.stdout.decode('ascii', errors='ignore')


def _local_map(con, rows, find_same, find_other, create=None):
    """server id → локальный id: тот же id с тем же ключом → он; иначе — по ключу; иначе create()."""
    out = {}
    for r in rows:
        sid = r[0]
        if find_same(sid, r):
            out[sid] = sid
            continue
        other = find_other(r)
        out[sid] = other if other is not None else (create(r) if create else None)
    return out


def apply_sample(db, data):
    """Заменить дефекты копии срезом с сервера. Номера карточек, этапов, фото — как на сервере;
    ганы, модели, точки, станции — локальные (по номеру G, коду модели, номеру точки, имени станции;
    гана нет — заводим); сотрудники среза — новыми записями srvNN@test.local без пароля.
    → {таблица: сколько строк}."""
    con = sqlite3.connect(db)
    try:
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'audit%'").fetchall():
            con.execute(f'DROP TRIGGER IF EXISTS "{name}"')
        have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ('defect_stage_cause', 'defect_group', 'defect_claim', 'defect_photo', 'defect_occurrence',
                  'defect_stage', 'defects'):
            if t in have:
                con.execute(f'DELETE FROM "{t}"')
        one = lambda sql, *a: (lambda r: r[0] if r else None)(con.execute(sql, a).fetchone())  # noqa: E731
        today = data.get('created', '')[:10] or '2026-01-01'
        wmap = {}
        for wid, surname, name, dept, active in data.get('workers', []):
            wmap[wid] = con.execute(
                """INSERT INTO worker (surname, name, position, password, start_date, is_active, department, login, role)
                   VALUES (?, ?, '', '!', ?, ?, ?, ?, 'user')""",
                (surname or '—', name or '—', today, 1 if active is None else active, dept, f'srv{wid}@test.local')).lastrowid
        gmap = _local_map(
            con, data.get('guns', []),
            lambda sid, r: one('SELECT g_num FROM gun WHERE UniqueID=?', sid) == r[1],
            lambda r: one('SELECT UniqueID FROM gun WHERE g_num=? ORDER BY UniqueID', r[1]),
            lambda r: con.execute('INSERT INTO gun (g_num, gun_type) VALUES (?, ?)', (r[1], r[2] or '—')).lastrowid)
        code = lambda c: (c or '').strip().upper()  # noqa: E731
        mmap = _local_map(
            con, data.get('models', []),
            lambda sid, r: code(one('SELECT model_code FROM model WHERE UniqueID=?', sid)) == code(r[1]),
            lambda r: one('SELECT UniqueID FROM model WHERE UPPER(TRIM(model_code))=? ORDER BY UniqueID', code(r[1])))
        spot_code = """SELECT s.spot_number, m.model_code FROM spot s LEFT JOIN model m ON m.UniqueID=s.model_id
                       WHERE s.UniqueID=?"""
        smap = _local_map(
            con, data.get('spots', []),
            lambda sid, r: (lambda x: bool(x) and str(x[0]) == str(r[1]) and code(x[1]) == code(r[2]))(
                con.execute(spot_code, (sid,)).fetchone()),
            lambda r: one("""SELECT s.UniqueID FROM spot s JOIN model m ON m.UniqueID=s.model_id
                             WHERE s.spot_number=? AND UPPER(TRIM(m.model_code))=? ORDER BY s.UniqueID""",
                          str(r[1]), code(r[2])))
        stmap = _local_map(
            con, data.get('stations', []),
            lambda sid, r: one('SELECT station_name FROM station WHERE UniqueID=?', sid) == r[1],
            lambda r: one('SELECT UniqueID FROM station WHERE station_name=? ORDER BY UniqueID', r[1])) \
            if 'station' in have else {}
        etd = _etd()
        remap = {('defects', 'gun_id'): gmap, ('defects', 'spot_id'): smap, ('defects', 'auto_created_spot_id'): smap,
                 ('defects', 'manual_model_id'): mmap, ('defects', 'snap_model_id'): mmap,
                 ('defects', 'snap_station_id'): stmap}
        for t, cols in etd.WORKER_COLS.items():
            for c in cols:
                remap[(t, c)] = wmap
        done = {}
        for t in etd.SAMPLE_TABLES:
            src = data.get('tables', {}).get(t)
            if not src or t not in have:
                continue
            local = {r[1] for r in con.execute(f'PRAGMA table_info("{t}")')}
            idx = [(i, c) for i, c in enumerate(src['columns']) if c in local]
            cols = ', '.join(f'"{c}"' for _i, c in idx)
            marks = ', '.join('?' * len(idx))
            rows = []
            for r in src['rows']:
                vals = []
                for i, c in idx:
                    v, m = r[i], remap.get((t, c))
                    vals.append(m.get(v) if (m is not None and v is not None) else v)
                rows.append(vals)
            con.executemany(f'INSERT INTO "{t}" ({cols}) VALUES ({marks})', rows)
            done[t] = len(rows)
        done['worker'] = len(wmap)
        con.commit()
        return done
    finally:
        con.close()


def make_sandbox_from_sample(text, src_db=REAL_DB, sandbox=SANDBOX):
    """Песочница: копия локальной базы, дефекты — срез с сервера (текст из буфера / .txt), фото —
    заглушки. Неполный срез — ValueError до того, как песочница тронута. → (путь к БД, итоги)."""
    data = _etd().decode_sample(text)
    db = make_sandbox(src_db, sandbox)
    (Path(sandbox) / 'sample.txt').write_text(text, encoding='ascii', errors='ignore')
    done = apply_sample(db, data)
    done['заглушки фото'] = make_placeholders(db, sandbox)
    return db, done


# ── фото-заглушки: какое фото здесь должно быть ──────────────────────────────
PH_HEAD = 'ФОТО-ЗАГЛУШКА · тестовая копия базы'
_DEPT = {'ОТК': 'УЗК'}


def placeholder_svg(title, lines):
    """Картинка-заглушка (SVG 800×600): что за фото здесь должно быть + подробности записи."""
    rows = ''.join(f'<text x="400" y="{350 + i * 34}" font-size="22" text-anchor="middle" fill="#3b4252">'
                   f'{escape(str(t))}</text>' for i, t in enumerate(lines[:6]))
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600">
<rect width="800" height="600" fill="#eef1f5"/>
<rect x="12" y="12" width="776" height="576" rx="18" fill="none" stroke="#8a94a6" stroke-width="4" stroke-dasharray="18 12"/>
<g fill="none" stroke="#8a94a6" stroke-width="6"><rect x="330" y="80" width="140" height="100" rx="14"/>
<circle cx="400" cy="130" r="30"/><rect x="360" y="64" width="40" height="18" rx="4"/></g>
<text x="400" y="232" font-family="Arial, sans-serif" font-size="20" text-anchor="middle" fill="#8a94a6">{escape(PH_HEAD)}</text>
<text x="400" y="290" font-family="Arial, sans-serif" font-size="30" font-weight="bold" text-anchor="middle" fill="#2e3440">{escape(title)}</text>
<g font-family="Arial, sans-serif">{rows}</g>
</svg>"""


def _has(con, table, col=None):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return False
    return col is None or any(r[1] == col for r in con.execute(f'PRAGMA table_info("{table}")'))


def _photo_kind(r):
    """Какое фото дефекта должно быть в записи — по шагу, на котором его сняли."""
    dept = r['sdept'] or r['stage_dept']
    if r['occurrence_id'] is not None or (r['stage_id'] is None and dept == 'ОТК'):
        return 'Фото дефекта при фиксации (УЗК)'
    if dept == 'ОТК':
        return 'Фото УЗК при согласовании закрытия'
    if r['outcome'] == 'closed':
        return 'Фото точки после контрмеры (перед «Закрыть»)'
    if dept:
        return f'Фото этапа «{_DEPT.get(dept, dept)}»' + ('' if r['left_at'] else ' (этап открыт)')
    return 'Фото дефекта'


def make_placeholders(db, sandbox):
    """Каждой записи фото копии — свой файл-заглушка, имя записывается в запись. Триггеры аудита
    снимаем: замена имён — не правка пользователя (приложение вернёт триггеры при старте).
    → {вид: сколько}."""
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    up, done = Path(sandbox) / 'uploads', {}
    try:
        for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'audit%'").fetchall():
            con.execute(f'DROP TRIGGER IF EXISTS "{name}"')

        def put(folder, fname, title, lines):
            (up / folder).mkdir(parents=True, exist_ok=True)
            (up / folder / fname).write_text(placeholder_svg(title, lines), encoding='utf-8')

        if _has(con, 'defect_photo', 'path'):
            occ = 'p.occurrence_id' if _has(con, 'defect_photo', 'occurrence_id') else 'NULL'
            snap = 'd.snap_g_num' if _has(con, 'defects', 'snap_g_num') else 'NULL'
            spot = 'd.snap_spot_number' if _has(con, 'defects', 'snap_spot_number') else 'NULL'
            rows = con.execute(f"""
                SELECT p.UniqueID, p.defect_id, p.stage_id, {occ} AS occurrence_id, p.stage_dept, p.ts,
                       d.problem_code, COALESCE({spot}, d.manual_spot_number) AS spot, {snap} AS g_num,
                       s.dept AS sdept, s.outcome, s.left_at,
                       TRIM(COALESCE(w.surname, '') || ' ' || COALESCE(w.name, '')) AS by_name
                FROM defect_photo p LEFT JOIN defects d ON d.UniqueID = p.defect_id
                LEFT JOIN defect_stage s ON s.UniqueID = p.stage_id
                LEFT JOIN worker w ON w.UniqueID = p.uploaded_by WHERE p.path IS NOT NULL""").fetchall()
            for r in rows:
                fname = f'ph_{r["UniqueID"]}.svg'
                put('defects', fname, _photo_kind(r), [
                    f'Дефект #{r["defect_id"]} · код {r["problem_code"] or "—"}'
                    + (f' · точка {r["spot"]}' if r['spot'] else '') + (f' · G.{r["g_num"]}' if r['g_num'] else ''),
                    f'Снял(а): {r["by_name"] or "—"} · {(r["ts"] or "").replace("T", " ")[:16]}'])
                con.execute('UPDATE defect_photo SET path=? WHERE UniqueID=?', (fname, r['UniqueID']))
            done['фото дефектов'] = len(rows)
        if _has(con, 'defect_claim', 'nameplate_path'):
            snap = 'd.snap_g_num' if _has(con, 'defects', 'snap_g_num') else 'NULL'
            rows = con.execute(f"""
                SELECT c.UniqueID, c.defect_id, c.dept, c.claimed_at, COALESCE({snap}, g.g_num) AS g_num,
                       TRIM(COALESCE(w.surname, '') || ' ' || COALESCE(w.name, '')) AS by_name
                FROM defect_claim c LEFT JOIN defects d ON d.UniqueID = c.defect_id
                LEFT JOIN gun g ON g.UniqueID = d.gun_id LEFT JOIN worker w ON w.UniqueID = c.worker_id
                WHERE c.nameplate_path IS NOT NULL""").fetchall()
            for r in rows:
                fname = f'np_{r["UniqueID"]}.svg'
                put('nameplates', fname, 'Фото шильдика сварочного пистолета'
                    + (f' G.{r["g_num"]}' if r['g_num'] else ''), [
                    f'Дефект #{r["defect_id"]} · отдел {_DEPT.get(r["dept"], r["dept"]) or "—"}',
                    f'Снял(а): {r["by_name"] or "—"} · {(r["claimed_at"] or "").replace("T", " ")[:16]}'])
                con.execute('UPDATE defect_claim SET nameplate_path=? WHERE UniqueID=?', (fname, r['UniqueID']))
            done['шильдики'] = len(rows)
        if _has(con, 'stud_defect', 'photo'):
            rows = con.execute("""SELECT id, vin, stud_no, station, category, created_at FROM stud_defect
                                  WHERE photo IS NOT NULL""").fetchall()
            for r in rows:
                fname = f'stud_{r["id"]}.svg'
                put('studs/photos', fname, f'Фото шпильки №{r["stud_no"] or "—"}', [
                    f'VIN {r["vin"] or "—"} · станция {r["station"] or "—"}',
                    f'{r["category"] or ""} · {(r["created_at"] or "").replace("T", " ")[:16]}'])
                con.execute('UPDATE stud_defect SET photo=? WHERE id=?', (fname, r['id']))
            done['шпильки'] = len(rows)
        con.commit()
    finally:
        con.close()
    return done


def clean(sandbox=SANDBOX):
    """Удалить песочницу (только с меткой MARKER). → True, если было что удалить."""
    sandbox = Path(sandbox)
    if not (sandbox / MARKER).is_file():
        return False
    shutil.rmtree(sandbox)
    return True


def main(argv=None):
    p = argparse.ArgumentParser(description='Сайт WeldTeam на копии БД для живой проверки')
    p.add_argument('--keep', action='store_true', help='не пересоздавать копию, если она есть')
    p.add_argument('--clean', action='store_true', help='удалить песочницу и выйти')
    p.add_argument('--from', dest='src', metavar='ФАЙЛ',
                   help='срез с сервера из файла .txt (scripts/export_test_db.py)')
    p.add_argument('--paste', action='store_true', help='дефекты — срез с сервера из буфера обмена')
    p.add_argument('--no-serve', action='store_true', help='только собрать песочницу, сервер не запускать')
    p.add_argument('--telegram', action='store_true',
                   help=f'включить Telegram через тестового бота ({QA_TG_TOKEN}, {QA_TG_USERNAME})')
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:  # noqa: BLE001 — старый поток без reconfigure: не критично
            pass
    if args.clean:
        print('Песочница удалена' if clean() else 'Песочницы нет')
        return 0
    tg = {'WELDTEAM_TG_BOT_TOKEN': ''}
    if args.telegram:
        from dotenv import load_dotenv
        load_dotenv(ROOT / '.env')                   # тестового бота можно держать в .env
        try:
            tg = telegram_env(os.environ)
        except ValueError as e:
            raise SystemExit(str(e)) from None
    db = (SANDBOX / REAL_DB.name).resolve()
    if not (args.keep and (SANDBOX / MARKER).is_file() and db.is_file()):
        if args.paste or args.src:
            text = read_clipboard() if args.paste else Path(args.src).read_text(encoding='ascii', errors='ignore')
            try:
                db, done = make_sandbox_from_sample(text)
            except ValueError as e:
                raise SystemExit(str(e)) from None
            print(f'Песочница: дефекты — срез с сервера {done}', flush=True)
        else:
            db = make_sandbox()
        if args.telegram:
            links, pending = reset_telegram(db)
            print(f'Telegram в копии: снято привязок — {links}, удалено неотправленных — {pending}', flush=True)
    if args.no_serve:
        print(f'Песочница собрана: {db} (запуск сервера на ней: python scripts/qa_server.py --keep)')
        return 0
    # до импорта приложения: конфиг читает окружение при импорте, .env его не перекрывает
    os.environ.update({'WELDTEAM_DB_PATH': str(db), 'HOST': '127.0.0.1', 'ADMIN_EMAIL': QA_ADMIN, **tg})
    sys.path.insert(0, str(ROOT))
    from waitress import serve

    from app import create_app
    app = create_app()
    if Path(app.config['DB_PATH']).resolve() == REAL_DB.resolve():
        raise SystemExit('Отказ: приложение смотрит в реальную БД')
    print(f'{BANNER} {db}', flush=True)
    if args.telegram:
        print(f'Telegram: тестовый бот @{tg["WELDTEAM_TG_BOT_USERNAME"]}. Подключить себя: '
              '«Дефекты» → «Подключить Telegram»', flush=True)
    serve(app, host='127.0.0.1', port=int(app.config['PORT']), threads=8)
    return 0


if __name__ == '__main__':
    sys.exit(main())
