# Installing the mate3s-monitoring package

The poller and dashboard install as one Debian package,
`mate3s-monitoring_<version>_all.deb`. It is architecture-independent
(Python 3 standard library only), so it can be built on any Debian or
Ubuntu machine and installed on another.

Production target: castle-nuc, on site with the Mate3S. nvr-display is the
prototype and the place to test the package first (see the test plan at the
end).

## Only one machine may poll the Mate3S

The Mate3S web server can hang under load. Exactly one machine at a time may
run a poller against it: the packaged `mate3s-poller` service, or the
prototype user service on nvr-display, never both. The package is built
around this:

- Installing the package never starts the poller, and never contacts the
  Mate3S.
- The poller unit is installed **disabled**. It runs only after someone
  enables it, with `sudo mate3s-configure --enable-poller` or by answering
  yes in `sudo mate3s-configure`.
- An upgrade restarts the poller only on a machine where it is enabled or
  was running. A machine whose poller was stopped and disabled (polling
  handed to another machine) stays stopped through upgrades.

Before enabling the poller anywhere, stop and disable it everywhere else.

## Build

    sudo apt install debhelper
    dpkg-buildpackage -us -uc -b

Run from the repository root. This writes
`../mate3s-monitoring_<version>_all.deb`. The build runs the test suite;
`DEB_BUILD_OPTIONS=nocheck dpkg-buildpackage -us -uc -b` skips it.

## Install and configure

    sudo apt install ./mate3s-monitoring_0.1-1_all.deb
    sudo mate3s-configure

The install:

- creates a `mate3s` system user and group;
- installs the scripts to `/usr/lib/mate3s-monitoring/`, the configurator
  to `/usr/sbin/mate3s-configure`, and an example config to
  `/etc/mate3s-monitoring/mate3s.conf.example`;
- installs two systemd units, `mate3s-dashboard` (enabled) and
  `mate3s-poller` (disabled). Both are skipped until
  `/etc/mate3s-monitoring/mate3s.conf` exists;
- creates `/var/lib/mate3s-monitoring/` for the database.

`mate3s-configure` asks for the Mate3S address, the poll interval and the
dashboard port (current values are the defaults), checks them, writes
`/etc/mate3s-monitoring/mate3s.conf`, creates an empty database if there is
none, restarts the dashboard, and then asks whether this machine should poll
(default no). Re-running it is safe; the previous config is kept as
`mate3s.conf.bak.<timestamp>`.

Non-interactive form, for scripting:

    sudo mate3s-configure -n --host 192.168.53.78 --interval 60 --port 8080
    sudo mate3s-configure -n --enable-poller     # poll from this machine
    sudo mate3s-configure -n --disable-poller    # stop polling from this machine

Other options: `--timeout`, `--backoff`, `--max-failures`, `--bind`. See
`mate3s-configure --help` and the comments in `mate3s.conf.example`.

Defaults are the approved polling limits: 192.168.53.78, one request at a
time, every 60 s, 10 s timeout, 300 s back-off after a failure, stop after 3
failures in a row, no Modbus. The configurator refuses an interval under
10 s and warns under 60 s.

Editing `mate3s.conf` by hand also works; restart the services afterwards
(`sudo systemctl restart mate3s-dashboard`, and `mate3s-poller` on the
polling machine).

## Running

| | |
|---|---|
| Dashboard | `http://<machine>:8080/` (no login; LAN only) |
| Database | `/var/lib/mate3s-monitoring/mate3s.db` |
| Logs | `journalctl -u mate3s-poller -f`, `journalctl -u mate3s-dashboard` |
| Status | `systemctl status mate3s-poller mate3s-dashboard` |

