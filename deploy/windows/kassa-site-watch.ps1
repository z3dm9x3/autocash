# The watchdog of the site of the kassas (autocashwebkassa_site): starts it when it is not running.
#
#   .\deploy\windows\kassa-site-watch.ps1            # one check: starts the site when port 8080 is free
#   .\deploy\windows\kassa-site-watch.ps1 -Install   # the task "Kassa site": at logon and every 5 minutes
#   .\deploy\windows\kassa-site-watch.ps1 -Uninstall
#
# The site listens on 127.0.0.1 only; it is published with `tailscale funnel --bg 8080` (the setting of Tailscale
# survives a restart, so only the process has to be started). Its log: data\kassa_site.log.
param(
    [switch]$Install,
    [switch]$Uninstall,
    [int]$Port = 8080,
    [int]$EveryMinutes = 5
)
$ErrorActionPreference = "Stop"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$task = "Kassa site"

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
    "removed task '$task'"
    return
}
if ($Install) {
    $self = Join-Path $PSScriptRoot "kassa-site-watch.ps1"
    $action = New-ScheduledTaskAction -Execute "powershell.exe" `
        -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$self`" -Port $Port"
    $logon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $repeat = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $EveryMinutes)
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew
    Register-ScheduledTask -TaskName $task -Action $action -Trigger @($logon, $repeat) -Settings $settings `
        -Description "Starts the site autocash.web.kassa_site when it is not running" -Force | Out-Null
    "installed task '$task': at logon and every $EveryMinutes min"
    return
}

if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { return }  # running
$py = Join-Path $root ".venv\Scripts\python.exe"
Start-Process -FilePath $py -ArgumentList "-m", "autocash.web.kassa_site.server", "$Port" -WorkingDirectory $root `
    -WindowStyle Hidden -RedirectStandardOutput (Join-Path $root "data\kassa_site.out.log") `
    -RedirectStandardError (Join-Path $root "data\kassa_site.log")
