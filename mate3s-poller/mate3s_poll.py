#!/usr/bin/env python3
"""Poll an Outback Mate3S and store readings in SQLite.

Fetches http://<host>/Dev_status.cgi?&Port=0 every N seconds and writes
one row per device (port) per poll, plus one SYS row on port 0 holding
system-level fields. Python 3 standard library only.

Less often, right after a successful poll, it also fetches CONFIG.XML (the
Mate3S settings; at start and every 24 h by default) and Dev_batt.cgi
(battery voltage min/max; every 30 min by default) into the `extras` table.
At most one of these follows any poll, so requests stay one at a time.

Field mapping checked against real Mate3S responses (2026-12-14/15). Every
row also stores the device's raw JSON (raw_json column), so no data is lost
if a field name below is ever wrong; columns can be back-filled from it.
"""

import argparse
import json
import logging
import re
import signal
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

# Column name -> JSON key(s) to try, in order. Missing keys store NULL.
# Radian (reported as Dev "GS"), charge controllers (Dev "CC"),
# and FLEXnet DC (Dev "FNDC") if present.
FIELDS = {
    # Common
    "batt_v": ["Batt_V"],
    # Inverter (GS / Radian), L1 and L2 legs
    "inv_i_l1": ["Inv_I_L1"], "inv_i_l2": ["Inv_I_L2"],
    "chg_i_l1": ["Chg_I_L1"], "chg_i_l2": ["Chg_I_L2"],
    "buy_i_l1": ["Buy_I_L1"], "buy_i_l2": ["Buy_I_L2"],
    "sell_i_l1": ["Sell_I_L1"], "sell_i_l2": ["Sell_I_L2"],
    "vac1_in_l1": ["VAC1_in_L1"], "vac1_in_l2": ["VAC1_in_L2"],
    "vac2_in_l1": ["VAC2_in_L1"], "vac2_in_l2": ["VAC2_in_L2"],
    "vac_out_l1": ["VAC_out_L1"], "vac_out_l2": ["VAC_out_L2"],
    "ac_input": ["AC_Input"],
    "ac_mode": ["AC_mode"],
    "inv_mode": ["INV_mode"],
    # Charge controller
    "out_i": ["Out_I"],
    "in_i": ["In_I"],
    "in_v": ["In_V"],
    "out_kwh": ["Out_kWh"],
    "out_ah": ["Out_AH"],
    "cc_mode": ["CC_mode"],
    # FLEXnet DC battery monitor (if installed)
    "soc": ["SOC"],
    # Status flags shared by several device types
    "aux": ["AUX"],
    "relay": ["RELAY"],
    "warn": ["Warn"],
    "error": ["Error"],
}

# System-level keys in devstatus (outside "ports"), stored on the SYS row.
SYS_FIELDS = {
    "sys_time": ["Sys_Time"],
    "sys_batt_v": ["Sys_Batt_V"],
    "gateway_type": ["Gateway_Type"],
}

TEXTY = {"ac_input", "ac_mode", "inv_mode", "cc_mode", "aux", "relay",
         "warn", "error", "gateway_type"}


def col_type(name):
    return "TEXT" if name in TEXTY else "REAL"


