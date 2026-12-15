"""Tests for the dashboard's HTTP API (mate3s_dashboard.py). Standard library only.

    python3 -m unittest discover -s tests -v
"""
import json
import time
import unittest
from unittest import mock

from support import Server, TempDB, dashboard, port_obj, sample_payload

RANGES = [1, 6, 24, 168]  # the page's range buttons (data-h in index.html)


class CurrentEndpoint(unittest.TestCase):
    def setUp(self):
        self.db = TempDB()
        self.now = time.time()
        self.db.add_poll(self.now - 120)
        self.db.add_poll(self.now - 30)  # newest
        self.srv = Server(self.db.path).__enter__()

    def tearDown(self):
        self.srv.__exit__()
        self.db.__exit__()

    def test_values_from_real_sample(self):
        status, c = self.srv.json("/api/current")
        self.assertEqual(status, 200)
        self.assertAlmostEqual(c["batt_v"], 53.3)        # SYS row Sys_Batt_V
        self.assertEqual(c["soc"], 98)
        self.assertEqual(c["soc_source"], "FNDC")
        self.assertEqual([x["port"] for x in c["cc"]], [8, 9])
        self.assertAlmostEqual(c["cc"][1]["pv_v"], 60.3)
        self.assertAlmostEqual(c["cc"][1]["kwh_today"], 16.9)
        self.assertEqual(c["inv_i"], 3)                   # 2 + 1
        self.assertEqual(c["vac_out_l1"], 122)
        self.assertEqual(c["ac_mode"], "NO AC")
        self.assertEqual(c["inv_mode"], "Inverting")
        self.assertEqual([d["port"] for d in c["devices"]], [0, 1, 8, 9, 10])
        self.assertEqual([d["dev"] for d in c["devices"]], ["SYS", "GS", "CC", "CC", "FNDC"])

    def test_uses_newest_poll_only(self):
        status, c = self.srv.json("/api/current")
        self.assertAlmostEqual(c["last_poll"], round(self.now - 30), delta=1)
        for d in c["devices"]:
            self.assertAlmostEqual(d["ts"], round(self.now - 30), delta=1)

    def test_last_poll_and_now_give_poll_age(self):
        # The page's stale banner is computed from now - last_poll.
        status, c = self.srv.json("/api/current")
        self.assertAlmostEqual(c["now"] - c["last_poll"], 30, delta=3)

    def test_padded_text_is_trimmed(self):
        # Real FM80s send "Silent " with a trailing space.
        self.assertEqual(port_obj(sample_payload(), 8)["CC_mode"], "Silent ")
        status, c = self.srv.json("/api/current")
        self.assertEqual([x["mode"] for x in c["cc"]], ["Silent", "Silent"])
        cc_fields = [d["fields"] for d in c["devices"] if d["dev"] == "CC"]
        for f in cc_fields:
            self.assertEqual(f["CC_mode"], "Silent")
            self.assertEqual(f["cc_mode"], "Silent")

    def test_none_alerts_are_not_reported(self):
        # The real sample has Warn/Error ["none"] on every device.
        status, c = self.srv.json("/api/current")
        self.assertEqual(c["alerts"], [])


class Alerts(unittest.TestCase):
    """summarize() alert handling, using rows as the Store returns them."""

    def current_with(self, mutate):
        with TempDB() as db:
            db.add_poll(time.time() - 5, mutate=mutate)
            return dashboard.current(db.store())

    def test_real_warning_is_reported(self):
        def m(p):
            port_obj(p, 1)["Warn"] = ["AC Freq Too Low"]
        a = self.current_with(m)["alerts"]
        self.assertEqual(a, [{"port": 1, "dev": "GS", "kind": "warn", "value": ["AC Freq Too Low"]}])

    def test_real_error_is_reported(self):
        def m(p):
            port_obj(p, 9)["Error"] = ["Over Temperature"]
        a = self.current_with(m)["alerts"]
        self.assertEqual(a, [{"port": 9, "dev": "CC", "kind": "error", "value": ["Over Temperature"]}])

    def test_none_mixed_with_real_entry_keeps_only_real(self):
        def m(p):
            port_obj(p, 1)["Error"] = ["none", "Low Battery V", " None "]
        a = self.current_with(m)["alerts"]
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0]["value"], ["Low Battery V"])

    def test_empty_list_and_missing_keys_are_quiet(self):
        def m(p):
            port_obj(p, 1)["Warn"] = []
            del port_obj(p, 1)["Error"]
        self.assertEqual(self.current_with(m)["alerts"], [])

    def test_typed_column_used_when_raw_json_lacks_field(self):
        # Rows written without raw JSON still go through the typed columns,
        # which hold the list as a JSON string.
        rows = [{"_port": 1, "_dev": "GS", "_ts": 0, "warn": '["Fan Failure"]', "error": '["none"]'}]
        a = dashboard.summarize(rows)["alerts"]
        self.assertEqual(a, [{"port": 1, "dev": "GS", "kind": "warn", "value": ["Fan Failure"]}])


