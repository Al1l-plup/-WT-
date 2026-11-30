"""Конфигурация приложения.

Значения читаются из переменных окружения (файл ``.env`` в корне проекта,
см. ``.env.example``). Есть три профиля: разработка, продакшн и тесты.
Профиль выбирается переменной ``FLASK_ENV`` (``development`` | ``production``).
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Корень проекта = папка на уровень выше пакета app/.
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / 'data'

# Загружаем .env (если есть) до чтения переменных окружения.
load_dotenv(BASE_DIR / '.env')


class Config:
    """Базовая конфигурация — общие настройки."""

    # Путь к БД: по умолчанию data/welding_shop.db, можно переопределить через WELDTEAM_DB_PATH.
    DB_PATH = os.environ.get('WELDTEAM_DB_PATH', str(DATA_DIR / 'welding_shop.db'))

    SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-insecure-change-me')

    # Верхняя граница размера запроса (защита от перегрузки): фото жмутся на клиенте до
    # ~300 КБ, большая вставка WB — пара МБ JSON; 64 МБ — с запасом и без риска для них.
    MAX_CONTENT_LENGTH = int(os.environ.get('MAX_CONTENT_LENGTH', 64 * 1024 * 1024))

    # Фото при фиксации дефекта. Когда включено — сервер отклоняет регистрацию без фото,
    # фронт блокирует отправку и ставит «*». Флаг отдаётся в /api/me, UI под него подстраивается.
    # ВРЕМЕННО ВЫКЛЮЧЕНО (по просьбе) — по умолчанию '0'. Чтобы снова сделать фото обязательным:
    # верните значение по умолчанию на '1' (или задайте env REQUIRE_DEFECT_PHOTO=1).
    REQUIRE_DEFECT_PHOTO = os.environ.get('REQUIRE_DEFECT_PHOTO', '0') not in ('0', 'false', 'False', '')

    HOST = os.environ.get('HOST', '0.0.0.0')
    PORT = int(os.environ.get('PORT', '5000'))

    # Уровень логирования (DEBUG/INFO/WARNING/ERROR).
    LOG_LEVEL = os.environ.get('LOG_LEVEL', 'INFO')

    # Почта суперпользователя (админа). Аккаунт с этим логином автоматически
    # получает роль admin при входе/регистрации и доступ к панели «Пользователи».
    ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL', 'al.galimov@astana-motors.kz').lower()

    # Telegram-уведомления (события вкладки «Дефекты»). Токен бота от @BotFather кладётся
    # в env WELDTEAM_TG_BOT_TOKEN (в репозиторий НЕ коммитить). Username — для ссылки
    # привязки t.me/<username>?start=<код>. Без токена фича полностью спит (фоновые
    # потоки не запускаются, уведомления не копятся).
    TG_BOT_TOKEN = os.environ.get('WELDTEAM_TG_BOT_TOKEN', '')
    TG_BOT_USERNAME = os.environ.get('WELDTEAM_TG_BOT_USERNAME', '')
    # Адрес сайта для кликабельной ссылки в уведомлении (например http://192.168.0.10:5000).
    # Пусто → сообщение без ссылки, только текст.
    SITE_URL = os.environ.get('WELDTEAM_SITE_URL', '')
    # Напоминания о непринятых дефектах: окно (локальное время) и интервал, минут.
    TG_REMIND_FROM = os.environ.get('WELDTEAM_REMIND_FROM', '07:30')
    TG_REMIND_TO = os.environ.get('WELDTEAM_REMIND_TO', '16:30')
    TG_REMIND_INTERVAL_MIN = int(os.environ.get('WELDTEAM_REMIND_INTERVAL_MIN', '60'))
    # Итог дня начальникам участков (worker.area_role='head'): время ЧЧ:ММ, локальное. Уходит один
    # раз в день в первый тик не раньше этого времени; пусто или off — итог выключен.
    TG_AREA_SUMMARY_AT = os.environ.get('WELDTEAM_AREA_SUMMARY_AT', '16:30')

    # Запускать миграции БД при старте приложения.
    RUN_MIGRATIONS = True

    # Актуализировать триггеры журнала версий (аудита) при старте.
    AUDIT_ENABLED = True

    # При старте довести WB до актуального состояния (станции, G-номера) и пересобрать
    # «Сверку» — app/wb_source.sync_wb_on_start. Идемпотентно.
    WB_SYNC_ON_START = True

    DEBUG = False
    TESTING = False


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False


class TestingConfig(Config):
    TESTING = True
    # В тестах путь к БД задаёт фикстура (копия боевой базы во временный файл).
    REQUIRE_DEFECT_PHOTO = False   # требование фото проверяется отдельным тестом (включая флаг)
    WB_SYNC_ON_START = False       # синхронизация WB проверяется отдельными тестами (tests/test_wb_source.py)


_CONFIG_BY_NAME = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
}


def get_config(name: str | None = None) -> type[Config]:
    """Вернуть класс конфигурации по имени профиля (или по FLASK_ENV)."""
    name = (name or os.environ.get('FLASK_ENV', 'development')).lower()
    return _CONFIG_BY_NAME.get(name, DevelopmentConfig)
