"""Tests for the values added so the dashboard shows what the Mate3S's own
web page shows (see docs/dashboard-parity.md). Standard library only; nothing
here contacts the Mate3S.

    python3 -m unittest discover -s tests -v
"""
import sqlite3
import time
import unittest
from datetime import datetime, timezone

from support import ROOT, Server, TempDB, dashboard, poller, port_obj
from test_dashboard_page import NODE, fixture_from, run_page


def local_midnight(now):
    lt = time.localtime(now)
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


class PageLayout(unittest.TestCase):
    def test_section_order(self):
        # Gregg, 2026-12-16: charts first, then Now, then Devices.
        html = (ROOT / "dashboard" / "index.html").read_text()
        pos = [html.index(f'id="{i}"') for i in
               ("alerts", "charts", "tiles", "cards", "cfgbox", "rawbox")]
        self.assertEqual(pos, sorted(pos))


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



# ---------------------------------------------------------------------------
# CONFIG.XML and Dev_batt.cgi, as stored by the poller in `extras`
# ---------------------------------------------------------------------------
CONFIG = (ROOT / "mate3s-poller" / "sample_config.xml").read_text()
BATT = (ROOT / "mate3s-poller" / "sample_batt.json").read_text()


def add_extra(db_path, kind, body, epoch):
    c = sqlite3.connect(db_path)
    poller.store_extra(c, kind, body,
                       datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds"))
    c.close()


class SettingsFromConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        now = time.time()
        with TempDB() as db:
            db.add_poll(now - 20)
            add_extra(db.path, "config", CONFIG, now - 3600)
            add_extra(db.path, "config", CONFIG, now - 600)   # unchanged re-check
            add_extra(db.path, "batt", BATT, now - 300)
            with Server(db.path) as srv:
                cls.c = srv.json("/api/current")[1]
        cls.now = now

    def test_system_values(self):
        cfg = self.c["config"]
        self.assertEqual(cfg["system_type"], "Off Grid")
        self.assertEqual(cfg["nominal_v"], 48)
        self.assertEqual(cfg["pv_size_w"], 4600)
        self.assertEqual(cfg["battery_ah"], 520)
        self.assertEqual(cfg["generator_kw"], 5.0)           # stored as 50
        self.assertEqual((cfg["max_inverter_kw"], cfg["max_charger_kw"]), (8.0, 2.4))
        self.assertEqual(cfg["mate3s_firmware"], "001.004.005")
        self.assertEqual((cfg["optics"], cfg["optics_reboot"], cfg["sunspec"]),
                         ("Enabled", "24 Hours", "Disabled"))

    def test_changed_and_checked_times(self):
        cfg = self.c["config"]
        self.assertAlmostEqual(cfg["changed"], self.now - 3600, delta=2)
        self.assertAlmostEqual(cfg["checked"], self.now - 600, delta=2)

    def test_ports(self):
        ports = {p["port"]: p for p in self.c["config"]["ports"]}
        self.assertEqual(sorted(ports), [1, 8, 9, 10])
        gs, cc, fndc = ports[1], ports[8], ports[10]
        self.assertEqual((gs["inverter_mode"], gs["charger_mode"]), ("ON", "Auto"))
        self.assertEqual((gs["aux_mode"], gs["relay_mode"]), ("Vent Fan", "Gen Alert"))
        self.assertEqual([(i["name"], i["type"], i["size_a"]) for i in gs["inputs"]],
                         [("AC1", "Generator", 100.0), ("AC2", "Generator", 160.0)])
        self.assertEqual(gs["firmware"], "001.006.063")
        self.assertEqual((cc["mppt_mode"], cc["sweep_mode"], cc["firmware"]),
                         ("Auto", "Half", "003.003.000"))
        self.assertEqual((fndc["battery_ah"], fndc["firmware"]), (1050, "001.001.071"))

    def test_mode_settings(self):
        modes = dict(self.c["config"]["remote_modes"])
        self.assertEqual(modes["AGS (advanced generator start)"], "Disabled")
        self.assertEqual(modes["Grid use P3"], "Disabled")
        self.assertEqual(len(modes), 11)

    def test_reference_lines_match_hand_copied_values(self):
        refs = self.c["config"]["refs"]
        self.assertEqual([(r["v"], r["label"]) for r in refs["batt_v"]], [
            (54.8, "Absorb 54.8 (CC)"), (54.4, "Absorb 54.4 (Radian)"),
            (54.0, "Float 54.0"), (50.8, "Re-bulk 50.8"), (49.6, "Low batt cut-out 49.6")])
        self.assertEqual([r["v"] for r in refs["soc"]], [20, 10])

    def test_all_settings_listing(self):
        rows = dict(self.c["config"]["all"])
        self.assertEqual(rows["System @Type"], "Off Grid")
        self.assertEqual(rows["Port 10/Device FNDC/Battery_AH_Capacity"], "1050")
        self.assertEqual(rows["Port 8/Device CC/Model FM/MPPT @Mode"], "Auto")
        self.assertGreater(len(rows), 250)

    def test_dev_batt(self):
        b = self.c["batt_mate3s"]
        self.assertEqual((b["today_max_v"], b["today_min_v"]), (54.9, 53.2))
        self.assertEqual((b["reset_max_v"], b["reset_min_v"]), (54.9, 52.7))
        self.assertEqual(b["reset_min_t"], 1797234832)
        self.assertAlmostEqual(b["fetched"], self.now - 300, delta=2)


class NoExtras(unittest.TestCase):
    def test_new_database_without_fetches(self):
        with TempDB() as db:
            db.add_poll(time.time() - 20)
            with Server(db.path) as srv:
                c = srv.json("/api/current")[1]
        self.assertIsNone(c["config"])
        self.assertIsNone(c["batt_mate3s"])

    def test_database_from_older_poller(self):
        with TempDB() as db:
            db.add_poll(time.time() - 20)
            con = sqlite3.connect(db.path)
            con.execute("DROP TABLE extras")
            con.close()
            with Server(db.path) as srv:
                status, c = srv.json("/api/current")
        self.assertEqual(status, 200)
        self.assertIsNone(c["config"])

    def test_bad_config_is_ignored(self):
        self.assertIsNone(dashboard.parse_config("not xml <"))
        self.assertIsNone(dashboard.parse_batt("[1, 2"))


@unittest.skipUnless(NODE, "node not on PATH")
class SettingsOnPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        now = time.time()
        with TempDB() as db:
            db.add_poll(now - 10)
            changed = CONFIG.replace("<Float>\n<Voltage>540", "<Float>\n<Voltage>536")
            add_extra(db.path, "config", changed, now - 600)
            add_extra(db.path, "batt", BATT, now - 300)
            fx = fixture_from(db.path)
            cls.out = run_page(fx)
            stale = dict(fx["current"], now=fx["current"]["now"] + 3 * 3600)
            fx["extra_current"] = [stale, dict(fx["current"], config=None, batt_mate3s=None)]
            cls.more = run_page(fx)["status"]
        cls.s = cls.out["status"][0]

    def test_system_and_mode_cards(self):
        c = self.s["cards"]
        for text in ("Off Grid", "4600 W", "520 Ah (Mate3S)",
                     "1050 Ah (FLEXnet DC, used for SOC)", "5.0 kW", "8.0 kW / 2.4 kW",
                     "Generator · 100 A", "Generator · 160 A", "001.006.063",
                     "Mode settings", "Gen Alert / Off", "AGS (advanced generator start)"):
            self.assertIn(text, c)

    def test_since_reset_and_mate3s_today(self):
        c = self.s["cards"]
        self.assertIn("Since reset max / min", c)
        self.assertIn("52.7 V", c)
        self.assertIn("<td>Today max / min</td><td>54.9 V", c)

    def test_old_dev_batt_falls_back_to_own_log(self):
        self.assertIn("Today max / min (1-min log)", self.more[1]["cards"])

    def test_reference_lines_follow_settings(self):
        labels = {r["label"] for c in self.out["ranges"]["24"]["charts"] for r in c["refs"]}
        self.assertIn("Float 53.6", labels)
        self.assertNotIn("Float 54.0", labels)

    def test_not_read_yet(self):
        self.assertIn("Not read yet", self.more[2]["cards"])


if __name__ == "__main__":
    unittest.main()
