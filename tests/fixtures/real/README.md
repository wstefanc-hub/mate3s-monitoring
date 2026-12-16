# Fixtures from real Mate3S polls

Built from a copy of the poller's database on nvr-display
(`~/.local/share/mate3s/mate3s.db`), taken 2026-12-16. Nothing was fetched
from the Mate3S for this; these are polls the running poller had already
stored.

Source: 1,395 polls, 2026-12-15 18:34:54Z to 2026-12-16 20:01:21Z (10:34 AM
Dec 15 to 12:01 PM Dec 16 Pacific). Three test polls, a 2 h gap, then one
poll every 60 s with no failures or gaps. Hardware: Radian on port 1 (GS),
FM80s on ports 8 and 9 (CC), FLEXnet DC on port 10 (FNDC).

## Files

- `scenarios.json`: 14 named polls. Each has the `Dev_status.cgi` response
  rebuilt from the stored `raw_json`, and `expected_rows`: the typed columns
  the running poller stored for that poll (one row per port, SYS first).
- `polls.jsonl`: 203 polls, one rebuilt response per line with its UTC
  timestamp: the three test polls, every 10th poll of the continuous run, every
  poll within 30 min of the daily counter reset, and every scenario poll.

Rebuilt responses hold the same keys, values and key order as the Mate3S sent,
but not its exact bytes: the poller stored parsed JSON, so number formatting
such as `-1.110` comes back as `-1.11`. `mate3s-poller/sample_response.json`
is the one byte-exact response on file.

## What the data covers

| Condition | Scenario(s) |
|---|---|
| Daytime charging, both FM80s | `first_test_poll`, `batt_v_max` |
| One FM80 Silent, other charging | `continuous_start`, `morning_mixed` |
| Night, both FM80s Silent | `both_silent_evening`, `night`, `soc_min` |
| SOC range 85 to 100 | `soc_min`, `soc_100` |
| FNDC `CHG_parms_met` true | `chg_parms_met` |
| Daily counter reset (Mate3S midnight, 07:00Z) | `before_daily_reset`, `after_daily_reset` |
| Padded/blank `CC_mode`: `"Silent "`, `" "`, `""`, `"  "` | `night`, `first_test_poll`, `cc_mode_empty`, `cc_mode_two_spaces` |
| Gap in polling (test polls, then continuous) | `polls.jsonl` |

Not in the data, so not covered by these fixtures:

- Any Warn or Error value other than `["none"]`. Alert tests still use
  modified copies of `sample_response.json`.
- Generator use: AC input was "NO AC" and the Radian was "Inverting" in every
  poll; AC1/AC2 voltages and currents were 0.
- Charging state text from the FM80s: no poll reported Bulk, Absorb or Float;
  `CC_mode` was blank whenever a controller was producing current.
- Failed polls or a Mate3S outage. The poller does not store failures, and
  none occurred during this run. No poll was missed, so if the OPTICS RE
  24 h reboot happened in this window it did not show in the data.

## Sensitive data check

The fixtures hold only the keys listed in `KNOWN_KEYS` in
`tests/test_poller_real.py`: power readings, device types and the Mate3S
clock. No IP addresses, hostnames, serial numbers or account data appear in
the stored responses. `test_fixture_keys_are_known` fails if a regenerated
fixture adds a key, so new fields get reviewed before they are committed.

## Rebuilding

On a copy of the database (the `.db` and `.db-wal` files together), never the
live file:

    python3 tests/fixtures/make_real_fixtures.py /path/to/copy/mate3s.db

The script opens the copy read-only and picks scenarios by condition, so a
newer copy can give different polls. Expected values in the tests are
computed from the responses, except `expected_rows`, which comes from the
database.
