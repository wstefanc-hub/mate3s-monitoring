"""Tests for the poller's occasional CONFIG.XML and Dev_batt.cgi fetches.

A fake Mate3S runs on 127.0.0.1; nothing contacts the real one. The poller's
clock is replaced with a fake one so the 60 s / 5 min waits take no real time.

    python3 -m unittest discover -s tests -v
"""
import json
import logging
import signal
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from support import ROOT, SAMPLE, poller

CONFIG = (ROOT / "mate3s-poller" / "sample_config.xml").read_text()
BATT = json.loads((ROOT / "mate3s-poller" / "sample_batt.json").read_text())


class FakeMate3S:
    """Serves the three endpoints; `fail` maps a path to an HTTP status."""

    def __init__(self):
        self.paths, self.fail, self.inflight, self.max_inflight = [], {}, 0, 0
        self.lock = threading.Lock()
        self.config = CONFIG
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                with outer.lock:
                    outer.inflight += 1
                    outer.max_inflight = max(outer.max_inflight, outer.inflight)
                    outer.paths.append(self.path)
                try:
                    path = self.path.split("?")[0]
                    if path in outer.fail:
                        self.send_error(outer.fail[path])
                        return
                    body = {"/Dev_status.cgi": SAMPLE.read_text(),
                            "/CONFIG.XML": outer.config,
                            "/Dev_batt.cgi": json.dumps(BATT)}[path]
                    data = body.encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                finally:
                    with outer.lock:
                        outer.inflight -= 1

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.host = f"127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def names(self):
        return [p.split("?")[0].lstrip("/") for p in self.paths]


class FakeTime:
    """Stands in for the poller's `time` module. sleep() advances the clock;
    once it passes `until`, SIGTERM stops the poller as systemd would."""

    def __init__(self, until):
        self.now, self.until, self.sent = 1000.0, until, False

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += s
        if self.now - 1000.0 >= self.until and not self.sent:
            self.sent = True
            signal.raise_signal(signal.SIGTERM)


def run_poller(fake, seconds, *args):
    """Run poller.main() for `seconds` of fake time; return (status, db rows)."""
    tmp = tempfile.TemporaryDirectory()
    db = str(Path(tmp.name) / "m.db")
    old = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    argv = ["mate3s_poll.py", fake.host, "-d", db, *args]
    logging.disable(logging.CRITICAL)
    try:
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(poller, "time", FakeTime(seconds)), \
             mock.patch.object(poller.logging, "basicConfig"):
            status = poller.main()
    finally:
        logging.disable(logging.NOTSET)
        signal.signal(signal.SIGTERM, old[0])
        signal.signal(signal.SIGINT, old[1])
    c = sqlite3.connect(db)
    extras = c.execute("SELECT kind, body FROM extras ORDER BY id").fetchall()
    polls = c.execute("SELECT COUNT(*) FROM readings WHERE port = 0").fetchone()[0]
    c.close()
    tmp.cleanup()
    return status, extras, polls


