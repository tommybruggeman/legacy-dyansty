#!/bin/bash
# Boot script for the free e2-micro that runs the game-day live stats watcher (scripts/live_watcher.py)
# and, every 5 minutes, the owners' push alert job (scripts/push_alerts.py; GitHub's schedule ran hours late), and
# every 15 minutes the Sleeper sync (scripts/run_sleeper_sync.py; GitHub ran its 15-minute schedule about every 6 hours).
# Runs on every boot: installs what's missing, pulls the latest main from the public repo, reads the Supabase
# settings from Google Secret Manager (secrets legacy-supabase-url and legacy-supabase-service-key), and starts
# the watcher as a systemd service that restarts itself if it ever stops. It also pulls the latest code daily.
set -euo pipefail

APP=/opt/legacy
REPO=https://github.com/tommybruggeman/legacy-dyansty.git

if ! command -v git >/dev/null || ! python3 -m venv --help >/dev/null 2>&1; then
  apt-get update -y
  apt-get install -y git python3-venv
fi
# 1 GB of memory: a small swap file keeps pandas (used once a day for the player id list) from running out.
if [ ! -f /swapfile ]; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
if [ ! -d "$APP/.git" ]; then
  git clone --depth 1 "$REPO" "$APP"
fi
# Self-heal the checkout on every boot: put every tracked file back to main. A pull cut off on this 1 GB machine
# (2026-12-20) left api/player_news.py as an empty file; every status copy then failed for a week, and later pulls
# touching that file would have failed too. Nothing on the VM is edited by hand, so nothing local is lost.
echo "boot: checkout"
heal() { timeout 180 git -C "$APP" fetch --depth 1 --quiet origin main && git -C "$APP" reset --hard --quiet FETCH_HEAD; }
# A fetch cut off mid-write (the VM reset on 2026-12-28 17:40 UTC) leaves an empty object file that breaks every later
# fetch ("loose object ... is corrupt"): clear empty objects and try again, and as a last resort clone fresh.
heal || { echo "boot: clearing empty git objects"; find "$APP/.git/objects" -type f -empty -delete; heal; } || {
  echo "boot: re-cloning the checkout"
  rm -rf "$APP.fresh" && git clone --depth 1 --quiet "$REPO" "$APP.fresh" \
    && rm -rf "$APP.fresh/.venv" && { [ ! -d "$APP/.venv" ] || mv "$APP/.venv" "$APP.fresh/.venv"; } \
    && rm -rf "$APP.old" && mv "$APP" "$APP.old" && mv "$APP.fresh" "$APP" && rm -rf "$APP.old"
} || echo "boot: checkout self-heal skipped"
echo "boot: checkout at $(git -C "$APP" rev-parse --short HEAD 2>/dev/null)"
echo "boot: packages"
python3 -m venv "$APP/.venv"
# Time-boxed (2026-12-28: a boot sat over an hour around here with no output, so the services were never restarted
# onto new code). The packages already installed keep working if an upgrade doesn't finish.
timeout 900 "$APP/.venv/bin/pip" install --quiet --upgrade supabase requests pandas || echo "boot: pip (core) did not finish; keeping installed packages"
# The alert job uses the app's server code (api/), which needs the website's packages plus HTTP/2 + JWT for Apple.
timeout 900 "$APP/.venv/bin/pip" install --quiet --upgrade -r "$APP/requirements.txt" "httpx[http2]" "pyjwt[crypto]" || echo "boot: pip (app) did not finish; keeping installed packages"
echo "boot: services"

secret() { gcloud secrets versions access latest --secret="$1" --quiet; }
umask 077
cat > /etc/legacy-watcher.env <<ENV
SUPABASE_URL=$(secret legacy-supabase-url)
SUPABASE_SERVICE_ROLE_KEY=$(secret legacy-supabase-service-key)
ROLE=main
INTERVAL=2
ENV

cat > /etc/systemd/system/legacy-watcher.service <<UNIT
[Unit]
Description=Legacy Dynasty live stats watcher
After=network-online.target
Wants=network-online.target

[Service]
EnvironmentFile=/etc/legacy-watcher.env
# The Apple key for the lock screen Live Activity loop, which runs inside this process (LIVE_ACTIVITY=1). The file
# is written further down; systemd reads it when the service starts at the end of this script.
EnvironmentFile=-/etc/legacy-alerts.env
Environment=LIVE_ACTIVITY=1 LIVE_FLAG=/run/legacy-live-games
WorkingDirectory=$APP
# Each start takes main as it is (fetch + reset): 'git pull' here failed with "Cannot fast-forward to multiple
# branches" from 2026-12-27, so new code stopped reaching the VM.
ExecStartPre=-/bin/sh -c 'find $APP/.git/objects -type f -empty -delete; /usr/bin/git -C $APP fetch --depth 1 --quiet origin main && /usr/bin/git -C $APP reset --hard --quiet FETCH_HEAD'
ExecStart=$APP/.venv/bin/python scripts/live_watcher.py
Restart=always
RestartSec=30
MemoryMax=700M

