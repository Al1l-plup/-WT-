"""Номер недели считается одним правилом: сервер (app/weeks.py) и страница (static/week-strip.js) дают одно и то же."""
import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from app.weeks import monday, week_key

APP = Path(__file__).resolve().parents[1] / 'app'


def test_one_rule_for_date_and_text():
    assert week_key(dt.date(2027, 1, 1)) == week_key('2027-01-01 08:00:00') == '2026-W53'
    assert monday('2026-W53') == dt.date(2026, 12, 28)
    with pytest.raises(ValueError):
        monday('2027-W53')


def test_nobody_counts_weeks_on_their_own():
    own = [p.name for p in APP.rglob('*.py') if p.name != 'weeks.py' and re.search(r'isocalendar\(', p.read_text(encoding='utf-8'))]
    assert own == [], 'неделю считает app/weeks.py'


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_page_and_server_agree():
    days = [(dt.date(2024, 12, 20) + dt.timedelta(days=i)).isoformat() for i in range(0, 1200)]
    code = ("global.window = global; global.document = {}; require(process.argv[1]);"
            f"const d = {json.dumps(days)}; console.log(JSON.stringify(d.map(x => {{ const w = WeekStrip.weekOf(x); "
            "return [w.key, WeekStrip.mondayOf(w.key)]; })));")
    r = subprocess.run(['node', '-e', code, str(APP / 'static/week-strip.js')], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [[week_key(d), monday(week_key(d)).isoformat()] for d in days]
