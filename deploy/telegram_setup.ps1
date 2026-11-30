<#
  Telegram bot setup on the shop server. Run once after the release with Telegram for area
  heads (and again any time the token changes), in an Administrator PowerShell:
      powershell -ExecutionPolicy Bypass -File C:\WeldTeam\deploy\telegram_setup.ps1
  Steps:
    1. Backs up .env and adds EMPTY lines for the keys that are missing:
         WELDTEAM_TG_BOT_TOKEN, WELDTEAM_TG_BOT_USERNAME, WELDTEAM_SITE_URL
       Values already in .env are kept as they are and never printed.
    2. Opens .env in Notepad: paste the bot token from @BotFather, the bot name (without @)
       and the site address as phones open it (http://<server>:<port>). Save, close Notepad.
    3. Checks the values without printing the token, asks Telegram who the bot is (getMe)
       with the server's own Python - the same HTTPS check the site uses - and only then
       restarts the service and looks for the Telegram start lines in logs\server.log.
  With -BotName <name> -SiteUrl <address> the new lines come prefilled - only the token is
  pasted by hand:
      ... telegram_setup.ps1 -BotName my_bot -SiteUrl http://<server>:<port>
  The token is a secret: it stays only in .env. -NoEdit skips Notepad on a re-run.
  Run it yourself (it waits for Notepad and Enter), not from a non-interactive tool.
  Messages are in English on purpose (reliable under any Windows codepage).
#>
param(
  [string]$Dir     = 'C:\WeldTeam',
  [string]$Branch  = 'PROD',
  [string]$Service = 'WeldTeamMES',
  [string]$BotName = '',
  [string]$SiteUrl = '',
  [switch]$NoEdit
)
$ErrorActionPreference = 'Stop'
function Info($m){ Write-Host "[WeldTeam] $m" -ForegroundColor Cyan }
function Warn($m){ Write-Host "[WeldTeam] $m" -ForegroundColor Yellow }
function Die($m){ Write-Host "[WeldTeam] ERROR: $m" -ForegroundColor Red; exit 1 }

$envFile = "$Dir\.env"
$py = "$Dir\.venv\Scripts\python.exe"
if (-not (Test-Path $envFile)) { Die "$envFile not found - run deploy\install.ps1 first. Nothing was changed." }
if (-not (Test-Path $py)) { Die "$py not found - run deploy\install.ps1 first. Nothing was changed." }
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
         ).IsInRole([Security.Principal.WindowsBuiltinRole]::Administrator)
if (-not $admin) { Die 'run in an Administrator PowerShell - restarting the service needs it. Nothing was changed.' }

# The server runs the production branch; Telegram for area heads arrives with it (update.ps1).
$ErrorActionPreference = 'Continue'
$head = & git -C $Dir rev-parse --abbrev-ref HEAD 2>$null
$ErrorActionPreference = 'Stop'
if ($head -and $head -ne $Branch) { Warn "Server checkout is on '$head', expected '$Branch' - run deploy\update.ps1 first." }

# 1) Empty lines for missing keys. Only key NAMES are looked up; values are not read out.
# -BotName / -SiteUrl prefill the new lines, so only the token is left to paste in Notepad.
$keys = [ordered]@{ 'WELDTEAM_TG_BOT_TOKEN' = ''; 'WELDTEAM_TG_BOT_USERNAME' = $BotName.Trim().TrimStart('@');
                    'WELDTEAM_SITE_URL' = $SiteUrl.Trim() }
$missing = @($keys.Keys | Where-Object { -not (Select-String -Path $envFile -Pattern "^\s*$_\s*=" -Quiet) })
if ($missing.Count) {
  $backup = "$envFile.bak-" + (Get-Date -Format 'yyyyMMdd-HHmmss')
  Copy-Item $envFile $backup
  Info "Backup of .env: $backup"
  $lines = @('', '# Telegram (deploy\telegram_setup.ps1): bot token and name from @BotFather; site address for message buttons') +
           @($missing | ForEach-Object { "$_=$($keys[$_])" })
  [IO.File]::AppendAllText($envFile, ($lines -join "`r`n") + "`r`n", (New-Object Text.UTF8Encoding($false)))
  Info ('Added empty lines to .env for: ' + ($missing -join ', '))
} else {
  Info 'All Telegram keys are already in .env.'
}

