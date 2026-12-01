# Load Grid-India reports into Neon: updates the code, then loads every day
# from the newest one already in the database up to yesterday. Run it as often
# or as rarely as you like - after a break it catches up on all missed days.
#
# Started by the Task Scheduler entry and by the desktop shortcut that
# setup_windows.ps1 creates. -Show (the shortcut) prints the result and waits.
param([switch]$Show)

$PSDefaultParameterValues['*:Encoding'] = 'utf8'   # keep grid.log in one encoding
$AppDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $AppDir
$Py  = Join-Path $AppDir '.venv\Scripts\python.exe'
$Log = Join-Path $AppDir 'grid.log'

if ($Show) { Write-Host 'Updating India Grid data from Grid-India... (a long break can take several minutes)' }
"---- $((Get-Date).ToString('yyyy-MM-dd HH:mm')) local" | Out-File $Log -Append
git pull --ff-only -q *>> $Log
& $Py -m pip install -q -r requirements.txt *>> $Log
& $Py -m pipeline.extract_grid direct *>> $Log
$status = $LASTEXITCODE

# Keep the log small.
$lines = Get-Content $Log
if ($lines.Count -gt 5000) { $lines | Select-Object -Last 2000 | Set-Content $Log }

if ($Show) {
    Get-Content $Log | Select-String -Pattern 'direct: checking|downloaded|rows written|Error|error' |
        Select-Object -Last 15 | ForEach-Object { $_.Line }
    if ($status -eq 0) { Write-Host "`nDone." -ForegroundColor Green }
    else { Write-Host "`nSomething failed - send the lines above (or $Log) to Claude." -ForegroundColor Red }
    Read-Host 'Press Enter to close'
}
exit $status
