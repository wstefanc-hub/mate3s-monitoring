#!/usr/bin/env python3
"""Internal Mate3S dashboard: reads the poller's SQLite file and serves one page.

Standard library only. LAN use only: there is no authentication.

    python3 mate3s_dashboard.py --db mate3s.db --host 0.0.0.0 --port 8080

Field names were checked against real Mate3S responses on 2026-12-15. Every
lookup goes through FIELD_CANDIDATES, so a renamed field is a one-line fix.
"""

import argparse
import contextlib
import json
import sqlite3
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Field names. GUESS = not yet checked against a real Mate3S response.
# Each entry lists candidate keys, tried in order, case-insensitively, against
# the row's typed columns and (if present) its raw JSON column.
# ---------------------------------------------------------------------------
FIELD_CANDIDATES = {
    # system row (port 0, written by the poller)          GUESS
    "sys_batt_v":  ["Sys_Batt_V", "sys_batt_v", "batt_v"],
    "sys_time":    ["Sys_Time", "sys_time"],       # Mate3S clock, local time as epoch
    "gateway":     ["Gateway_Type", "gateway_type"],
    # Radian (Dev "GS")                                    GUESS
    "batt_v":      ["Batt_V", "batt_v"],
    "inv_i_l1":    ["Inv_I_L1", "inv_i_l1"],
    "inv_i_l2":    ["Inv_I_L2", "inv_i_l2"],
    "chg_i_l1":    ["Chg_I_L1", "chg_i_l1"],
    "chg_i_l2":    ["Chg_I_L2", "chg_i_l2"],
    "buy_i_l1":    ["Buy_I_L1", "buy_i_l1"],
    "buy_i_l2":    ["Buy_I_L2", "buy_i_l2"],
    "sell_i_l1":   ["Sell_I_L1", "sell_i_l1"],
    "sell_i_l2":   ["Sell_I_L2", "sell_i_l2"],
    "vac1_in_l1":  ["VAC1_in_L1", "vac1_in_l1"],   # AC1: generator 1
    "vac1_in_l2":  ["VAC1_in_L2", "vac1_in_l2"],
    "vac2_in_l1":  ["VAC2_in_L1", "vac2_in_l1"],   # AC2: generator 2
    "vac2_in_l2":  ["VAC2_in_L2", "vac2_in_l2"],
    "vac_out_l1":  ["VAC_out_L1", "vac_out_l1"],
    "vac_out_l2":  ["VAC_out_L2", "vac_out_l2"],
    "ac_input":    ["AC_Input", "ac_input"],
    "ac_mode":     ["AC_mode", "ac_mode"],
    "inv_mode":    ["INV_mode", "inv_mode"],
    "aux":         ["AUX", "aux"],
    "relay":       ["RELAY", "relay"],
    "aux_mode":    ["Aux_mode", "aux_mode"],
    # charge controllers (Dev "CC")                        GUESS
    "cc_out_i":    ["Out_I", "out_i"],
    "cc_in_i":     ["In_I", "in_i"],
    "cc_in_v":     ["In_V", "in_v"],
    "cc_out_kwh":  ["Out_kWh", "out_kwh"],
    "cc_out_ah":   ["Out_AH", "out_ah"],
    "cc_mode":     ["CC_mode", "cc_mode"],
    # FLEXnet DC (Dev "FNDC"), the only source of SOC     GUESS
    "soc":         ["SOC", "soc"],
    "min_soc":     ["Min_SOC", "min_soc"],
    "days_since_full": ["Days_since_full", "days_since_full"],
    "chg_parms_met": ["CHG_parms_met", "chg_parms_met"],
    "net_cfc_ah":  ["Net_CFC_AH", "net_cfc_ah"],
    "net_cfc_kwh": ["Net_CFC_kWh", "net_cfc_kwh"],
    "in_ah_today": ["In_AH_today", "in_ah_today"],
    "out_ah_today": ["Out_AH_today", "out_ah_today"],
    "in_kwh_today": ["In_kWh_today", "in_kwh_today"],
    "out_kwh_today": ["Out_kWh_today", "out_kwh_today"],
    "batt_temp":   ["Batt_temp", "batt_temp"],
    "enabled":     ["Enabled", "enabled"],
    # common
    "warn":        ["Warn", "warn"],
    "error":       ["Error", "error"],
}

