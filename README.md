# mate3s-monitoring

Collects data from an Outback Mate3S (Radian 8048 inverter, two charge
controllers) on the home LAN and shows it on an internal web page.

- [`mate3s-poller/`](mate3s-poller/README.md): polls the Mate3S
  `Dev_status.cgi?&Port=0` JSON endpoint every minute and stores readings in
  SQLite; also reads its settings (`CONFIG.XML`) daily and battery voltage
  min/max (`Dev_batt.cgi`) every 30 min.
- [`dashboard/`](dashboard/README.md): serves a LAN-only web page that reads
  the poller's SQLite file.
- [`debian/`](docs/install.md), [`packaging/`](packaging/): Debian package
  (`mate3s-monitoring_<version>_all.deb`) that installs both as system
  services. Build, install, configuration, the single-poller rule and the
  move to castle-nuc are in [`docs/install.md`](docs/install.md).
- [`docs/mate3s-web-ui.md`](docs/mate3s-web-ui.md): how the Mate3S's own web
  page polls the device, and considerations for polling faster.
- [`docs/dashboard-parity.md`](docs/dashboard-parity.md): each item on the
  Mate3S's own web page and where the dashboard shows it.
- [`tests/`](tests/README.md): `python3 -m unittest discover -s tests -v`

Both use the Python 3 standard library only and must run on a machine that
can reach the Mate3S.

**Status:** running against the real Mate3S since 2026-12-15 (Radian on
port 1, FM80 charge controllers on ports 8 and 9, FLEXnet DC on port 10).
All field mappings matched the real responses. The dashboard has no login; do
not expose it outside the LAN.

## Deployment

Production target: castle-nuc, installed from the Debian package (see
[`docs/install.md`](docs/install.md)). nvr-display is the prototype, set up
by hand as below.

### Prototype (nvr-display)

- Repo at `~/claude-projects/mate3s-monitoring`, database at
  `~/.local/share/mate3s/mate3s.db`. Old data is kept; nothing prunes it
  (about 2–3 MB a day at 60 s polling, about 5 MB at 30 s).
- Mate3S at 192.168.53.78, reached over Tailscale (subnet route), not the
  local network. Polling fails while that route is down.
- Two systemd user services in `~/.config/systemd/user/`:
  - `mate3s-poller.service`: `-i 30 -t 10 --first-backoff 30 --backoff 300 --max-failures 3`
    (first retry after 30 s since 2026-12-16, at Gregg's request).
    30 s since 2026-12-16 1:04 PM PT (approved by Gregg; was 60 s). The
    60 s unit is kept beside it as `mate3s-poller.service.bak-60s`. The
    package default (castle-nuc) is still 60 s.
    After 3 failed polls in a row it exits with status 3 and systemd does not
    restart it (`RestartPreventExitStatus=3`). Restart it by hand with
    `systemctl --user restart mate3s-poller` once the Mate3S is reachable.
  - `mate3s-dashboard.service`: serves http://192.168.125.56:8080/.
- User services stop at logout unless lingering is on:
  `sudo loginctl enable-linger wstef`. Reaching port 8080 from other machines
  needs a ufw rule, e.g.
  `sudo ufw allow from 192.168.125.0/24 to any port 8080 proto tcp`.
- Logs: `journalctl --user -u mate3s-poller` (one line per poll with its
  response time).
