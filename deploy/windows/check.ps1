# check.ps1 - the check of a writer's task (dev/architect.md, the cycle with the developer).
# Run from the root of the live folder (the developer works in branch dev there):
#   powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\check.ps1
# Reads "## Files" and "## Tests" from CLAUDE.md of the folder, then:
#   1. every changed / new / deleted file is listed in Files;
#   2. ruff check on the changed .py files;
#   3. mypy autocash;
#   4. pytest -q on Tests + tests/unit/test_module_contracts.py.
# Prints one line "OK ..." or the failures (at most 40 tail lines per check). Exit code 0 / 1.
# Python - the venv of the main folder, by its absolute path.
param(
    [string]$Root = (Get-Location).Path,
    [string]$Python = 'C:\Users\user\remote-project\Autocash 1.1\.venv\Scripts\python.exe'
)

$ErrorActionPreference = 'Continue'
$env:PYTHONIOENCODING = 'utf-8'
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
Set-Location -LiteralPath $Root

$tail = 40
$failed = $false

function Write-Fail([string]$name, [string[]]$lines) {
    Write-Output "FAIL $name"
    if ($lines) { $lines | Select-Object -Last $tail | ForEach-Object { Write-Output "  $_" } }
}

function Get-Section([string[]]$text, [string]$name) {
    $items = @()
    $inside = $false
    foreach ($line in $text) {
        if ($line -match '^##\s+(.+?)\s*$') { $inside = ($Matches[1] -eq $name); continue }
        if ($inside -and $line -match '^\s*[-*]\s+(.+?)\s*$') {
            $p = $Matches[1].Trim().Trim('`').Trim().Replace('\', '/')
            if ($p -and $p -notmatch '^[<(]' -and $p -ne 'none') { $items += $p }
        }
    }
    return ,$items
}

if (-not (Test-Path -LiteralPath $Python)) { Write-Output "FAIL python not found: $Python"; exit 1 }
if (-not (Test-Path -LiteralPath 'CLAUDE.md')) { Write-Output "FAIL no CLAUDE.md in $Root"; exit 1 }

$task = Get-Content -LiteralPath 'CLAUDE.md' -Encoding UTF8
$files = Get-Section $task 'Files'
$tests = Get-Section $task 'Tests'

# 1. Changed files against Files.
$changed = @()
$changed += & git diff --name-only HEAD 2>$null
$changed += & git ls-files --others --exclude-standard 2>$null
$changed = @($changed | Where-Object { $_ } | ForEach-Object { $_.Trim() } | Sort-Object -Unique)
$extra = @()
foreach ($c in $changed) {
    $ok = $false
    foreach ($f in $files) {
        if ($c -eq $f -or ($f.EndsWith('/') -and $c.StartsWith($f))) { $ok = $true; break }
    }
    if (-not $ok) { $extra += $c }
}
if ($extra.Count -gt 0) { $failed = $true; Write-Fail 'files outside the list Files' $extra }

# 2. ruff on the changed .py files.
$py = @($changed | Where-Object { $_ -like '*.py' -and (Test-Path -LiteralPath $_) })
if ($py.Count -gt 0) {
    $out = & $Python -m ruff check @py 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { $failed = $true; Write-Fail 'ruff' $out }
}

# 3. mypy.
$out = & $Python -m mypy autocash 2>&1 | ForEach-Object { "$_" }
if ($LASTEXITCODE -ne 0) { $failed = $true; Write-Fail 'mypy' $out }

# 4. pytest.
$missing = @($tests | Where-Object { -not (Test-Path -LiteralPath ($_ -replace '::.*$', '')) })
if ($missing.Count -gt 0) { $failed = $true; Write-Fail 'tests not found' $missing }
$run = @($tests | Where-Object { Test-Path -LiteralPath ($_ -replace '::.*$', '') }) + 'tests/unit/test_module_contracts.py'
$out = & $Python -m pytest -q -p no:cacheprovider @run 2>&1 | ForEach-Object { "$_" }
if ($LASTEXITCODE -ne 0) { $failed = $true; Write-Fail 'pytest' $out }

if ($failed) { exit 1 }
Write-Output ("OK: files {0}, ruff {1} file(s), mypy, pytest {2} path(s)" -f $changed.Count, $py.Count, $run.Count)
exit 0
