# Backups of the PostgreSQL database of Autocash on the Windows machine (TZ-01, D-OPS-1).
#
#   .\deploy\windows\autocash-backup.ps1 -Kind half|daily|auto   # one snapshot (auto: half if one is due, else daily)
#   .\deploy\windows\autocash-backup.ps1 -Verify                  # the newest snapshot restored into a temp cluster
#   .\deploy\windows\autocash-backup.ps1 -Install                 # tasks "Autocash backup" (daily 03:30 local, auto)
#                                                                 # and "Autocash backup verify" (Sunday 04:30 local)
#   .\deploy\windows\autocash-backup.ps1 -Uninstall
#
# Snapshots: <BackupDir>\autocash_<kind>_<yyyyMMdd-HHmm>.dump (pg_dump -Fc), written as *.partial and renamed only when
# complete; kept: half 2 (the 1st and the 15th of a month), daily 7. Next to each - <file>.counts.json (tables and
# rows of key tables before the dump): the verify compares the restored database with it.
# The DSN is read from "secrets\AutoCash Secrets\pg.env" and given to pg_dump through PG* variables of this process
# only: the password never reaches the command line, the console or the log. Log: data\backup.log. The result of the
# last run: data\backup.status.json - Autocash reads it every 10 minutes and puts a card into `logs` on a failure.
# The machine clock is UTC+2: 03:30 local = 04:30 MSK.
param(
    [ValidateSet("half", "daily", "auto")][string]$Kind = "auto",
    [string]$BackupDir = "",
    [int]$Keep = 0,
    [switch]$Verify,
    [switch]$Install,
    [switch]$Uninstall,
    [string]$SecretsDir = (Join-Path (Split-Path $PSScriptRoot -Parent | Split-Path -Parent | Split-Path -Parent) "secrets\AutoCash Secrets"),
    [string]$PgBin = (Get-ChildItem "C:\Program Files\PostgreSQL" -Directory -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.FullName "bin\pg_dump.exe") } |
        Sort-Object { [int]($_.Name -replace '\D', '0') } -Descending | Select-Object -First 1 |
        ForEach-Object { Join-Path $_.FullName "bin" })
)
$ErrorActionPreference = "Stop"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$dataDir = Join-Path $root "data"
if (-not $BackupDir) { $BackupDir = Join-Path $dataDir "backups" }  # customer 2026-12-11: in the project folder for now
$logFile = Join-Path $dataDir "backup.log"
$statusFile = Join-Path $dataDir "backup.status.json"
$KeyTables = @("orders_deposits", "rm_users", "players", "schema_migrations")