[Install]
WantedBy=multi-user.target
UNIT

# Restart once a day at 9:00 UTC (no games then) so it picks up new code from main.
cat > /etc/systemd/system/legacy-watcher-update.service <<UNIT
[Unit]
Description=Restart the live stats watcher on the latest code

[Service]
Type=oneshot
ExecStart=/bin/systemctl restart legacy-watcher.service
UNIT
cat > /etc/systemd/system/legacy-watcher-update.timer <<UNIT
[Unit]
Description=Daily watcher code update

[Timer]
OnCalendar=*-*-* 09:00:00 UTC

[Install]
WantedBy=timers.target
UNIT

# Push alerts: the Apple key (secret legacy-apns-key, the .p8 text) goes in its own env file with its line breaks
# written as \n (api/apns.py turns them back). No key yet: the job still queues and sends once it's there.
{
  echo "SUPABASE_URL=$(secret legacy-supabase-url)"
  echo "SUPABASE_SERVICE_ROLE_KEY=$(secret legacy-supabase-service-key)"
  echo "APNS_KEY_P8='$(secret legacy-apns-key 2>/dev/null | awk '{printf "%s\\n", $0}')'"
  echo "APNS_KEY_ID=$(secret legacy-apns-key-id 2>/dev/null || echo M4JQR79FN5)"
} > /etc/legacy-alerts.env

cat > /etc/systemd/system/legacy-alerts.service <<UNIT
[Unit]
Description=Legacy Dynasty push alerts (one pass)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
EnvironmentFile=/etc/legacy-alerts.env
WorkingDirectory=$APP
# Each start takes main as it is (fetch + reset): 'git pull' here failed with "Cannot fast-forward to multiple
# branches" from 2026-12-27, so new code stopped reaching the VM.
ExecStartPre=-/bin/sh -c 'find $APP/.git/objects -type f -empty -delete; /usr/bin/git -C $APP fetch --depth 1 --quiet origin main && /usr/bin/git -C $APP reset --hard --quiet FETCH_HEAD'
ExecStart=$APP/.venv/bin/python scripts/push_alerts.py
TimeoutStartSec=240
MemoryMax=600M
UNIT
cat > /etc/systemd/system/legacy-alerts.timer <<UNIT
[Unit]
Description=Push alerts every 5 minutes

[Timer]
OnBootSec=2min
OnUnitActiveSec=5min
AccuracySec=15s

[Install]
WantedBy=timers.target
UNIT

# Lock screen Live Activities (2026-12-11): the loop now runs inside the live stats watcher (LIVE_ACTIVITY=1 above),
# woken the moment new stat lines are saved. Its own service is retired: on Sundays this 1 GB machine ran out of memory
# with it as a separate Python process, and each lock screen refresh took 1-2 minutes instead of 15 seconds.
systemctl disable --now legacy-live-activity.service 2>/dev/null || true
rm -f /etc/systemd/system/legacy-live-activity.service

# Player status watcher (Tommy, 2026-11-17: "a player ruled out on Friday should be updated the second it's
# announced"): always on, reads ESPN's injury report every minute (rosters every 5) into our own player status and
# alerts owners right away (scripts/status_watch.py). Same env file as the alerts; the daily update restarts it.
cat > /etc/systemd/system/legacy-status.service <<UNIT
[Unit]
Description=Legacy Dynasty player status watcher
After=network-online.target
Wants=network-online.target

[Service]
EnvironmentFile=/etc/legacy-alerts.env
Environment=INTERVAL=60
WorkingDirectory=$APP
# Each start takes main as it is (fetch + reset): 'git pull' here failed with "Cannot fast-forward to multiple
# branches" from 2026-12-27, so new code stopped reaching the VM.
ExecStartPre=-/bin/sh -c 'find $APP/.git/objects -type f -empty -delete; /usr/bin/git -C $APP fetch --depth 1 --quiet origin main && /usr/bin/git -C $APP reset --hard --quiet FETCH_HEAD'
ExecStart=$APP/.venv/bin/python scripts/status_watch.py
Restart=always
RestartSec=30
MemoryMax=350M

[Install]
WantedBy=multi-user.target
UNIT