class HistoryEndpoint(unittest.TestCase):
    """Two hours of 60 s polls, the live poller's interval."""

    @classmethod
    def setUpClass(cls):
        cls.db = TempDB()
        cls.now = time.time()
        cls.n = 121

        def vary(p, i, t):
            p["devstatus"]["Sys_Batt_V"] = 52.0 + (i % 2)   # 52 / 53 alternating
        cls.db.add_series(cls.now - 120 * 60, cls.now, 60, mutate=vary)
        cls.srv = Server(cls.db.path).__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.srv.__exit__()
        cls.db.__exit__()

    def test_every_range_returns_points(self):
        for hours in RANGES:
            with self.subTest(hours=hours):
                status, h = self.srv.json(f"/api/history?hours={hours}")
                self.assertEqual(status, 200)
                self.assertEqual(h["hours"], hours)
                self.assertAlmostEqual(h["bucket_s"], max(hours * 3600 / 300, 10))
                pts = h["series"]["batt_v"]
                self.assertGreater(len(pts), 0)
                self.assertLessEqual(len(pts), 302)
                ts = [p[0] for p in pts]
                self.assertEqual(ts, sorted(ts))
                self.assertEqual(len(ts), len(set(ts)))
                self.assertGreaterEqual(ts[0], self.now - hours * 3600 - h["bucket_s"])
                self.assertLessEqual(ts[-1], self.now + h["bucket_s"])
                for v in (x[1] for x in pts):
                    self.assertTrue(52.0 <= v <= 53.0, v)
                for key in ("soc", "pv_w", "cc_out_i", "inv_i", "chg_i", "buy_i",
                            "load_w", "ac1_v_l1", "ac1_v_l2", "ac2_v_l1", "ac2_v_l2"):
                    self.assertEqual(len(h["series"][key]), len(pts), key)
                self.assertEqual(sorted(h["cc_w"]), ["8", "9"])

    def test_one_hour_has_one_point_per_poll(self):
        # 12 s buckets, 60 s polls: each bucket holds at most one poll, so
        # points are ~60 s apart (the spacing that blanked the 1 h charts).
        status, h = self.srv.json("/api/history?hours=1")
        pts = h["series"]["batt_v"]
        self.assertIn(len(pts), (59, 60, 61))
        gaps = [b[0] - a[0] for a, b in zip(pts, pts[1:])]
        for g in gaps:
            self.assertAlmostEqual(g, 60, delta=13)
        self.assertEqual({p[1] for p in pts}, {52.0, 53.0})

    def test_longer_ranges_cover_all_data(self):
        # 6 h+ ranges include the whole 2 h of data.
        for hours in (6, 24, 168):
            with self.subTest(hours=hours):
                status, h = self.srv.json(f"/api/history?hours={hours}")
                pts = h["series"]["batt_v"]
                span = pts[-1][0] - pts[0][0]
                self.assertAlmostEqual(span, 120 * 60, delta=2 * h["bucket_s"])

    def test_hours_are_clamped(self):
        for q, want in (("0", 0.25), ("0.1", 0.25), ("100000", 24 * 31), ("2", 2)):
            with self.subTest(q=q):
                status, h = self.srv.json(f"/api/history?hours={q}")
                self.assertEqual(status, 200)
                self.assertEqual(h["hours"], want)

    def test_default_range_is_24_h(self):
        status, h = self.srv.json("/api/history")
        self.assertEqual(h["hours"], 24)

    def test_bad_hours_returns_json_error(self):
        status, body = self.srv.json("/api/history?hours=abc")
        self.assertEqual(status, 500)
        self.assertIn("error", body)