def init_db(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    cols = ",\n  ".join(
        f"{c} {col_type(c)}" for c in list(FIELDS) + list(SYS_FIELDS))
    db.execute(f"""
CREATE TABLE IF NOT EXISTS readings (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,          -- UTC ISO-8601 time of the poll
  port INTEGER NOT NULL,     -- 0 = SYS row
  dev TEXT NOT NULL,         -- GS, CC, FNDC, SYS ...
  type TEXT,
  {cols},
  raw_json TEXT NOT NULL
)""")
    # Occasional fetches other than Dev_status.cgi. kind = "config"
    # (CONFIG.XML text, stored only when it differs from the last one) or
    # "batt" (Dev_batt.cgi JSON, stored on every fetch).
    db.execute("""
CREATE TABLE IF NOT EXISTS extras (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,          -- UTC ISO-8601 time of the fetch
  kind TEXT NOT NULL,
  body TEXT NOT NULL,
  checked_ts TEXT            -- last fetch that returned this same body
)""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_extras_kind_ts "
               "ON extras(kind, ts)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings(ts)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_readings_port_ts "
               "ON readings(port, ts)")
    db.commit()
    return db


def pick(obj, keys):
    for k in keys:
        if k in obj:
            v = obj[k]
            if isinstance(v, (list, dict)):
                return json.dumps(v)
            if isinstance(v, str):
                return v.strip()  # Mate3S pads some values, e.g. "Silent "
            return v
    return None


def fetch(host, timeout):
    url = f"http://{host}/Dev_status.cgi?&Port=0"
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# The paths the Mate3S's own web page uses (app.js, firmware 001.004.005).
EXTRA_PATHS = {"config": "/CONFIG.XML", "batt": "/Dev_batt.cgi"}


def fetch_extra(host, kind, timeout):
    """Fetch CONFIG.XML or Dev_batt.cgi; return the text to store.

    Raises ValueError if the body is not what that endpoint should return,
    so a bad answer counts as a failure like a bad poll.
    """
    with urllib.request.urlopen(f"http://{host}{EXTRA_PATHS[kind]}",
                                timeout=timeout) as r:
        text = r.read().decode("utf-8", "replace")
    if kind == "batt":
        body = json.loads(text)
        if not isinstance(body, dict) or not body:
            raise ValueError("Dev_batt.cgi: unexpected response")
        return json.dumps(body)
    try:
        ET.fromstring(text)
    except ET.ParseError as e:
        raise ValueError(f"CONFIG.XML: not XML ({e})") from None
    return text


def config_key(text):
    """CONFIG.XML text for change detection: without <Time_Stamp> (which
    the Mate3S may rewrite on its own) and with line endings normalised.
    The Mate3S sends no ETag or usable Last-Modified, so the body is all
    there is to compare."""
    text = re.sub(r"<Time_Stamp>.*?</Time_Stamp>", "", text, flags=re.S)
    return text.replace("\r\n", "\n").strip()


def store_extra(db, kind, body, ts):
    """Insert a fetched extra. CONFIG.XML is stored only when it changed.

    Returns True if a row was written.
    """
    if kind == "config":
        last = db.execute("SELECT id, body FROM extras WHERE kind = 'config' "
                          "ORDER BY ts DESC, id DESC LIMIT 1").fetchone()
        if last and config_key(last[1]) == config_key(body):
            db.execute("UPDATE extras SET checked_ts = ? WHERE id = ?",
                       (ts, last[0]))
            db.commit()
            return False
    db.execute("INSERT INTO extras (ts, kind, body, checked_ts) "
               "VALUES (?, ?, ?, ?)", (ts, kind, body, ts))
    db.commit()
    return True


def due_extra(last, intervals, now):
    """Which extra fetch (if any) should follow this poll.

    `last` maps kind -> monotonic time of its last successful fetch (absent
    = never). CONFIG.XML goes first when both are due; the other waits for
    the next poll, so a poll is followed by at most one extra request.
    """
    for kind in ("config", "batt"):
        iv = intervals.get(kind) or 0
        if iv > 0 and (kind not in last or now - last[kind] >= iv):
            return kind
    return None


def rows_from(payload, ts):
    status = payload.get("devstatus", payload)
    rows = []
    sys_obj = {k: v for k, v in status.items() if k != "ports"}
    sys_row = {"ts": ts, "port": 0, "dev": "SYS", "type": None,
               "raw_json": json.dumps(sys_obj)}
    for col, keys in SYS_FIELDS.items():
        sys_row[col] = pick(sys_obj, keys)
    rows.append(sys_row)
    for p in status.get("ports", []) or []:
        row = {"ts": ts, "port": int(p.get("Port", -1)),
               "dev": str(p.get("Dev", "?")), "type": p.get("Type"),
               "raw_json": json.dumps(p)}
        for col, keys in FIELDS.items():
            row[col] = pick(p, keys)
        rows.append(row)
    return rows


def insert(db, rows):
    for r in rows:
        cols = ",".join(r)
        qs = ",".join("?" for _ in r)
        db.execute(f"INSERT INTO readings ({cols}) VALUES ({qs})",
                   list(r.values()))
    db.commit()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("host", help="Mate3S IP or hostname, e.g. 192.168.1.50")
    ap.add_argument("-i", "--interval", type=float, default=60.0,
                    help="seconds between polls (default 60)")
    ap.add_argument("-d", "--db", default="mate3s.db",
                    help="SQLite file (default mate3s.db)")
    ap.add_argument("-t", "--timeout", type=float, default=10.0,
                    help="HTTP timeout in seconds (default 10)")
    ap.add_argument("--backoff", type=float, default=300.0,
                    help="seconds to wait after a failed request (default 300)")
    ap.add_argument("--first-backoff", type=float, default=None,
                    help="seconds to wait after the first failure of a run; "
                         "later failures in a row wait --backoff (default: "
                         "same as --backoff)")
    ap.add_argument("--max-failures", type=int, default=3,
                    help="exit with status 3 after this many failed requests "
                         "in a row (default 3; 0 = never)")
    ap.add_argument("--config-interval", type=float, default=86400.0,
                    help="seconds between CONFIG.XML fetches, first one at "
                         "start (default 86400; 0 = never)")
    ap.add_argument("--batt-interval", type=float, default=1800.0,
                    help="seconds between Dev_batt.cgi fetches (default "
                         "1800; 0 = never)")
    ap.add_argument("--extra-gap", type=float, default=2.0,
                    help=argparse.SUPPRESS)  # pause between poll and extra
    ap.add_argument("--once", action="store_true",
                    help="poll once, print rows, and exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if a.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s")
    db = init_db(a.db)

    stop = False

    def handle(sig, frame):
        nonlocal stop
        stop = True
    signal.signal(signal.SIGINT, handle)
    signal.signal(signal.SIGTERM, handle)

    # One request at a time (single thread). The first failure in a row
    # waits --first-backoff (if set), later ones --backoff, before the next
    # try; --max-failures in a row stops the poller so a
    # struggling Mate3S isn't kept under load. Never retries immediately.
    # An extra fetch (CONFIG.XML, Dev_batt.cgi) follows a good poll after a
    # short pause and is held to the same rules: a failure counts toward
    # --max-failures and triggers --backoff. The failure count resets only
    # when a poll and its extra (if any) both succeed.
    failures = 0
    last_extra = {}
    intervals = {"config": a.config_interval, "batt": a.batt_interval}
    while not stop:
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        start = time.monotonic()
        what = "poll"
        try:
            rows = rows_from(fetch(a.host, a.timeout), ts)
            if len(rows) < 2:
                raise ValueError("response had no device ports")
            insert(db, rows)
            logging.info("poll ok in %.2f s, %d rows",
                         time.monotonic() - start, len(rows))
            if a.once:
                for r in rows:
                    print({k: v for k, v in r.items()
                           if v is not None and k != "raw_json"})
                break
            kind = due_extra(last_extra, intervals, start)
            if kind:
                what = EXTRA_PATHS[kind].lstrip("/")
                gap_end = time.monotonic() + a.extra_gap
                while not stop and time.monotonic() < gap_end:
                    time.sleep(min(gap_end - time.monotonic(), 0.5))
                if stop:
                    break
                t0 = time.monotonic()
                ets = datetime.now(timezone.utc).isoformat(timespec="seconds")
                body = fetch_extra(a.host, kind, a.timeout)
                stored = store_extra(db, kind, body, ets)
                last_extra[kind] = start  # cadence follows the poll schedule
                logging.info("%s ok in %.2f s, %d bytes%s", what,
                             time.monotonic() - t0, len(body),
                             "" if stored else " (unchanged, not stored)")
            if failures:
                logging.info("recovered after %d failed request(s)", failures)
            failures = 0
            wait = a.interval
        except (urllib.error.URLError, TimeoutError, OSError,
                json.JSONDecodeError, ValueError) as e:
            failures += 1
            logging.warning("%s failed after %.2f s (%d in a row): %s",
                            what, time.monotonic() - start, failures, e)
            if a.once:
                return 1
            if a.max_failures and failures >= a.max_failures:
                logging.error("%d failed requests in a row; stopping", failures)
                db.close()
                return 3
            backoff = a.backoff
            if failures == 1 and a.first_backoff is not None:
                backoff = a.first_backoff
            wait = max(backoff, a.interval)
        # Measured from the start of this poll, but always at least 5 s
        # after it ended, so a slow response can't cause back-to-back calls.
        next_t = max(start + wait, time.monotonic() + 5)
        while not stop and time.monotonic() < next_t:
            time.sleep(min(next_t - time.monotonic(), 0.5))
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