# Sleeper sync every 15 minutes (Tommy, 2026-11-17): GitHub's "every 15 minutes" schedule only ran about every 6 hours,
# so trades and pickups reached the app hours late. Same job as .github/workflows/sleeper-sync.yml (kept as a backup);
# the sync is idempotent by key and flock keeps two passes on this VM from overlapping. Then the trade alerts.
{
  echo "SUPABASE_URL=$(secret legacy-supabase-url)"
  echo "SUPABASE_SERVICE_ROLE_KEY=$(secret legacy-supabase-service-key)"
  echo "SUPABASE_ANON_KEY=$(secret legacy-supabase-anon-key 2>/dev/null || true)"
  echo "SYNC_BOT_EMAIL=$(secret legacy-sync-bot-email 2>/dev/null || true)"
  echo "SYNC_BOT_PASSWORD='$(secret legacy-sync-bot-password 2>/dev/null || true)'"
} > /etc/legacy-sync.env

cat > /etc/systemd/system/legacy-sleeper-sync.service <<UNIT
[Unit]
Description=Legacy Dynasty Sleeper sync (one pass) + trade alerts
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
EnvironmentFile=/etc/legacy-sync.env
WorkingDirectory=$APP
# Each start takes main as it is (fetch + reset): 'git pull' here failed with "Cannot fast-forward to multiple
# branches" from 2026-12-27, so new code stopped reaching the VM.
ExecStartPre=-/bin/sh -c 'find $APP/.git/objects -type f -empty -delete; /usr/bin/git -C $APP fetch --depth 1 --quiet origin main && /usr/bin/git -C $APP reset --hard --quiet FETCH_HEAD'
ExecStart=/usr/bin/flock -n /run/legacy-sleeper-sync.lock $APP/.venv/bin/python scripts/run_sleeper_sync.py
ExecStartPost=-$APP/.venv/bin/python scripts/notify_trades.py
TimeoutStartSec=600
MemoryMax=500M
UNIT
cat > /etc/systemd/system/legacy-sleeper-sync.timer <<UNIT
[Unit]
Description=Sleeper sync every 15 minutes

[Timer]
OnBootSec=4min
OnUnitActiveSec=15min
AccuracySec=30s

[Install]
WantedBy=timers.target
UNIT

# Practice reports every 5 minutes, Sep-Jan (10 until 2026-11-24) (Tommy, 2026-11-20: "take every day into account"). GitHub's three daily
# practice runs were mostly skipped or hours late, so Thursday's line could miss the app until Friday afternoon.
# Each pass fetches ESPN's injury notes and the official report file and stops right there when neither changed
# (fingerprint in /var/lib/legacy-practice.state), so a pass with nothing new is one small download and no writes.
# Same job as the practice slots in .github/workflows/nfl-data-sync.yml (kept as a backup).
cat > /etc/systemd/system/legacy-practice.service <<UNIT
[Unit]
Description=Legacy Dynasty practice reports (one pass)
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
EnvironmentFile=/etc/legacy-sync.env
Environment=NFL_PRACTICE_STATE=/var/lib/legacy-practice.state
WorkingDirectory=$APP
# Each start takes main as it is (fetch + reset): 'git pull' here failed with "Cannot fast-forward to multiple
# branches" from 2026-12-27, so new code stopped reaching the VM.
ExecStartPre=-/bin/sh -c 'find $APP/.git/objects -type f -empty -delete; /usr/bin/git -C $APP fetch --depth 1 --quiet origin main && /usr/bin/git -C $APP reset --hard --quiet FETCH_HEAD'
# Sits out while 2+ NFL games are live (the stats watcher keeps the count in /run/legacy-live-games): no practice news
# comes mid-game, and this job's memory pushed the live watchers into swap on Sundays. Thursday night (1 game) still runs.
# (A stale count from a stopped watcher is ignored after 5 minutes. \$\$ is a plain \$ to systemd.)
ExecCondition=/bin/sh -c 'f=/run/legacy-live-games; [ -n "\$\$(find \$\$f -mmin -5 2>/dev/null)" ] && [ "\$\$(cat \$\$f)" -ge 2 ] && exit 1; exit 0'
ExecStart=/usr/bin/flock -n /run/legacy-practice.lock $APP/.venv/bin/python -m pipeline.nfl_data.run --practice
TimeoutStartSec=600
MemoryMax=400M
UNIT
cat > /etc/systemd/system/legacy-practice.timer <<UNIT
[Unit]
Description=Practice reports every 5 minutes, September to January

[Timer]
OnCalendar=*-01,09..12-* *:02/5:00
AccuracySec=30s
Persistent=false

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
# The daily 9:00 UTC update restarts the always-on services on the latest code.
cat > /etc/systemd/system/legacy-watcher-update.service <<UNIT
[Unit]
Description=Restart the live stats watcher on the latest code

[Service]
Type=oneshot
ExecStart=/bin/systemctl restart legacy-watcher.service legacy-status.service
UNIT

systemctl daemon-reload
systemctl enable --now legacy-watcher.service legacy-watcher-update.timer legacy-alerts.timer legacy-sleeper-sync.timer legacy-status.service legacy-practice.timer
systemctl restart legacy-watcher.service legacy-status.service