class HistoryAveraging(unittest.TestCase):
    """Bucket maths with a fixed clock, so boundaries are predictable."""

    def test_polls_in_one_bucket_are_averaged(self):
        now = 1_800_000_000.0
        with TempDB() as db:
            cutoff = now - 3600            # 1 h range, 12 s buckets
            t = cutoff + 12 * 100 + 1      # bucket 100
            db.add_poll(t, mutate=lambda p: p["devstatus"].update(Sys_Batt_V=50.0))
            db.add_poll(t + 5, mutate=lambda p: p["devstatus"].update(Sys_Batt_V=52.0))
            db.add_poll(t + 60, mutate=lambda p: p["devstatus"].update(Sys_Batt_V=54.0))
            with mock.patch.object(dashboard.time, "time", return_value=now):
                h = dashboard.history(db.store(), 1)
        pts = h["series"]["batt_v"]
        self.assertEqual(pts, [[round(cutoff + 100.5 * 12), 51.0],
                               [round(cutoff + 105.5 * 12), 54.0]])

    def test_old_rows_are_excluded(self):
        now = 1_800_000_000.0
        with TempDB() as db:
            db.add_poll(now - 3 * 3600)
            db.add_poll(now - 600)
            with mock.patch.object(dashboard.time, "time", return_value=now):
                self.assertEqual(len(dashboard.history(db.store(), 1)["series"]["batt_v"]), 1)
                self.assertEqual(len(dashboard.history(db.store(), 6)["series"]["batt_v"]), 2)


class EmptyDatabase(unittest.TestCase):
    def setUp(self):
        self.db = TempDB()       # schema only, no rows
        self.srv = Server(self.db.path).__enter__()

    def tearDown(self):
        self.srv.__exit__()
        self.db.__exit__()

    def test_current(self):
        status, c = self.srv.json("/api/current")
        self.assertEqual(status, 200)
        self.assertIsNone(c["last_poll"])
        self.assertIsNone(c["batt_v"])
        self.assertIsNone(c["soc"])
        self.assertEqual(c["alerts"], [])
        self.assertEqual(c["devices"], [])
        self.assertEqual(c["cc"], [])

    def test_history_every_range(self):
        for hours in RANGES:
            with self.subTest(hours=hours):
                status, h = self.srv.json(f"/api/history?hours={hours}")
                self.assertEqual(status, 200)
                self.assertTrue(all(v == [] for v in h["series"].values()))
                self.assertEqual(h["cc_w"], {})

    def test_no_data_in_range(self):
        # Data exists but is older than the range (poller stopped).
        self.db.add_poll(time.time() - 3 * 3600)
        status, h = self.srv.json("/api/history?hours=1")
        self.assertEqual(status, 200)
        self.assertEqual(h["series"]["batt_v"], [])
        status, h = self.srv.json("/api/history?hours=6")
        self.assertEqual(len(h["series"]["batt_v"]), 1)


class Routing(unittest.TestCase):
    def setUp(self):
        self.db = TempDB()
        self.srv = Server(self.db.path).__enter__()

    def tearDown(self):
        self.srv.__exit__()
        self.db.__exit__()

    def test_index_page(self):
        for path in ("/", "/index.html"):
            status, ctype, body = self.srv.get(path)
            self.assertEqual(status, 200)
            self.assertTrue(ctype.startswith("text/html"))
            self.assertIn(b"Mate3S", body)

    def test_unknown_path_404(self):
        status, ctype, body = self.srv.get("/nope")
        self.assertEqual(status, 404)

    def test_json_content_type(self):
        status, ctype, body = self.srv.get("/api/current")
        self.assertEqual(ctype, "application/json")
        json.loads(body)

    def test_connections_are_closed(self):
        # Regression: _conn() was used as "with sqlite3.connect() as c", which
        # never closed, leaving one connection per request for the GC.
        opened = []
        real = dashboard.sqlite3.connect

        def tracking(*a, **k):
            c = real(*a, **k)
            opened.append(c)
            return c
        self.db.add_poll(time.time() - 10)
        store = self.db.store()
        with mock.patch.object(dashboard.sqlite3, "connect", tracking):
            dashboard.current(store)
            dashboard.history(store, 1)
            dashboard.history(store, 168)
        self.assertEqual(len(opened), 3)
        for c in opened:
            with self.assertRaisesRegex(dashboard.sqlite3.ProgrammingError, "closed",
                                        msg="connection left open"):
                c.execute("SELECT 1")

    def test_no_resource_warnings(self):
        import gc
        import warnings
        self.db.add_poll(time.time() - 10)
        store = self.db.store()
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always", ResourceWarning)
            dashboard.current(store)
            dashboard.history(store, 1)
            gc.collect()
        self.assertEqual([str(x.message) for x in w if issubclass(x.category, ResourceWarning)], [])

    def test_database_is_opened_read_only(self):
        store = self.db.store()
        with store._conn() as conn:
            with self.assertRaises(Exception):
                conn.execute("DELETE FROM readings")


if __name__ == "__main__":
    unittest.main()
