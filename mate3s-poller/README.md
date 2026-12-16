# Mate3S poller

Polls an Outback Mate3S (Radian 8048 + two charge controllers) and stores
readings in SQLite. Python 3 standard library only; no installs needed.

**Status:** running against the real Mate3S since 2026-12-15 (one poll per
minute; every 30 s on nvr-display since 2026-12-16). Each row also stores the device's raw JSON, so nothing is lost if a
column mapping is ever wrong.

## Run

Must run on a machine that can reach the Mate3S (here 192.168.53.78).

    python3 mate3s_poll.py 192.168.53.78 --once     # single poll, prints rows
    python3 mate3s_poll.py 192.168.53.78            # every 60 s into mate3s.db
    python3 mate3s_poll.py 192.168.53.78 -i 30      # every 30 s
    python3 mate3s_poll.py 192.168.53.78 -d /path/to/mate3s.db

## Arguments

    python3 mate3s_poll.py [options] HOST

| Argument | Default | What it does |
|---|---|---|
| `HOST` (required) | | Mate3S IP address or hostname, e.g. `192.168.53.78`. A port can be added (`host:8080`). |
| `-i`, `--interval SECONDS` | `60` | Time between `Dev_status.cgi` polls, measured from the start of one poll to the start of the next. Decimals allowed. nvr-display runs at `30` since 2026-12-16. |
| `-d`, `--db PATH` | `mate3s.db` | SQLite file to write. Created, with its tables, if missing. |
| `-t`, `--timeout SECONDS` | `10` | HTTP timeout for each request (polls and the `CONFIG.XML` / `Dev_batt.cgi` fetches). |
| `--backoff SECONDS` | `300` | Wait after a failed request before the next poll (after the first failure in a row too, unless `--first-backoff` is set). The actual wait is the larger of this and `--interval`. |
| `--first-backoff SECONDS` | same as `--backoff` | Wait after the first failure in a row only; the second and later failures in a row wait `--backoff`. Lets one dropped request be retried quickly without keeping a hung Mate3S under load. |
| `--max-failures N` | `3` | Exit with status 3 after N failed requests in a row. `0` = never exit. The count resets only when a poll and its extra fetch (if any) both succeed. |
| `--config-interval SECONDS` | `86400` | Fetch `CONFIG.XML` (settings) after the first good poll, then this often. `0` = never. |
| `--batt-interval SECONDS` | `1800` | Fetch `Dev_batt.cgi` (battery V min/max) this often. The first one follows the first good poll that is not followed by `CONFIG.XML` (normally the second poll). `0` = never. |
| `--once` | off | Poll `Dev_status.cgi` once, store and print the rows, and exit. No `CONFIG.XML` or `Dev_batt.cgi` request. |
| `-v`, `--verbose` | off | Debug-level logging. |
| `-h`, `--help` | | Print the usage and exit. |

There is also a hidden `--extra-gap SECONDS` (default `2`): the pause
between a poll and the `CONFIG.XML` / `Dev_batt.cgi` request that follows it.
It is there for tests; leave it alone.

Timing rules that hold whatever the arguments: only one request is ever in
flight; the next poll starts at least 5 s after the previous request ended,
even if `--interval` is shorter; a failure is never retried immediately.

Exit status: `0` stopped by Ctrl-C or SIGTERM (it finishes the current
request first), `1` the `--once` poll failed, `2` bad arguments, `3` gave up
after `--max-failures` failures in a row. Under systemd, status 3 leaves the
poller stopped until someone restarts it.

Logging goes to stderr (the journal under systemd): one line per poll with
its response time, one per extra fetch, and a warning per failure.

### Where the arguments are set

- **nvr-display (user service):** `ExecStart` in
  `~/.config/systemd/user/mate3s-poller.service`, currently
  `-i 30 -t 10 --first-backoff 30 --backoff 300 --max-failures 3`: retry
  30 s after a first failure, then every 5 min; stop after 3 failures in a
  row (about 6 min with no answer). After editing:
  `systemctl --user daemon-reload && systemctl --user restart mate3s-poller`.
- **Debian package (castle-nuc):** `/etc/mate3s-monitoring/mate3s.conf`,
  set with `sudo mate3s-configure`. The unit passes these keys:

  | Config key | Argument | Package default |
  |---|---|---|
  | `MATE3S_HOST` | `HOST` | `192.168.53.78` |
  | `POLL_INTERVAL` | `--interval` | `60` |
  | `POLL_TIMEOUT` | `--timeout` | `10` |
  | `POLL_BACKOFF` | `--backoff` | `300` |
  | `POLL_MAX_FAILURES` | `--max-failures` | `3` |
  | (fixed) | `--db` | `/var/lib/mate3s-monitoring/mate3s.db` |

  `--first-backoff`, `--config-interval` and `--batt-interval` have no
  config key; the package uses their defaults (first back-off same as
  `POLL_BACKOFF`, CONFIG.XML daily, Dev_batt.cgi every 30 min).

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
