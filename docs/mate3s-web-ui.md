# Mate3S built-in web page: request behavior

How the Mate3S's own web page (served by the Mate3S at
`http://192.168.53.78/`) talks to the device, compared with our poller. Written
to help decide whether to poll more often than once a minute.

Source: one load of the page and its script (`app.js`) on 2026-12-15, plus one
fetch each of `Dev_batt.cgi` and `CONFIG.XML` that day. The Mate3S was not
contacted again to write this document. Firmware: Mate3S 001.004.005.

## What the page requests

The page runs a 5 s timer. On each tick it sends:

| Request | When | Approx. rate |
|---|---|---|
| `Dev_status.cgi?&Port=0` | every tick | 12/min |
| `Dev_batt.cgi` | every tick | 12/min |
| `CONFIG.XML` | every 8th tick (~40 s) | 1.5/min |

The requests on a tick are sent together, and the timer does not wait for the
previous tick's requests to finish. There is no guard against overlap, so if
the Mate3S is slow to answer, requests pile up. One open browser tab sends
about 25 requests a minute, and each extra tab adds the same again.

## What each endpoint returns

- **`Dev_status.cgi?&Port=0`**: live readings for every device (Radian on
  port 1, FM80s on ports 8 and 9, FLEXnet DC on port 10) plus system fields.
  This is the only endpoint our poller uses. See
  [`mate3s-poller/sample_response.json`](../mate3s-poller/sample_response.json).
- **`Dev_batt.cgi`**: battery voltage minimum and maximum, for today and since
  the last reset, with timestamps. Nothing else. Not worth polling; daily
  min/max can be computed from the poller database.
- **`CONFIG.XML`**: system settings, no passwords and no live readings. It
  only changes when a setting is changed. Values seen on 2026-12-15:
  - System type Off Grid; AC1 and AC2 both set as generator inputs (correct
    for this install).
  - Absorb 54.4 V (Radian) / 54.8 V (charge controllers); float 54.0 V;
    re-bulk 50.8 V; low-battery cut-out 49.6 V.
  - SOC warning 20%, error 10%.
  - Battery capacity: FLEXnet DC set to 1050 Ah, Mate3S system setting 520 Ah
    (they disagree).
  - OPTICS RE enabled, with 24 h automatic reboot.
  - Modbus off.

## Our poller, for comparison

`mate3s-poller` sends `Dev_status.cgi?&Port=0` once a minute by default
(every 30 s on nvr-display since 2026-12-16 1:04 PM PT), and since
2026-12-16 also `CONFIG.XML` at start and every 24 h and `Dev_batt.cgi`
every 30 min (each 2 s after a poll, at most one per poll):

- About 1,490 requests a day at 60 s (1,440 polls + about 50 extras;
  about 2,930 at 30 s), never more
  than one in flight; the next poll starts at least 5 s after the previous
  one ends.
- 10 s timeout; after a failure (of any of the three) it waits 5 min (on
  nvr-display since 2026-12-16: 30 s after the first failure in a row, then
  5 min); after
  3 failures in a row it exits and systemd does not restart it.

That is about 1/25 of the load of one open tab of the built-in page.
`Dev_status.cgi` answered in under 0.2 s during the first continuous polls on
2026-12-15 (see `journalctl --user -u mate3s-poller` on nvr-display for
per-poll response times).

Other observation: the Mate3S clock (`Sys_Time`) reads 1 h ahead of Pacific
time. The poller timestamps rows with nvr-display's clock (`ts`, UTC).

## Reports from other users

- A Home Assistant user polling `Dev_status.cgi` every 30 s saw occasional
  dropouts and warned that rapid calls can crash the Mate3S web server on
  port 80:
  https://community.home-assistant.io/t/outback-power-mate3s-rest-pv-solar-system-sensors-and-occasionally-unavailable/229853
- Another user in that thread polled every 5 min with no problems.
- The `mate3` Python library (Modbus) warns that heavy polling can lock up
  the interface until the Mate3S is rebooted.

## Considerations for polling faster

These are inferences from the behavior above, not tested limits.

- **Upper reference.** The vendor's own page polls `Dev_status.cgi` every 5 s
  (plus `Dev_batt.cgi` at the same rate). A poll every 5 to 15 s of
  `Dev_status.cgi` alone is still well under what one open tab sends. That
  does not prove the device is stable at that rate over days; the 30 s
  dropout report above suggests it may not be.
- **Overlap.** The built-in page's lack of an overlap guard is the most likely
  way to pile up requests. Our poller already sends one request at a time and
  waits after each, so a shorter interval does not change that.
- **Combined load.** Anyone viewing the built-in page adds about 25
  requests/min on top of the poller. If the poller rate goes up, avoid
  leaving the built-in page open, and keep Modbus off (it is off now).
- **Daily reboot.** OPTICS RE reboots the Mate3S every 24 h. Polls during the
  reboot will fail. At 60 s with a 3-failure stop, a reboot longer than about
  10 minutes (60 s, then two 5 min backoffs) would stop the poller. At a
  shorter interval the backoff still applies, so the stop threshold is set by
  `--backoff` and `--max-failures`, not by the interval. On nvr-display
  (`--first-backoff 30 --backoff 300 --max-failures 3`) the stop comes
  after about 6 minutes without an answer. Check the poller log
  for failures around the reboot time before shortening the interval.
- **Step change.** If the rate is raised, a single step (for example 60 s to
  30 s) followed by a few days of watching failure counts and response times
  in the log gives a basis for the next step.
- **First step taken.** 60 s to 30 s on 2026-12-16. Response times in the
  first 5 minutes at 30 s: 0.10 to 0.23 s (average 0.14 s), against 0.10 to
  0.18 s (average 0.12 s) for the last 20 polls at 60 s; no failures.
- **Database size.** About 2-3 MB a day at 60 s; this scales linearly
  (about 5 MB a day at 30 s, 10-15 MB a day at 10-15 s). No pruning is in place.
