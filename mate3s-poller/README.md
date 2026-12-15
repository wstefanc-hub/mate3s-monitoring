# Mate3S poller

Polls an Outback Mate3S (Radian 8048 + two charge controllers) and stores
readings in SQLite. Python 3 standard library only; no installs needed.

**Status: field mapping untested against real hardware.** It was checked only
against a fake server built from the commonly documented `Dev_status.cgi`
JSON layout. Each row also stores the device's raw JSON, so nothing is lost if
a column mapping is wrong.

## Run

Must run on a machine on the home LAN that can reach the Mate3S.

    python3 mate3s_poll.py 192.168.1.50 --once      # single poll, prints rows
    python3 mate3s_poll.py 192.168.1.50             # every 10 s into mate3s.db
    python3 mate3s_poll.py 192.168.1.50 -i 30 -d /path/to/mate3s.db

Options: `-i/--interval` seconds (default 10), `-d/--db` SQLite path
(default `mate3s.db`), `-t/--timeout` HTTP timeout (default 5),
`--once`, `-v/--verbose`. Stops cleanly on Ctrl-C or SIGTERM. A failed poll
is logged and the loop continues.

Data source: `http://<host>/Dev_status.cgi?&Port=0`. The Mate3S data stream
/ HTTP access may need to be enabled in the Mate3S settings.

## Storage

One table, `readings`. Each poll writes one row per device port plus one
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

At 10 s with 4 rows per poll, expect roughly 35,000 rows/day.

## First run checklist

1. `python3 mate3s_poll.py <host> --once` and compare printed values with
   the Mate3S screen.
2. If a column is NULL that should have a value, inspect `raw_json` for the
   real key name and update `FIELDS` in the script.
