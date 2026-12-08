<#
.SYNOPSIS
  Fetch the NexTrend keyword basket on this computer and (optionally) push it to GitHub.

.DESCRIPTION
  Backup for the daily GitHub Actions job: a home internet connection is rate-limited by
  Google far less than GitHub's servers. Safe to run any time; it continues where the last
  run (here or on GitHub) stopped.

.EXAMPLE
  .\scripts\fetch_and_publish.ps1            # fetch + update the local dashboard only
  .\scripts\fetch_and_publish.ps1 -Push      # also commit data/published and push to GitHub
  .\scripts\fetch_and_publish.ps1 -Limit 5   # quick test: 5 batches only
#>
param(
    [switch]$Push,
    [int]$Limit = 0
)

# Not "Stop": Windows PowerShell 5.1 turns any git/uv progress text on stderr into a
# terminating error when it is redirected, which would abort a perfectly good run.
$ErrorActionPreference = "Continue"
# Show Thai text correctly in the console (Python prints UTF-8)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
Set-Location (Split-Path -Parent $PSScriptRoot)
$log = Join-Path "data" "fetch-log.txt"
"`n=== $(Get-Date -Format 'yyyy-MM-dd HH:mm') ===" | Out-File -Append -Encoding utf8 $log

if ($Push) {
    # make sure the local branch follows GitHub (first run after cloning or linking the remote)
    git rev-parse --abbrev-ref "@{u}" *> $null
    if ($LASTEXITCODE -ne 0) {
        git branch --set-upstream-to=origin/main *> $null
    }
    git pull --rebase --autostash 2>&1 | Out-File -Append -Encoding utf8 $log
}

uv run nextrend basket load-published 2>&1 | Out-File -Append -Encoding utf8 $log

$fetchArgs = @("run", "nextrend", "basket", "fetch")
if ($Limit -gt 0) { $fetchArgs += @("--limit", "$Limit") }
& uv @fetchArgs 2>&1 | Tee-Object -Append -FilePath $log
$fetchExit = $LASTEXITCODE

uv run nextrend basket publish 2>&1 | Out-File -Append -Encoding utf8 $log

if ($Push) {
    git add data/published
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) {
        git commit -m "data: refresh keyword basket (local $(Get-Date -Format 'yyyy-MM-dd'))" | Out-Null
        git push 2>&1 | Out-File -Append -Encoding utf8 $log
        "pushed" | Out-File -Append -Encoding utf8 $log
    }
}

if ($fetchExit -eq 3) { Write-Host "Google asked to slow down (429). Run again in 30-60 minutes." }
exit 0
