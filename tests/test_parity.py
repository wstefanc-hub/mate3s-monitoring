"""Tests for the values added so the dashboard shows what the Mate3S's own
web page shows (see docs/dashboard-parity.md). Standard library only; nothing
here contacts the Mate3S.

    python3 -m unittest discover -s tests -v
"""
import time
import unittest

from support import Server, TempDB, dashboard, port_obj
from test_dashboard_page import NODE, fixture_from, run_page


def local_midnight(now):
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


class BatteryMonitorFields(unittest.TestCase):
    """FLEXnet DC (port 10) values, from the captured real response."""

    @classmethod
    def setUpClass(cls):
        with TempDB() as db:
            db.add_poll(time.time() - 20)
            with Server(db.path) as srv:
                cls.c = srv.json("/api/current")[1]

    def test_cumulative_amp_hours_and_soc(self):
        c = self.c
        self.assertEqual(c["soc"], 98)
        self.assertEqual(c["min_soc"], 76)
        self.assertEqual(c["days_since_full"], 0.0)
        self.assertIs(c["chg_parms_met"], False)
        self.assertEqual(c["net_cfc_ah"], -17)
        self.assertAlmostEqual(c["net_cfc_kwh"], -0.92)

    def test_today_in_and_out(self):
        c = self.c
        self.assertEqual((c["in_ah_today"], c["out_ah_today"]), (375, 216))
        self.assertAlmostEqual(c["in_kwh_today"], 20.38)
        self.assertAlmostEqual(c["out_kwh_today"], 11.69)

    def test_shunts_and_net_sums(self):
        c = self.c
        self.assertEqual([s["ch"] for s in c["shunts"]], ["A", "B", "C"])
        self.assertEqual([s["ah"] for s in c["shunts"]], [-20, 0, 3])
        self.assertAlmostEqual(c["shunt_net_i"], -9.9)
        self.assertEqual(c["shunt_net_ah"], -17)
        self.assertAlmostEqual(c["shunt_net_kwh"], -0.92)
        self.assertEqual(c["shunts_enabled"], ["A", "B", "C"])

    def test_temperature_without_sensor_is_null(self):
        self.assertIsNone(self.c["batt_temp"])   # Mate3S sends "###"

    def test_fndc_aux(self):
        self.assertEqual(self.c["fndc_aux_mode"], "manual")
        self.assertEqual(self.c["fndc_aux"], "disabled")

    def test_mate3s_clock(self):
        self.assertEqual(self.c["mate3s_time"], 1797270825)
        self.assertEqual(self.c["gateway"], "Mate3s")


class RadianAndChargeControllerFields(unittest.TestCase):
    def current(self, mutate=None):
        with TempDB() as db:
            db.add_poll(time.time() - 20, mutate=mutate)
            with Server(db.path) as srv:
                return srv.json("/api/current")[1]

    def test_per_leg_currents_and_states(self):
        c = self.current()
        self.assertEqual(c["legs"]["inv_i"], [2, 1])
        self.assertEqual(c["legs"]["sell_i"], [0, 0])
        self.assertAlmostEqual(c["inv_batt_v"], 53.2)
        self.assertEqual((c["inv_aux"], c["inv_relay"]), ("disabled", "disabled"))

    def test_power_as_the_mate3s_page_computes_it(self):
        c = self.current()
        self.assertAlmostEqual(c["inv_kw"], (2 * 122 + 1 * 123) / 1000)
        self.assertEqual((c["chg_kw"], c["buy_kw"], c["sell_kw"]), (0, 0, 0))

    def test_input_power_uses_ac1_volts_when_input_is_grid(self):
        def m(p):
            port_obj(p, 1).update({"AC_Input": "Grid", "VAC1_in_L1": 120, "VAC1_in_L2": 121,
                                   "VAC2_in_L1": 240, "VAC2_in_L2": 240,
                                   "Buy_I_L1": 10, "Buy_I_L2": 5, "Chg_I_L1": 4, "Chg_I_L2": 0})
        c = self.current(m)
        self.assertAlmostEqual(c["buy_kw"], (10 * 120 + 5 * 121) / 1000)
        self.assertAlmostEqual(c["chg_kw"], 4 * 120 / 1000)

    def test_input_power_uses_ac2_volts_otherwise(self):
        def m(p):
            port_obj(p, 1).update({"AC_Input": "Gen", "VAC1_in_L1": 0, "VAC1_in_L2": 0,
                                   "VAC2_in_L1": 119, "VAC2_in_L2": 118,
                                   "Buy_I_L1": 10, "Buy_I_L2": 10})
        c = self.current(m)
        self.assertAlmostEqual(c["buy_kw"], (10 * 119 + 10 * 118) / 1000)

    def test_charge_controller_extras(self):
        c = self.current()
        self.assertEqual([x["ah_today"] for x in c["cc"]], [53, 311])
        self.assertEqual([x["batt_v"] for x in c["cc"]], [53.2, 53.2])
        self.assertEqual([x["aux_mode"] for x in c["cc"]], ["Manual", "Manual"])
        self.assertEqual([x["aux"] for x in c["cc"]], ["disabled", "disabled"])


