# macOS Dashboard Host LAN Deployment

Always-on LAN setup for the GigaMeter geofencing Streamlit dashboard over plain HTTP behind a shared password gate. Do not expose this service to the public internet.

## 1. Install and configure

1. **Create a Python 3.11+ environment with the dashboard extra** inside a clone of the repository:

   ```bash
   cd /path/to/gigameter-research
   python3 -m venv .venv
   .venv/bin/pip install -e ".[dashboard]"
   ```

2. **Choose a ledger root** on the dashboard host, for example `/path/to/ledgers`. Ledger builds arrive there from the laptop with `scripts/sync_ledgers.sh` (section 4). Do not copy legacy CSV ledgers by hand.

3. **Create `.streamlit/secrets.toml`** from the example template and set a strong shared password:

   ```bash
   cp .streamlit/secrets.toml.example .streamlit/secrets.toml
   chmod 600 .streamlit/secrets.toml
   ```

   Edit `.streamlit/secrets.toml` to set `password = "<your-shared-password>"`. Do **not** set `GIGAMETER_AUTH_DISABLED=1` on the dashboard host (that flag is for local development only).

4. **Do not install Delta credentials.** The dashboard takes official pins from each build's pins snapshot and never calls Delta Sharing, so the dashboard host needs no `API_*` settings and no `.share` profile.

## 2. Install the LaunchAgent

1. Copy the plist and replace `/path/to/python-env`, `/path/to/gigameter-research`, and `YOUR_USER` with the real paths on the dashboard host:

   ```bash
   cp deploy/dashboard-macos-host/org.giga.gigameter-geofencing.plist ~/Library/LaunchAgents/
   ```

2. Point the dashboard at the ledger root by adding `GIGAMETER_LEDGER_DIR` under `EnvironmentVariables` in the copied plist, next to `PATH`:

   ```xml
   <key>GIGAMETER_LEDGER_DIR</key>
   <string>/path/to/ledgers</string>
   ```

   Then check the plist:

   ```bash
   plutil -lint ~/Library/LaunchAgents/org.giga.gigameter-geofencing.plist
   ```

3. Load and start the service (LaunchAgents run in the logged-in user session, so enable automatic login for the service account on the dashboard host):

   ```bash
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.giga.gigameter-geofencing.plist
   ```

   Logs are written to `~/Library/Logs/gigameter-geofencing.out.log` and `~/Library/Logs/gigameter-geofencing.err.log`.

   Useful lifecycle commands:

   ```bash
   launchctl kickstart -k gui/$(id -u)/org.giga.gigameter-geofencing   # restart
   launchctl bootout gui/$(id -u)/org.giga.gigameter-geofencing        # stop and unload
   ```

## 3. Keep the dashboard host awake and allow LAN traffic

1. Disable sleep so the service stays reachable:

   ```bash
   sudo pmset -a sleep 0 displaysleep 0 disksleep 0 autorestart 1
   ```

2. Allow incoming connections in **System Settings → Network → Firewall** (or permit `/path/to/python-env/bin/python` via `/usr/libexec/ApplicationFirewall/socketfilterfw`).

## 4. Receive ledger builds

Builds are made on the laptop and pushed to the dashboard host over SSH.

1. On the dashboard host, turn on **Remote Login** in **System Settings → General → Sharing**, and allow only the service account.

2. On the laptop, set up key-based SSH to the service account, then set both variables in the shell. `sync_ledgers.sh` reads them only from the process environment, never from `.env`. Keep the real host name out of the repository:

   ```bash
   export GIGAMETER_LEDGER_DIR=/path/to/laptop/ledgers
   export GIGAMETER_SYNC_DEST=YOUR_USER@<host-name>.local:/path/to/ledgers
   ```

   `GIGAMETER_SYNC_DEST` is the dashboard host's ledger root, the same folder as the plist's `GIGAMETER_LEDGER_DIR`.

3. Preview, then sync:

   ```bash
   scripts/sync_ledgers.sh --dry-run
   scripts/sync_ledgers.sh
   ```

   Pass 1 copies every build folder. Pass 2 copies each country's `LATEST` and runs only if pass 1 succeeded, so the dashboard never reads a `LATEST` that names a build that has not arrived. The script never deletes anything on the dashboard host. The dashboard shows the new builds on the next page load, without a restart.

## 5. Colleague access

Colleagues on the same LAN open:

```text
http://<host-name>.local:8601
```

Check `<host-name>` with `scutil --get LocalHostName` (or use the dashboard host's LAN IP if mDNS `.local` resolution is disabled on the LAN).

## 6. Rotating the shared password

1. Update `password = "..."` in `.streamlit/secrets.toml`.
2. Restart the LaunchAgent so the new secret is loaded and existing sessions are cleared:

   ```bash
   launchctl kickstart -k gui/$(id -u)/org.giga.gigameter-geofencing
   ```

3. Share the new password with colleagues out of band.
