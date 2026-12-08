<#
.SYNOPSIS
  Create a Windows scheduled task that runs fetch_and_publish.ps1 every Monday at 09:17.

.DESCRIPTION
  If the computer is off at that time, Windows runs the task the next time it starts
  (StartWhenAvailable). Remove it any time with:
      Unregister-ScheduledTask -TaskName "NexTrend weekly fetch" -Confirm:$false

.EXAMPLE
  .\scripts\register_weekly_task.ps1          # fetch + push to GitHub
  .\scripts\register_weekly_task.ps1 -NoPush  # fetch for the local dashboard only
#>
param([switch]$NoPush)

$repo = Split-Path -Parent $PSScriptRoot
$script = Join-Path $PSScriptRoot "fetch_and_publish.ps1"
$argList = "-NoProfile -ExecutionPolicy Bypass -File `"$script`""
if (-not $NoPush) { $argList += " -Push" }

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argList -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 9:17am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName "NexTrend weekly fetch" -Action $action -Trigger $trigger `
    -Settings $settings -Description "Fetch Google Trends for the NexTrend keyword basket" -Force | Out-Null

Write-Host "Scheduled: every Monday 09:17 (runs at next start-up if the PC was off)."
Write-Host "Log file: $repo\data\fetch-log.txt"
