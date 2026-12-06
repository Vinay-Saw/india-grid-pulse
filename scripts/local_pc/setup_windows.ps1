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
#   4. runs a first load: every day missing since the newest one in the database
#   5. adds a desktop shortcut "Update India Grid data" to run it whenever you
#      like, and a daily 11:47 / 16:47 task that runs when the PC is next on.
#      Either way each run catches up on all days missed since the last one.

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
# pipeline.check_db_url cleans paste slips, rejects a double paste and
# test-connects; it prints the cleaned string only when it works.
function Test-DbUrl([string]$raw) {
    $env:CHECK_URL = $raw
    try { $out = & $Py -m pipeline.check_db_url } finally { Remove-Item Env:CHECK_URL -ErrorAction SilentlyContinue }
    if ($LASTEXITCODE -eq 0 -and $out) { return ($out | Select-Object -Last 1) }
    return $null
}
$EnvFile = Join-Path $AppDir '.env'
# An earlier version of this script could lock .env so that even Python could
# not read it (PermissionError). Put normal permissions back first; the file is
# locked to this user again further down.
if (Test-Path $EnvFile) { icacls $EnvFile /reset | Out-Null }
if ((Test-Path $EnvFile) -and (Get-Item $EnvFile).Length -gt 0) {
    $saved = (Get-Content $EnvFile | Where-Object { $_ -like 'NEON_DATABASE_URL=*' } | Select-Object -First 1)
    if (-not (Test-DbUrl ("$saved" -replace '^NEON_DATABASE_URL=', ''))) {
        Write-Host '   The saved connection string does not work, so it will be asked again.'
        Remove-Item $EnvFile -Force
    }
}
if (-not (Test-Path $EnvFile)) {
    Write-Host '   Copy it from Neon > Connect (or your GitHub secret). Nothing shows while'
    Write-Host '   you paste - that is normal. Paste ONCE (right-click or Ctrl+V), then Enter.'
    $url = $null
    foreach ($attempt in 1..3) {
        $secure = Read-Host '   NEON_DATABASE_URL' -AsSecureString
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try { $raw = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr) }
        finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr) }
        $url = Test-DbUrl $raw
        if ($url) { break }
        if ($attempt -lt 3) { Write-Host "   Let's try again." }
    }
    if (-not $url) { Write-Host '   Stopping after 3 tries. Run the script again when ready.'; exit 1 }
    [IO.File]::WriteAllText($EnvFile, "NEON_DATABASE_URL=$url`n")   # UTF-8, no BOM
}
# Only this Windows user may read .env. Grant by SID (not by user name, which
# can map to the wrong account), then make sure Python can still read it.
$Me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
icacls $EnvFile /inheritance:r /grant:r "*$($Me):(F)" | Out-Null
& $Py -c "import sys; open(sys.argv[1], encoding='utf-8').read()" $EnvFile 2>$null
if ($LASTEXITCODE -ne 0) {
    icacls $EnvFile /reset | Out-Null
    Write-Host '   Note: .env keeps the normal folder permissions on this PC.'
}

Write-Host '== 4/5  First load (every day missing since the newest one in the database)'
Write-Host '   This can take a few minutes; each day is one small download.'
& $Py -m pipeline.extract_grid direct
if ($LASTEXITCODE -ne 0) { Write-Host '   The load failed; send the output above to Claude.'; exit 1 }
$found = @'
from pipeline.db import connect
with connect() as c:
    n, last = c.execute("SELECT count(*), max(report_date) FROM mart.agg_daily_grid_india "
                        "WHERE source = 'grid-india'").fetchone()
    print(n, last)
'@ | & $Py -
Write-Host "   days loaded straight from Grid-India so far, and the newest: $found"
if ("$found".Trim() -like '0 *') {
    Write-Host '   Connected, but no reports were found. Send the output above to Claude before scheduling.'
    exit 1
}

Write-Host '== 5/5  Desktop shortcut, plus a daily task at 11:47 and 16:47'
$runner = Join-Path $AppDir 'scripts\local_pc\run_grid.ps1'
$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Update India Grid data.lnk'))
$lnk.TargetPath = 'powershell.exe'
$lnk.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$runner`" -Show"
$lnk.WorkingDirectory = $AppDir
$lnk.Description = 'Load all Grid-India reports missed since the last run into Neon'
$lnk.Save()
Write-Host '   Desktop shortcut: "Update India Grid data" - double-click it whenever you like.'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runner`""
$triggers = @((New-ScheduledTaskTrigger -Daily -At '11:47'), (New-ScheduledTaskTrigger -Daily -At '16:47'))
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2)
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $triggers -Settings $settings `
    -Description 'Downloads the daily Grid-India PSP report into Neon (india-grid-pulse).' -Force | Out-Null
Get-ScheduledTask -TaskName $TaskName | Select-Object TaskName, State | Format-Table -AutoSize
Write-Host 'Done. The task only runs while the PC is on; any run (task or shortcut) catches up on missed days.'
Write-Host "Log: $AppDir\grid.log   Remove the task later with: Unregister-ScheduledTask -TaskName '$TaskName'"
