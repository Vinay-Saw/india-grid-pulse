# One-time setup: load Grid-India reports from your own Windows PC or laptop.
# A PC in India can reach Grid-India, which refuses GitHub's servers abroad.
# Safe to run again.
#
#   1. Install Python 3.10+ and Git once (PowerShell):
#        winget install -e --id Python.Python.3.12
#        winget install -e --id Git.Git
#      then close and reopen PowerShell.
#   2. Run this script:
#        powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
#
# What it does:
#   1. checks that Grid-India answers from this PC
#   2. clones the repo to %USERPROFILE%\india-grid-pulse and creates a virtualenv
#   3. asks for the Neon connection string and stores it in .env (only on this PC)
#   4. runs one load of the last 7 days as a test
#   5. schedules it daily at 11:47 and 16:47; a missed run starts when the PC is next on

$ErrorActionPreference = 'Stop'
$RepoUrl = 'https://github.com/Vinay-Saw/india-grid-pulse.git'
$AppDir  = Join-Path $env:USERPROFILE 'india-grid-pulse'
$TaskName = 'India Grid Pulse - Grid-India load'

Write-Host '== 1/5  Can this PC reach Grid-India?'
$month = (Get-Date).ToUniversalTime().ToString('yyyy/MM')
try {
    $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 `
        -Uri "https://webcdn.grid-india.in/?list-type=2&prefix=files/grdw/$month/"
    Write-Host "   webcdn.grid-india.in answered HTTP $($r.StatusCode)"
} catch {
    Write-Host "   Grid-India did not answer: $($_.Exception.Message)"
    Write-Host '   Check the internet connection (a VPN outside India will be refused) and try again.'
    exit 1
}

Write-Host '== 2/5  Code and Python packages'
foreach ($tool in 'git', 'python') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Host "   '$tool' was not found. Install it (see the top of this file), reopen PowerShell, run again."
        exit 1
    }
}
if (Test-Path (Join-Path $AppDir '.git')) {
    git -C $AppDir pull --ff-only -q
} else {
    git clone -q $RepoUrl $AppDir
}
Set-Location $AppDir
if (-not (Test-Path '.venv')) { python -m venv .venv }
$Py = Join-Path $AppDir '.venv\Scripts\python.exe'
& $Py -m pip install -q --upgrade pip
& $Py -m pip install -q -r requirements.txt

Write-Host '== 3/5  Neon connection string'
$EnvFile = Join-Path $AppDir '.env'
if (-not (Test-Path $EnvFile) -or (Get-Item $EnvFile).Length -eq 0) {
    $secure = Read-Host '   Paste NEON_DATABASE_URL (hidden), then Enter' -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $url = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
    if ($url -notmatch '^postgres(ql)?://') { Write-Host "   That doesn't look like a postgresql:// URL"; exit 1 }
    [IO.File]::WriteAllText($EnvFile, "NEON_DATABASE_URL=$url`n")   # UTF-8, no BOM
}
# Only this Windows user may read .env.
icacls $EnvFile /inheritance:r /grant:r "$($env:USERNAME):(R,W)" | Out-Null

Write-Host '== 4/5  Test load (last 7 days from Grid-India)'
& $Py -m pipeline.extract_grid direct
if ($LASTEXITCODE -ne 0) { Write-Host '   The load failed; send the output above to Claude.'; exit 1 }
$found = @'
from pipeline.db import connect
with connect() as c:
    print(c.execute("SELECT count(*) FROM mart.agg_daily_grid_india "
                    "WHERE source = 'grid-india' AND report_date >= current_date - 10").fetchone()[0])
'@ | & $Py -
Write-Host "   days loaded straight from Grid-India: $found"
if ("$found".Trim() -eq '0') {
    Write-Host '   Connected, but no reports were found. Send the output above to Claude before scheduling.'
    exit 1
}

Write-Host '== 5/5  Scheduling at 11:47 and 16:47 every day'
$runner = Join-Path $AppDir 'scripts\local_pc\run_grid.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`""
$triggers = @((New-ScheduledTaskTrigger -Daily -At '11:47'), (New-ScheduledTaskTrigger -Daily -At '16:47'))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 20)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -Description 'Downloads the daily Grid-India PSP report into Neon (india-grid-pulse).' -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Select-Object TaskName, State | Format-Table -AutoSize
Write-Host "Done. Log: $AppDir\grid.log   Remove later with: Unregister-ScheduledTask -TaskName '$TaskName'"