function Write-Log([string]$text) {
    New-Item -ItemType Directory -Force $dataDir | Out-Null
    Add-Content -Path $logFile -Value ("{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $text) -Encoding UTF8
}

function Write-Status([bool]$ok, [string]$what, [string]$kind, [string]$file, [string]$err) {
    $status = [ordered]@{ ok = $ok; what = $what; kind = $kind; file = $file; error = $err;
                          at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ") }
    [System.IO.File]::WriteAllText($statusFile, ($status | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
}

function Set-PgEnv {
    # postgresql://user:password@host:port/db -> PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE of this process only.
    $line = Get-Content (Join-Path $SecretsDir "pg.env") -Encoding UTF8 | Where-Object { $_ -like "AUTOCASH_PG_DSN=*" } | Select-Object -First 1
    if (-not $line) { throw "no AUTOCASH_PG_DSN in pg.env" }
    $uri = [System.Uri]($line.Substring($line.IndexOf("=") + 1).Trim())
    $user, $password = $uri.UserInfo.Split(":", 2)
    $env:PGHOST = $uri.Host
    $env:PGPORT = if ($uri.Port -gt 0) { "$($uri.Port)" } else { "5432" }
    $env:PGUSER = [System.Uri]::UnescapeDataString($user)
    $env:PGPASSWORD = [System.Uri]::UnescapeDataString($password)
    $env:PGDATABASE = $uri.AbsolutePath.TrimStart("/")
}

function Clear-PgEnv { Remove-Item Env:PGHOST, Env:PGPORT, Env:PGUSER, Env:PGPASSWORD, Env:PGDATABASE -ErrorAction SilentlyContinue }

function Get-Counts {
    # Tables of the schema public and the rows of the key tables (those that exist).
    $psql = Join-Path $PgBin "psql.exe"
    $counts = [ordered]@{ tables = [int](& $psql -X -At -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") }
    foreach ($t in $KeyTables) {
        $exists = & $psql -X -At -c "SELECT to_regclass('public.$t') IS NOT NULL"
        if ($exists -eq "t") { $counts[$t] = [long](& $psql -X -At -c "SELECT count(*) FROM $t") }
    }
    if ($LASTEXITCODE -ne 0) { throw "psql failed ($LASTEXITCODE)" }
    return $counts
}

function Get-Snapshots([string]$kind) {
    Get-ChildItem -Path $BackupDir -Filter "autocash_${kind}_*.dump" -File -ErrorAction SilentlyContinue | Sort-Object Name
}

function Resolve-Kind {
    # auto: a half snapshot when there is none since the last 1st / 15th of the month (a run missed while the machine
    # was off is made up at the next run), else a daily one.
    if ($Kind -ne "auto") { return $Kind }
    $now = Get-Date
    $boundary = if ($now.Day -ge 15) { Get-Date -Year $now.Year -Month $now.Month -Day 15 -Hour 0 -Minute 0 -Second 0 }
                else { Get-Date -Year $now.Year -Month $now.Month -Day 1 -Hour 0 -Minute 0 -Second 0 }
    $last = Get-Snapshots "half" | Select-Object -Last 1
    if ($null -eq $last -or $last.LastWriteTime -lt $boundary) { return "half" }
    return "daily"
}

function Invoke-Snapshot {
    $kind = Resolve-Kind
    $keep = if ($Keep -gt 0) { $Keep } elseif ($kind -eq "half") { 2 } else { 7 }
    New-Item -ItemType Directory -Force $BackupDir | Out-Null
    $name = "autocash_{0}_{1}.dump" -f $kind, (Get-Date -Format "yyyyMMdd-HHmm")
    $final = Join-Path $BackupDir $name
    $partial = "$final.partial"
    $started = Get-Date
    Set-PgEnv
    try {
        $counts = Get-Counts
        & (Join-Path $PgBin "pg_dump.exe") -Fc --no-password -f $partial 2>&1 | ForEach-Object { Write-Log "pg_dump: $_" }
        if ($LASTEXITCODE -ne 0) { throw "pg_dump exit code $LASTEXITCODE" }
        if (-not (Test-Path $partial) -or (Get-Item $partial).Length -eq 0) { throw "the dump is empty" }
        Move-Item -Force $partial $final
        [System.IO.File]::WriteAllText("$final.counts.json", ($counts | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
    } catch {
        Remove-Item -Force $partial -ErrorAction SilentlyContinue
        throw
    } finally {
        Clear-PgEnv
    }
    $size = [math]::Round((Get-Item $final).Length / 1MB, 1)
    $secs = [int]((Get-Date) - $started).TotalSeconds
    Write-Log "snapshot ok: $kind $name $size MB in $secs s"
    $old = @(Get-Snapshots $kind)
    if ($old.Count -gt $keep) {
        foreach ($f in $old[0..($old.Count - $keep - 1)]) {
            Remove-Item -Force $f.FullName, "$($f.FullName).counts.json" -ErrorAction SilentlyContinue
            Write-Log "removed old snapshot $($f.Name)"
        }
    }
    Write-Status $true "snapshot" $kind $name ""
    Write-Output "snapshot ok: $final ($size MB)"
}

function Invoke-Verify {
    $last = Get-ChildItem -Path $BackupDir -Filter "autocash_*.dump" -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime | Select-Object -Last 1
    if ($null -eq $last) { throw "no snapshot in $BackupDir" }
    $expected = Get-Content "$($last.FullName).counts.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    # A temporary cluster of its own (the user of Autocash may not create databases; the live server is not touched).
    $tmp = Join-Path $env:TEMP ("autocash_verify_" + [guid]::NewGuid().ToString("N"))
    $port = Get-Random -Minimum 55000 -Maximum 59000
    $pgctl = Join-Path $PgBin "pg_ctl.exe"
    $started = Get-Date
    try {
        & (Join-Path $PgBin "initdb.exe") -D "$tmp\data" -U verify -A trust -E UTF8 --locale=C 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "initdb exit code $LASTEXITCODE" }
        # Detached, without a pipe: the server inherits the handles of pg_ctl, a pipe would never close (the same as
        # autocash-pg.ps1). Ready - by pg_isready.
        Start-Process -FilePath $pgctl -WindowStyle Hidden -ArgumentList @("-D", "`"$tmp\data`"", "-l", "`"$tmp\pg.log`"",
            "-o", "`"-p $port -c listen_addresses=127.0.0.1`"", "start")
        $ready = $false
        for ($i = 0; $i -lt 60; $i++) {
            & (Join-Path $PgBin "pg_isready.exe") -h 127.0.0.1 -p $port -q
            if ($LASTEXITCODE -eq 0) { $ready = $true; break }
            Start-Sleep -Seconds 1
        }
        if (-not $ready) { throw "the temporary server did not start" }
        $env:PGHOST = "127.0.0.1"; $env:PGPORT = "$port"; $env:PGUSER = "verify"; $env:PGDATABASE = "postgres"
        & (Join-Path $PgBin "createdb.exe") autocash_verify
        if ($LASTEXITCODE -ne 0) { throw "createdb exit code $LASTEXITCODE" }
        $env:PGDATABASE = "autocash_verify"
        & (Join-Path $PgBin "pg_restore.exe") --no-owner --no-privileges -d autocash_verify $last.FullName 2>&1 |
            ForEach-Object { Write-Log "pg_restore: $_" }
        if ($LASTEXITCODE -ne 0) { throw "pg_restore exit code $LASTEXITCODE" }
        $got = Get-Counts
        $short = @()
        foreach ($p in $expected.PSObject.Properties) {
            if ($null -eq $got[$p.Name] -or [long]$got[$p.Name] -lt [long]$p.Value) { $short += "$($p.Name): $($got[$p.Name]) < $($p.Value)" }
        }
        if ($short.Count -gt 0) { throw ("restored less than dumped: " + ($short -join "; ")) }
    } finally {
        if (Test-Path "$tmp\data\postmaster.pid") {
            Start-Process -FilePath $pgctl -WindowStyle Hidden -Wait -ArgumentList @("-D", "`"$tmp\data`"", "-m", "immediate", "-w", "stop")
        }
        Clear-PgEnv
        Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
    }
    $secs = [int]((Get-Date) - $started).TotalSeconds
    Write-Log "verify ok: $($last.Name) in $secs s"
    Write-Status $true "verify" "" $last.Name ""
    Write-Output "verify ok: $($last.Name)"
}

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName "Autocash backup" -Confirm:$false -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName "Autocash backup verify" -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "tasks removed"
    return
}
if ($Install) {
    $script = Join-Path $PSScriptRoot "autocash-backup.ps1"
    $base = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3)
    $daily = New-ScheduledTaskTrigger -Daily -At "03:30"
    Register-ScheduledTask -TaskName "Autocash backup" -Trigger $daily -Settings $settings -Force `
        -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument "$base -Kind auto" -WorkingDirectory $root) `
        -Description "Autocash: a snapshot of PostgreSQL every night (half on the 1st and 15th, keep 2; daily, keep 7)" | Out-Null
    $weekly = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At "04:30"
    Register-ScheduledTask -TaskName "Autocash backup verify" -Trigger $weekly -Settings $settings -Force `
        -Action (New-ScheduledTaskAction -Execute "powershell.exe" -Argument "$base -Verify" -WorkingDirectory $root) `
        -Description "Autocash: the newest snapshot restored into a temporary cluster and compared" | Out-Null
    Write-Output "tasks installed: Autocash backup (daily 03:30), Autocash backup verify (Sunday 04:30)"
    return
}

$mutex = New-Object System.Threading.Mutex($false, "Global\AutocashBackup")
if (-not $mutex.WaitOne(0)) { Write-Output "another backup run is going"; return }
try {
    if ($Verify) { Invoke-Verify } else { Invoke-Snapshot }
} catch {
    $err = $_.Exception.Message
    Write-Log ("FAILED " + $(if ($Verify) { "verify" } else { "snapshot" }) + ": $err")
    Write-Status $false $(if ($Verify) { "verify" } else { "snapshot" }) $Kind "" $err
    Write-Error $err -ErrorAction Continue
    exit 1
} finally {
    $mutex.ReleaseMutex()
}
