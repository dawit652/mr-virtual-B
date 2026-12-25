# Runs the recorder in the background whenever you are signed in to Windows.
#   startup.ps1           check .env with one real read of every game, then switch it on
#   startup.ps1 -Status   is it running, and the last log lines
#   startup.ps1 -Remove   stop it and switch it off
param(
    [switch]$Status,
    [switch]$Remove,
    [string]$TaskName = "mr-virtual-B recorder"
)
$ErrorActionPreference = "Stop"
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$pythonw = Join-Path $PSScriptRoot ".venv\Scripts\pythonw.exe"
$logFile = Join-Path $PSScriptRoot "logs\recorder.log"
$task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue

if ($Status) {
    if ($task) { Write-Host "$TaskName : $($task.State)" } else { Write-Host "$TaskName : not switched on" }
    if (Test-Path -LiteralPath $logFile) { Get-Content -LiteralPath $logFile -Tail 10 }
    exit 0
}

if ($Remove) {
    if ($task) {
        Stop-ScheduledTask -TaskName $TaskName
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Switched off. Saved rounds are still in Postgres."
    } else { Write-Host "It was not switched on." }
    exit 0
}

if (-not (Test-Path -LiteralPath $pythonw)) { Write-Host "Set up .venv first (see README.md)."; exit 1 }
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot ".env"))) {
    Write-Host "Copy .env.example to .env and fill it in first."; exit 1
}

# One real read: checks the database and the login before anything is switched on
Push-Location -LiteralPath $PSScriptRoot
$ErrorActionPreference = "Continue"
& $python -m recorder --once
$code = $LASTEXITCODE
$ErrorActionPreference = "Stop"
Pop-Location
if ($code -ne 0) { Write-Host "Not switched on: fix the problem above, then run this again."; exit 1 }

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "-m recorder --log logs\recorder.log" -WorkingDirectory $PSScriptRoot
# Every 5 minutes Windows starts it if it is not already running: after sign-in, a crash, or Postgres being late
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
if ($task) { Stop-ScheduledTask -TaskName $TaskName }
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "Saves behulusport.com virtual game rounds to Postgres" -Force | Out-Null
Start-ScheduledTask -TaskName $TaskName
Write-Host "Switched on. It starts by itself within 5 minutes of signing in to Windows."
