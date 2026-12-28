"""Ролевой доступ по отделам (RBAC).

Матрица (кроме админа-суперпользователя, который может всё + панель «Пользователи»):

| Отдел         | Разделы (видит) | Может менять (остальное — только просмотр)          |
|---------------|-----------------|-----------------------------------------------------|
| WeldTeam      | все             | да, везде                                           |
| ИТО           | все             | Редактор, Обзор, Дефекты, Сверка, Шпильки           |
| ОТК           | все             | Дефекты (регистрация), Шпильки (разбор)             |
| Производство  | все             | Дефекты (участие в цепочке 4M), Шпильки (запись)    |
| ОТО           | все             | Дефекты (исполнитель по оборудованию)               |

Проверка идёт по «разделам» (features). Каждый эндпоинт относится к разделу
(по имени blueprint + несколько явных исключений). Право на раздел — 'r'
(только чтение) или 'w' (чтение+запись). Метод записи (POST/PUT/DELETE) при
праве 'r' запрещён. Неотнесённые эндпоинты (auth.me, logout, смена своего
пароля) доступны любому вошедшему.
"""

WRITE_METHODS = {'POST', 'PUT', 'DELETE', 'PATCH'}

# Разделы сайта.
AREAS = ('home', 'maintenance', 'defects', 'studs', 'analytics', 'workers',
         'explorer', 'editor', 'catalog', 'reconciliation')

# Страницы (path → раздел) — для гейта страниц и построения навигации.
# 'useradmin' — только админ.
PAGES = [
    ('/', 'home', 'Главная'),
    ('/maintenance', 'maintenance', 'ТО'),
    ('/defects', 'defects', 'Дефекты'),
    ('/studs', 'studs', 'Шпильки'),
    ('/analytics', 'analytics', 'Аналитика'),
    ('/workers', 'workers', 'Сотрудники'),
    ('/explorer', 'explorer', 'Обзор'),
    ('/admin', 'editor', 'Редактор'),
    ('/history', 'editor', 'Журнал'),
    ('/reconciliation', 'reconciliation', 'Сверка'),
    ('/users', 'useradmin', 'Пользователи'),
]

# Явные исключения endpoint → раздел (переопределяют маппинг по blueprint).
_ENDPOINT_AREA = {
    'pages.index': 'home',
    'pages.maintenance': 'maintenance',
    'pages.defects_page': 'defects',
    'pages.analytics_page': 'analytics',
    'pages.workers_page': 'workers',
    'pages.explorer_page': 'explorer',
    'weld_map3d.view_page': 'explorer',   # /explorer/3d — тот же кузов для технологов
    'admin.admin_page': 'editor',
    'admin.history_page': 'editor',
    'analytics.stats': 'home',   # /api/stats — плитки на Главной, нужны всем вошедшим
}

# blueprint → раздел (для остальных эндпоинтов).
_BP_AREA = {
    'maintenance': 'maintenance',
    'defects': 'defects',
    'uzk_parts': 'defects',    # парты УЗК на день: кто какой парт бренда проверяет
    'studs': 'studs',          # «Шпильки»: оператор сборки записывает, ИТО/УЗК разбирают
    'analytics': 'analytics',
    'stud_map': 'studs',       # 3D-карта шпилек на странице «Шпильки» (запись и карта дефектов)
    'stud_map3d': 'studs',     # 3D-карта шпилек по CAD (/studs/3d): точные места шпилек по моделям и участкам
    'workers': 'workers',
    'explorer': 'explorer',
    'weld_map3d': 'defects',   # 3D-кузов с точками контактной сварки (/defects/3d): запись УЗК и место дефекта
    'admin': 'editor',
    'catalog': 'catalog',
    'admin_users': 'useradmin',
    'reconciliation': 'reconciliation',   # «Сверка» с WB: видят все, разбирает ИТО
}

# Параметры клещей (тип, режим, ток, усилие, времена, замеры ТО) видит только WeldTeam. Остальным отделам
# остаётся номер клещей, а УЗК не видит и номера (can_see_guns). Что убирается — app/gun_view.py.
WELD_PARAM_DEPARTMENTS = ('WeldTeam',)
_WELD_PARAM_ENDPOINTS = {'weld_map3d.view_page', 'weld_map3d.gun_json',
                         'catalog.get_parameters', 'catalog.get_gun_history', 'catalog.update_parameters_direct'}


def can_see_weld_params(dept: str | None, is_admin: bool) -> bool:
    """Показывать ли параметры клещей: тип, режим сварки, замеры ТО."""
    return bool(is_admin) or dept in WELD_PARAM_DEPARTMENTS


def can_see_guns(dept: str | None, is_admin: bool) -> bool:
    """Показывать ли номера клещей на страницах сайта. Не показываем только УЗК (отдел ОТК): им
    для работы нужны точка и станция. Что убирается — app/gun_view.py."""
    return bool(is_admin) or dept != 'ОТК'


