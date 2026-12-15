# The watchdog of Autocash on a Windows dev machine: PostgreSQL of Autocash and the process of Autocash itself.
#
#   .\deploy\windows\autocash-watch.ps1            # one check: starts what is not running
#   .\deploy\windows\autocash-watch.ps1 -Install   # the task "Autocash watchdog": at logon and every minute (TZ-07)
#   .\deploy\windows\autocash-watch.ps1 -Uninstall
#
# It starts Autocash only when no process `autocash.cli.run` exists (a running one is never touched, so a
# restart by hand is not fought). A start rotates data\run.log to run.<time>.log. The secrets are read from
# "secrets\AutoCash Secrets\pg.env" and given to the new process through its environment only; they are never
# printed or logged. The log of this script: data\watch.log (kept short): only actions are written, not every check,
# and run.log is rotated only right before a start. Autocash ends with code 3 when its buffer thread is dead (TZ-07).
param(
    [switch]$Install,
    [switch]$Uninstall,
    [int]$EveryMinutes = 1,
    [string]$SecretsDir = (Join-Path (Split-Path $PSScriptRoot -Parent | Split-Path -Parent | Split-Path -Parent) "secrets\AutoCash Secrets")
)
$ErrorActionPreference = "Stop"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$dataDir = Join-Path $root "data"
$watchLog = Join-Path $dataDir "watch.log"
$task = "Autocash watchdog"

function Write-Watch([string]$text) {
    New-Item -ItemType Directory -Force $dataDir | Out-Null
    Add-Content -Path $watchLog -Value ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $text) -Encoding UTF8
    if ((Test-Path $watchLog) -and (Get-Item $watchLog).Length -gt 200KB) {
        $tail = Get-Content $watchLog -Tail 300 -Encoding UTF8
        Set-Content -Path $watchLog -Value $tail -Encoding UTF8
    }
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "task removed: $task"
    return
}

if ($Install) {
    $script = Join-Path $PSScriptRoot "autocash-watch.ps1"
    # conhost --headless: no console window at all (-WindowStyle Hidden alone still flashes a cmd window every run)
    $action = New-ScheduledTaskAction -Execute "conhost.exe" -Argument "--headless powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`"" -WorkingDirectory $root
    $repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $EveryMinutes)
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName $task -Action $action -Trigger @($repeat, $logon) -Settings $settings `
        -Description "Every $EveryMinutes min: starts PostgreSQL of Autocash and Autocash if they are not running (autocash-watch.ps1)" -Force | Out-Null
    Write-Output "task installed: $task (every $EveryMinutes min and at logon)"
    return
}

# ---- one check ----------------------------------------------------------------------------------------------
$mutex = New-Object System.Threading.Mutex($false, "Global\AutocashWatchdog")
if (-not $mutex.WaitOne(0)) { return }  # another check is running
try {
    $pg = Join-Path $PSScriptRoot "autocash-pg.ps1"
    if (-not (Get-NetTCPConnection -LocalPort 5434 -State Listen -ErrorAction SilentlyContinue)) {
        Write-Watch "PostgreSQL (5434) is not running: starting"
        try { & $pg start | Out-Null; Write-Watch "PostgreSQL started" } catch { Write-Watch "PostgreSQL NOT started: $($_.Exception.Message)"; return }
    }
    $running = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*autocash.cli.run*" }
    if ($running) { return }
    Write-Watch "Autocash is not running: starting"
    $envFile = Join-Path $SecretsDir "pg.env"
    $line = Get-Content $envFile -Encoding UTF8 | Where-Object { $_ -like "AUTOCASH_PG_DSN=*" } | Select-Object -First 1
    if (-not $line) { Write-Watch "no AUTOCASH_PG_DSN in the secrets file: not started"; return }
    $log = Join-Path $dataDir "run.log"
    if (Test-Path $log) { Rename-Item $log ("run.{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss")) }
    $env:AUTOCASH_PG_DSN = $line.Substring($line.IndexOf("=") + 1).Trim()
    $env:AUTOCASH_SESSION_KEY_FILE = Join-Path $SecretsDir "session.key"
    $env:PYTHONIOENCODING = "utf-8"
    try {
        $p = Start-Process -FilePath (Join-Path $root ".venv\Scripts\python.exe") -WorkingDirectory $root `
            -ArgumentList "-m", "autocash.cli.run", "--config", "config", "--data", "data" -WindowStyle Hidden `
            -RedirectStandardError $log -RedirectStandardOutput (Join-Path $dataDir "run.out.log") -PassThru
        Write-Watch "Autocash started, PID $($p.Id)"
    } finally {
        Remove-Item Env:AUTOCASH_PG_DSN, Env:AUTOCASH_SESSION_KEY_FILE, Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
    }
} finally {
    $mutex.ReleaseMutex()
}
