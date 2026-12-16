# Dashboard vs the Mate3S's own web page

Goal: the dashboard shows everything the Mate3S's built-in page shows, so the
Mate3S page never needs to be opened. Only the poller contacts the Mate3S.

Source for the Mate3S side: the copy of the page (`root.html`) and its script
(`app.js`, firmware 001.004.005) fetched once on 2026-12-15, read on
nvr-display on 2026-12-16. The Mate3S was not contacted to write this.

Status key: **Yes** = shown before this work; **Added** = added from
`Dev_status.cgi` data the poller already stored; **Added (fetch)** = added
from `CONFIG.XML` or `Dev_batt.cgi`, which the poller now also fetches
(approved by Gregg 2026-12-16: CONFIG.XML at start and every 24 h,
Dev_batt.cgi every 30 min).

## Status tab

| Mate3S page item | Source | Dashboard |
|---|---|---|
| PV output (W) | CC `Out_I` x `Batt_V`, summed | Yes ("PV to battery") |
| Inverter output / Charger / AC load / Support / Selling (kW) | Radian amps x volts per leg | Added (Radian card, "Power") |
| Bar widths (PV vs array size, inverter vs max kW) | `CONFIG.XML` sizes | Not copied; the bars sit near 100% almost always, only the kW text carries information |
| Warnings / errors per port | `Warn`, `Error` | Yes (banner) |
| Battery % charged | FNDC `SOC` | Yes |
| Battery current, Ch A/B/C and net | FNDC `Shunt_X_I` | Added (tile, battery monitor card) |
| Min SOC today | FNDC `Min_SOC` | Added |
| Days since full | FNDC `Days_since_full` | Added |
| Net battery Ah / kWh (since last full) | FNDC `Net_CFC_AH`, `Net_CFC_kWh` | Added |
| Battery voltage | `Sys_Batt_V` | Yes |
| Today max / min battery V, with times | `Dev_batt.cgi` | Added (fetch); falls back to our 1-min log when the last Dev_batt.cgi reading is over 2 h old (see note 1) |
| Since-last-reset max / min battery V, with dates | `Dev_batt.cgi` | Added (fetch) |

## Meters tab

| Mate3S page item | Source | Dashboard |
|---|---|---|
| Radian per leg: inverting, AC charge, buy, sell currents | `Inv_I_Lx`, `Chg_I_Lx`, `Buy_I_Lx`, `Sell_I_Lx` | Added (were totals only) |
| Radian per leg: AC1 in, AC2 in, AC out volts | `VAC1_in_Lx`, `VAC2_in_Lx`, `VAC_out_Lx` | Yes |
| Radian battery V | GS `Batt_V` | Added |
| CC: kWh today, output A, PV A, PV V | `Out_kWh`, `Out_I`, `In_I`, `In_V` | Yes |
| CC: daily Ah | `Out_AH` | Added |
| CC: battery V | CC `Batt_V` | Added |
| Battery temperature | FNDC `Batt_temp` (`###` = no sensor) | Added ("No sensor") |
| Accumulated Ah and kWh, Ch A/B/C and net | FNDC `Shunt_X_AH`, `Shunt_X_kWh` | Added |
| Today's net input / output, Ah and kWh | FNDC `In_AH_today`, `Out_AH_today`, `In_kWh_today`, `Out_kWh_today` | Added |

## Mode tab

| Mate3S page item | Source | Dashboard |
|---|---|---|
| Radian mode, AC input mode | `INV_mode`, `AC_mode` | Yes |
| Radian aux / relay output state | `AUX`, `RELAY` | Added |
| CC MPPT mode | `CC_mode` | Yes |
| CC aux output state, aux program mode | `AUX`, `Aux_mode` | Added |
| FLEXnet DC aux mode and state | `Aux_mode`, `AUX` | Added |
| Inverter mode / charger mode settings | `CONFIG.XML` | Added (fetch), "Mode settings" card |
| Radian aux and relay program / operation mode | `CONFIG.XML` | Added (fetch) |
| CC aux operation mode | `CONFIG.XML` | Added (fetch) |
| Grid Use (and P2, P3), High Battery Transfer, Load Grid Transfer | `CONFIG.XML` | Added (fetch) |
| AGS and its Quiet Time, Must Run, Load Start, Exercise modes | `CONFIG.XML` | Added (fetch) |

## System and Firmware tabs

| Mate3S page item | Source | Dashboard |
|---|---|---|
| Current time (Mate3S clock) | `Sys_Time` | Added (header, clock reading at the last poll) |
| Gateway type | `Gateway_Type` | Stored and returned by the API; not shown separately |
| System name, type (Off Grid), nominal voltage, PV size, battery capacity, generator kW, max inverter / charger kW | `CONFIG.XML` | Added (fetch), "System" card |
| Firmware of each device | `CONFIG.XML` | Added (fetch), "System" card |

## Setup tab

About two-thirds of the Mate3S page is a read-only listing of `CONFIG.XML`
settings. The dashboard lists every setting in the stored `CONFIG.XML`
(about 310 entries, path and value) under "All Mate3S settings" at the
bottom of the page. The battery voltage and SOC reference lines on the
charts now come from the stored settings; the values copied by hand from the
2026-12-15 snapshot (`REFS` in `dashboard/index.html`) are used only until
the first `CONFIG.XML` is stored.

## Notes

1. Today's battery V max/min come from `Dev_batt.cgi` (at most 30 min old).
   If the newest reading is over 2 h old, the dashboard shows its own
   figures from the SYS rows since this machine's local midnight, labelled
   "1-min log". Those can be slightly narrower than the Mate3S's (it samples
   more often), and the Mate3S's "today" starts at its own clock's midnight,
   which runs 1 h ahead of Pacific.
2. The Mate3S page's Battery Capacity on the System tab is the top-level
   setting (520 Ah). The FLEXnet DC uses its own 1050 Ah setting for SOC.
3. Mate3S times (`Sys_Time`, `Dev_batt.cgi` times) are its local wall-clock
   time written as an epoch. The dashboard shows them as the Mate3S would.

## Not copied

- The Status tab's bar widths (see above).
- The page title (`Sys_Title`); the System card shows `Sys_Name`.
- "time_stamp_last_reset": the Mate3S page has a place for it but never
  fills it in.

## How the extra data is fetched

The poller sends `CONFIG.XML` once at start and then every 24 h, and
`Dev_batt.cgi` every 30 min (`--config-interval`, `--batt-interval`). Each
goes 2 s after a successful `Dev_status.cgi` poll, never more than one per
poll, one request at a time, with the same 10 s timeout. A failure counts
toward the same 3-in-a-row stop and triggers the same 5 min back-off. That
is about 50 extra requests a day on top of 1,440 polls. See
[`mate3s-poller/README.md`](../mate3s-poller/README.md).
