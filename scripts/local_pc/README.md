# Local PC setup (Grid-India direct load)

Grid-India's server only answers from Indian networks, so the daily grid report is loaded from a PC in India. Full guide: [`docs/local-pc.md`](../../docs/local-pc.md).

| File | What it does |
| --- | --- |
| `setup_windows.ps1` | One-time Windows setup: checks Grid-India, installs the code, saves the Neon connection string in `.env`, runs a first catch-up load, adds the desktop shortcut and the scheduled task (11:47 and 16:47) |
| `run_grid.ps1` | What the shortcut and the task run: `git pull`, then `python -m pipeline.extract_grid direct`, which loads every day missing since the newest one in the database |
| `setup_ubuntu.sh` | The same setup for Ubuntu, with a systemd timer |

## Windows: set up, repair or update

Run in PowerShell. It is safe to run again: it keeps a working connection string and only loads missing days.

```powershell
cd $env:USERPROFILE\Downloads
Invoke-WebRequest https://raw.githubusercontent.com/Vinay-Saw/india-grid-pulse/main/scripts/local_pc/setup_windows.ps1 -OutFile setup_windows.ps1
powershell -ExecutionPolicy Bypass -File .\setup_windows.ps1
```

GitHub can serve the previous copy of the script for up to 5 minutes after a change; if a fix doesn't seem to apply, wait and run the three lines again.

## Setup log

| Date | Machine | Result |
| --- | --- | --- |
| 6 Dec 2026 | Windows PC (vinay) | First run stopped with `PermissionError` on `.env` (the script's file lock also blocked Python). Fixed in `753601f`; second run loaded 13 days, 23 Nov to 5 Dec 2026, straight from Grid-India and created the shortcut and the scheduled task |
