# Hourly backup trigger for the Nijmegen tracker, run by the Windows task
# "NijmegenTracker-HourlyTrigger" on the owner's VPS.
# GitHub's own schedule (cron in hourly-check.yml) often runs late or not at all,
# so this asks GitHub to run the check now. It skips when a run started in the
# last 40 minutes (e.g. GitHub's own schedule) and stops after the test ends.
# Uses the gh login stored in Windows Credential Manager; no token in this file.

$ErrorActionPreference = "Stop"
$Repo     = "KarwanG/nijmegen-early-listings"
$Workflow = "hourly-check.yml"
$TestEnd  = [datetime]::Parse("2026-12-24T18:00:00Z").ToUniversalTime()
$Home2    = "C:\Users\Administrator\nijmegen-tracker-vps"
$Log      = Join-Path $Home2 "trigger.log"
$Gh       = "C:\Program Files\GitHub CLI\gh.exe"
$env:GH_CONFIG_DIR = Join-Path $Home2 "gh"   # hosts.yml (no token) lives here
$env:GH_PROMPT_DISABLED = "1"

function Write-Log($msg) {
    $line = "{0:u}  {1}" -f (Get-Date).ToUniversalTime(), $msg
    Add-Content -Path $Log -Value $line -Encoding utf8
    $all = Get-Content $Log
    if ($all.Count -gt 600) { $all | Select-Object -Last 500 | Set-Content $Log -Encoding utf8 }
}

try {
    $now = (Get-Date).ToUniversalTime()
    if ($now -gt $TestEnd) { Write-Log "test period over, nothing to do"; exit 0 }

    $last = & $Gh run list --repo $Repo --workflow $Workflow -L 1 --json createdAt,event,status | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw "gh run list failed (exit $LASTEXITCODE)" }
    if ($last) {
        $age = ($now - ([datetime]$last[0].createdAt).ToUniversalTime()).TotalMinutes
        if ($age -lt 40) {
            Write-Log ("skip: a run started {0:N0} min ago ({1}, {2})" -f $age, $last[0].event, $last[0].status)
            exit 0
        }
    }
    & $Gh workflow run $Workflow --repo $Repo
    if ($LASTEXITCODE -ne 0) { throw "gh workflow run failed (exit $LASTEXITCODE)" }
    Write-Log "started a run"
} catch {
    Write-Log ("ERROR: " + $_.Exception.Message)
    exit 1
}
