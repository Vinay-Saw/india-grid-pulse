# Run by Windows Task Scheduler (see setup_windows.ps1): update the code, then
# load any of the last 7 days not yet loaded straight from Grid-India.
# Missing a day is fine: the next run picks up everything from the past week.

$AppDir = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $AppDir
$Py  = Join-Path $AppDir '.venv\Scripts\python.exe'
$Log = Join-Path $AppDir 'grid.log'

"---- $((Get-Date).ToString('yyyy-MM-dd HH:mm')) local" | Out-File $Log -Append -Encoding utf8
git pull --ff-only -q *>> $Log
& $Py -m pip install -q -r requirements.txt *>> $Log
& $Py -m pipeline.extract_grid direct *>> $Log
$status = $LASTEXITCODE

# Keep the log small.
$lines = Get-Content $Log
if ($lines.Count -gt 5000) { $lines | Select-Object -Last 2000 | Set-Content $Log -Encoding utf8 }
exit $status
