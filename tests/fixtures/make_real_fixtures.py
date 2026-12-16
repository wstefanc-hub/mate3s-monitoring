#!/usr/bin/env python3
"""Rebuild tests/fixtures/real/ from a copy of the poller's SQLite database.

    python3 tests/fixtures/make_real_fixtures.py COPY_OF_mate3s.db

Run it on a copy (mate3s.db plus mate3s.db-wal), not on the live file the
poller is writing. The database is opened read-only. Nothing here contacts
the Mate3S.

Writes two files:

  real/scenarios.json  Named polls picked for the conditions they cover. Each
                       has the Dev_status.cgi response rebuilt from the
                       stored raw_json and the typed columns the poller
                       stored for it ("expected_rows").
  real/polls.jsonl     A thinned-out run of polls, one rebuilt response per
                       line, for loading into a dashboard test database.
"""
import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent / "real"
THIN_EVERY = 10              # keep every Nth poll of the continuous run
FULL_RES_HOURS = 1.0         # 60 s resolution this long around the daily reset
CONTINUOUS_GAP_S = 300       # a gap longer than this ends the test-poll period
SKIP_COLS = {"id", "ts", "raw_json"}


def connect(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def load(db):
    """{ts: {port: row dict}} in time order."""
    polls = {}
    for r in db.execute("SELECT * FROM readings ORDER BY ts, port"):
        polls.setdefault(r["ts"], {})[r["port"]] = dict(r)
    return polls


def response(rows):
    """Rebuild the Dev_status.cgi payload from one poll's raw_json values."""
    status = json.loads(rows[0]["raw_json"])
    status["ports"] = [json.loads(rows[p]["raw_json"])
                       for p in sorted(rows) if p != 0]
    return {"devstatus": status}


def expected(rows):
    return [{k: v for k, v in rows[p].items() if k not in SKIP_COLS}
            for p in sorted(rows)]


def raw(rows, port, key):
    return json.loads(rows[port]["raw_json"]).get(key)


def pick_scenarios(polls):
    ts = list(polls)
    t = {x: datetime.fromisoformat(x) for x in ts}
    # Continuous polling starts after the last gap longer than CONTINUOUS_GAP_S.
    first_cont = ts[0]
    for a, b in zip(ts, ts[1:]):
        if (t[b] - t[a]).total_seconds() > CONTINUOUS_GAP_S:
            first_cont = b
    found = {}

    def first(name, desc, pred):
        x = next((x for x in ts if pred(x, polls[x])), None)
        if x:
            found.setdefault(name, (x, desc))

    cc_raw = lambda r, p: raw(r, p, "CC_mode")
    silent = lambda r, p: cc_raw(r, p).strip() == "Silent"
    soc = lambda r: r[10]["soc"]
    min_soc = min(soc(polls[x]) for x in ts)

    reset = next(b for a, b in zip(ts, ts[1:])
                 if polls[b][8]["out_kwh"] < polls[a][8]["out_kwh"])
    first("first_test_poll",
          "First stored poll; daytime, both FM80s charging with CC_mode ' '",
          lambda x, r: True)
    found["continuous_start"] = (
        first_cont, "First poll of continuous 60 s polling, after a 2 h gap "
                    "from the test polls; FM80 port 8 Silent, port 9 charging")
    first("chg_parms_met", "FNDC CHG_parms_met true, SOC 99",
          lambda x, r: raw(r, 10, "CHG_parms_met") is True)
    first("soc_100", "First poll with FNDC SOC 100", lambda x, r: soc(r) == 100)
    first("cc_mode_empty", "FM80 CC_mode '' while charging",
          lambda x, r: cc_raw(r, 8) == "" or cc_raw(r, 9) == "")
    first("cc_mode_two_spaces", "FM80 CC_mode '  ' (two spaces) while charging",
          lambda x, r: "  " in (cc_raw(r, 8), cc_raw(r, 9)))
    first("both_silent_evening",
          "First poll after sunset with both FM80s Silent",
          lambda x, r: t[x] > t[first_cont] and silent(r, 8) and silent(r, 9))
    night = min(ts, key=lambda x: abs((t[x] - (t[ts[0]].replace(
        hour=11, minute=0, second=0) + timedelta(days=1))).total_seconds()))
    found["night"] = (night, "Middle of the night: inverting, both FM80s "
                             "Silent, PV input below battery voltage")
    before = ts[ts.index(reset) - 1]
    found["before_daily_reset"] = (
        before, "Last poll before the daily counter reset (FM80 Out_kWh/"
                "Out_AH, FNDC *_today); Mate3S clock 23:59")
    found["after_daily_reset"] = (
        reset, "First poll after the daily counter reset; counters 0")
    first("soc_min", f"Lowest SOC in the data ({min_soc:g})",
          lambda x, r: soc(r) == min_soc)
    first("morning_mixed",
          "Morning: one FM80 Silent, the other starting to charge",
          lambda x, r: t[x] > t[reset] and silent(r, 8) != silent(r, 9))
    max_v = max(polls[x][10]["batt_v"] for x in ts)
    first("batt_v_max", f"Highest battery voltage in the data ({max_v:g} V)",
          lambda x, r: r[10]["batt_v"] == max_v)
    found["latest"] = (ts[-1], "Newest poll in the database copy")
    return found, first_cont, reset


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db", help="copy of the poller database")
    a = ap.parse_args()
    polls = load(connect(a.db))
    if not polls:
        sys.exit("no readings")
    scen, first_cont, reset = pick_scenarios(polls)

    out = {"source": {"first_poll": next(iter(polls)), "last_poll": list(polls)[-1],
                      "polls": len(polls)},
           "scenarios": []}
    for name, (ts, desc) in sorted(scen.items(), key=lambda kv: (kv[1][0], kv[0])):
        out["scenarios"].append({"name": name, "description": desc, "ts": ts,
                                 "response": response(polls[ts]),
                                 "expected_rows": expected(polls[ts])})
    OUT.mkdir(exist_ok=True)
    (OUT / "scenarios.json").write_text(json.dumps(out, indent=1) + "\n")

    ts = list(polls)
    rt = datetime.fromisoformat(reset)
    half = timedelta(hours=FULL_RES_HOURS / 2)
    keep = set(ts[:ts.index(first_cont)])                     # test polls
    keep |= set(ts[ts.index(first_cont)::THIN_EVERY])         # thinned run
    keep |= {x for x in ts if abs(datetime.fromisoformat(x) - rt) <= half}
    keep |= {v[0] for v in scen.values()}
    keep.add(ts[-1])
    with open(OUT / "polls.jsonl", "w") as f:
        for x in sorted(keep):
            f.write(json.dumps({"ts": x, "response": response(polls[x])},
                               separators=(",", ":")) + "\n")
    print(f"{len(out['scenarios'])} scenarios, {len(keep)} of {len(ts)} polls")


if __name__ == "__main__":
    main()
