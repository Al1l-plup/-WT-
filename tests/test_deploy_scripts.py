"""Скрипты развёртывания (deploy/*.ps1): защиты, на которые опирается восстановление сервера.

Случай 2026-11-17: обновление Windows на сервере снесло Git и службу WeldTeamMES; установщик
должен восстанавливать стек, не трогая базу, а update.ps1 — находить Git и требовать админа.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[1] / 'deploy'
SCRIPTS = sorted(DEPLOY.glob('*.ps1'))


@pytest.mark.parametrize('path', SCRIPTS, ids=lambda p: p.name)
def test_scripts_are_ascii(path):
    """Сообщения на английском и только ASCII: под кодировкой консоли сервера кириллица в
    PowerShell 5.1 без BOM превращается в «кракозябры» и ломает строки."""
    bad = [i for i, line in enumerate(path.read_bytes().splitlines(), 1) if re.search(rb'[^\x00-\x7f]', line)]
    assert not bad, f'{path.name}: не-ASCII в строках {bad}'


def test_installer_keeps_data_and_rebuilds_broken_venv():
    src = (DEPLOY / 'install.ps1').read_text(encoding='ascii')
    assert "Test-Path $db) { Info 'Database present - not touched.'" in src         # базу не трогает
    assert '$script:Existing -and -not $FreshDb' in src                              # без БД на старой установке — стоп
    assert 'virtualenv is broken or too old' in src and 'Remove-Item "$Dir\\.venv"' in src
    assert "$PyOk = 'Python 3\\.(1[2-9]|[2-9]\\d)'" in src                          # Python 3.12+, как CI
    assert 'safe.directory' in src                                                  # смена владельца папки


def test_update_finds_git_and_requires_admin():
    src = (DEPLOY / 'update.ps1').read_text(encoding='ascii')
    assert 'Get-Command git' in src and r'Git\cmd' in src                             # git вне PATH — ищем сами
    assert 'IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)' in src
    # всё проверяется ДО первой команды, меняющей код
    assert src.index('Run as administrator') < src.index('Git-Do -C $Dir fetch')
    assert src.index('Git not found') < src.index('Git-Do -C $Dir fetch')


@pytest.mark.parametrize('path', SCRIPTS, ids=lambda p: p.name)
def test_server_runs_production_branch(path):
    """Сервер цеха — ветка PROD; DEV (разработка и тест) попадает на сервер только через
    вливание в PROD. Ни один скрипт не берёт код или сам себя из DEV."""
    src = path.read_text(encoding='ascii')
    assert re.search(r"\[string\]\$Branch\s*=\s*'PROD'", src), path.name
    assert '/DEV/' not in src and "'DEV'" not in src, path.name


@pytest.mark.skipif(not (shutil.which('powershell') or shutil.which('pwsh')), reason='нет PowerShell')
@pytest.mark.parametrize('path', SCRIPTS, ids=lambda p: p.name)
def test_scripts_parse(path):
    ps = shutil.which('powershell') or shutil.which('pwsh')
    cmd = ('$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile('
           f"'{path}',[ref]$t,[ref]$e);$e.Count")
    r = subprocess.run([ps, '-NoProfile', '-NonInteractive', '-Command', cmd], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == '0', r.stdout + r.stderr


# ── telegram_setup.ps1: место для токена в .env и проверка бота на сервере ──
def _tg_setup():
    return (DEPLOY / 'telegram_setup.ps1').read_text(encoding='ascii')


def test_telegram_setup_keeps_token_secret_and_order():
    """Токен не выводится; .env копируется до правки; дописываются только недостающие ключи;
    служба перезапускается только после того, как Telegram ответил на getMe."""
    src = _tg_setup()
    assert 'Get-Content $envFile' not in src and "replace(tok, '<token>')" in src
    for key in ('WELDTEAM_TG_BOT_TOKEN', 'WELDTEAM_TG_BOT_USERNAME', 'WELDTEAM_SITE_URL'):
        assert f"'{key}'" in src
    assert src.index('Copy-Item $envFile $backup') < src.index('AppendAllText')
    assert src.index('/getMe') < src.index('Restarting service')
    assert 'IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)' in src
    # имя бота и адрес сайта можно передать параметрами — руками вставляется только токен
    assert "'WELDTEAM_TG_BOT_USERNAME' = $BotName" in src and "'WELDTEAM_SITE_URL' = $SiteUrl" in src
    assert "'WELDTEAM_TG_BOT_TOKEN' = ''" in src


def _tg_check_code():
    return re.search(r"\$check = @'\r?\n(.*?)\r?\n'@", _tg_setup(), re.S).group(1)


@pytest.mark.parametrize('env, line', [
    ('WELDTEAM_TG_BOT_TOKEN=\nWELDTEAM_TG_BOT_USERNAME=\nWELDTEAM_SITE_URL=\n', 'token: MISSING'),
    ('WELDTEAM_TG_BOT_TOKEN=abc\nWELDTEAM_TG_BOT_USERNAME=\n', 'bot name: MISSING'),
])
def test_telegram_setup_check_stops_without_token(tmp_path, env, line):
    """Проверка из скрипта (её же запускает Python сервера): пустой токен или имя — код 2,
    службу скрипт не перезапускает, в Telegram не ходит."""
    import sys
    code = tmp_path / 'check.py'
    code.write_text(_tg_check_code(), encoding='ascii')
    (tmp_path / '.env').write_text(env, encoding='utf-8')
    r = subprocess.run([sys.executable, str(code), str(tmp_path / '.env')], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and line in r.stdout, r.stdout + r.stderr


@pytest.mark.skipif(not (shutil.which('powershell') or shutil.which('pwsh')), reason='нет PowerShell')
def test_telegram_setup_adds_only_missing_lines(tmp_path):
    """Блок «место для токена» из скрипта, как есть: копия .env, пустой токен, имя бота и адрес —
    из параметров; строка, что уже есть в .env, не дублируется и не меняется."""
    block = re.search(r'(# 1\) Empty lines.*?)\r?\n# 2\)', _tg_setup(), re.S).group(1)
    env = tmp_path / '.env'
    env.write_text('HOST=0.0.0.0\nWELDTEAM_SITE_URL=http://old:5000\n', encoding='utf-8')
    script = tmp_path / 'block.ps1'
    script.write_text("$ErrorActionPreference='Stop'\nfunction Info($m){ Write-Host $m }\n"
                      f"$envFile='{env}'\n$BotName='@shop_bot'\n$SiteUrl='http://new:8090'\n" + block,
                      encoding='ascii')
    ps = shutil.which('powershell') or shutil.which('pwsh')
    r = subprocess.run([ps, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(script)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = env.read_text(encoding='utf-8').splitlines()
    assert lines[:2] == ['HOST=0.0.0.0', 'WELDTEAM_SITE_URL=http://old:5000']        # старое — как было
    assert 'WELDTEAM_TG_BOT_TOKEN=' in lines and 'WELDTEAM_TG_BOT_USERNAME=shop_bot' in lines
    assert sum(1 for x in lines if x.startswith('WELDTEAM_SITE_URL=')) == 1
    assert len(list(tmp_path.glob('.env.bak-*'))) == 1
