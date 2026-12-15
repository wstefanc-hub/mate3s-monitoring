# mate3s-monitoring

Collects data from an Outback Mate3S (Radian 8048 inverter, two charge
controllers) on the home LAN and shows it on an internal web page.

- [`mate3s-poller/`](mate3s-poller/README.md): polls the Mate3S
  `Dev_status.cgi?&Port=0` JSON endpoint and stores readings in SQLite.
- [`dashboard/`](dashboard/README.md): serves a LAN-only web page that reads
  the poller's SQLite file.
- [`tests/`](tests/README.md): `python3 -m unittest discover -s tests -v`

Both use the Python 3 standard library only and must run on a machine on the
same network as the Mate3S.

**Status:** field mappings in both parts are untested against real hardware.
Each poller row keeps the raw JSON, so mappings can be corrected after the
first real run. The dashboard has no login; do not expose it outside the LAN.
