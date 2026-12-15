"""Фото дефекта на этапе отдела: папка файлов и запись снимка, присланного не через форму сайта.

Сайт кладёт фото из карточки сам (blueprints/defects._save_photos) — в ту же папку. Отсюда —
снимок точки, который Telegram-бот принял при «✓ Закрыть» (правило «закрыть — с фото точки»:
defect_flow.close_photo_required): ложится на открытый этап дефекта, как фото из карточки.
"""
import os
import uuid

from app import defect_flow as df
from app.nameplates import image_ext


def folder(db_path):
    d = os.path.join(os.path.dirname(db_path), 'uploads', 'defects')
    os.makedirs(d, exist_ok=True)
    return d


def save_bytes(conn, db_path, defect_id, uid, data):
    """Снимок (байты) → файл + строка defect_photo на открытом этапе; не картинка — None.
    Без commit: строку подтверждает действие (perform_action), откат — у вызывающего.
    → имя файла."""
    ext = image_ext(data)
    if not ext:
        return None
    sid = df.open_stage_id(conn, defect_id)
    row = conn.execute('SELECT dept FROM defect_stage WHERE UniqueID=?', (sid,)).fetchone() if sid else None
    fname = f'{defect_id}_{uuid.uuid4().hex}{ext}'
    with open(os.path.join(folder(db_path), fname), 'wb') as f:
        f.write(data)
    conn.execute("""INSERT INTO defect_photo
                      (defect_id, path, uploaded_by, stage_dept, stage_id, occurrence_id, taken_at_stage_id, ts)
                    VALUES (?,?,?,?,?,NULL,?,?)""", (defect_id, fname, uid, row[0] if row else None, sid, sid, df._now()))
    return fname


def remove_file(db_path, fname):
    """Удалить файл фото (только по basename в папке фото; нет файла — не ошибка)."""
    if not fname:
        return
    try:
        p = os.path.join(folder(db_path), os.path.basename(fname))
        if os.path.isfile(p):
            os.remove(p)
    except OSError:
        pass
