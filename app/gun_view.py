"""Что из данных о клещах убрать, когда страницу смотрит не WeldTeam.

Одно правило на «Обзор», «Редактор», «Журнал» правок, «Сверку» и карточку дефекта:
* параметры клещей (тип, режим, ток, усилие, времена, замеры ТО) сервер присылает только WeldTeam
  (permissions.can_see_weld_params);
* УЗК (отдел ОТК) не присылает и номер клещей (permissions.can_see_guns).
Базу это не меняет.
"""
import json

from flask import session

from app.permissions import can_see_guns, can_see_weld_params

# Таблицы только о клещах, режимах и ТО клещей — целиком
GUN_TABLES = frozenset({'gun', 'gun_transformer_assignment', 'welding_setup', 'parameters',
                        'equipment_item', 'equipment_link', 'maintenance', 'maintenance_schedule',
                        'maintenance_daily_task'})
# Колонки о клещах и режиме в остальных таблицах и документах Редактора
GUN_COLUMNS = frozenset({'gun_id', 'g_num', 'gun_type', 'gun_mntc', 'k_g', 'parameter_id', 'snap_g_num', 'snap_gun_type',
                         'snap_mode', 'snap_pressure', 'snap_heat_1', 'snap_heat_2', 'snap_turn_R'})
# Парты УЗК: таблицы и настройки в Редакторе и журнале правок — только WeldTeam и администратору
PARTS_TABLES = frozenset({'uzk_part', 'uzk_point', 'uzk_absent'})
NO_PARTS_SETTINGS = "SUBSTR({}, 1, 4) <> 'uzk_'"
# Параметры клещей: таблицы целиком и колонки в остальных таблицах
PARAM_TABLES = GUN_TABLES - {'gun', 'equipment_item', 'equipment_link'}
PARAM_COLUMNS = frozenset({'gun_type', 'item_type', 'parameter_id', 'snap_gun_type', 'snap_mode', 'snap_pressure',
                           'snap_heat_1', 'snap_heat_2', 'snap_turn_R'})
# Колонки документов с типом клещей. Колонка остаётся на своём месте пустой: вставка листа Excel идёт по порядку колонок.
_MASKED = {'gun_type': "''",                                                        # Weld Balance
           'item_type': "CASE WHEN el.g_num IS NULL THEN e.item_type ELSE '' END"}   # Перечень: только строки клещей
# Так параметры клещей называются в ответах «Обзора» и справочников
ROW_PARAMS = frozenset({'gun_type', 'model', 'gun_model', 'transformer', 'trans_name', 'parameter_id', 'mode', 'pressure',
                        'squeeze_time', 'up_slope_time', 'weld_1', 'heat_1', 'cool_1', 'weld_2', 'heat_2', 'hold',
                        'turn_R', 'comments'})
MASK_HINT = 'Тип клещей видит только WeldTeam.'
# Типы строк «Сверки» о точках, станциях и дефектах; остальные типы — о самих клещах
POINT_ISSUE_KINDS = ('station_not_in_directory', 'wb_no_station', 'wb_spot_no_gun', 'point_two_stations',
                     'defect_not_in_wb')


def shows_gun() -> bool:
    return can_see_guns(session.get('dept'), bool(session.get('is_admin')))


def shows_params() -> bool:
    return can_see_weld_params(session.get('dept'), bool(session.get('is_admin')))


def _hidden_tables():
    if not shows_gun():
        return GUN_TABLES | PARTS_TABLES
    return frozenset() if shows_params() else PARAM_TABLES | PARTS_TABLES


def _hidden_columns():
    if not shows_gun():
        return GUN_COLUMNS | PARAM_COLUMNS
    return frozenset() if shows_params() else PARAM_COLUMNS


def hidden_tables():
    """Таблицы, которых текущий пользователь не видит (для «Журнала» правок)."""
    return sorted(_hidden_tables())


def tables(names):
    """Таблицы Редактора, которые видит текущий пользователь."""
    hidden = _hidden_tables()
    return [t for t in names if t not in hidden]


def columns(cols):
    hidden = _hidden_columns()
    return [c for c in cols if c not in hidden]


def strip(row):
    """Строка ответа без параметров клещей (номер остаётся)."""
    return dict(row) if shows_params() else {k: v for k, v in dict(row).items() if k not in ROW_PARAMS}


def snapshot(raw_json):
    """Снимок строки из журнала правок без полей о клещах."""
    hidden = _hidden_columns()
    if not raw_json or not hidden:
        return raw_json
    try:
        row = json.loads(raw_json)
    except ValueError:
        return None
    if not isinstance(row, dict):
        return raw_json
    return json.dumps({k: v for k, v in row.items() if k not in hidden}, ensure_ascii=False)


def _mask(col):
    expr = _MASKED.get(col['field'])
    return {**col, 'expr': expr, 'hint': MASK_HINT} if expr else col


def documents(docs):
    """Документы Редактора. Не WeldTeam: без «Параметров сварки» и «Записей ТО», тип клещей пустой.
    УЗК, кроме того: в Перечне без строк клещей, в остальных без колонок о клещах."""
    if shows_params():
        return docs
    if 'defect_config' in docs:
        docs = {**docs, 'defect_config': {**docs['defect_config'], 'where': NO_PARTS_SETTINGS.format('c.key')}}
    if shows_gun():
        return {doc_id: {**cfg, 'columns': [_mask(c) for c in cfg['columns']]}
                for doc_id, cfg in docs.items() if doc_id not in ('parameters', 'maintenance')}
    out = {}
    for doc_id, cfg in docs.items():
        if doc_id in ('parameters', 'maintenance'):
            continue
        cfg = {**cfg, 'columns': [c for c in cfg['columns'] if c['field'] not in GUN_COLUMNS]}
        if doc_id == 'equipment':
            cfg['where'] = "el.g_num IS NULL AND COALESCE(e.item_code, '') NOT GLOB 'G[. -]*[0-9]*'"
            cfg['columns'] = [c for c in cfg['columns'] if c['field'] not in ('wb_station_name', 'wb_match')]
        out[doc_id] = cfg
    return out


def issue_kinds(kinds):
    """Типы строк «Сверки» из перечисленных, которые видит текущий пользователь."""
    return list(kinds) if shows_gun() else [k for k in kinds if k in POINT_ISSUE_KINDS]


def issue(it):
    """Строка «Сверки» без клещей. У точки без G-номера в подробностях лежит сырой текст «Клещи (G)»."""
    if shows_gun():
        return it
    it = {k: v for k, v in it.items() if k not in GUN_COLUMNS}
    if it['kind'] == 'wb_spot_no_gun':
        it['details'] = None
    return it
