"""Песочница живой проверки (scripts/qa_server.py): копия БД и фото, реальная БД не трогается."""
import sqlite3

import pytest

from scripts import qa_server


def _real(tmp_path):
    data = tmp_path / 'data'
    (data / 'uploads' / 'defects').mkdir(parents=True)
    (data / 'uploads' / 'defects' / 'p.jpg').write_bytes(b'jpg')
    db = data / 'welding_shop.db'
    c = sqlite3.connect(db)
    c.execute('CREATE TABLE t (x)')
    c.execute('INSERT INTO t VALUES (1)')
    c.commit()
    c.close()
    return db


def test_sandbox_is_a_copy(tmp_path):
    real = _real(tmp_path)
    box = tmp_path / 'box'
    db = qa_server.make_sandbox(real, box)
    assert db == (box / 'welding_shop.db').resolve()
    c = sqlite3.connect(db)
    c.execute('INSERT INTO t VALUES (2)')
    c.commit()
    c.close()
    assert sqlite3.connect(real).execute('SELECT COUNT(*) FROM t').fetchone()[0] == 1   # реальная не изменилась
    assert (box / 'uploads' / 'defects' / 'p.jpg').read_bytes() == b'jpg'


def test_sandbox_is_fresh_each_time(tmp_path):
    real, box = _real(tmp_path), tmp_path / 'box'
    db = qa_server.make_sandbox(real, box)
    c = sqlite3.connect(db)
    c.execute('INSERT INTO t VALUES (2)')
    c.commit()
    c.close()
    db = qa_server.make_sandbox(real, box)
    assert sqlite3.connect(db).execute('SELECT COUNT(*) FROM t').fetchone()[0] == 1


def test_sandbox_never_in_real_data_dir(tmp_path):
    real = _real(tmp_path)
    with pytest.raises(ValueError):
        qa_server.make_sandbox(real, real.parent)
    with pytest.raises(ValueError):
        qa_server.make_sandbox(real, tmp_path)


def test_clean_removes_only_marked_folder(tmp_path):
    real, box = _real(tmp_path), tmp_path / 'box'
    qa_server.make_sandbox(real, box)
    assert qa_server.clean(box) is True and not box.exists()
    other = tmp_path / 'other'
    other.mkdir()
    assert qa_server.clean(other) is False and other.exists()
    assert qa_server.clean(real.parent) is False and real.exists()


# ── --telegram: только тестовый бот, сотрудникам песочница не пишет ──────────
def test_telegram_needs_separate_test_bot():
    with pytest.raises(ValueError, match='WELDTEAM_QA_TG_BOT_TOKEN'):
        qa_server.telegram_env({})
    with pytest.raises(ValueError, match='боевого бота'):
        qa_server.telegram_env({'WELDTEAM_QA_TG_BOT_TOKEN': '123:abc', 'WELDTEAM_QA_TG_BOT_USERNAME': 'qa_bot',
                                'WELDTEAM_TG_BOT_TOKEN': '123:abc'})
    env = qa_server.telegram_env({'WELDTEAM_QA_TG_BOT_TOKEN': ' 999:test ', 'WELDTEAM_QA_TG_BOT_USERNAME': '@qa_bot',
                                  'WELDTEAM_TG_BOT_TOKEN': '123:abc', 'WELDTEAM_SITE_URL': 'http://shop:5000'})
    assert env == {'WELDTEAM_TG_BOT_TOKEN': '999:test', 'WELDTEAM_TG_BOT_USERNAME': 'qa_bot', 'WELDTEAM_SITE_URL': ''}
    env = qa_server.telegram_env({'WELDTEAM_QA_TG_BOT_TOKEN': '999:test', 'WELDTEAM_QA_TG_BOT_USERNAME': 'qa_bot',
                                  'WELDTEAM_QA_SITE_URL': ' http://10.0.0.5:8090 '})
    assert env['WELDTEAM_SITE_URL'] == 'http://10.0.0.5:8090'      # кнопки — только по явному адресу песочницы


def test_reset_telegram_only_in_copy(tmp_path):
    real = _real(tmp_path)
    c = sqlite3.connect(real)
    c.execute('CREATE TABLE worker (UniqueID INTEGER PRIMARY KEY, tg_chat_id TEXT, tg_link_code TEXT)')
    c.execute('CREATE TABLE notification_outbox (id INTEGER PRIMARY KEY, status TEXT)')
    c.executemany('INSERT INTO worker VALUES (?,?,?)', [(1, '501', None), (2, None, 'code'), (3, None, None)])
    c.executemany('INSERT INTO notification_outbox (status) VALUES (?)', [('pending',), ('sent',)])
    c.commit()
    c.close()
    db = qa_server.make_sandbox(real, tmp_path / 'box')
    assert qa_server.reset_telegram(db) == (2, 1)
    copy = sqlite3.connect(db)
    assert copy.execute('SELECT COUNT(*) FROM worker WHERE tg_chat_id IS NOT NULL OR tg_link_code IS NOT NULL').fetchone()[0] == 0
    assert copy.execute('SELECT status FROM notification_outbox').fetchall() == [('sent',)]
    copy.close()
    orig = sqlite3.connect(real)                                   # реальная база не тронута
    assert orig.execute("SELECT tg_chat_id FROM worker WHERE UniqueID=1").fetchone()[0] == '501'
    assert orig.execute('SELECT COUNT(*) FROM notification_outbox').fetchone()[0] == 2
    orig.close()


def test_reset_telegram_on_db_without_telegram(tmp_path):
    db = qa_server.make_sandbox(_real(tmp_path), tmp_path / 'box')
    c = sqlite3.connect(db)
    c.execute('CREATE TABLE worker (UniqueID INTEGER PRIMARY KEY)')
    c.commit()
    c.close()
    assert qa_server.reset_telegram(db) == (0, 0)
