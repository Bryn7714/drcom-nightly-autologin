<#
.SYNOPSIS
Register a Windows Scheduled Task for drcom_autologin.py.

.EXAMPLE
.\install_task.ps1 -WakeToRun
.\install_task.ps1 -TaskName DrcomAutoLogin -At 08:00 -WakeToRun
.\install_task.ps1 -Unregister
#>
[CmdletBinding()]
param(
    [string]$TaskName = 'DrcomAutoLogin',
    [string]$At = '08:00',
    [string]$PythonPath = '',
    [string]$ConfigPath = (Join-Path $PSScriptRoot 'config.json'),
    [switch]$WakeToRun,
    [switch]$Unregister
)

$ErrorActionPreference = 'Stop'

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Output "Removed scheduled task: $TaskName"
    exit 0
}

$scriptPath = Join-Path $PSScriptRoot 'drcom_autologin.py'
if (-not (Test-Path -LiteralPath $scriptPath)) { throw "Missing script: $scriptPath" }
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    throw "Missing local config: $ConfigPath (copy config.example.json to config.json and edit it)"
}
$ConfigPath = (Resolve-Path -LiteralPath $ConfigPath).Path

if (-not $PythonPath) {
    $python = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $python -and $PSVersionTable.PSEdition -eq 'Desktop') {
        # The Microsoft Store python.exe alias can resolve without an installed runtime.
        $python = Get-Command py.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    if ($null -eq $python) { throw 'Python was not found. Pass -PythonPath with the full path to python.exe.' }
    $PythonPath = $python.Source
    if ($python.Name -eq 'py.exe') {
        throw 'Python launcher py.exe was found instead of python.exe. Pass -PythonPath.'
    }
}
$PythonPath = (Resolve-Path -LiteralPath $PythonPath).Path
$pythonDir = Split-Path -Parent $PythonPath
$windowless = Join-Path $pythonDir 'pythonw.exe'
if (Test-Path -LiteralPath $windowless) { $PythonPath = $windowless }

try {
    $atTime = [DateTime]::ParseExact($At, 'HH:mm', [Globalization.CultureInfo]::InvariantCulture)
} catch {
    throw 'At must use 24-hour HH:mm format, for example 08:00.'
}
$atTime = [DateTime]::Today.Add($atTime.TimeOfDay)

$arguments = '"{0}" --config "{1}"' -f $scriptPath, $ConfigPath
$action = New-ScheduledTaskAction -Execute $PythonPath -Argument $arguments -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $atTime
$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited
$settingArgs = @{
    StartWhenAvailable = $true
    AllowStartIfOnBatteries = $true
    DontStopIfGoingOnBatteries = $true
    MultipleInstances = 'IgnoreNew'
    ExecutionTimeLimit = (New-TimeSpan -Minutes 5)
    Hidden = $true
}
if ($WakeToRun) { $settingArgs.WakeToRun = $true }
$settings = New-ScheduledTaskSettingsSet @settingArgs
$description = 'Dr.COM ePortal auto-login. Configuration is stored only in the local config.json.'
$task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description $description
Register-ScheduledTask -TaskName $TaskName -TaskPath '\' -InputObject $task -Force | Out-Null

$registered = Get-ScheduledTask -TaskName $TaskName -TaskPath '\'
$info = Get-ScheduledTaskInfo -InputObject $registered
[pscustomobject]@{
    TaskName = $registered.TaskName
    State = [string]$registered.State
    NextRunTime = $info.NextRunTime
    LastTaskResult = $info.LastTaskResult
    WakeToRun = $registered.Settings.WakeToRun
    StartWhenAvailable = $registered.Settings.StartWhenAvailable
    RunAs = $registered.Principal.UserId
} | Format-List
