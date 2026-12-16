# Dashboard vs the Mate3S's own web page

Goal: the dashboard shows everything the Mate3S's built-in page shows, so the
Mate3S page never needs to be opened. Only the poller contacts the Mate3S.

Source for the Mate3S side: the copy of the page (`root.html`) and its script
(`app.js`, firmware 001.004.005) fetched once on 2026-12-15, read on
nvr-display on 2026-12-16. The Mate3S was not contacted to write this.

Status key: **Yes** = shown now; **Added** = added with this document;
**Needs fetch** = needs a second Mate3S request that the poller does not make
today (`Dev_batt.cgi` or `CONFIG.XML`).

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
| Today max / min battery V, with times | `Dev_batt.cgi` | Added, computed from our 1-min log (see note 1) |
| Since-last-reset max / min battery V, with dates | `Dev_batt.cgi` | Needs fetch |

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
| Inverter mode / charger mode settings | `CONFIG.XML` | Needs fetch |
| Radian aux and relay program / operation mode | `CONFIG.XML` | Needs fetch |
| CC aux operation mode | `CONFIG.XML` | Needs fetch |
| Grid Use (and P2, P3), High Battery Transfer, Load Grid Transfer | `CONFIG.XML` | Needs fetch |
| AGS and its Quiet Time, Must Run, Load Start, Exercise modes | `CONFIG.XML` | Needs fetch |

## System and Firmware tabs

| Mate3S page item | Source | Dashboard |
|---|---|---|
| Current time (Mate3S clock) | `Sys_Time` | Added (header, clock reading at the last poll) |
| Gateway type | `Gateway_Type` | Stored and returned by the API; not shown separately |
| System name, title, type (Off Grid), nominal voltage, PV size, battery capacity, generator kW, max inverter / charger kW | `CONFIG.XML` | Needs fetch |
| Firmware of each device | `CONFIG.XML` | Needs fetch |

## Setup tab

About two-thirds of the Mate3S page is a read-only listing of `CONFIG.XML`
settings (116 of its 321 entries match a page element). None of it is in our
database. Showing it needs `CONFIG.XML`. Today the dashboard holds only the
charge setpoints and SOC thresholds used for its reference lines, copied by
hand from the 2026-12-15 snapshot (`REFS` in `dashboard/index.html`).

## Notes

1. Today's battery V max/min come from the SYS rows since this machine's
   local midnight. The Mate3S samples more often than once a minute, so its
   figures can be slightly wider, and its "today" starts at its own clock's
   midnight, which runs 1 h ahead of Pacific.
2. The Mate3S page's Battery Capacity on the System tab is the top-level
   setting (520 Ah). The FLEXnet DC uses its own 1050 Ah setting for SOC.
3. Mate3S times (`Sys_Time`, `Dev_batt.cgi` times) are its local wall-clock
   time written as an epoch. The dashboard shows them as the Mate3S would.

## What closing the remaining gaps would take

All remaining items need the poller to make a second kind of request:

- `Dev_batt.cgi` for since-reset battery V max/min (one small JSON object).
- `CONFIG.XML` for every settings item (System, Firmware, Mode settings,
  Setup). It changes only when a setting is changed.

These would be sent by the poller itself, one request at a time, right after
a `Dev_status.cgi` poll, under the same timeout and failure rules. The rate
needs Gregg's approval before the poller is changed.
