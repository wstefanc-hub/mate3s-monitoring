"""Tests for the dashboard page's JavaScript (dashboard/index.html).

Runs the page's script under Node with a tiny fake DOM (page_harness.js),
feeding it real responses from the Python API built on a temp database.
Needs `node` (v18+) on PATH; the tests are skipped without it. No browser
or npm packages are needed.

    python3 -m unittest discover -s tests -v
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from support import INDEX_HTML, Server, TempDB, port_obj

NODE = shutil.which("node")
HARNESS = Path(__file__).resolve().parent / "page_harness.js"
RANGES = ["1", "6", "24", "168"]


def run_page(fixture, html=INDEX_HTML):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(fixture, f)
    try:
        p = subprocess.run([NODE, str(HARNESS), str(html), f.name],
                           capture_output=True, text=True, timeout=60)
    finally:
        os.unlink(f.name)
    if p.returncode:
        raise AssertionError("page harness failed:\n" + p.stderr)
    return json.loads(p.stdout)


def fixture_from(db_path, extra_current=()):
    with Server(db_path) as srv:
        _, cur = srv.json("/api/current")
        hist = {h: srv.json(f"/api/history?hours={h}")[1] for h in RANGES}
    return {"current": cur, "history": hist, "extra_current": list(extra_current)}


def segments(path):
    """Number of separate line runs in an SVG path (one per 'M')."""
    return path.count("M")


@unittest.skipUnless(NODE, "node not on PATH")
class ChartsWithContinuousPolls(unittest.TestCase):
    """Two hours of 60 s polls with no outage: every chart is one unbroken line."""

    @classmethod
    def setUpClass(cls):
        now = time.time()
        with TempDB() as db:
            def vary(p, i, t):
                p["devstatus"]["Sys_Batt_V"] = 52.0 + (i % 5) * 0.2
                for port in (8, 9):
                    port_obj(p, port)["Out_I"] = 10.0 + i % 3
            db.add_series(now - 120 * 60, now, 60, mutate=vary)
            cls.out = run_page(fixture_from(db.path))

    def test_no_page_errors(self):
        self.assertEqual(self.out["errors"], [])

    def test_each_range_button_fetches_its_history(self):
        for h in RANGES:
            self.assertIn(f"/api/history?hours={h}", self.out["requests"])

    def test_every_range_draws_lines(self):
        # Regression: on the 1 h range (12 s buckets, 60 s polls) every point
        # was treated as a gap, so paths were all "M" moves and charts looked
        # blank. Fixed in 13bfc05.
        for h in RANGES:
            charts = self.out["ranges"][h]["charts"]
            self.assertEqual(len(charts), 6)
            for c in charts:
                with self.subTest(range=h, chart=c["title"]):
                    self.assertFalse(c["empty"])
                    self.assertTrue(c["paths"])
                    for d in c["paths"]:
                        self.assertIn("L", d, "no line segments drawn")
                        self.assertEqual(segments(d), 1, "line broken without an outage")

    def test_one_hour_bucket_label(self):
        self.assertIn("12 s", self.out["ranges"]["1"]["bucket"])
        self.assertIn("5 min", self.out["ranges"]["24"]["bucket"])


    def _chart(self, h, prefix):
        return next(c for c in self.out["ranges"][h]["charts"] if c["title"].startswith(prefix))

    def test_battery_voltage_reference_lines(self):
        # Setpoints from the Mate3S CONFIG.XML snapshot (2026-12-15).
        want = ["Absorb 54.8 (CC)", "Absorb 54.4 (Radian)", "Float 54.0",
                "Re-bulk 50.8", "Low batt cut-out 49.6"]
        for h in RANGES:
            refs = self._chart(h, "Battery voltage")["refs"]
            with self.subTest(range=h):
                self.assertEqual([r["label"] for r in refs], want)
                ys = [r["y"] for r in refs]
                self.assertEqual(ys, sorted(ys), "higher volts must be drawn higher")
                for y in ys:  # inside the plot area (viewBox 190 high, margins 8/22)
                    self.assertTrue(8 - 0.01 <= y <= 168 + 0.01, y)
                self.assertEqual(refs[-1]["kind"], "crit")

    def test_soc_reference_lines(self):
        refs = self._chart("24", "State of charge")["refs"]
        self.assertEqual([(r["label"], r["kind"]) for r in refs],
                         [("Low SOC warning 20%", "warn"), ("Low SOC error 10%", "crit")])
        self.assertLess(refs[0]["y"], refs[1]["y"])

    def test_other_charts_have_no_reference_lines(self):
        for c in self.out["ranges"]["24"]["charts"]:
            if not c["title"].startswith(("Battery voltage", "State of charge")):
                self.assertEqual(c["refs"], [], c["title"])


@unittest.skipUnless(NODE, "node not on PATH")
class ChartsWithOutage(unittest.TestCase):
    """A 20 min poller outage must still break the line on 1 h and 6 h."""

    @classmethod
    def setUpClass(cls):
        now = time.time()
        with TempDB() as db:
            db.add_series(now - 120 * 60, now - 40 * 60, 60)
            db.add_series(now - 20 * 60, now, 60)
            cls.out = run_page(fixture_from(db.path))

    def test_line_breaks_at_outage(self):
        for h in ("1", "6"):
            for c in self.out["ranges"][h]["charts"]:
                with self.subTest(range=h, chart=c["title"]):
                    for d in c["paths"]:
                        self.assertEqual(segments(d), 2)
                        self.assertIn("L", d)


@unittest.skipUnless(NODE, "node not on PATH")
class StatusAndAlerts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        now = time.time()
        with TempDB() as db:
            def warn(p):
                port_obj(p, 1)["Warn"] = ["AC Freq Too Low"]
                port_obj(p, 9)["Error"] = ["none", "Over Temp"]
            db.add_poll(now - 10, mutate=warn)
            fx = fixture_from(db.path)
        base = fx["current"]
        t = base["last_poll"]
        ages = [100, 149, 151, 600]
        fx["extra_current"] = [dict(base, now=t + a) for a in ages] + [
            dict(base, last_poll=None, alerts=[], devices=[], cc=[])]
        cls.ages = ages
        cls.out = run_page(fx)

    def test_fresh_poll_not_stale(self):
        s = self.out["status"][0]
        self.assertFalse(s["stale"])
        self.assertNotIn("Stale", s["text"])

    def test_stale_threshold_is_150_s(self):
        # 60 s polls must not trip the banner; it moved from 60 s to 150 s in 13bfc05.
        got = {a: s["stale"] for a, s in zip(self.ages, self.out["status"][1:])}
        self.assertEqual(got, {100: False, 149: False, 151: True, 600: True})
        self.assertIn("Stale", self.out["status"][3]["text"])

    def test_no_data_is_stale(self):
        s = self.out["status"][-1]
        self.assertTrue(s["stale"])
        self.assertEqual(s["text"], "No data")
        self.assertEqual(s["alerts"], "")

    def test_alert_banner(self):
        a = self.out["status"][0]["alerts"]
        self.assertEqual(a.count('class="alert'), 2)
        self.assertIn("Port 1 GS: AC Freq Too Low", a)
        self.assertIn("Port 9 CC: Over Temp", a)
        self.assertNotIn("none", a.lower().replace("display:none", ""))

    def test_generator_labels(self):
        # Both Radian AC inputs are generators on this install; no "grid" wording.
        s = self.out["status"][0]
        self.assertIn("Generators", s["tiles"])
        self.assertIn(">Off<", s["tiles"])
        self.assertIn("Gen 1 in (AC1)", s["cards"])
        self.assertIn("Gen 2 in (AC2)", s["cards"])
        self.assertIn("input AC1 (Gen 1)", s["cards"])
        self.assertNotIn("grid", (s["tiles"] + s["cards"]).lower())

    def test_trimmed_mode_text_on_page(self):
        cards = self.out["status"][0]["cards"]
        self.assertIn("· Silent<", cards)
        self.assertNotIn("Silent <", cards)


@unittest.skipUnless(NODE, "node not on PATH")
class EmptyDatabasePage(unittest.TestCase):
    def test_every_range_shows_no_data(self):
        with TempDB() as db:
            out = run_page(fixture_from(db.path))
        self.assertEqual(out["errors"], [])
        for h in RANGES:
            for c in out["ranges"][h]["charts"]:
                self.assertTrue(c["empty"], (h, c["title"]))
        self.assertEqual(out["status"][0]["text"], "No data")


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(NODE, "node not on PATH")
class GeneratorRunning(unittest.TestCase):
    def test_gen2_on(self):
        with TempDB() as db:
            def gen2(p):
                port_obj(p, 1).update({"VAC2_in_L1": 121, "VAC2_in_L2": 120, "AC_Input": "Gen"})
            db.add_poll(time.time() - 10, mutate=gen2)
            out = run_page(fixture_from(db.path))
        s = out["status"][0]
        self.assertIn(">Gen 2 on<", s["tiles"])
        self.assertIn("AC2 121 V", s["tiles"])
        self.assertIn("input AC2 (Gen 2)", s["cards"])
