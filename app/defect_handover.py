"""Передача карточки дефекта между отделами: что следующий отдел должен увидеть первым.

Карточка отвечает на два вопроса раньше, чем показывает историю:
  1) откуда пришла и что с ней сделали (arrival) — «вернулась из ОТО, контрмера выполнена», «УЗК
     отказал в закрытии», «возврат на доработку», «передал отдел …»;
  2) какие причины уже назвали и что стало с каждой (defect_flow.cause_trail).
Только чтение: всё вычисляется из этапов (defect_stage) и ответов чек-листа (defect_stage_cause).
"""
from datetime import datetime

from app import defect_flow as df

# Этап закрыт и следующий открыт одним действием — не дальше этого (сек). Больше — карточка стояла
# закрытой или «не выявленной», и её открыли заново: последний исход этапа уже ни при чём.
GAP = 60
# С чего начинается запись, которую составил сайт по чек-листу (defect_flow.apply_checklist)
SITE_TEXT = ('Нужен ОТО: ', 'Передали «', 'Исправили: ', 'Не исправили: ')


def own_words(text, causes):
    """Слова сотрудника из записи этапа, где итог составил сайт по чек-листу: причины карточка
    показывает отдельным списком, второй раз в тексте они не нужны. Запись чек-листа — первая строка
    сайта, дальше комментарий (defect_flow._with_comment); правили руками — отдаём как есть.
    Строка сайта называет не все причины этапа: для ОТО — только его, без той, что ждёт другой отдел."""
    text = text or ''
    if not causes or not text.startswith(SITE_TEXT):
        return text
    if '\n' in text:
        return text.split('\n', 1)[1].strip()
    named = [x for x in map(df.cause_label, causes) if x in text]
    if not named:
        return text
    tail = text[max(text.rindex(x) + len(x) for x in named):]
    return '' if tail.startswith(';') else tail.strip(' .')     # «; …» — ещё одна причина, а не комментарий


def _seconds(a, b):
    try:
        return abs((datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds())
    except (TypeError, ValueError):
        return None


def arrival(conn, defect_id):
    """Как карточка попала туда, где она сейчас → {kind, dept, by, at, text, cause, vin, stage_id} или
    None (первый этап — ещё никто не отрабатывал). dept/by — кто передал; text — его слова (контрмера,
    причина отказа или возврата, комментарий); stage_id — этап, с которого передали: его фото. kind:
      oto_done, otk_rejected, returned, handed, passed, to_oto — исход прошлого этапа;
      closed       — отдел закрыл, УЗК перепроверяет;     otk_approved — закрыт окончательно;
      serial_repeat — дефект повторился на точке;         reopened     — закрытый открыли заново."""
    d = conn.execute("""SELECT d.status, d.closed_by_dept, d.solution, d.root_cause, d.vin,
                               TRIM(COALESCE(w.surname, '') || ' ' || COALESCE(substr(w.name, 1, 1) || '.', ''))
                        FROM defects d LEFT JOIN worker w ON w.UniqueID = d.worker_solve_id
                        WHERE d.UniqueID=?""", (defect_id,)).fetchone()
    if not d:
        return None
    stages = conn.execute("""SELECT s.UniqueID, s.dept, s.entered_at, s.left_at, s.outcome, s.cause, s.countermeasure, s.note,
                                    TRIM(COALESCE(w.surname, '') || ' ' || COALESCE(substr(w.name, 1, 1) || '.', ''))
                             FROM defect_stage s LEFT JOIN worker w ON w.UniqueID = s.actor_id
                             WHERE s.defect_id=? ORDER BY s.UniqueID""", (defect_id,)).fetchall()
    done = [s for s in stages if s[3]]
    if not done:
        return None
    prev = done[-1]
    cur = stages[-1] if not stages[-1][3] else None
    causes = [{'text': r[0], 'other_text': r[1]} for r in conn.execute(
        'SELECT text, COALESCE(other_text, \'\') FROM defect_stage_cause WHERE stage_id=? ORDER BY UniqueID', (prev[0],))]

    def out(kind, text, cause='', dept=prev[1], by=prev[8], at=prev[3], vin='', stage_id=prev[0]):
        return {'kind': kind, 'dept': dept, 'by': by, 'at': at, 'text': (text or '').strip(),
                'cause': (cause or '').strip(), 'vin': vin or '', 'stage_id': stage_id}

    if d[0] == 'pending_otk':                       # закрыть могли и без этапа — берём саму карточку
        return out('closed', own_words(d[2], causes), '' if causes else d[3], dept=d[1] or prev[1],
                   by=d[5] or prev[8], vin=d[4])
    if d[0] == 'closed':
        return out('otk_approved', prev[7]) if prev[4] == 'otk_approved' else None
    if not cur:                                     # «не выявленные»: ни у кого, последний — конец маршрута
        return out(prev[4], own_words(prev[7], causes))
    gap = _seconds(prev[3], cur[2])
    if prev[4] == 'otk_approved' or (gap is not None and gap > GAP):
        if (cur[7] or '').strip():                  # WeldTeam открыл заново и написал почему
            return out('reopened', cur[7], dept='', by=cur[8], at=cur[2], stage_id=None)
        return out('serial_repeat', '', dept='', by='', at=cur[2], stage_id=None)
    if prev[4] == 'serial_repeat':
        return out('serial_repeat', '', dept='', by='', at=cur[2], stage_id=None)
    if prev[4] == 'oto_done':
        return out('oto_done', prev[6])
    if prev[4] == 'handed' and not causes:          # «Дальше» с оставшейся причиной: первая строка — от сайта,
        return out('handed', (prev[7] or '').partition('\n')[2])   # а причина и так в списке возможных
    return out(prev[4], own_words(prev[7], causes))


def group_brief(conn, ids):
    """Группа карточек кейса без чек-листа: что просили сделать ОТО (карточки в ОТО) или что он сделал
    (вернулись от ОТО) → [{text, n}] — одинаковое один раз, со счётчиком карточек."""
    count = {}
    for did in ids:
        a = arrival(conn, did)
        if not a:
            continue
        lines = [a['text']] if a['text'] else []
        if a['kind'] == 'to_oto':
            lines = [df.cause_label(c) for c in df.cause_trail(conn, did) if c['state'] == 'now'] + lines
        for x in lines:
            count[x] = count.get(x, 0) + 1
    return [{'text': t, 'n': n} for t, n in count.items()]