# 2) The person pastes the token; the script waits until Notepad is closed.
if (-not $NoEdit) {
  Info 'Notepad: fill WELDTEAM_TG_BOT_TOKEN, WELDTEAM_TG_BOT_USERNAME (no @), WELDTEAM_SITE_URL. Save (Ctrl+S) and CLOSE Notepad.'
  Start-Process notepad.exe -ArgumentList "`"$envFile`"" -Wait
  # new Notepad (Windows 11) may return at once when another Notepad window is open
  [void](Read-Host '[WeldTeam] Press Enter after .env is saved')
}

# 3) Check with the server's Python (python-dotenv, urllib) - the token is never printed.
$check = @'
import json, re, sys, urllib.request
from dotenv import dotenv_values
v = dotenv_values(sys.argv[1])
tok = (v.get('WELDTEAM_TG_BOT_TOKEN') or '').strip()
user = (v.get('WELDTEAM_TG_BOT_USERNAME') or '').strip().lstrip('@')
site = (v.get('WELDTEAM_SITE_URL') or '').strip()
print('token: ' + ('OK' if re.fullmatch(r'\d{6,12}:[A-Za-z0-9_-]{30,}', tok) else 'MISSING or not a bot token'))
print('bot name: ' + ('OK' if user else 'MISSING'))
print('site address for buttons: ' + (site or 'EMPTY - messages will have no buttons'))
if not tok or not user:
    sys.exit(2)
try:
    with urllib.request.urlopen('https://api.telegram.org/bot' + tok + '/getMe', timeout=20) as r:
        me = json.loads(r.read().decode())
except Exception as e:
    print('Telegram: FAILED - ' + type(e).__name__ + ': ' + str(e).replace(tok, '<token>')[:200])
    sys.exit(3)
got = (me.get('result') or {}).get('username') or ''
print('Telegram: OK, bot @' + got)
if got.lower() != user.lower():
    print('WARNING: WELDTEAM_TG_BOT_USERNAME does not match the token - the bot is @' + got)
'@
$tmp = Join-Path $env:TEMP ('weldteam_tg_check_' + [guid]::NewGuid().ToString('N') + '.py')
Set-Content -Path $tmp -Value $check -Encoding ASCII
$ErrorActionPreference = 'Continue'
try { & $py -I $tmp $envFile 2>&1 | ForEach-Object { Write-Host "  $_" }; $code = $LASTEXITCODE }
finally { Remove-Item $tmp -Force -ErrorAction SilentlyContinue; $ErrorActionPreference = 'Stop' }
if ($code -eq 2) { Die 'token or bot name is empty in .env - fill them and run this script again. Service not restarted.' }
if ($code -ne 0) {
  Write-Host '[WeldTeam] Telegram is not reachable from this server. Service not restarted.' -ForegroundColor Red
  Write-Host '  CERTIFICATE_VERIFY_FAILED: an antivirus/proxy replaces HTTPS certificates - ask IT for an' -ForegroundColor Yellow
  Write-Host '  exclusion for api.telegram.org (do not turn certificate checks off in the code).' -ForegroundColor Yellow
  Write-Host '  HTTP 401/404: wrong token. Timeout/connection error: no internet access to api.telegram.org:443.' -ForegroundColor Yellow
  Write-Host '  Fix it and run: powershell -ExecutionPolicy Bypass -File C:\WeldTeam\deploy\telegram_setup.ps1 -NoEdit' -ForegroundColor Yellow
  exit 1
}

# 4) Restart and look for the Telegram start lines written after the restart.
$log = "$Dir\logs\server.log"
$from = if (Test-Path $log) { (Get-Item $log).Length } else { 0 }
$nssm = "$Dir\deploy\nssm.exe"
Info 'Restarting service ...'
if (Test-Path $nssm) { & $nssm restart $Service | Out-Null } else { Restart-Service $Service }
Start-Sleep -Seconds 20
if (Test-Path $log) {
  $fs = [IO.File]::Open($log, 'Open', 'Read', 'ReadWrite')
  try {
    if ($from -gt $fs.Length) { $from = 0 }
    [void]$fs.Seek($from, 'Begin')
    $buf = New-Object byte[] ($fs.Length - $from)
    [void]$fs.Read($buf, 0, $buf.Length)
  } finally { $fs.Close() }
  $new = [Text.Encoding]::GetEncoding(28591).GetString($buf)
  if ($new -match 'CERTIFICATE_VERIFY_FAILED') { Warn "CERTIFICATE_VERIFY_FAILED in $log - see the antivirus note above." }
  if (([regex]::Matches($new, 'Telegram')).Count -ge 2) { Info 'Telegram sender and bot are running.' }
  else { Warn "Telegram start lines not found in $log yet - open the log and check." }
} else {
  Warn "$log not found - check that the service $Service is running."
}
Info 'Done. On the site the Defects page now shows the Telegram banner. Next: Users page - mark area heads and check their zones.'
