"""Dashboard regression tests fed real Mate3S polls (tests/fixtures/real).

Polls are inserted with the poller's own code, shifted in time so the newest
is 30 s old; the spacing between polls is kept. Expected values are computed
from the raw responses, so the tests check the dashboard's arithmetic and
handling of real-data quirks rather than a frozen copy of its output.

    python3 -m unittest discover -s tests -v
"""
import time
import unittest

import real_fixtures as rf
from support import Server, TempDB

RANGES = [1, 6, 24, 168]  # the page's range buttons (data-h in index.html)


def expected_current(resp):
    st = resp["devstatus"]
    bv = st["Sys_Batt_V"]
    gs = rf.port(resp, 1)
    ccs = [rf.port(resp, 8), rf.port(resp, 9)]
    return {
        "batt_v": bv,
        "soc": rf.port(resp, 10)["SOC"],
        "pv_w": sum(c["Out_I"] * bv for c in ccs),
        "cc_out_i": sum(c["Out_I"] for c in ccs),
        "kwh": [c["Out_kWh"] for c in ccs],
        "pv_v": [c["In_V"] for c in ccs],
        "modes": [c["CC_mode"].strip() for c in ccs],
        "inv_i": gs["Inv_I_L1"] + gs["Inv_I_L2"],
        "load_w": (gs["VAC_out_L1"] * max(gs["Inv_I_L1"] + gs["Buy_I_L1"] - gs["Chg_I_L1"], 0)
                   + gs["VAC_out_L2"] * max(gs["Inv_I_L2"] + gs["Buy_I_L2"] - gs["Chg_I_L2"], 0)),
    }


class CurrentPerScenario(unittest.TestCase):
    """Each named real poll alone in a database, checked via /api/current."""

    def test_scenarios(self):
        for s in rf.scenarios():
            with self.subTest(s["name"]), TempDB() as db:
                db.add_poll(time.time() - 30, payload=s["response"])
                with Server(db.path) as srv:
                    status, c = srv.json("/api/current")
                self.assertEqual(status, 200)
                e = expected_current(s["response"])
                self.assertAlmostEqual(c["batt_v"], e["batt_v"])
                self.assertEqual(c["soc"], e["soc"])
                self.assertAlmostEqual(c["pv_w"], e["pv_w"], places=3)
                self.assertAlmostEqual(c["cc_out_i"], e["cc_out_i"], places=3)
                self.assertEqual([x["port"] for x in c["cc"]], [8, 9])
                self.assertEqual([x["kwh_today"] for x in c["cc"]], e["kwh"])
                self.assertEqual([x["pv_v"] for x in c["cc"]], e["pv_v"])
                self.assertEqual([x["mode"] for x in c["cc"]], e["modes"])
                self.assertEqual(c["inv_i"], e["inv_i"])
                self.assertAlmostEqual(c["load_w"], e["load_w"])
                self.assertEqual(c["inv_mode"], "Inverting")
                self.assertEqual(c["ac_mode"], "NO AC")
                # Warn/Error are ["none"] in every real poll: no alert banner.
                self.assertEqual(c["alerts"], [])
                for d in c["devices"]:
                    for k, v in d["fields"].items():
                        if isinstance(v, str):
                            self.assertEqual(v, v.strip(), (s["name"], d["port"], k))

    def test_night_has_no_pv_power(self):
        with TempDB() as db:
            db.add_poll(time.time() - 30, payload=rf.scenario("night")["response"])
            with Server(db.path) as srv:
                _, c = srv.json("/api/current")
        self.assertEqual(c["pv_w"], 0)
        self.assertEqual([x["mode"] for x in c["cc"]], ["Silent", "Silent"])

    def test_counters_after_daily_reset(self):
        with TempDB() as db:
            db.add_poll(time.time() - 30, payload=rf.scenario("after_daily_reset")["response"])
            with Server(db.path) as srv:
                _, c = srv.json("/api/current")
        self.assertEqual([x["kwh_today"] for x in c["cc"]], [0, 0])


class HistoryFromRealRun(unittest.TestCase):
    """The thinned 25 h run of real polls, via /api/history."""

    @classmethod
    def setUpClass(cls):
        cls.items = rf.polls()
        cls.db = TempDB()
        cls.shift = rf.fill(cls.db, cls.items, time.time() - 30)
        cls.srv = Server(cls.db.path).__enter__()
        socs = [rf.port(r, 10)["SOC"] for _, r in cls.items]
        volts = [r["devstatus"]["Sys_Batt_V"] for _, r in cls.items]
        cls.soc_range = (min(socs), max(socs))
        cls.v_range = (min(volts), max(volts))

    @classmethod
    def tearDownClass(cls):
        cls.srv.__exit__()
        cls.db.__exit__()

    def test_current_is_newest_poll(self):
        _, c = self.srv.json("/api/current")
        e = expected_current(self.items[-1][1])
        self.assertAlmostEqual(c["batt_v"], e["batt_v"])
        self.assertEqual(c["soc"], e["soc"])
        self.assertAlmostEqual(c["pv_w"], e["pv_w"], places=3)

    def test_every_range_has_lines_within_real_bounds(self):
        for h in RANGES:
            with self.subTest(hours=h):
                status, d = self.srv.json(f"/api/history?hours={h}")
                self.assertEqual(status, 200)
                s = d["series"]
                for key in ("batt_v", "soc", "pv_w", "inv_i", "load_w"):
                    self.assertGreaterEqual(len(s[key]), 2, key)
                for _, v in s["soc"]:
                    self.assertGreaterEqual(v, self.soc_range[0] - 0.01)
                    self.assertLessEqual(v, self.soc_range[1] + 0.01)
                for _, v in s["batt_v"]:
                    self.assertGreaterEqual(v, self.v_range[0] - 0.01)
                    self.assertLessEqual(v, self.v_range[1] + 0.01)
                for _, v in s["pv_w"]:
                    self.assertGreaterEqual(v, 0)
                self.assertEqual(sorted(d["cc_w"]), ["8", "9"])

    def test_test_poll_gap_shows_in_week_view(self):
        # 2026-12-15 had test polls, then 2 h with none before continuous
        # polling began. The week view must show that as a gap, not fill it.
        _, d = self.srv.json("/api/history?hours=168")
        t = [p[0] for p in d["series"]["batt_v"]]
        self.assertGreater(max(b - a for a, b in zip(t, t[1:])), 90 * 60)

    def test_night_pv_is_zero(self):
        night = rf.epoch(rf.scenario("night")["ts"]) + self.shift
        _, d = self.srv.json("/api/history?hours=24")
        near = [v for t, v in d["series"]["pv_w"] if abs(t - night) < 3600]
        self.assertTrue(near)
        self.assertEqual(set(near), {0})


if __name__ == "__main__":
    unittest.main()
