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

Top to bottom: error and alert banners, History (charts), Now (tiles),
Devices (cards), then the collapsed settings and raw-field listings.

- Now: battery V (with today's min-max), SOC (with today's minimum and days
  since full), battery current (FLEXnet DC net shunt current, with net Ah and
  kWh since last full), PV to battery, charge current, inverter load,
  generators.
- Devices: Radian per-leg volts and currents (inverting, charging, AC in,
  sell), power in kW, battery V, aux and relay state, modes; each charge
  controller's PV V/I, output A, mode, kWh and Ah today, battery V, aux state
  and mode; the FLEXnet DC battery monitor (SOC, min SOC today, days since
  full, net Ah/kWh since full, Ah/kWh in and out today, voltage, today's
  max/min battery V with times, temperature, aux, and shunts A/B/C/net:
  current, accumulated Ah and kWh).
- Settings, from the `CONFIG.XML` the poller stores (at start and daily):
  a System card (type, nominal V, PV size, battery capacity of the Mate3S
  and of the FLEXnet DC, generator and max inverter/charger kW, AC1/AC2
  input type and size, input priority, OPTICS RE, Modbus, firmware of every
  device, when the settings were last read and last changed), a Mode
  settings card (Radian inverter/charger/aux/relay, CC MPPT and aux, FLEXnet
  DC aux relay, AGS, grid use, high battery and load grid transfer), and
  every setting listed under "All Mate3S settings" (the Mate3S page's Setup
  tab). "Not read yet" until the first `CONFIG.XML` is stored.
- Battery V max/min today and since the last reset, from `Dev_batt.cgi`
  (every 30 min); today's falls back to our own log when that is over 2 h old.
- Header: time of the last poll and the Mate3S's own clock at that poll.
- What this covers relative to the Mate3S's own web page, and what it
  still lacks: [`docs/dashboard-parity.md`](../docs/dashboard-parity.md).
- History (1 h / 6 h / 24 h / 7 d), ~300 averaged points per chart: battery V,
  SOC, PV power by controller, inverter load, charge current, generator input V (L1 of each).
  At 60 s polling the 1 h and 6 h views show every poll; 24 h averages into
  about 5-minute points and 7 d into about 34-minute points. Lines break only
  at gaps longer than 3 buckets or 3 typical poll spacings.
- Reference lines (dashed) from the Mate3S settings: from the newest stored
  `CONFIG.XML` once there is one; before that from the 2026-12-15 snapshot
  kept in `REFS` near the top of the script in `index.html`. Battery voltage:
  absorb 54.8 V (charge controllers) and 54.4 V (Radian), float 54.0 V,
  re-bulk 50.8 V, low-battery cut-out 49.6 V. SOC: low warning 20%, error
  10%. The voltage axis always spans these, so normal variation looks flatter
  than before.
- Warn/Error lists from any port as a banner; a stale banner if the newest
  poll is over 150 s old (the poller runs every 30 or 60 s).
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
- Radian power (kW) is computed as the Mate3S page computes it: inverter
  output = `Inv_I` x `VAC_out`; charger, AC in and sell = `Chg_I`, `Buy_I`,
  `Sell_I` x the input volts of the selected input (`VAC1_in` when
  `AC_Input` is `Grid`, otherwise `VAC2_in`), summed over both legs.
- Today's battery V max/min come from our own once-a-minute log (SYS rows
  since this machine's local midnight), not from the Mate3S's `Dev_batt.cgi`.
  They can miss short spikes between polls, and the Mate3S's own "today"
  starts at its clock's midnight, which runs 1 h ahead of Pacific.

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
