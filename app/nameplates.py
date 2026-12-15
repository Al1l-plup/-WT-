"""Фото шильдика сварочного пистолета: где лежат файлы, запись, удаление.

Шильдик просим при «Передать дальше» / «В ОТО» (до 2026-12-15 — при «Взять в работу»); снимок
пишется в defect_claim того, кто передаёт. Правило (нужно ли фото) — в defect_flow (plate_needed,
perform_action).
Сайт (blueprints/defects.py) и Telegram-бот (tg_actions.py) кладут снимок сюда одинаково.
Шильдики лежат отдельно от фото дефекта (uploads/nameplates): их удаляет срок хранения, и он не
должен дотянуться до фото дефекта.
"""
import os
import uuid

from app import defect_flow as df

# Что принимаем от бота: Telegram отдаёт байты, расширение берём по их началу, а не по имени.
_MAGIC = ((b'\xff\xd8\xff', '.jpg'), (b'\x89PNG\r\n\x1a\n', '.png'))


def folder(db_path):
    d = os.path.join(os.path.dirname(db_path), 'uploads', 'nameplates')
    os.makedirs(d, exist_ok=True)
    return d


def new_name(defect_id, ext):
    return f'{defect_id}_{uuid.uuid4().hex}{ext}'


def image_ext(data):
    """Расширение по содержимому: JPEG / PNG / WebP; не картинка — None."""
    data = data or b''
    for magic, ext in _MAGIC:
        if data.startswith(magic):
            return ext
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    return None


def save_bytes(db_path, defect_id, data):
    """Сохранить снимок (из бота) → имя файла; не картинка — None."""
    ext = image_ext(data)
    if not ext:
        return None
    fname = new_name(defect_id, ext)
    with open(os.path.join(folder(db_path), fname), 'wb') as f:
        f.write(data)
    return fname


def remove(db_path, fname):
    """Удалить файл шильдика (только по basename в папке шильдиков; нет файла — не ошибка)."""
    if not fname:
        return
    try:
        p = os.path.join(folder(db_path), os.path.basename(fname))
        if os.path.isfile(p):
            os.remove(p)
    except OSError:
        pass


def purge_expired(conn, db_path, now=None):
    """Срок хранения: дефект закрыт и прошло окно серийности → файл удаляем, отметка «шильдик
    подтверждён» остаётся. Сначала запись в базе, потом файл — ссылки на удалённый файл не будет.
    → сколько файлов удалено."""
    old = df.nameplates_to_purge(conn, now)
    for cid, _path in old:
        df.mark_nameplate_purged(conn, cid)
    conn.commit()
    for _cid, path in old:
        remove(db_path, path)
    return len(old)
