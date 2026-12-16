# Tests

    python3 -m unittest discover -s tests -v

Run from the repository root. Standard library only; nothing contacts the
Mate3S. Each test builds a temporary SQLite file with the poller's own schema
and insert code, filled from the captured response in
`mate3s-poller/sample_response.json`, and starts the dashboard on a free
127.0.0.1 port.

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
- `test_packaging.py`: the Debian packaging. Unit files against the
  example config and the poller's options, the approved poll limits as
  defaults, `mate3s-configure` (validation, backups, database creation) on
  temporary paths, `debian/postinst`'s restart-on-upgrade decisions against
  stub systemd commands (a disabled poller stays stopped), and purge leaving
  the database. Builds the `.deb` and checks its contents when
  `dpkg-buildpackage` and debhelper are installed; skipped otherwise.
