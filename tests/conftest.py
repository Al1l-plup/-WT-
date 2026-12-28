"""Общие фикстуры для тестов.

Тесты самодостаточны: эталонная БД собирается из миграций Alembic + db/seed.sql
(как в scripts/init_db.py) один раз за сессию, а каждый тест получает её свежую копию.
Закоммиченная бинарная БД для тестов НЕ требуется — прогон воспроизводим в CI.
"""
import io
import shutil
import sqlite3
from pathlib import Path

import pytest

from app import create_app
from app.audit import ensure_audit_triggers
from app.config import TestingConfig
from scripts.init_db import init_db


@pytest.fixture(scope='session')
def template_db(tmp_path_factory):
    """Собрать эталонную БД (схема + справочники + триггеры аудита) один раз за сессию."""
    db_path = tmp_path_factory.mktemp('db') / 'template.db'
    init_db(db_path, force=True)
    con = sqlite3.connect(db_path)
    ensure_audit_triggers(con)  # чтобы копии уже содержали журнал версий
    con.close()
    return db_path


@pytest.fixture()
def app(template_db, tmp_path):
    db_copy = tmp_path / 'test.db'
    shutil.copy(template_db, db_copy)

    class _Config(TestingConfig):
        DB_PATH = str(db_copy)
        RUN_MIGRATIONS = False   # копия эталона уже мигрирована
        AUDIT_ENABLED = False    # триггеры уже в копии — не пересоздаём

    yield create_app(_Config)


# По умолчанию тест-клиент — из отдела WeldTeam (полный доступ ко всем разделам),
# чтобы тесты функций не упирались в ролевые ограничения: поэтому и доступ к кнопкам журнала
# шпилек (tests/test_studs_rights.py) у него есть, а удалять записи он не может. RBAC проверяется отдельно
# (tests/test_permissions.py) через фабрику register_client с нужным отделом.
TEST_USER = {'surname': 'Тестов', 'name': 'Тест', 'department': 'WeldTeam',
             'login': 'test@weldteam.kz', 'password': 'test1234', 'password2': 'test1234'}


@pytest.fixture()
def no_checklist(app):
    """Действия этапа по-старому — «Закрыть / Дальше / В ОТО / контрмера ОТО» текстом:
    require_cause_checklist = '0' (так его выключают и в «Параметрах дефектов»). Для модулей,
    которые проверяют маршрут, права, фото и статистику этим путём; чек-лист причин (по
    умолчанию включён) — tests/test_defect_checklist.py."""
    con = sqlite3.connect(app.config['DB_PATH'])
    con.execute("UPDATE defect_config SET value='0' WHERE key='require_cause_checklist'")
    con.commit()
    con.close()


@pytest.fixture()
def anon_client(app):
    """Клиент без входа (для проверки щита аутентификации)."""
    return app.test_client()


@pytest.fixture()
def client(app):
    """Клиент с выполненным входом (вход обязателен на весь сайт)."""
    c = app.test_client()
    c.post('/register', data=TEST_USER)
    con = sqlite3.connect(app.config['DB_PATH'])
    con.execute('UPDATE worker SET stud_tools=1 WHERE login=?', (TEST_USER['login'],))   # кнопки журнала шпилек
    con.commit()
    con.close()
    return c


@pytest.fixture()
def register_client(app):
    """Фабрика: зарегистрировать и залогинить пользователя нужного отдела.

    Использование: `c = register_client(department='ОТК')` → вошедший клиент ОТК.
    Логин генерируется уникальным; для админа передайте его почту явным login.
    """
    counter = {'n': 0}

    def _make(department='WeldTeam', login=None, surname='Роль', name='Тест'):
        counter['n'] += 1
        login = login or f'user{counter["n"]}@weldteam.kz'
        c = app.test_client()
        c.post('/register', data={'surname': surname, 'name': name, 'department': department,
                                  'login': login, 'password': 'test1234', 'password2': 'test1234'})
        return c

    return _make


# Фото при сохранении этапа (2026-12-15): «Взять в работу» — без фото; «Закрыть» — с фото точки
# после контрмеры (require_close_photo), «Передать дальше» / «В ОТО» — с фото шильдика сварочного
# пистолета (require_nameplate_photo). Сервер содержимое не разбирает — хватит заглушки JPEG.
NAMEPLATE_JPEG = b'\xff\xd8\xff\xe0' + b'\x00' * 16 + b'\xff\xd9'
SPOT_JPEG = NAMEPLATE_JPEG


def claim(c, did):
    """Взять дефект в работу, как на сайте (без фото)."""
    return c.post(f'/api/defects/{did}/act', json={'action': 'claim'})


def spot_photo(c, did):
    """Фото точки из карточки — ложится на этап отдела (как перед «Закрыть» на сайте)."""
    return c.post(f'/api/defects/{did}/photo', data={'photo': (io.BytesIO(SPOT_JPEG), 'spot.jpg')},
                  content_type='multipart/form-data')


def act(c, did, action, **data):
    """Действие, как его делает страница: «Закрыть» — сначала фото точки, «Передать дальше» /
    «В ОТО» — одним запросом с фото шильдика; остальное — /act."""
    if action == 'close':
        spot_photo(c, did)
    if action in ('pass', 'delegate_oto'):
        form = {'action': action, **data, 'photo': (io.BytesIO(NAMEPLATE_JPEG), 'nameplate.jpg')}
        return c.post(f'/api/defects/{did}/plate-act', data=form, content_type='multipart/form-data')
    return c.post(f'/api/defects/{did}/act', json={'action': action, **data})


def studs_js():
    """Код раздела «Шпильки» целиком: чтение QR, запись, журнал, запуск — в порядке подключения на странице."""
    static = Path(__file__).resolve().parent.parent / 'app' / 'static'
    page = '\n'.join((static / name).read_text(encoding='utf-8') for name in ('studs.js', 'studs-log.js', 'studs-page.js'))
    # отступ как у функций внутри qr-read.js: проверки ищут начало функции по двум пробелам
    page = '\n'.join('  ' + line if line else line for line in page.split('\n'))
    return (static / 'qr-read.js').read_text(encoding='utf-8') + page