If ufw is active, allow the dashboard port from the LAN only, for example
`sudo ufw allow from 192.168.53.0/24 to any port 8080 proto tcp` (use the
LAN's own subnet).

### When the poller stops by itself

After `POLL_MAX_FAILURES` (3) failed polls in a row the poller exits with
status 3, and systemd leaves it stopped (`RestartPreventExitStatus=3`).
`systemctl status mate3s-poller` then shows it failed with status 3. Restart
it once the Mate3S answers again:

    sudo systemctl restart mate3s-poller

With the defaults the three failures span about 10 minutes (fail, wait
5 min, fail, wait 5 min, fail). The Mate3S reboots itself once a day (OPTICS
RE auto-reboot). A reboot shorter than that costs one or two missed polls; a
longer outage stops the poller until someone restarts it. Any other exit
(a crash) is restarted after 5 minutes. Status 2 (a bad value in
`mate3s.conf`) is not restarted either.

### Data

Nothing prunes the database. At 60 s polling it grows about 2–3 MB a day.
`apt remove` leaves the config and the database. `apt purge` removes
`/etc/mate3s-monitoring` but **never** the database; delete
`/var/lib/mate3s-monitoring/mate3s.db` by hand if it is no longer wanted.
The `mate3s` user is left in place because it owns that file.

## Moving production from nvr-display to castle-nuc

1. Install and configure the package on castle-nuc **without** enabling the
   poller (`sudo mate3s-configure`, answer no).
2. On nvr-display, stop the prototype poller so only one machine polls:

        systemctl --user disable --now mate3s-poller

3. Copy the history. On nvr-display:

        python3 -c 'import sqlite3,sys; sqlite3.connect(sys.argv[1]).backup(sqlite3.connect(sys.argv[2]))' \
            ~/.local/share/mate3s/mate3s.db /tmp/mate3s.db

   Copy `/tmp/mate3s.db` to castle-nuc, then on castle-nuc:

        sudo systemctl stop mate3s-dashboard
        sudo rm -f /var/lib/mate3s-monitoring/mate3s.db-wal /var/lib/mate3s-monitoring/mate3s.db-shm
        sudo install -o mate3s -g mate3s -m 644 /tmp/mate3s.db /var/lib/mate3s-monitoring/mate3s.db

4. Start polling on castle-nuc and check it:

        sudo mate3s-configure -n --enable-poller
        journalctl -u mate3s-poller -f       # expect "poll ok" once a minute

5. On nvr-display, stop the prototype dashboard if it is no longer wanted:
   `systemctl --user disable --now mate3s-dashboard`.

The history has a gap from step 2 to step 4.

## Test plan on nvr-display (before castle-nuc)

nvr-display already runs the prototype as user services: `mate3s-poller`
(polling the Mate3S) and `mate3s-dashboard` on port 8080. The package runs
as system services under different unit names, a different user and a
different database, so both can be installed side by side. Use port 8081 for
the packaged dashboard while the prototype holds 8080.

**Phase A: install, no Mate3S contact.** The prototype keeps polling.

    sudo apt install ./mate3s-monitoring_0.1-1_all.deb
    sudo mate3s-configure -n --port 8081       # -n: poller stays disabled
    systemctl status mate3s-dashboard mate3s-poller

Expect the dashboard active, the poller "inactive (dead)" and disabled. To
see real data, copy a snapshot of the prototype database in, as in step 3
above (the source is `~/.local/share/mate3s/mate3s.db`, the copy is local).
Then open `http://192.168.125.56:8081/` (needs
`sudo ufw allow from 192.168.125.0/24 to any port 8081 proto tcp`).

**Phase B: polling handover.** This changes which process polls the
Mate3S, so do it only when agreed.

    systemctl --user disable --now mate3s-poller
    sudo mate3s-configure -n --enable-poller
    journalctl -u mate3s-poller -f

Roll back:

    sudo mate3s-configure -n --disable-poller
    systemctl --user enable --now mate3s-poller

While the packaged poller runs, the prototype database gets no new rows.

**Phase C: upgrade and removal.** Install the same `.deb` again and check
that the dashboard (and the poller, if enabled) restarted and the config is
unchanged. `sudo apt purge mate3s-monitoring` should remove the units and
`/etc/mate3s-monitoring` and leave `/var/lib/mate3s-monitoring/mate3s.db`.
