# proxmox-monitoring-ui

PVE Pulse is a read-only HTTPS dashboard for one Proxmox VE node. It samples guest state, CPU, memory, network rates and storage every 30 seconds. SQLite retains up to 31 days of samples. The dashboard also shows recent tasks, backups and alert changes.

## Run on Linux

Use Python 3.11 or later, OpenSSL and flock. The Python code uses the standard library. The dashboard serves its fonts and icons locally.

1. Replace the documentation addresses in `pulse.py` with your dashboard address (`192.0.2.10`), trusted subnet (`192.0.2.0/24`) and Proxmox address (`192.0.2.20`). Update the allowed hostnames and redirect URL too. Update matching display text in `public/app.js` and port bindings in `compose.yaml` if using Docker. The example expects a node named `pve1`. For another name, replace that name in the collector, dashboard and notification messages.
2. Create a private configuration directory with `install -d -m 700 ~/.config/pve-pulse`. Place a TLS certificate and private key for the dashboard there as `server.pem` and `server.key`. Restrict the key to mode 600.
3. Create a dedicated Proxmox read-only API token with inventory access. Store the full token in the form `user@realm!tokenid=secret` in `~/.config/pve-pulse/token` with mode 600.
4. Obtain the SHA-256 fingerprint of the active Proxmox API certificate directly from the trusted host. Export `PVE_CERT_SHA256` with the fingerprint in hexadecimal. Colons are optional. The collector checks the fingerprint before sending the token. Missing or mismatched fingerprints prevent authenticated collection.
5. Run `./run.sh` and open the dashboard over HTTPS on port 3443. Port 3000 redirects to HTTPS. Check `~/.config/pve-pulse/service.log` for startup errors.

Any client on the configured LAN can read metrics and task logs without signing in. Keep the dashboard on a trusted network. When Proxmox collection fails, the page switches to local Linux metrics. Availability reflects observed guest states and excludes missing samples. A collector running on the monitored node cannot report a complete host outage.

## Notifications

Run `python3 line_notify.py` or `python3 telegram_notify.py` in a private terminal to pair one destination. Use a LINE Messaging API channel token and recipient user ID, or a dedicated Telegram bot token. Pairing replaces the previous destination and pending deliveries. Both scripts accept `--status` and `--disable`.

## Tests and licenses

Run `python3 -B -m unittest` from the project root before customizing the example settings. The tests use temporary databases and simulated API responses.

See LICENSE for the project license and the license files in public/ for bundled fonts and Lucide icons.

## Dashboard checks

Run the offline browser checks from a Python virtual environment in the repository root.

```sh
python -m pip install playwright==1.66.1
python -m playwright install chromium
python browser_check.py
```

The script uses temporary SQLite data, intercepts browser requests and simulates Proxmox responses. It covers every dashboard page at 320, 375, 1024 and 1440 pixels, both themes, keyboard navigation, chart readings, all time ranges, topology, guest status, logs and alert recovery. It requires no server credentials and sends no notifications. The notification unit tests simulate provider responses. Live delivery needs a paired destination.

On the dashboard, focus the availability strip or line chart and use the arrow keys to inspect samples. Home and End move to the first and last samples. Escape hides the tooltip or closes the mobile navigation.

In Topology the CPU and RAM chart follows the selected VM, container or host. Guest readings come from the local sample archive. Stopped intervals have no usage values. Overview, Metrics and Network continue to show the host.
