# India server: direct Grid-India downloads

Grid-India's servers refuse connections from outside India, and that includes
GitHub's runners. GitHub therefore loads grid data from the public
[Grid-Sentinel](https://github.com/HalcyonVector/Grid-Sentinel) mirror, which
currently runs about a week behind. A small free server in India downloads each
day's report straight from Grid-India instead, usually the next day. Rows it
loads replace the mirror's rows (`source = 'grid-india'`).

If this server is ever down, nothing breaks: the daily GitHub run keeps filling
the same tables from the mirror, just with a lag.

**Time needed:** about 30–45 minutes, once.

## 1. Create an Oracle Cloud account

1. Go to <https://www.oracle.com/cloud/free/> and click **Start for free**.
2. Verify your email and phone. Add a **Visa or Mastercard** for identity
   verification. Always Free resources are not charged. Some users report that
   RuPay cards are rejected.
3. **Home region:** pick **India West (Mumbai)** or **India South (Hyderabad)**.
   This cannot be changed later, and Always Free servers can only be created in
   the home region. A server outside India would be blocked by Grid-India like
   GitHub is.

## 2. Create the server

1. In the console: **Compute → Instances → Create instance**.
2. Name: `grid-pulse`.
3. **Image:** Canonical Ubuntu 24.04 (Minimal is fine).
4. **Shape:** *Change shape → Virtual machine → Specialty and previous
   generation → VM.Standard.E2.1.Micro* (Always Free, 1 GB RAM). That is
   plenty for this job. Ampere A1 also works if Mumbai has capacity, but it is
   often "out of capacity".
5. **Networking:** keep the defaults (new virtual cloud network, public subnet,
   assign a public IPv4 address).
6. **SSH keys:** choose *Generate a key pair for me* and download the private
   key. Or skip SSH entirely and use **Cloud Shell** (step 3).
7. Click **Create** and wait until the state is *Running*.

## 3. Connect and run the setup script

Easiest: open **Cloud Shell** (the `>_` icon at the top of the console), then
use the instance's **Connect** button or SSH with the downloaded key:

```bash
ssh -i path/to/private.key ubuntu@<public-ip>
```

On the server:

```bash
curl -fsSLO https://raw.githubusercontent.com/Vinay-Saw/india-grid-pulse/main/scripts/india_server/setup.sh
bash setup.sh
```

The script:

1. **Tests whether Grid-India accepts this server.** If it prints *refused*,
   stop here. That means Grid-India blocks this data centre too, and the
   project stays on the mirror (or switches to a laptop-based download).
2. Installs Python, clones this repository and installs dependencies.
3. Asks for the **Neon connection string** (the same value as the
   `NEON_DATABASE_URL` GitHub secret). It is stored only in `.env` on the
   server, readable only by your user.
4. Loads the last 7 days from Grid-India as a test.
5. Schedules the download at **11:47 and 16:47 IST** every day with cron.

## 4. Check it is working

- On the server: `tail -n 50 ~/grid.log`
- In Neon:

  ```sql
  SELECT source, count(*), max(report_date)
  FROM mart.agg_daily_grid_india
  GROUP BY source;
  ```

  Recent days should show `grid-india`, older days `mirror:grid-sentinel`.

- `ops.etl_run_log` has a `grid_direct` row per run. `partial` means
  yesterday's report wasn't published yet; the afternoon run picks it up.

## Keeping the free server

Oracle may stop Always Free servers that stay **idle for 7 days** (CPU, network
and, on Arm shapes, memory all under 20%). A server that wakes twice a day for
a minute can look idle. If Oracle emails a warning or stops the server:

- **Restart it** from the console (*Instance → Start*). Cron resumes on its own.
- Or **upgrade the account to Pay As You Go**. Always Free resources stay free,
  and the idle rule applies only to free-tier accounts. Set a budget alert
  (*Billing → Budgets*, e.g. ₹100) so any accidental paid usage emails you.

While the server is stopped, the daily GitHub run keeps the data flowing from
the mirror.

## Updating

Nothing to do: `run_grid.sh` runs `git pull` before every load, so the server
always uses the latest code from `main`.