class Schedule(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMate3S()

    def tearDown(self):
        self.fake.close()

    def test_first_hour_sequence(self):
        # 60 s polls for ~1 h: CONFIG.XML after the first poll, Dev_batt.cgi
        # after the second, Dev_batt.cgi again 30 min later; one at a time.
        status, extras, _ = run_poller(self.fake, 3700)
        self.assertEqual(status, 0)
        n = self.fake.names()
        self.assertEqual(n[:5], ["Dev_status.cgi", "CONFIG.XML", "Dev_status.cgi",
                                 "Dev_batt.cgi", "Dev_status.cgi"])
        self.assertEqual(n.count("CONFIG.XML"), 1)
        self.assertEqual(n.count("Dev_batt.cgi"), 3)      # ~0, 30 and 60 min
        for i, p in enumerate(n):
            if p != "Dev_status.cgi":                      # every extra follows a poll
                self.assertEqual(n[i - 1], "Dev_status.cgi")
        self.assertEqual(self.fake.max_inflight, 1)
        self.assertEqual([k for k, _ in extras], ["config", "batt", "batt", "batt"])
        self.assertEqual(extras[0][1], CONFIG)
        self.assertEqual(json.loads(extras[1][1]), BATT)

    def test_extra_rate_per_day(self):
        _, _, polls = run_poller(self.fake, 86400 + 30)
        n = self.fake.names()
        self.assertEqual(n.count("CONFIG.XML"), 2)        # at start and after 24 h
        self.assertEqual(n.count("Dev_batt.cgi"), 48)     # every 30 min
        self.assertGreater(polls, 1400)

    def test_unchanged_config_is_not_stored_again(self):
        _, extras, _ = run_poller(self.fake, 86400 + 30, "--batt-interval", "0")
        self.assertEqual(self.fake.names().count("CONFIG.XML"), 2)
        self.assertEqual([k for k, _ in extras], ["config"])

    def test_both_disabled(self):
        _, extras, _ = run_poller(self.fake, 600, "--config-interval", "0",
                                  "--batt-interval", "0")
        self.assertEqual(set(self.fake.names()), {"Dev_status.cgi"})
        self.assertEqual(extras, [])

    def test_once_makes_no_extra_request(self):
        with mock.patch("builtins.print"):
            status, extras, _ = run_poller(self.fake, 600, "--once")
        self.assertEqual(status, 0)
        self.assertEqual(self.fake.names(), ["Dev_status.cgi"])


class Failures(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMate3S()

    def tearDown(self):
        self.fake.close()

    def test_failing_extra_counts_and_stops_poller(self):
        self.fake.fail["/CONFIG.XML"] = 500
        status, extras, polls = run_poller(self.fake, 7200)
        self.assertEqual(status, 3)
        self.assertEqual(self.fake.names(), ["Dev_status.cgi", "CONFIG.XML"] * 3)
        self.assertEqual(polls, 3)        # the polls themselves were stored
        self.assertEqual(extras, [])

    def test_backoff_after_failed_extra(self):
        self.fake.fail["/CONFIG.XML"] = 500
        t = FakeTime(7200)
        times = []
        real = poller.fetch

        def spy(host, timeout):
            times.append(t.now)
            return real(host, timeout)
        tmp = tempfile.TemporaryDirectory()
        old = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
        logging.disable(logging.CRITICAL)
        try:
            with mock.patch.object(sys, "argv", ["p", self.fake.host, "-d",
                                                 str(Path(tmp.name) / "m.db")]), \
                 mock.patch.object(poller, "time", t), \
                 mock.patch.object(poller, "fetch", spy), \
                 mock.patch.object(poller.logging, "basicConfig"):
                poller.main()
        finally:
            logging.disable(logging.NOTSET)
            signal.signal(signal.SIGTERM, old[0])
            signal.signal(signal.SIGINT, old[1])
            tmp.cleanup()
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertTrue(all(g >= 300 for g in gaps), gaps)

    def poll_times(self, *args, seconds=7200):
        """Fake-clock times of each Dev_status.cgi request, and exit status."""
        t = FakeTime(seconds)
        times = []
        real = poller.fetch

        def spy(host, timeout):
            times.append(t.now)
            return real(host, timeout)
        tmp = tempfile.TemporaryDirectory()
        old = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
        logging.disable(logging.CRITICAL)
        try:
            with mock.patch.object(sys, "argv", ["p", self.fake.host, "-d",
                                                 str(Path(tmp.name) / "m.db"), *args]), \
                 mock.patch.object(poller, "time", t), \
                 mock.patch.object(poller, "fetch", spy), \
                 mock.patch.object(poller.logging, "basicConfig"):
                status = poller.main()
        finally:
            logging.disable(logging.NOTSET)
            signal.signal(signal.SIGTERM, old[0])
            signal.signal(signal.SIGINT, old[1])
            tmp.cleanup()
        return [round(b - a) for a, b in zip(times, times[1:])], status

    def test_first_backoff_then_backoff(self):
        # Gregg, 2026-12-16: retry after 30 s once, then every 5 min; 3 failures stop.
        self.fake.fail["/Dev_status.cgi"] = 500
        gaps, status = self.poll_times("-i", "30", "--first-backoff", "30",
                                       "--backoff", "300")
        self.assertEqual(gaps, [30, 300])
        self.assertEqual(status, 3)

    def test_first_backoff_resets_after_recovery(self):
        # fail, ok, fail: both failures are "first" ones and wait 30 s.
        self.fake.fail["/Dev_status.cgi"] = 500
        n = {"i": 0}
        orig_get = self.fake.srv.RequestHandlerClass.do_GET

        def do_get(handler):
            if handler.path.startswith("/Dev_status.cgi"):
                n["i"] += 1
                if n["i"] == 2:
                    self.fake.fail.pop("/Dev_status.cgi", None)
                elif n["i"] == 3:
                    self.fake.fail["/Dev_status.cgi"] = 500
            orig_get(handler)
        with mock.patch.object(self.fake.srv.RequestHandlerClass, "do_GET", do_get):
            gaps, _ = self.poll_times("-i", "30", "--first-backoff", "30", "--backoff", "300",
                                      "--config-interval", "0", "--batt-interval", "0",
                                      seconds=400)
        self.assertEqual(gaps[:3], [30, 30, 30])
        self.assertEqual(gaps[3], 300)

    def test_without_first_backoff_unchanged(self):
        self.fake.fail["/Dev_status.cgi"] = 500
        gaps, status = self.poll_times()
        self.assertEqual(gaps, [300, 300])
        self.assertEqual(status, 3)

    def test_recovers_when_extra_later_succeeds(self):
        self.fake.fail["/CONFIG.XML"] = 500
        calls = {"n": 0}
        real = poller.fetch_extra

        def flaky(host, kind, timeout):
            calls["n"] += 1
            if calls["n"] == 2:
                self.fake.fail.clear()
            return real(host, kind, timeout)
        with mock.patch.object(poller, "fetch_extra", flaky):
            status, extras, _ = run_poller(self.fake, 7200)
        self.assertEqual(status, 0)
        self.assertEqual(extras[0], ("config", CONFIG))

    def test_bad_bodies_are_failures(self):
        self.fake.config = "not xml <"
        with self.assertRaises(ValueError):
            poller.fetch_extra(self.fake.host, "config", 5)
        with mock.patch.object(poller.json, "loads", return_value=[]):
            with self.assertRaises(ValueError):
                poller.fetch_extra(self.fake.host, "batt", 5)


class Helpers(unittest.TestCase):
    def test_due_extra(self):
        iv = {"config": 86400, "batt": 1800}
        self.assertEqual(poller.due_extra({}, iv, 0), "config")
        self.assertEqual(poller.due_extra({"config": 0}, iv, 1), "batt")
        self.assertIsNone(poller.due_extra({"config": 0, "batt": 0}, iv, 1799))
        self.assertEqual(poller.due_extra({"config": 0, "batt": 0}, iv, 1800), "batt")
        self.assertEqual(poller.due_extra({"config": 0, "batt": 86000}, iv, 86400), "config")
        self.assertIsNone(poller.due_extra({}, {"config": 0, "batt": 0}, 5))

    def test_store_extra_dedupes_config_only(self):
        with tempfile.TemporaryDirectory() as d:
            db = poller.init_db(str(Path(d) / "m.db"))
            self.assertTrue(poller.store_extra(db, "config", "<a/>", "t1"))
            self.assertFalse(poller.store_extra(db, "config", "<a/>", "t2"))
            self.assertTrue(poller.store_extra(db, "config", "<b/>", "t3"))
            self.assertTrue(poller.store_extra(db, "batt", "{}", "t4"))
            self.assertTrue(poller.store_extra(db, "batt", "{}", "t5"))
            # Only the Mate3S's own timestamp or line endings changed: not stored.
            stamped = CONFIG.replace("12/15/26 14:36", "12/16/26 09:00")
            self.assertTrue(poller.store_extra(db, "config", CONFIG, "t6"))
            self.assertFalse(poller.store_extra(db, "config", stamped, "t7"))
            self.assertFalse(poller.store_extra(db, "config", CONFIG.replace("\n", "\r\n"), "t8"))
            self.assertTrue(poller.store_extra(db, "config", CONFIG.replace(
                "<Float_Voltage>540", "<Float_Voltage>536", 1), "t9"))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM extras").fetchone()[0], 6)
            db.close()


if __name__ == "__main__":
    unittest.main()
