# Mate3S dashboard (first version, untested on real hardware)

One page that reads the poller's SQLite file (`readings` table, written by
`mate3s-poller/mate3s_poll.py`) and shows current status and history for the
Radian 8048, both charge controllers, the FLEXnet DC (if present) and the
system row. Python standard library only; no internet access needed.

## Run

    python3 mate3s_dashboard.py --db /path/to/mate3s.db --port 8080

Then open http://<machine-ip>:8080/ from any device on the home LAN.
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
- Warn/Error lists from any port as a banner; a stale banner if the newest
  poll is over 150 s old (the poller runs every 60 s).
- "Latest raw fields per port" lists every stored field for checking names.

Current values refresh every 10 s, history every 60 s.

## Marked as guesses ("guess" badge on the page)

Field names are from the remembered Dev_status.cgi layout, not a captured
response. All names live in `FIELD_CANDIDATES` at the top of
`mate3s_dashboard.py`; the raw JSON is checked first, then typed columns.

- SOC: read from the FLEXnet DC (`SOC`). Without an FNDC on the HUB there is
  no SOC in Dev_status, and the tile shows "–".
- PV to battery W = CC `Out_I` x battery V (output side, not panel-side watts).
- Inverter load W = sum over legs of `VAC_out` x max(`Inv_I` + `Buy_I` - `Chg_I`, 0).
  This is an estimate; it ignores power factor.
- Radian device code assumed to be `GS`; grid on `VAC1_in`, generator on `VAC2_in`.
- Naive (no time zone) timestamps would be read as UTC. The poller writes `+00:00`.

## Endpoints

- `/api/current`: latest row per port plus derived values.
- `/api/history?hours=24`: bucket averages computed in SQL.

Measured on a synthetic 7-day file at 10 s polling (300k rows, 120 MB):
24 h history 0.3 s, 7 d history 1.8 s.
