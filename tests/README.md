# Tests

    python3 -m unittest discover -s tests -v

Run from the repository root. Standard library only; nothing contacts the
Mate3S. Each test builds a temporary SQLite file with the poller's own schema
and insert code, filled from the captured response in
`mate3s-poller/sample_response.json`, and starts the dashboard on a free
127.0.0.1 port.

## Real-data regression tests

`test_poller_real.py` and `test_dashboard_real.py` use fixtures built from
polls the running poller stored on nvr-display (`tests/fixtures/real/`; see
its README for coverage and how to rebuild).

- `test_poller_real.py`: feeds real responses to `rows_from()` and checks
  the result against the columns the production poller stored for the same
  poll; insert/read-back through the schema; blank and padded `CC_mode`
  strings; `["none"]` Warn/Error; Mate3S clock offset; daily counter reset;
  and that fixtures hold no keys beyond the known set.
- `test_dashboard_real.py`: `/api/current` for each named real poll
  (values computed from the raw response, no alerts, all text trimmed), and
  `/api/history` over a 25 h run of real polls on every range (values within
  the real bounds, zero PV at night, the 2 h polling gap kept as a gap).

## Other tests

- `test_dashboard_api.py`: `/api/current` and `/api/history` (every range
  button, clamping, bucket averaging), Warn/Error alerts including `["none"]`,
  trimming of padded strings, empty database, routing, read-only DB access,
  connections closed after each request.
- `test_dashboard_page.py`: runs the script in `dashboard/index.html` under
  Node with a small fake DOM (`page_harness.js`), feeds it real API output,
  clicks each range button, and checks what was drawn: chart lines on every
  range (regression test for the blank 1 h charts, fixed in 13bfc05), line
  breaks at a poller outage, the 150 s stale banner, alert banner, trimmed
  mode text, battery/SOC reference lines, generator labels. Needs `node` 18+ on PATH (no npm packages); skipped without it.
- `test_parity.py`: values added to match the Mate3S's own page: FLEXnet DC
  fields (net Ah/kWh since full, min SOC, days since full, Ah/kWh today,
  shunts and their sums, temperature with no sensor), Radian per-leg
  currents and kW computed the Mate3S page's way (AC1 vs AC2 volts by
  `AC_Input`), charge controller daily Ah/aux, today's battery V min/max
  from SYS rows only since local midnight, and the page's new tile and
  battery monitor card (page part needs `node`); settings parsed from the
  stored CONFIG.XML (system values in tenths, ports, mode settings, full
  listing, reference lines), Dev_batt.cgi min/max, databases without the
  `extras` table, and the settings cards on the page.
- `test_poller_extras.py`: the poller's CONFIG.XML / Dev_batt.cgi schedule
  against a fake Mate3S on 127.0.0.1 with a fake clock: order of requests
  in the first hour, count per day (2 + 48), one request in flight, no
  extra with `--once`, failures counted with back-off and the 3-failure
  stop, recovery, unchanged CONFIG.XML not stored again.
- `test_packaging.py`: the Debian packaging. Unit files against the
  example config and the poller's options, the approved poll limits as
  defaults, `mate3s-configure` (validation, backups, database creation) on
  temporary paths, `debian/postinst`'s restart-on-upgrade decisions against
  stub systemd commands (a disabled poller stays stopped), and purge leaving
  the database. Builds the `.deb` and checks its contents when
  `dpkg-buildpackage` and debhelper are installed; skipped otherwise.
