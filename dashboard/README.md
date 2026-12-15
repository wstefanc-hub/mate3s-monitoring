# Mate3S dashboard

One page that reads the poller's SQLite file (`readings` table, written by
`mate3s-poller/mate3s_poll.py`) and shows current status and history for the
Radian 8048, both charge controllers, the FLEXnet DC (if present) and the
system row. Python standard library only; no internet access needed.

## Run

    python3 mate3s_dashboard.py --db /path/to/mate3s.db --port 8080

Then open http://<machine-ip>:8080/ from any device on the home LAN
(on nvr-display: http://192.168.125.56:8080/; it runs as a systemd user
service, see the top-level README).
There is no login. Do not forward this port on the router.
`index.html` must sit beside `mate3s_dashboard.py`. The database is opened
read-only, so it can run while the poller writes (the poller uses WAL mode).

To try it without the Mate3S:

    python3 make_sample_db.py --poller ../mate3s-poller/mate3s_poll.py --out sample.db --hours 48
    python3 mate3s_dashboard.py --db sample.db

## What it shows

- Now: battery V, SOC, PV to battery, charge current, inverter load, grid input.
- Devices: Radian per-leg volts/currents and modes; each charge controller's
  PV V/I, output A, mode, kWh today.
- History (1 h / 6 h / 24 h / 7 d), ~300 averaged points per chart: battery V,
  SOC, PV power by controller, inverter load, charge current, grid input V.
  At 60 s polling the 1 h and 6 h views show every poll; 24 h averages into
  about 5-minute points and 7 d into about 34-minute points. Lines break only
  at gaps longer than 3 buckets or 3 typical poll spacings.
- Warn/Error lists from any port as a banner; a stale banner if the newest
  poll is over 150 s old (the poller runs every 60 s).
- "Latest raw fields per port" lists every stored field for checking names.

Current values refresh every 10 s, history every 60 s.

## Field names and estimates

Field names were checked against real Mate3S responses (2026-12-14/15). All
names live in `FIELD_CANDIDATES` at the top of `mate3s_dashboard.py`; the raw
JSON is checked first, then typed columns.

- SOC is read from the FLEXnet DC (`SOC`, port 10).
- The Radian reports as Dev `GS` on port 1.

Values with an "estimate" badge are calculated, not reported by the Mate3S:

- PV to battery W = CC `Out_I` x battery V (output side, not panel-side watts).
- Inverter load W = sum over legs of `VAC_out` x max(`Inv_I` + `Buy_I` - `Chg_I`, 0).
  It ignores power factor.

AC inputs, per the owner: the Radian's AC1 is wired to the grid (`VAC1_in`)
and AC2 to the generator (`VAC2_in`). The Mate3S settings (CONFIG.XML,
checked 2026-12-15) don't match this: they list the system as Off Grid and
both inputs as `Generator` (AC1 100 A, AC2 160 A, input priority Gen). The
dashboard follows the wiring. Both inputs read 0 V so far because there has
been no AC input.

Naive (no time zone) timestamps would be read as UTC; the poller writes
`+00:00`.

## Endpoints

- `/api/current`: latest row per port plus derived values.
- `/api/history?hours=24`: bucket averages computed in SQL.

Measured on a synthetic 7-day file at 10 s polling (300k rows, 120 MB):
24 h history 0.3 s, 7 d history 1.8 s.
