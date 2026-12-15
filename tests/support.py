"""Shared helpers for the dashboard tests. Standard library only.

Builds throwaway SQLite files with the poller's own schema and insert code,
using the real Mate3S response in mate3s-poller/sample_response.json, and runs
the dashboard's HTTP handler on a free localhost port. Nothing here talks to
the Mate3S.
"""
import copy
import importlib.util
import json
import os
import sqlite3
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
POLLER = ROOT / "mate3s-poller" / "mate3s_poll.py"
DASHBOARD = ROOT / "dashboard" / "mate3s_dashboard.py"
SAMPLE = ROOT / "mate3s-poller" / "sample_response.json"
INDEX_HTML = ROOT / "dashboard" / "index.html"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


poller = _load("mate3s_poll", POLLER)
dashboard = _load("mate3s_dashboard", DASHBOARD)


def sample_payload():
    """A fresh copy of the captured Mate3S response."""
    return json.loads(SAMPLE.read_text())


def port_obj(payload, port):
    return next(p for p in payload["devstatus"]["ports"] if p["Port"] == port)


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")


class TempDB:
    """A poller-format database in a temp dir. Use as a context manager."""

    def __init__(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "mate3s.db")
        db = poller.init_db(self.path)
        db.close()

    def add_poll(self, epoch, payload=None, mutate=None):
        """Insert one poll at `epoch` the way the poller would."""
        p = copy.deepcopy(payload or sample_payload())
        if mutate:
            mutate(p)
        db = sqlite3.connect(self.path)
        poller.insert(db, poller.rows_from(p, iso(epoch)))
        db.close()

    def add_series(self, start, end, interval=60, mutate=None):
        """Polls every `interval` s from start to end inclusive.

        `mutate(payload, i, epoch)` may change each poll before insert.
        """
        db = sqlite3.connect(self.path)
        t, i = start, 0
        while t <= end:
            p = sample_payload()
            if mutate:
                mutate(p, i, t)
            poller.insert(db, poller.rows_from(p, iso(t)))
            t += interval
            i += 1
        db.close()

    def store(self):
        return dashboard.Store(self.path)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.dir.cleanup()


class Server:
    """Runs the dashboard handler for one DB on 127.0.0.1:<free port>."""

    def __init__(self, db_path):
        handler = type("H", (dashboard.Handler,), {"store": dashboard.Store(db_path)})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()

    def get(self, path):
        """Returns (status, content_type, body bytes)."""
        try:
            with urllib.request.urlopen(self.base + path, timeout=10) as r:
                return r.status, r.headers.get("Content-Type"), r.read()
        except urllib.error.HTTPError as e:
            with e:  # close the error response, or it leaks a ResourceWarning
                return e.code, e.headers.get("Content-Type"), e.read()

    def json(self, path):
        status, ctype, body = self.get(path)
        return status, json.loads(body)
