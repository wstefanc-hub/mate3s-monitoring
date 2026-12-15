#!/usr/bin/env python3
"""Make a fake mate3s.db for trying the dashboard without the real Mate3S.

Uses the poller's own init_db / rows_from / insert so the schema matches.
The JSON payload is SYNTHETIC: built from the remembered Dev_status layout,
not a captured response.

    python3 make_sample_db.py --poller ../mate3s-poller/mate3s_poll.py --out sample.db --hours 48
"""
import argparse
import importlib.util
import math
import random
from datetime import datetime, timedelta, timezone


def load_poller(path):
    spec = importlib.util.spec_from_file_location("mate3s_poll", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def payload(t):
    hour = t.hour + t.minute / 60  # treat UTC as local for the fake sun
    sun = max(0.0, math.sin((hour - 6) / 12 * math.pi))
    batt = 50.5 + 4.5 * sun + random.uniform(-0.2, 0.2)
    pv = [sun * 62 + random.uniform(0, 2), sun * 55 + random.uniform(0, 2)]
    load_l1, load_l2 = 6 + random.uniform(0, 4), 4 + random.uniform(0, 3)
    grid_up = not (2 <= hour < 3)
    return {"devstatus": {
        "Gateway_Type": "Mate3s", "Sys_Time": int(t.timestamp()),
        "Sys_Batt_V": round(batt, 1),
        "ports": [
            {"Port": 1, "Dev": "GS", "Type": "60Hz",
             "Inv_I_L1": round(load_l1, 1), "Chg_I_L1": 0, "Buy_I_L1": 0, "Sell_I_L1": 0,
             "Inv_I_L2": round(load_l2, 1), "Chg_I_L2": 0, "Buy_I_L2": 0, "Sell_I_L2": 0,
             "VAC1_in_L1": 121 if grid_up else 0, "VAC1_in_L2": 120 if grid_up else 0,
             "VAC2_in_L1": 0, "VAC2_in_L2": 0, "VAC_out_L1": 120, "VAC_out_L2": 120,
             "AC_Input": "Grid", "Batt_V": round(batt, 1),
             "AC_mode": "AC USE" if grid_up else "NO AC", "INV_mode": "Inverting",
             "Warn": [] if grid_up else ["AC Freq Too Low"], "Error": [],
             "AUX": "disabled", "RELAY": "disabled"},
            {"Port": 2, "Dev": "CC", "Type": "FM80", "Out_I": round(pv[0], 1),
             "In_I": round(pv[0] * batt / 140, 1), "Batt_V": round(batt, 1),
             "In_V": round(140 * (sun > 0) + random.uniform(0, 5), 1),
             "Out_kWh": round(sun * 4, 1), "Out_AH": 0,
             "CC_mode": "Bulk" if sun > 0.1 else "Silent", "Error": [],
             "AUX_mode": "Manual", "AUX": "disabled"},
            {"Port": 3, "Dev": "CC", "Type": "FM80", "Out_I": round(pv[1], 1),
             "In_I": round(pv[1] * batt / 135, 1), "Batt_V": round(batt, 1),
             "In_V": round(135 * (sun > 0) + random.uniform(0, 5), 1),
             "Out_kWh": round(sun * 3.6, 1), "Out_AH": 0,
             "CC_mode": "Bulk" if sun > 0.1 else "Silent", "Error": [],
             "AUX_mode": "Manual", "AUX": "disabled"},
            {"Port": 4, "Dev": "FNDC", "Enabled": ["A", "B", "C"],
             "SOC": int(70 + 28 * sun), "Batt_V": round(batt, 1)},
        ]}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--poller", required=True)
    ap.add_argument("--out", default="sample.db")
    ap.add_argument("--hours", type=float, default=48)
    ap.add_argument("--interval", type=int, default=60, help="seconds between fake polls")
    a = ap.parse_args()
    poll = load_poller(a.poller)
    db = poll.init_db(a.out)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    t = now - timedelta(hours=a.hours)
    n = 0
    while t <= now:
        poll.insert(db, poll.rows_from(payload(t), t.isoformat(timespec="seconds")))
        t += timedelta(seconds=a.interval)
        n += 1
    db.commit()
    print(f"wrote {n} fake polls to {a.out}")


if __name__ == "__main__":
    main()
