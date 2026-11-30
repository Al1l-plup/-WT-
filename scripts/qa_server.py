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
import sys
import tempfile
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
        db = make_sandbox()
        if args.telegram:
            links, pending = reset_telegram(db)
            print(f'Telegram в копии: снято привязок — {links}, удалено неотправленных — {pending}', flush=True)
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
