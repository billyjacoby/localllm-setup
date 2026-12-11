# Run the gateway at logon, without a console window, and restart it if it fails.
# Run from an elevated PowerShell, signed in as the user who plays games on this PC.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\pythonw.exe'
foreach ($needed in $python, (Join-Path $root 'config.json')) {
    if (-not (Test-Path -LiteralPath $needed)) { throw "Missing $needed. Follow Setup in README.md first." }
}

# Windows only shows toast notifications for a registered app id.
$appId = 'HKCU:\Software\Classes\AppUserModelId\LlmGameGateway'
New-Item -Path $appId -Force | Out-Null
Set-ItemProperty -Path $appId -Name DisplayName -Value 'Local models'

$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$task = @{
    TaskName  = 'LLM Game Gateway'
    Action    = New-ScheduledTaskAction -Execute $python -Argument "`"$(Join-Path $root 'gateway.py')`"" -WorkingDirectory $root
    Trigger   = New-ScheduledTaskTrigger -AtLogOn -User $user
    Principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
    Settings  = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 100 -RestartInterval (New-TimeSpan -Minutes 1)
}
Register-ScheduledTask @task -Force | Out-Null
Start-ScheduledTask -TaskName $task.TaskName
"Installed and started '$($task.TaskName)' for $user."