DEV_COLUMNS = ["dev", "device", "dev_type", "Dev", "type"]
PORT_COLUMNS = ["port", "Port", "port_num"]
TS_COLUMNS = ["ts", "timestamp", "time", "polled_at", "created_at"]
RAW_COLUMNS = ["raw_json", "raw", "json", "data"]


def _ci_get(d, names):
    if not d:
        return None
    lower = {k.lower(): v for k, v in d.items()}
    for n in names:
        v = lower.get(n.lower())
        if v is not None:
            return v
    return None


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _to_epoch(v):
    """Accept epoch seconds/ms or an ISO string. Naive ISO is taken as UTC (GUESS)."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return v / 1000.0 if v > 1e11 else float(v)
    s = str(v).strip()
    try:
        f = float(s)
        return f / 1000.0 if f > 1e11 else f
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


class Store:
    """Finds the poller's table and normalises rows to dicts of fields."""

    def __init__(self, path, table=None):
        self.path = path
        self.table = table
        self.cols = None

    @contextlib.contextmanager
    def _conn(self):
        # sqlite3's own "with conn:" only commits; it does not close. Close
        # here so each request releases its connection immediately.
        c = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=5)
        try:
            c.row_factory = sqlite3.Row
            yield c
        finally:
            c.close()

    def _detect(self, conn):
        if self.cols is not None:
            return
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        candidates = [self.table] if self.table else tables
        for t in candidates:
            cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')]
            low = {c.lower(): c for c in cols}
            ts = next((low[c] for c in map(str.lower, TS_COLUMNS) if c in low), None)
            port = next((low[c] for c in map(str.lower, PORT_COLUMNS) if c in low), None)
            if ts and port:
                self.table = t
                self.cols = {
                    "all": cols, "ts": ts, "port": port,
                    "dev": next((low[c] for c in map(str.lower, DEV_COLUMNS) if c in low), None),
                    "raw": next((low[c] for c in map(str.lower, RAW_COLUMNS) if c in low), None),
                }
                return
        raise RuntimeError(
            f"No table with a timestamp and port column found in {self.path}. "
            f"Tables: {tables}. Pass --table, or edit TS_COLUMNS/PORT_COLUMNS.")

    def _row(self, r):
        d = dict(r)
        raw = self.cols["raw"]
        if raw and d.get(raw):
            try:
                parsed = json.loads(d[raw])
                if isinstance(parsed, dict):
                    # Raw JSON wins over typed columns: it is what the Mate3S sent.
                    d = {**{k: v for k, v in d.items() if k != raw}, **parsed}
            except (TypeError, ValueError):
                pass
        # The Mate3S pads some strings (e.g. "Silent "); strip them for display.
        d = {k: v.strip() if isinstance(v, str) else v for k, v in d.items()}
        d["_ts"] = _to_epoch(d.get(self.cols["ts"]))
        d["_port"] = int(_num(d.get(self.cols["port"])) or 0)
        dev = d.get(self.cols["dev"]) if self.cols["dev"] else None
        if dev is None:
            dev = _ci_get(d, ["Dev"])
        if dev is None and d["_port"] == 0:
            dev = "SYS"
        d["_dev"] = str(dev or "?").upper()
        return d

    def latest(self, conn=None):
        if conn is None:
            with self._conn() as conn:
                return self.latest(conn)
        self._detect(conn)
        c = self.cols
        rows = conn.execute(
            f'SELECT t.* FROM "{self.table}" t JOIN ('
            f'  SELECT "{c["port"]}" AS p, MAX("{c["ts"]}") AS m FROM "{self.table}" '
            f'  GROUP BY "{c["port"]}") x '
            f'ON t."{c["port"]}" = x.p AND t."{c["ts"]}" = x.m').fetchall()
        return [self._row(r) for r in rows]


# ---------------------------------------------------------------------------
# Derived values
# ---------------------------------------------------------------------------
def f(d, key):
    return _ci_get(d, FIELD_CANDIDATES[key])


def fn(d, key):
    return _num(f(d, key))