def sees_uzk_parts(dept: str | None) -> bool:
    """Парты УЗК (блок «Парты УЗК» в «Дефектах», парты и отметки «Проверено» на 3D) — только для УЗК.
    Кто из УЗК настраивает и раздаёт — app/uzk_shift.py (is_senior, can_manage)."""
    return dept == 'ОТК'


# Права отдела на разделы: 'w' — чтение+запись, 'r' — только чтение,
# отсутствие ключа — раздел недоступен вовсе.
_ALL_R = {a: 'r' for a in AREAS if a != 'maintenance'}   # «ТО» — это замеры и уставки клещей: только WeldTeam
_ALL_W = {a: 'w' for a in AREAS}
# Дефекты 4M: Производство/WeldTeam/ИТО/ОТО участвуют в цепочке согласования,
# поэтому все получают запись в раздел «Дефекты». КТО именно может действовать над
# конкретным дефектом (владение этапом, регистрация=ОТК, переоткрытие=WeldTeam) решает
# сам эндпоинт по текущему этапу — см. app/blueprints/defects.py.
# «Шпильки»: записывают все отделы с правом записи (оператор сборки — Производство),
# разбирают по фото ИТО и УЗК — это проверяет сам эндпоинт (app/studs.py: can_review).
DEPARTMENT_PERMS = {
    'WeldTeam': _ALL_W,                                                  # всё (+ админ/переоткрытие)
    'ИТО': {**_ALL_R, 'editor': 'w', 'explorer': 'w', 'defects': 'w',
            'reconciliation': 'w', 'studs': 'w'},                       # Редактор+Обзор+Дефекты+Сверка+Шпильки
    'ОТК': {**_ALL_R, 'defects': 'w', 'studs': 'w'},                     # регистрация + участие + разбор шпилек
    'Производство': {**_ALL_R, 'defects': 'w', 'studs': 'w'},            # участие в цепочке + запись шпилек
    'ОТО': {**_ALL_R, 'defects': 'w'},                                   # исполнитель по оборудованию
}


def area_for_endpoint(endpoint: str | None) -> str | None:
    """Раздел эндпоинта или None — если эндпоинт не под контролем прав (доступен всем вошедшим)."""
    if not endpoint:
        return None
    if endpoint in _ENDPOINT_AREA:
        return _ENDPOINT_AREA[endpoint]
    return _BP_AREA.get(endpoint.split('.', 1)[0])


# Право на эти действия личное, его даёт администратор (worker.stud_tools, worker.stud_delete), и проверяет сам эндпоинт
# (app/blueprints/studs.py). Отделу достаточно видеть раздел: иначе у ОТО (чтение) выданный доступ не действовал бы.
_PERSONAL = {'studs.volumes_save', 'studs.history_load', 'studs.record_delete', 'studs.history_delete', 'studs.china_delete'}


def can_access(dept: str | None, is_admin: bool, endpoint: str | None, method: str) -> bool:
    """Разрешён ли данному пользователю (отдел + флаг админа) вызов эндпоинта."""
    if is_admin:
        return True
    if endpoint in _WELD_PARAM_ENDPOINTS and not can_see_weld_params(dept, is_admin):
        return False
    if endpoint == 'explorer.explorer_gun' and not can_see_guns(dept, is_admin):
        return False
    area = area_for_endpoint(endpoint)
    if area is None:
        return True                      # неотнесённое — любому вошедшему
    if area == 'useradmin':
        return False                     # панель пользователей — только админ
    perm = DEPARTMENT_PERMS.get(dept, {}).get(area)
    if perm is None:
        return False                     # раздел недоступен отделу
    if method.upper() in WRITE_METHODS and perm != 'w' and endpoint not in _PERSONAL:
        return False                     # запись при праве «только чтение»
    return True


def visible_pages(dept: str | None, is_admin: bool) -> list[str]:
    """Список путей страниц, которые пользователь может открыть (для навигации)."""
    out = []
    for path, area, _label in PAGES:
        if area == 'useradmin':
            if is_admin:
                out.append(path)
        elif is_admin or DEPARTMENT_PERMS.get(dept, {}).get(area) is not None:
            out.append(path)
    return out


def is_readonly(dept: str | None, is_admin: bool) -> bool:
    """True, если отдел не может ничего менять ни в одном разделе.

    Сейчас таких отделов нет: у каждого есть запись хотя бы в «Дефекты» (см. матрицу выше),
    поэтому для всех вошедших возвращается False."""
    if is_admin:
        return False
    perms = DEPARTMENT_PERMS.get(dept, {})
    return bool(perms) and 'w' not in perms.values()


def can_edit_docs(dept: str | None, is_admin: bool) -> bool:
    """Может ли пользователь править «документы» Редактора (в т.ч. встроенные
    редакторы записей ТО/Дефектов) — т.е. есть ли право записи в раздел editor."""
    return bool(is_admin) or DEPARTMENT_PERMS.get(dept, {}).get('editor') == 'w'