class BatteryVoltageToday(unittest.TestCase):
    """Today's min/max battery voltage from our own log (SYS rows only)."""

    def test_min_max_since_local_midnight(self):
        now = time.time()
        mid = local_midnight(now)
        if now - mid < 120:  # too close to midnight to place polls after it
            self.skipTest("within 2 min of local midnight")
        with TempDB() as db:
            def volts(v, gs_v=40.0):
                def m(p):
                    p["devstatus"]["Sys_Batt_V"] = v
                    port_obj(p, 1)["Batt_V"] = gs_v   # must be ignored
                return m
            db.add_poll(mid - 300, mutate=volts(47.0))          # yesterday: excluded
            t1, t2, t3 = mid + 30, mid + (now - mid) / 2, now - 10
            db.add_poll(t1, mutate=volts(52.1))
            db.add_poll(t2, mutate=volts(54.6))
            db.add_poll(t3, mutate=volts(52.1))
            bt = dashboard.battery_today(db.store(), now=now)
            with Server(db.path) as srv:
                api = srv.json("/api/current")[1]["batt_today"]
        self.assertEqual(bt["min_v"], 52.1)
        self.assertAlmostEqual(bt["min_ts"], round(t1), delta=1)   # first occurrence
        self.assertEqual(bt["max_v"], 54.6)
        self.assertAlmostEqual(bt["max_ts"], round(t2), delta=1)
        self.assertEqual(api["min_v"], 52.1)
        self.assertEqual(api["max_v"], 54.6)

    def test_no_polls_today(self):
        now = time.time()
        with TempDB() as db:
            db.add_poll(local_midnight(now) - 300)
            self.assertIsNone(dashboard.battery_today(db.store(), now=now))

    def test_empty_database(self):
        with TempDB() as db:
            self.assertIsNone(dashboard.battery_today(db.store()))


@unittest.skipUnless(NODE, "node not on PATH")
class ParityOnPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TempDB() as db:
            db.add_poll(time.time() - 10)
            cls.s = run_page(fixture_from(db.path))["status"][0]

    def test_battery_current_tile(self):
        t = self.s["tiles"]
        self.assertIn("Battery current", t)
        self.assertIn("-9.9", t)
        self.assertIn("Net since full -17 Ah", t)
        self.assertIn("Min today 76%", t)

    def test_battery_monitor_card(self):
        c = self.s["cards"]
        self.assertIn("Battery monitor", c)
        for text in ("-17 Ah", "-0.92 kWh", "375 Ah", "216 Ah", "20.38 kWh", "11.69 kWh",
                     "<td>A</td><td>-9.9 A</td><td>-20</td><td>-1.110</td>",
                     "<td>Net</td><td>-9.9 A</td><td>-17</td><td>-0.920</td>",
                     "No sensor", "Today max / min"):
            self.assertIn(text, c)

    def test_radian_per_leg_rows(self):
        c = self.s["cards"]
        self.assertIn("<td>Inverting</td><td>2.0 A</td><td>1.0 A</td>", c)
        self.assertIn("0.37 kW", c)
        self.assertIn("Aux / relay", c)

    def test_charge_controller_daily_ah(self):
        c = self.s["cards"]
        self.assertIn("53 Ah", c)
        self.assertIn("311 Ah", c)

    def test_mate3s_clock_in_status(self):
        self.assertIn("Mate3S clock then", self.s["text"])

    def test_no_grid_wording(self):
        self.assertNotIn("grid", (self.s["tiles"] + self.s["cards"]).lower())


if __name__ == "__main__":
    unittest.main()
