# Sets the tempo of Silent Seeker (modules.silent_seeker.config.share in config\autocash.yaml) and restarts
# Autocash so it takes effect. The scan goes on from where it was (its progress and memory survive, D-SS-8).
#
#   .\deploy\windows\ss-share.ps1 -Share 0.85 -Note "17 reads a minute until Monday 06:00 MSK"
#
# -Backfill sets pool.backfill_share too (the limiter caps the backfill priority to it; default 0.5).
# share is the part of the read limit of an account (20 a minute): 0.45 = 9 pages a minute, 0.85 = 17.
param(
    [Parameter(Mandatory = $true)][double]$Share,
    [double]$Backfill = 0.5,  # pool.backfill_share: the part of the reads the backfill priority (SS) may take
    [string]$Note = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$config = Join-Path $root "config\autocash.yaml"
$log = Join-Path $root "data\watch.log"
$value = $Share.ToString([Globalization.CultureInfo]::InvariantCulture)
$reads = [int][Math]::Round($Share * 20)
$comment = if ($Note) { $Note } else { "$reads reads a minute of 20" }
$text = [IO.File]::ReadAllText($config, [Text.Encoding]::UTF8)
$pattern = '(?m)^(\s+share:\s*)[0-9.]+([^\r\n]*)$'
if ($text -notmatch $pattern) { throw "no silent_seeker share in $config" }
$text = [regex]::Replace($text, $pattern, { param($m) $m.Groups[1].Value + $value + "                    # $comment" }, 1)
$bf = $Backfill.ToString([Globalization.CultureInfo]::InvariantCulture)
$text = [regex]::Replace($text, '(?m)^(\s+backfill_share:\s*)[0-9.]+', { param($m) $m.Groups[1].Value + $bf }, 1)
[IO.File]::WriteAllText($config, $text, (New-Object Text.UTF8Encoding $false))
Add-Content -Path $log -Value ("{0} SS share -> {1}, backfill_share -> {3} ({2})" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $value, $comment, $bf) -Encoding UTF8
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*autocash.cli.run*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Start-Sleep -Seconds 3
& (Join-Path $PSScriptRoot "autocash-watch.ps1")
