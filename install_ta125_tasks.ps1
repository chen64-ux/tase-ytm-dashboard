# install_ta125_tasks.ps1 - registers 3 tasks in Windows Task Scheduler (run once, in PowerShell).
#   "TA125 Daily"              - Mon-Fri 19:15 : TA-125 collection + weights + sections 7-8 + dashboard
#   "US Sectors Daily"         - Tue-Sat 05:00 : US sectors (section 9) + dashboard
#   "Normalized PE Overrides"  - Mon      06:00 : refreshes normalized_pe_overrides.json from the
#                                                  Maya financial-reports central table (OneDrive)
# Runs while the user is logged on (needed for git credentials), wakes from sleep, and catches up a missed run.
# Paths are taken from the current Windows user - no hard-coded user name.

$repo = Join-Path $env:USERPROFILE "tase-ytm-dashboard"
if (-not (Test-Path (Join-Path $repo "run_ta125_local.py"))) {
    Write-Host "ERROR: run_ta125_local.py not found in $repo" -ForegroundColor Red
    Write-Host "Clone/copy the repo to that folder first (not under Downloads), then run this script again."
    exit 1
}

$cmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $cmd) { $cmd = Get-Command py -ErrorAction SilentlyContinue }
if (-not $cmd) {
    Write-Host "ERROR: Python not found. Install Python (with 'Add to PATH') and run again." -ForegroundColor Red
    exit 1
}
$py = $cmd.Source
Write-Host "Python: $py"
Write-Host "Repo:   $repo"

function Add-Ta125Task($name, $job, $time, $days) {
    $action   = New-ScheduledTaskAction -Execute $py -Argument "run_ta125_local.py $job" -WorkingDirectory $repo
    $trigger  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At $time
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
                -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "Registered task: $name ($job, $time)"
}

function Add-ScriptTask($name, $scriptFile, $time, $days) {
    $action   = New-ScheduledTaskAction -Execute $py -Argument $scriptFile -WorkingDirectory $repo
    $trigger  = New-ScheduledTaskTrigger -Weekly -DaysOfWeek $days -At $time
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
                -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
    Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
    Write-Host "Registered task: $name ($scriptFile, $time)"
}

Add-Ta125Task "TA125 Daily"      "ta125" "19:15" @("Monday","Tuesday","Wednesday","Thursday","Friday")
Add-Ta125Task "US Sectors Daily" "us"    "05:00" @("Tuesday","Wednesday","Thursday","Friday","Saturday")
Add-ScriptTask "Normalized PE Overrides" "update_normalized_pe_overrides.py" "06:00" @("Monday")

Get-ScheduledTask -TaskName "TA125 Daily","US Sectors Daily","Normalized PE Overrides" | Get-ScheduledTaskInfo |
    Select-Object TaskName, NextRunTime | Format-Table -AutoSize