def _sum(*vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


def mate3s_power(gs):
    """Radian power in kW, computed the way the Mate3S page's Status tab does.

    Inverter output uses the output volts. Charger, AC input (buy) and sell
    use the input volts of the active input: AC1 when AC_Input is "Grid",
    otherwise AC2. Current x volts per leg, summed: apparent power, an estimate.
    """
    ac1 = (f(gs, "ac_input") or "") == "Grid"
    vin = [fn(gs, "vac1_in_l1"), fn(gs, "vac1_in_l2")] if ac1 else \
          [fn(gs, "vac2_in_l1"), fn(gs, "vac2_in_l2")]
    vout = [fn(gs, "vac_out_l1"), fn(gs, "vac_out_l2")]

    def kw(key, volts):
        total = None
        for leg, v in zip(("l1", "l2"), volts):
            i = fn(gs, f"{key}_{leg}")
            if i is not None and v is not None:
                total = (total or 0) + i * v
        return None if total is None else total / 1000

    return {"inv_kw": kw("inv_i", vout), "chg_kw": kw("chg_i", vin),
            "buy_kw": kw("buy_i", vin), "sell_kw": kw("sell_i", vin)}


def battery_monitor(fndc):
    """FLEXnet DC values shown on the Mate3S page (Status and Meters tabs)."""
    shunts = []
    for ch in "ABC":
        shunts.append({"ch": ch,
                       "i": _num(_ci_get(fndc, [f"Shunt_{ch}_I"])),
                       "ah": _num(_ci_get(fndc, [f"Shunt_{ch}_AH"])),
                       "kwh": _num(_ci_get(fndc, [f"Shunt_{ch}_kWh"]))})
    temp = f(fndc, "batt_temp")
    # "###" (or any non-number) means no temperature sensor is fitted.
    temp = _num(temp)
    met = f(fndc, "chg_parms_met")
    enabled = f(fndc, "enabled")
    return {
        "min_soc": fn(fndc, "min_soc"),
        "days_since_full": fn(fndc, "days_since_full"),
        "chg_parms_met": met if isinstance(met, bool) else None,
        "net_cfc_ah": fn(fndc, "net_cfc_ah"),
        "net_cfc_kwh": fn(fndc, "net_cfc_kwh"),
        "in_ah_today": fn(fndc, "in_ah_today"),
        "out_ah_today": fn(fndc, "out_ah_today"),
        "in_kwh_today": fn(fndc, "in_kwh_today"),
        "out_kwh_today": fn(fndc, "out_kwh_today"),
        "batt_temp": temp,
        "fndc_batt_v": fn(fndc, "batt_v"),
        "fndc_aux_mode": f(fndc, "aux_mode"),
        "fndc_aux": f(fndc, "aux"),
        "shunts_enabled": enabled if isinstance(enabled, list) else None,
        "shunts": shunts,
        "shunt_net_i": _sum(*[x["i"] for x in shunts]),
        "shunt_net_ah": _sum(*[x["ah"] for x in shunts]),
        "shunt_net_kwh": _sum(*[x["kwh"] for x in shunts]),
    }


def summarize(rows):
    """One flat dict of headline numbers from one poll's worth of rows."""
    by_dev = {}
    for d in rows:
        by_dev.setdefault(d["_dev"], []).append(d)
    for v in by_dev.values():
        v.sort(key=lambda d: d["_port"])

    sysr = (by_dev.get("SYS") or [None])[0]
    gs = (by_dev.get("GS") or by_dev.get("RADIAN") or [None])[0]
    ccs = by_dev.get("CC") or []
    fndc = (by_dev.get("FNDC") or [None])[0]

    batt_v = fn(sysr, "sys_batt_v") if sysr else None
    if batt_v is None and gs:
        batt_v = fn(gs, "batt_v")
    if batt_v is None and ccs:
        batt_v = fn(ccs[0], "batt_v")

    s = {
        "batt_v": batt_v,
        "mate3s_time": fn(sysr, "sys_time") if sysr else None,
        "gateway": f(sysr, "gateway") if sysr else None,
        "soc": fn(fndc, "soc") if fndc else None,
        "soc_source": "FNDC" if fndc else None,
        "cc": [],
    }
    for cc in ccs:
        out_i = fn(cc, "cc_out_i")
        s["cc"].append({
            "port": cc["_port"],
            "pv_v": fn(cc, "cc_in_v"),
            "pv_i": fn(cc, "cc_in_i"),
            "out_i": out_i,
            # Output power is batt V x output current: an estimate.
            "out_w": (out_i * batt_v) if (out_i is not None and batt_v) else None,
            "kwh_today": fn(cc, "cc_out_kwh"),
            "ah_today": fn(cc, "cc_out_ah"),
            "batt_v": fn(cc, "batt_v"),
            "mode": f(cc, "cc_mode"),
            "aux_mode": f(cc, "aux_mode"),
            "aux": f(cc, "aux"),
            "ts": cc["_ts"],
        })
    s["pv_w"] = _sum(*[c["out_w"] for c in s["cc"]])
    s["cc_out_i"] = _sum(*[c["out_i"] for c in s["cc"]])

    if gs:
        inv = _sum(fn(gs, "inv_i_l1"), fn(gs, "inv_i_l2"))
        chg = _sum(fn(gs, "chg_i_l1"), fn(gs, "chg_i_l2"))
        buy = _sum(fn(gs, "buy_i_l1"), fn(gs, "buy_i_l2"))
        sell = _sum(fn(gs, "sell_i_l1"), fn(gs, "sell_i_l2"))
        vout = [fn(gs, "vac_out_l1"), fn(gs, "vac_out_l2")]
        # Load per leg ~ (inverter + buy - charger) current x output volts. Estimate.
        load_w = None
        for leg, v in (("l1", vout[0]), ("l2", vout[1])):
            if v is None:
                continue
            i = _sum(fn(gs, f"inv_i_{leg}"), fn(gs, f"buy_i_{leg}"))
            c = fn(gs, f"chg_i_{leg}") or 0
            if i is not None:
                load_w = (load_w or 0) + v * max(i - c, 0)
        s.update({
            "inv_i": inv, "chg_i": chg, "buy_i": buy, "sell_i": sell,
            "vac_out_l1": vout[0], "vac_out_l2": vout[1],
            # Both Radian AC inputs are generators on this install.
            "ac1_v_l1": fn(gs, "vac1_in_l1"), "ac1_v_l2": fn(gs, "vac1_in_l2"),
            "ac2_v_l1": fn(gs, "vac2_in_l1"), "ac2_v_l2": fn(gs, "vac2_in_l2"),
            "load_w": load_w,
            "ac_input": f(gs, "ac_input"), "ac_mode": f(gs, "ac_mode"),
            "inv_mode": f(gs, "inv_mode"),
            "inv_ts": gs["_ts"],
            "inv_batt_v": fn(gs, "batt_v"),
            "inv_aux": f(gs, "aux"), "inv_relay": f(gs, "relay"),
            # Per-leg currents, as the Mate3S page's Meters tab lists them.
            "legs": {k: [fn(gs, f"{k}_l1"), fn(gs, f"{k}_l2")]
                     for k in ("inv_i", "chg_i", "buy_i", "sell_i")},
        })
        s.update(mate3s_power(gs))
    if fndc:
        s.update(battery_monitor(fndc))
    warnings = []
    for d in rows:
        for key in ("warn", "error"):
            v = f(d, key)
            if isinstance(v, str):
                try:
                    v = json.loads(v)
                except ValueError:
                    pass
            if isinstance(v, list):
                # Real Mate3S sends ["none"] when there is nothing to report.
                v = [x for x in v if str(x).strip().lower() not in ("", "none")]
            if v and v not in ([], "", "0", 0, "none", "None"):
                warnings.append({"port": d["_port"], "dev": d["_dev"], "kind": key,
                                 "value": v})
    s["alerts"] = warnings
    return s


HISTORY_KEYS = ["batt_v", "soc", "pv_w", "cc_out_i", "inv_i", "chg_i", "buy_i",
                "load_w", "ac1_v_l1", "ac1_v_l2", "ac2_v_l1", "ac2_v_l2"]


NUMERIC_FIELDS = ["sys_batt_v", "batt_v", "inv_i_l1", "inv_i_l2", "chg_i_l1", "chg_i_l2",
                  "buy_i_l1", "buy_i_l2", "sell_i_l1", "sell_i_l2", "vac1_in_l1",
                  "vac1_in_l2", "vac2_in_l1", "vac2_in_l2", "vac_out_l1", "vac_out_l2",
                  "cc_out_i", "cc_in_i", "cc_in_v", "cc_out_kwh", "soc"]


def history(store, hours, points=300):
    """Average each field per port per time bucket in SQL, then derive totals.

    Derived values (sums, V x I) are computed from bucket averages, which is
    exact for sums and a close estimate for products.
    """
    now = time.time()
    cutoff = now - hours * 3600
    bucket = max(hours * 3600 / points, 10)
    with store._conn() as conn:
        store._detect(conn)
        c = store.cols
        low = {x.lower(): x for x in c["all"]}
        sample = conn.execute(
            f'SELECT "{c["ts"]}" FROM "{store.table}" ORDER BY rowid DESC LIMIT 1').fetchone()
        if sample is None:
            return {"hours": hours, "bucket_s": bucket, "series": {k: [] for k in HISTORY_KEYS}, "cc_w": {}}
        if isinstance(sample[0], (int, float)):
            scale = 1000 if sample[0] > 1e11 else 1
            epoch = f'("{c["ts"]}" / {scale}.0)'
            cut = cutoff * scale
        else:
            epoch = f'CAST(strftime(\'%s\', "{c["ts"]}") AS REAL)'
            cut = datetime.fromtimestamp(cutoff, timezone.utc).isoformat(timespec="seconds")
        exprs = []
        for key in NUMERIC_FIELDS:
            parts = []
            if c["raw"]:
                parts += [f"json_extract(\"{c['raw']}\", '$.{n}')" for n in FIELD_CANDIDATES[key]]
            parts += [f'"{low[n.lower()]}"' for n in FIELD_CANDIDATES[key] if n.lower() in low]
            exprs.append(f"AVG(COALESCE({', '.join(parts)}))" if parts else "NULL")
        dev = f'"{c["dev"]}"' if c["dev"] else "NULL"
        sql = (f'SELECT CAST(({epoch} - ?) / ? AS INTEGER) AS b, "{c["port"]}" AS port, '
               f'MAX({dev}) AS dev, {", ".join(exprs)} FROM "{store.table}" '
               f'WHERE "{c["ts"]}" >= ? GROUP BY b, port ORDER BY b')
        rows = conn.execute(sql, (cutoff, bucket, cut)).fetchall()

    buckets = {}
    for r in rows:
        d = {FIELD_CANDIDATES[k][0]: r[3 + i] for i, k in enumerate(NUMERIC_FIELDS)}
        port = int(r[1] or 0)
        d.update({"_port": port, "_ts": None,
                  "_dev": str(r[2] or ("SYS" if port == 0 else "?")).upper()})
        buckets.setdefault(r[0], []).append(d)

    series = {k: [] for k in HISTORY_KEYS}
    cc_series = {}
    for bi in sorted(buckets):
        t = round(cutoff + (bi + 0.5) * bucket)
        s = summarize(buckets[bi])
        for k in HISTORY_KEYS:
            if s.get(k) is not None:
                series[k].append([t, round(s[k], 2)])
        for cc in s["cc"]:
            if cc["out_w"] is not None:
                cc_series.setdefault(str(cc["port"]), []).append([t, round(cc["out_w"], 1)])
    return {"hours": hours, "bucket_s": bucket, "series": series, "cc_w": cc_series}


def battery_today(store, now=None, conn=None):
    """Battery voltage min/max since local midnight, from the SYS rows.

    Same idea as the Mate3S page's "Today Max/Min" (Dev_batt.cgi), but from
    our own once-a-minute log, so short spikes between polls are missed, and
    the day starts at this machine's midnight rather than the Mate3S clock's.
    """
    now = time.time() if now is None else now
    lt = time.localtime(now)
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    if conn is None:
        with store._conn() as conn:
            return battery_today(store, now, conn)
    store._detect(conn)
    c = store.cols
    low = {x.lower(): x for x in c["all"]}
    parts = []
    if c["raw"]:
        parts += [f"json_extract(\"{c['raw']}\", '$.{n}')"
                  for n in FIELD_CANDIDATES["sys_batt_v"]]
    parts += [f'"{low[n.lower()]}"' for n in FIELD_CANDIDATES["sys_batt_v"]
              if n.lower() in low]
    if not parts:
        return None
    v = f"COALESCE({', '.join(parts)})"
    sample = conn.execute(
        f'SELECT "{c["ts"]}" FROM "{store.table}" ORDER BY rowid DESC LIMIT 1').fetchone()
    if sample is None:
        return None
    if isinstance(sample[0], (int, float)):
        cut = midnight * (1000 if sample[0] > 1e11 else 1)
    else:
        cut = datetime.fromtimestamp(midnight, timezone.utc).isoformat(timespec="seconds")
    base = (f'SELECT {v} AS v, "{c["ts"]}" AS t FROM "{store.table}" '
            f'WHERE "{c["port"]}" = 0 AND "{c["ts"]}" >= ? AND {v} IS NOT NULL ')
    lo = conn.execute(base + "ORDER BY v ASC, t ASC LIMIT 1", (cut,)).fetchone()
    hi = conn.execute(base + "ORDER BY v DESC, t ASC LIMIT 1", (cut,)).fetchone()
    if lo is None:
        return None
    return {"since": midnight,
            "min_v": _num(lo["v"]), "min_ts": _to_epoch(lo["t"]),
            "max_v": _num(hi["v"]), "max_ts": _to_epoch(hi["t"])}


# ---------------------------------------------------------------------------
# Occasional fetches stored by the poller in the `extras` table
# ---------------------------------------------------------------------------
def latest_extras(store, conn):
    """Newest CONFIG.XML and Dev_batt.cgi rows, or {} if the table is absent
    (a database written by an older poller)."""
    out = {}
    for kind in ("config", "batt"):
        try:
            r = conn.execute(
                "SELECT ts, body, checked_ts FROM extras WHERE kind = ? "
                "ORDER BY ts DESC, id DESC LIMIT 1", (kind,)).fetchone()
        except sqlite3.OperationalError:
            return {}
        if r:
            out[kind] = {"ts": _to_epoch(r["ts"]), "body": r["body"],
                         "checked": _to_epoch(r["checked_ts"] or r["ts"])}
    return out


def _tenths(v):
    """CONFIG.XML stores volts, kW and amps in tenths (544 = 54.4 V)."""
    n = _num(v)
    return None if n is None else round(n / 10, 1)


def _txt(root, path, attr=None):
    el = root.find(path)
    if el is None:
        return None
    v = el.get(attr) if attr else el.text
    return v.strip() if isinstance(v, str) else v


def flatten_config(root):
    """Every setting as [path, value]: leaf text and each attribute, in file
    order. This is what the Mate3S page's Setup tab lists."""
    rows = []

    def walk(el, path):
        label = el.tag
        if el.tag in ("Port",) and el.get("Num"):
            label = f"Port {el.get('Num')}"
        elif el.tag in ("Device", "Model") and el.get("Type"):
            label = f"{el.tag} {el.get('Type')}"
        p = f"{path}/{label}" if path else label
        for k, v in el.attrib.items():
            if not (el.tag == "Port" and k == "Num") and \
               not (el.tag in ("Device", "Model") and k == "Type"):
                rows.append([f"{p} @{k}", v])
        kids = list(el)
        if not kids:
            t = (el.text or "").strip()
            if not el.attrib or t:
                rows.append([p, t])
        for c in kids:
            walk(c, p)
    for c in root:
        walk(c, "")
    return rows


def parse_config(text):
    """The CONFIG.XML values the Mate3S page shows outside its Setup tab."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    nr = "New_Remote"
    ags = f"{nr}/Advance_Generator_Start"
    cfg = {
        "sys_name": _txt(root, "Sys_Name"),
        "sys_title": _txt(root, "Sys_Title"),
        "time_stamp": _txt(root, "Time_Stamp"),
        "system_type": _txt(root, "System", "Type"),
        "nominal_v": _num(_txt(root, "Nominal_Voltage")),
        "pv_size_w": _num(_txt(root, "PV_Size_Watts")),
        "battery_ah": _num(_txt(root, "Battery_AH_Capacity")),
        "generator_kw": _tenths(_txt(root, "Generator_KW")),
        "max_inverter_kw": _tenths(_txt(root, "Max_Inverter_Output_KW")),
        "max_charger_kw": _tenths(_txt(root, "Max_Charger_Output_KW")),
        "low_soc_warn": _num(_txt(root, f"{nr}/Low_SOC_Warning_Percentage")),
        "low_soc_error": _num(_txt(root, f"{nr}/Low_SOC_Error_Percentage")),
        "mate3s_firmware": _txt(root, f"{nr}/Firmware"),
        "optics": _txt(root, f"{nr}/Network_Options/OPTICSre"),
        "optics_reboot": _txt(root, f"{nr}/Network_Options/OPTICS_Auto_Reboot_Interval"),
        "sunspec": _txt(root, f"{nr}/Network_Options/SunSpec"),
        "remote_modes": [[label, _txt(root, path, "Mode")] for label, path in (
            ("AGS (advanced generator start)", ags),
            ("AGS quiet time", f"{ags}/Quiet_Time"),
            ("AGS must run", f"{ags}/Must_Run"),
            ("AGS load start", f"{ags}/Load_Start"),
            ("AGS SOC start", f"{ags}/SOC_Start"),
            ("AGS generator exercise", f"{ags}/Generator_Exercise"),
            ("Grid use", f"{nr}/Grid_Use"),
            ("Grid use P2", f"{nr}/Grid_Use_P2"),
            ("Grid use P3", f"{nr}/Grid_Use_P3"),
            ("High battery transfer", f"{nr}/High_Battery_Transfer"),
            ("Load grid transfer", f"{nr}/Load_Grid_Transfer"),
        ) if root.find(path) is not None],
        "ports": [],
        "all": flatten_config(root),
    }
    for port in root.findall("Port"):
        dev = port.find("Device")
        if dev is None:
            continue
        typ = dev.get("Type")
        d = {"port": int(_num(port.get("Num")) or 0), "dev": typ}
        model = dev.find("Model")
        base = model if model is not None else dev
        d["firmware"] = _txt(base, "Firmware")
        if typ == "GS":
            d.update({
                "inverter_mode": _txt(dev, "Inverter", "Mode"),
                "charger_mode": _txt(dev, "Charger", "Mode"),
                "aux_mode": _txt(dev, "AUX_Output", "Mode"),
                "aux_operation": _txt(dev, "AUX_Output/Operation_Mode"),
                "relay_mode": _txt(dev, "Relay", "Mode"),
                "relay_operation": _txt(dev, "Relay/Operation_Mode"),
                "ac_priority": _txt(dev, "AC_Input_Priority"),
                "absorb_v": _tenths(_txt(dev, "Charger/Absorb/Voltage")),
                "float_v": _tenths(_txt(dev, "Charger/Float/Voltage")),
                "rebulk_v": _tenths(_txt(dev, "Charger/Re_Bulk/Voltage")),
                "lbco_v": _tenths(_txt(dev, "Inverter/Low_battery/Cut_Out_Voltage")),
                "lbci_v": _tenths(_txt(dev, "Inverter/Low_battery/Cut_In_Voltage")),
                "inputs": [{"name": n,
                            "type": _txt(dev, f"{n}_input/Input_type"),
                            "size_a": _tenths(_txt(dev, f"{n}_input/Input_size")),
                            "transfer_delay": _num(_txt(dev, f"{n}_input/Transfer_Delay"))}
                           for n in ("AC1", "AC2") if dev.find(f"{n}_input") is not None],
            })
        elif typ == "CC":
            d.update({
                "model": model.get("Type") if model is not None else None,
                "mppt_mode": _txt(base, "MPPT", "Mode"),
                "sweep_mode": _txt(base, "MPPT/Sweep_Mode"),
                "max_sweep": _num(_txt(base, "MPPT/Max_Sweep")),
                "aux_mode": _txt(base, "AUX_Output", "Mode"),
                "aux_operation": _txt(base, "AUX_Output/Operation_Mode"),
                "absorb_v": _tenths(_txt(base, "Charger/Absorb/Voltage")),
                "float_v": _tenths(_txt(base, "Charger/Float_Voltage")),
                "rebulk_v": _tenths(_txt(base, "Charger/Rebulk_Voltage")),
            })
        elif typ == "FNDC":
            d.update({
                "battery_ah": _num(_txt(dev, "Battery_AH_Capacity")),
                "charge_factor": _num(_txt(dev, "Charge_Factor")),
                "full_volts": _tenths(_txt(dev, "Parms_Met/Full_Volts")),
                "return_amps": _num(_txt(dev, "Parms_Met/Return_Amps")),
                "aux_mode": _txt(dev, "AUX_Relay/Mode"),
            })
        cfg["ports"].append(d)
    cfg["refs"] = config_refs(cfg)
    return cfg


def config_refs(cfg):
    """Chart reference lines from the settings, in the page's REFS format."""
    gs = next((p for p in cfg["ports"] if p["dev"] == "GS"), {})
    cc = next((p for p in cfg["ports"] if p["dev"] == "CC"), {})
    batt = []
    if cc.get("absorb_v") is not None and cc["absorb_v"] != gs.get("absorb_v"):
        batt.append((cc["absorb_v"], "Absorb {:.1f} (CC)", "info"))
        if gs.get("absorb_v") is not None:
            batt.append((gs["absorb_v"], "Absorb {:.1f} (Radian)", "info"))
    elif gs.get("absorb_v") is not None:
        batt.append((gs["absorb_v"], "Absorb {:.1f}", "info"))
    batt += [(gs.get("float_v", cc.get("float_v")), "Float {:.1f}", "info"),
             (gs.get("rebulk_v", cc.get("rebulk_v")), "Re-bulk {:.1f}", "warn"),
             (gs.get("lbco_v"), "Low batt cut-out {:.1f}", "crit")]
    soc = [(cfg.get("low_soc_warn"), "Low SOC warning {:.0f}%", "warn"),
           (cfg.get("low_soc_error"), "Low SOC error {:.0f}%", "crit")]
    ref = lambda items: [{"v": v, "label": fmt.format(v), "kind": k}
                         for v, fmt, k in items if v is not None]
    return {"batt_v": ref(batt), "soc": ref(soc)}


def parse_batt(text):
    """Dev_batt.cgi: battery V min/max today and since the last reset. Times
    are the Mate3S's local clock written as an epoch, like Sys_Time."""
    try:
        b = json.loads(text)
    except (TypeError, ValueError):
        return None
    b = b.get("sys_battery", b) if isinstance(b, dict) else None
    if not isinstance(b, dict):
        return None
    g = lambda k: _num(b.get(k))
    return {"today_min_v": g("today_min_batt"), "today_min_t": g("today_min_batt_time"),
            "today_max_v": g("today_max_batt"), "today_max_t": g("today_max_batt_time"),
            "reset_min_v": g("sys_min_batt"), "reset_min_t": g("sys_min_batt_time"),
            "reset_max_v": g("sys_max_batt"), "reset_max_t": g("sys_max_batt_time")}


def current(store):
    with store._conn() as conn:
        rows = store.latest(conn)
        bt = battery_today(store, conn=conn)
        extras = latest_extras(store, conn)
    s = summarize(rows)
    s["batt_today"] = bt
    cfg = extras.get("config")
    s["config"] = None
    if cfg:
        parsed = parse_config(cfg["body"])
        if parsed:
            parsed.update({"changed": cfg["ts"], "checked": cfg["checked"]})
            s["config"] = parsed
    b = extras.get("batt")
    s["batt_mate3s"] = None
    if b:
        parsed = parse_batt(b["body"])
        if parsed:
            parsed["fetched"] = b["ts"]
            s["batt_mate3s"] = parsed
    s["now"] = time.time()
    s["last_poll"] = max((d["_ts"] for d in rows if d["_ts"]), default=None)
    s["devices"] = [{"port": d["_port"], "dev": d["_dev"], "ts": d["_ts"],
                     "fields": {k: v for k, v in d.items() if not k.startswith("_")}}
                    for d in sorted(rows, key=lambda d: d["_port"])]
    return s


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    store = None

    def _send(self, code, body, ctype):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        try:
            if u.path in ("/", "/index.html"):
                self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif u.path == "/api/current":
                self._send(200, json.dumps(current(self.store), default=str), "application/json")
            elif u.path == "/api/history":
                q = parse_qs(u.query)
                hours = min(max(float(q.get("hours", ["24"])[0]), 0.25), 24 * 31)
                self._send(200, json.dumps(history(self.store, hours)), "application/json")
            else:
                self._send(404, "not found", "text/plain")
        except Exception as e:  # report to the page rather than dropping the socket
            self._send(500, json.dumps({"error": str(e)}), "application/json")

    def log_message(self, fmt, *args):
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", default="mate3s.db", help="poller SQLite file")
    ap.add_argument("--table", default=None, help="table name (auto-detected if omitted)")
    ap.add_argument("--host", default="0.0.0.0", help="bind address (LAN only)")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    if not Path(a.db).exists():
        raise SystemExit(f"database not found: {a.db}")
    Handler.store = Store(a.db, a.table)
    print(f"Mate3S dashboard on http://{a.host}:{a.port}/  db={a.db}")
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
