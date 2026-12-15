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

- Now: battery V, SOC, PV to battery, charge current, inverter load, generators.
- Devices: Radian per-leg volts/currents and modes; each charge controller's
  PV V/I, output A, mode, kWh today.
- History (1 h / 6 h / 24 h / 7 d), ~300 averaged points per chart: battery V,
  SOC, PV power by controller, inverter load, charge current, generator input V (L1 of each).
  At 60 s polling the 1 h and 6 h views show every poll; 24 h averages into
  about 5-minute points and 7 d into about 34-minute points. Lines break only
  at gaps longer than 3 buckets or 3 typical poll spacings.
- Reference lines (dashed) from the Mate3S settings (CONFIG.XML, 2026-12-15),
  kept in `REFS` near the top of the script in `index.html`. Battery voltage:
  absorb 54.8 V (charge controllers) and 54.4 V (Radian), float 54.0 V,
  re-bulk 50.8 V, low-battery cut-out 49.6 V. SOC: low warning 20%, error
  10%. The voltage axis always spans these, so normal variation looks flatter
  than before. They are not re-read from the Mate3S; update `REFS` if the
  settings change.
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

AC inputs: on this install both Radian inputs are generators, AC1 = Gen 1
(`VAC1_in`) and AC2 = Gen 2 (`VAC2_in`), matching the Mate3S settings
(CONFIG.XML: system type Off Grid, both inputs `Generator`). The Radian still
reports the selected input as `Grid` (AC1) or `Gen` (AC2) in `AC_Input`; the
page shows these as AC1/AC2. A generator counts as on when either leg reads
over 90 V. "AC in" is the Radian's `Buy_I`.

Naive (no time zone) timestamps would be read as UTC; the poller writes
`+00:00`.

## Endpoints

- `/api/current`: latest row per port plus derived values.
- `/api/history?hours=24`: bucket averages computed in SQL.

Measured on a synthetic 7-day file at 10 s polling (300k rows, 120 MB):
24 h history 0.3 s, 7 d history 1.8 s.
