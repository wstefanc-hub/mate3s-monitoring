"""Regression tests for the poller's parsing, fed real Mate3S responses.

The responses and the expected column values both come from the poller's
database on nvr-display (tests/fixtures/real): the expected values are what
the running poller stored, not what this code produces today.

    python3 -m unittest discover -s tests -v
"""
import json
import sqlite3
import unittest

import real_fixtures as rf
from support import TempDB, poller

# Every key seen in 1,395 real polls (2026-12-15/16), per device. A new key in
# regenerated fixtures fails this test so it gets a look (parsing and privacy)
# before it is committed.
KNOWN_KEYS = {
    "SYS": {"Gateway_Type", "Sys_Time", "Sys_Batt_V"},
    "GS": {"Port", "Dev", "Type", "Inv_I_L1", "Chg_I_L1", "Buy_I_L1", "Sell_I_L1",
           "VAC1_in_L1", "VAC2_in_L1", "VAC_out_L1", "Inv_I_L2", "Chg_I_L2",
           "Buy_I_L2", "Sell_I_L2", "VAC1_in_L2", "VAC2_in_L2", "VAC_out_L2",
           "AC_Input", "Batt_V", "AC_mode", "INV_mode", "Warn", "Error", "AUX",
           "RELAY"},
    "CC": {"Port", "Dev", "Type", "Out_I", "In_I", "Batt_V", "In_V", "Out_kWh",
           "Out_AH", "CC_mode", "Error", "Aux_mode", "AUX"},
    "FNDC": {"Port", "Dev", "Enabled", "Shunt_A_I", "Shunt_A_AH", "Shunt_A_kWh",
             "Shunt_B_I", "Shunt_B_AH", "Shunt_B_kWh", "Shunt_C_I", "Shunt_C_AH",
             "Shunt_C_kWh", "SOC", "Min_SOC", "Days_since_full", "CHG_parms_met",
             "In_AH_today", "Out_AH_today", "In_kWh_today", "Out_kWh_today",
             "Net_CFC_AH", "Net_CFC_kWh", "Batt_V", "Batt_temp", "Aux_mode", "AUX"},
}


def as_stored(rows, expected):
    """rows_from() output in the shape of the stored rows: the database fills
    columns a row does not set (e.g. batt_v on the SYS row) with NULL."""
    out = []
    for r, e in zip(rows, expected):
        extra = set(r) - set(e) - {"raw_json", "ts"}
        assert not extra, f"rows_from() sets columns the database lacks: {extra}"
        out.append({k: r.get(k) for k in e})
    return out


class ScenarioParsing(unittest.TestCase):
    def test_rows_match_what_the_poller_stored(self):
        for s in rf.scenarios():
            with self.subTest(s["name"]):
                rows = poller.rows_from(s["response"], s["ts"])
                self.assertEqual(len(rows), len(s["expected_rows"]))
                self.assertEqual(as_stored(rows, s["expected_rows"]), s["expected_rows"])

    def test_raw_json_keeps_the_device_objects(self):
        for s in rf.scenarios():
            with self.subTest(s["name"]):
                rows = poller.rows_from(s["response"], s["ts"])
                ports = s["response"]["devstatus"]["ports"]
                self.assertEqual([json.loads(r["raw_json"]) for r in rows[1:]], ports)

    def test_insert_and_read_back(self):
        # Catches schema or column-type changes that would alter stored values.
        for s in rf.scenarios():
            with self.subTest(s["name"]), TempDB() as t:
                t.add_poll(rf.epoch(s["ts"]), payload=s["response"])
                db = sqlite3.connect(t.path)
                db.row_factory = sqlite3.Row
                got = [{k: r[k] for k in r.keys() if k not in ("id", "ts", "raw_json")}
                       for r in db.execute("SELECT * FROM readings ORDER BY port")]
                db.close()
                self.assertEqual(got, s["expected_rows"])


class RealDataQuirks(unittest.TestCase):
    def test_blank_and_padded_cc_mode_strings_are_stripped(self):
        # Real FM80s send "Silent ", " ", "" and "  "; only "Silent" was ever
        # seen as text. Charging states (Bulk/Absorb/Float) come back blank.
        cases = {"night": "Silent ", "first_test_poll": " ",
                 "cc_mode_empty": "", "cc_mode_two_spaces": "  "}
        for name, raw_mode in cases.items():
            with self.subTest(name):
                s = rf.scenario(name)
                modes = {rf.port(s["response"], p)["CC_mode"] for p in (8, 9)}
                self.assertIn(raw_mode, modes)
                for r in poller.rows_from(s["response"], s["ts"]):
                    if r["dev"] == "CC":
                        self.assertEqual(r["cc_mode"], r["cc_mode"].strip())
                        self.assertIn(r["cc_mode"], ("Silent", ""))

    def test_warn_and_error_lists_stored_as_json(self):
        for s in rf.scenarios():
            with self.subTest(s["name"]):
                for r in poller.rows_from(s["response"], s["ts"]):
                    if r["dev"] == "GS":
                        self.assertEqual(r["warn"], '["none"]')
                    if r["dev"] in ("GS", "CC"):
                        self.assertEqual(r["error"], '["none"]')

    def test_sys_time_is_mate3s_local_clock(self):
        # Sys_Time is the Mate3S's local clock as an epoch: 7 h behind UTC
        # (1 h ahead of Pacific standard time).
        for s in rf.scenarios():
            with self.subTest(s["name"]):
                st = s["response"]["devstatus"]["Sys_Time"]
                self.assertAlmostEqual(st - rf.epoch(s["ts"]), -7 * 3600, delta=5)

    def test_daily_counter_reset(self):
        # FM80 Out_kWh/Out_AH and FNDC *_today reset at Mate3S midnight.
        before = rf.scenario("before_daily_reset")["response"]
        after = rf.scenario("after_daily_reset")["response"]
        for p in (8, 9):
            self.assertGreater(rf.port(before, p)["Out_kWh"], 0)
            self.assertEqual(rf.port(after, p)["Out_kWh"], 0)
            self.assertEqual(rf.port(after, p)["Out_AH"], 0)
        for k in ("In_AH_today", "Out_AH_today", "In_kWh_today", "Out_kWh_today"):
            self.assertGreater(rf.port(before, 10)[k], 0)
            self.assertEqual(rf.port(after, 10)[k], 0)

    def test_fndc_types(self):
        f = rf.port(rf.scenario("chg_parms_met")["response"], 10)
        self.assertIs(f["CHG_parms_met"], True)
        self.assertEqual(f["Batt_temp"], "###")    # no temperature sensor
        self.assertEqual(f["Enabled"], ["A", "B", "C"])


class PollFixture(unittest.TestCase):
    def test_every_poll_parses_to_five_rows(self):
        items = rf.polls()
        self.assertGreater(len(items), 100)
        self.assertEqual([ts for ts, _ in items], sorted(ts for ts, _ in items))
        for ts, resp in items:
            rows = poller.rows_from(resp, ts)
            self.assertEqual([(r["port"], r["dev"]) for r in rows],
                             [(0, "SYS"), (1, "GS"), (8, "CC"), (9, "CC"), (10, "FNDC")])

    def test_fixture_keys_are_known(self):
        items = rf.polls() + [(s["ts"], s["response"]) for s in rf.scenarios()]
        for ts, resp in items:
            st = resp["devstatus"]
            self.assertEqual(set(st) - {"ports"}, KNOWN_KEYS["SYS"], ts)
            for p in st["ports"]:
                self.assertEqual(set(p), KNOWN_KEYS[p["Dev"]], (ts, p["Port"]))


if __name__ == "__main__":
    unittest.main()
