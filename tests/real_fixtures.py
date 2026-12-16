"""Loaders for the fixtures built from real Mate3S polls (tests/fixtures/real).

See tests/fixtures/real/README.md for where the data came from and how to
rebuild it. Standard library only; nothing here contacts the Mate3S.
"""
import json
from datetime import datetime
from pathlib import Path

REAL = Path(__file__).resolve().parent / "fixtures" / "real"


def scenarios():
    """List of {name, description, ts, response, expected_rows}."""
    return json.loads((REAL / "scenarios.json").read_text())["scenarios"]


def scenario(name):
    return next(s for s in scenarios() if s["name"] == name)


def polls():
    """List of (ts, response) in time order."""
    out = []
    with open(REAL / "polls.jsonl") as f:
        for line in f:
            if line.strip():
                d = json.loads(line)
                out.append((d["ts"], d["response"]))
    return out


def epoch(ts):
    return datetime.fromisoformat(ts).timestamp()


def port(response, n):
    return next(p for p in response["devstatus"]["ports"] if p["Port"] == n)


def fill(tempdb, items, newest_at):
    """Insert (ts, response) items into a support.TempDB, shifted in time so
    the newest lands at epoch `newest_at`. Spacing between polls is kept.
    Returns the shift in seconds."""
    shift = newest_at - epoch(items[-1][0])
    for ts, resp in items:
        tempdb.add_poll(epoch(ts) + shift, payload=resp)
    return shift
