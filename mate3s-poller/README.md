# Mate3S poller

Polls an Outback Mate3S (Radian 8048 + two charge controllers) and stores
readings in SQLite. Python 3 standard library only; no installs needed.

**Status:** running against the real Mate3S since 2026-12-15 at one poll per
minute. Each row also stores the device's raw JSON, so nothing is lost if a
column mapping is ever wrong.

## Run

Must run on a machine that can reach the Mate3S (here 192.168.53.78).

    python3 mate3s_poll.py 192.168.53.78 --once     # single poll, prints rows
    python3 mate3s_poll.py 192.168.53.78            # every 60 s into mate3s.db
    python3 mate3s_poll.py 192.168.53.78 -d /path/to/mate3s.db

Options: `-i/--interval` seconds (default 60), `-d/--db` SQLite path
(default `mate3s.db`), `-t/--timeout` HTTP timeout (default 10),
`--backoff` seconds to wait after a failed poll (default 300),
`--max-failures` failed requests in a row before exiting with status 3
(default 3, 0 = never), `--config-interval` seconds between `CONFIG.XML`
fetches (default 86400, first one at start; 0 = never), `--batt-interval`
seconds between `Dev_batt.cgi` fetches (default 1800; 0 = never), `--once`
(one `Dev_status.cgi` poll only), `-v/--verbose`. Stops cleanly on Ctrl-C or
SIGTERM. Only one request is ever in flight, and the next poll starts at
least 5 s after the previous one ended.

### CONFIG.XML and Dev_batt.cgi

Approved by Gregg on 2026-12-16 so the dashboard can show everything the
Mate3S's own page shows (settings, firmware, battery voltage min/max since
reset). After a successful poll, if one is due, the poller waits 2 s and
sends one of them: `CONFIG.XML` first when both are due, the other after the
next poll. Never more than one extra request per poll. The same timeout
applies, and a failed or malformed answer counts like a failed poll: it
triggers `--backoff` and counts toward `--max-failures`. The failure count
resets only when a poll and its extra request both succeed. With the
defaults that is about 50 extra requests a day (2 `CONFIG.XML`, 48
`Dev_batt.cgi`) next to 1,440 polls.

The Mate3S web server is reported to hang under frequent requests (a Home
Assistant user saw dropouts at 30 s), so the defaults are deliberately slow.
Don't poll it over Modbus at the same time. See
[`docs/mate3s-web-ui.md`](../docs/mate3s-web-ui.md) for how the Mate3S's own
web page polls and what to weigh before shortening the interval. On nvr-display it runs as a
systemd user service; see the top-level README.

Data sources: `http://<host>/Dev_status.cgi?&Port=0` every poll, plus
`/CONFIG.XML` and `/Dev_batt.cgi` as above (the same paths the Mate3S's own
page uses). The Mate3S data stream
/ HTTP access may need to be enabled in the Mate3S settings.

## Storage

Two tables, `readings` (below) and `extras`.

`extras` holds the occasional fetches: `ts` (UTC fetch time), `kind`
(`config` or `batt`), `body` (the `CONFIG.XML` text, or the `Dev_batt.cgi`
JSON), `checked_ts`. A `CONFIG.XML` is stored only when it differs from the
last one stored (ignoring its `<Time_Stamp>` and line endings; the Mate3S
sends no ETag or Last-Modified to compare); an unchanged fetch only updates
`checked_ts` on the stored row. Every `Dev_batt.cgi` answer is stored (under
100 bytes, 48 a day). `sample_config.xml` and `sample_batt.json` are the
real answers captured on 2026-12-15 (`CONFIG.XML` holds no passwords).

`readings`: Each poll writes one row per device port plus one
`SYS` row on port 0 for system-level fields.

- `ts` UTC ISO-8601, e.g. `2026-12-14T02:36:53+00:00` (same value for all rows of one poll)
- `port` Mate3S port number; 0 = SYS
- `dev` `GS` (Radian), `CC` (charge controller), `FNDC`, `SYS`
- `type`, then typed columns: `batt_v`, `inv_i_l1/l2`, `chg_i_l1/l2`,
  `buy_i_l1/l2`, `sell_i_l1/l2`, `vac1_in_l1/l2`, `vac2_in_l1/l2`,
  `vac_out_l1/l2`, `ac_input`, `ac_mode`, `inv_mode`, `out_i`, `in_i`,
  `in_v`, `out_kwh`, `out_ah`, `cc_mode`, `soc`, `aux`, `relay`, `warn`,
  `error` (JSON lists as text), `sys_time`, `sys_batt_v`, `gateway_type`
- `raw_json` the device's full JSON object for that poll

Columns that don't apply to a device are NULL. To read a field the typed
columns miss: `SELECT json_extract(raw_json, '$.Some_Key') FROM readings`.

At 60 s with 5 rows per poll, expect about 7,200 rows (2–3 MB) a day.

If a column is ever NULL that should have a value, inspect `raw_json` for the
real key name and update `FIELDS` in the script.

## Checked against real hardware (2026-12-14 and 2026-12-15)

`sample_response.json` is one real Dev_status.cgi response from this system's
Mate3S (Radian on port 1 as Dev "GS", FM80 charge controllers on ports 8 and 9,
FLEXnet DC on port 10). Every key in FIELDS and SYS_FIELDS matched it.

Notes from that response:
- `Warn` and `Error` are lists, `["none"]` when clear.
- `CC_mode` is padded (`"Silent "`); the poller strips string values. While
  the FM80s were charging (about 60 A) it came back as `" "` (blank), so an
  empty mode in the database is what the Mate3S sent.
- `Sys_Time` is the Mate3S clock's local time encoded as a Unix epoch, not UTC.
  In the sample it read one hour ahead of Pacific time. Use `ts` for timing.
- FNDC keys beyond `SOC` (shunt currents, `Min_SOC`, `Days_since_full`,
  `In_kWh_today`, `Out_kWh_today`, `Net_CFC_*`, `Batt_temp`) and `Aux_mode`
  have no column; they are kept in `raw_json`.
