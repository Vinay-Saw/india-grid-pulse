# Load Grid-India data from your own PC

Grid-India's servers refuse connections from outside India, so GitHub's runners can only use the public mirror, which lags about 8 days. A PC or laptop on an Indian internet connection can download the reports directly. This is the same job as the [India server](india-server.md), without a server.

## How it behaves

- Runs at **11:47 and 16:47** every day through Windows Task Scheduler (reports usually appear late morning).
- **The PC does not need to be on all the time.** Each run loads every day of the last 7 that is not yet in the database, and a run missed while the PC was off starts as soon as it is next on. Switching it on once a week keeps the data complete.
- Rows it loads are marked `source = 'grid-india'` and always replace mirror rows for the same day.
- The next morning's GitHub run rebuilds the summaries, so the dashboard picks the new days up on its next 12-hour refresh.

## Set up (Windows, about 10 minutes)

1. Install Python and Git once, in PowerShell:
   ```powershell
   winget install -e --id Python.Python.3.12
   winget install -e --id Git.Git
   ```
   Close PowerShell and open it again.
2. Download [`scripts/local_pc/setup_windows.ps1`](../scripts/local_pc/setup_windows.ps1) and run it:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
   ```
3. When asked, paste the Neon connection string (the same value as the `NEON_DATABASE_URL` GitHub secret: Neon console, **Connect**). It is saved only in `%USERPROFILE%\india-grid-pulse\.env`, readable only by your Windows user, and never committed.

The script checks that Grid-India answers, runs one load as a test, and only then creates the scheduled task.

## Check or remove it

```powershell
Get-Content $env:USERPROFILE\india-grid-pulse\grid.log -Tail 30      # last runs
Start-ScheduledTask -TaskName 'India Grid Pulse - Grid-India load'   # run now
Unregister-ScheduledTask -TaskName 'India Grid Pulse - Grid-India load'   # remove
```

The dashboard's pipeline-health page shows `grid_freshness_days`: it falls from about 8 to 1 or 2 once the PC loads are running.

## Notes

- A VPN that exits outside India will be refused, like GitHub.
- The task runs only while you are signed in to Windows, so it needs no stored Windows password.
- macOS or Linux: use the India server scripts (`scripts/india_server/`) with your own cron or launchd schedule.
