# Mac mini LAN Deployment

Always-on office-LAN setup for the GigaMeter geofencing Streamlit dashboard over plain HTTP behind a shared password gate. Do not expose this service to the public internet.

## 1. Install and configure

1. **Create a Python 3.10+ environment with the dashboard extra** inside a clone of the repository:

   ```bash
   cd /path/to/gigameter-research
   python3 -m venv .venv
   .venv/bin/pip install -e ".[dashboard]"
   ```

2. **Copy ledger exports** into `data/spatial_confidence_ledger/<ISO3>/` (`data/` is gitignored and is not cloned).

3. **Create `.streamlit/secrets.toml`** from the example template and set a strong shared password:

   ```bash
   cp .streamlit/secrets.toml.example .streamlit/secrets.toml
   chmod 600 .streamlit/secrets.toml
   ```

   Edit `.streamlit/secrets.toml` to set `password = "<your-shared-password>"`. Do **not** set `GIGAMETER_AUTH_DISABLED=1` on the Mac mini (that flag is for local development only).

4. **Configure official pins** (pick one):
   - **Live pins (Delta Sharing):** create a cut-down `.env` in the repository root containing only the Delta Sharing settings (omit `DB_CONFIG`):

     ```dotenv
     API_PROFILE_FILE_PATH=/path/to/profile.share
     API_SHARE_NAME=your_share_name
     API_SCHEMA_NAME=your_schema_name
     ```

   - **Ledger pins only:** skip `.env` and add `GIGAMETER_LIVE_PINS` under `EnvironmentVariables` in the plist:

     ```xml
     <key>GIGAMETER_LIVE_PINS</key>
     <string>0</string>
     ```

     (`app.py` reads `GIGAMETER_LIVE_PINS` from the process environment rather than `.env`.)

## 2. Install the LaunchAgent

1. Copy the plist and replace `/path/to/python-env`, `/path/to/gigameter-research`, and `YOUR_USER` with the real paths on the Mac mini:

   ```bash
   cp deploy/macmini/org.giga.gigameter-geofencing.plist ~/Library/LaunchAgents/
   plutil -lint ~/Library/LaunchAgents/org.giga.gigameter-geofencing.plist
   ```

2. Load and start the service (LaunchAgents run in the logged-in user session, so enable automatic login for the service account on the Mac mini):

   ```bash
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/org.giga.gigameter-geofencing.plist
   ```

   Logs are written to `~/Library/Logs/gigameter-geofencing.out.log` and `~/Library/Logs/gigameter-geofencing.err.log`.

   Useful lifecycle commands:

   ```bash
   launchctl kickstart -k gui/$(id -u)/org.giga.gigameter-geofencing   # restart
   launchctl bootout gui/$(id -u)/org.giga.gigameter-geofencing        # stop and unload
   ```

## 3. Keep the Mac mini awake and allow LAN traffic

1. Disable sleep so the service stays reachable:

   ```bash
   sudo pmset -a sleep 0 displaysleep 0 disksleep 0 autorestart 1
   ```

2. Allow incoming connections in **System Settings → Network → Firewall** (or permit `/path/to/python-env/bin/python` via `/usr/libexec/ApplicationFirewall/socketfilterfw`).

## 4. Colleague access

Colleagues on the same office LAN open:

```text
http://<mini-name>.local:8601
```

Check `<mini-name>` with `scutil --get LocalHostName` (or use the Mac mini's LAN IP if mDNS `.local` resolution is disabled on the office network).

## 5. Rotating the shared password

1. Update `password = "..."` in `.streamlit/secrets.toml`.
2. Restart the LaunchAgent so the new secret is loaded and existing sessions are cleared:

   ```bash
   launchctl kickstart -k gui/$(id -u)/org.giga.gigameter-geofencing
   ```

3. Share the new password with colleagues out of band.
