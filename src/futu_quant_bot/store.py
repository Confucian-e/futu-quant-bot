import hashlib
import json
import sqlite3
import zlib
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from .domain import STEP, Bar
from .sessions import series_key

SERIES = series_key("RTH")


def connect(path=Path("data/bot.sqlite3")):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS bars(
        symbol TEXT, series TEXT, start TEXT, end TEXT, open TEXT, high TEXT,
        low TEXT, close TEXT, volume TEXT, reset INTEGER,
        PRIMARY KEY(symbol, series, end));
    CREATE TABLE IF NOT EXISTS runs(
        run_id TEXT PRIMARY KEY, config TEXT, digest TEXT, summary TEXT);
    CREATE TABLE IF NOT EXISTS decision_snapshots(
        run_id TEXT NOT NULL, stamp TEXT NOT NULL, payload BLOB NOT NULL,
        checksum TEXT NOT NULL, PRIMARY KEY(run_id,stamp));
    CREATE TABLE IF NOT EXISTS decisions(
        run_id TEXT, stamp TEXT, signal TEXT, target INTEGER, action TEXT,
        PRIMARY KEY(run_id, stamp));
    CREATE TABLE IF NOT EXISTS orders(
        run_id TEXT, oid INTEGER, stamp TEXT, side TEXT, price TEXT,
        PRIMARY KEY(run_id, oid));
    CREATE TABLE IF NOT EXISTS replay_fills(
        run_id TEXT, oid INTEGER, quantity INTEGER, price TEXT, fee TEXT, slippage TEXT,
        PRIMARY KEY(run_id, oid));
    CREATE TABLE IF NOT EXISTS order_events(
        run_id TEXT, oid INTEGER, stamp TEXT, status TEXT,
        PRIMARY KEY(run_id, oid, status));
    CREATE TABLE IF NOT EXISTS positions(
        run_id TEXT, stamp TEXT, quantity INTEGER, cash TEXT, equity TEXT,
        PRIMARY KEY(run_id, stamp));
    """)
    # Older M1 caches held whole-share volumes in an INTEGER column.
    if any(r[1:3] == ("volume", "INTEGER") for r in db.execute("PRAGMA table_info(bars)")):
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("ALTER TABLE bars RENAME COLUMN volume TO old_volume")
            db.execute("ALTER TABLE bars ADD COLUMN volume TEXT")
            db.execute("UPDATE bars SET volume=CAST(old_volume AS TEXT)")
            db.execute("ALTER TABLE bars DROP COLUMN old_volume")
    return db


def records(bars):
    for b in bars:
        yield ((b.end - STEP).isoformat(), b.end.isoformat(), str(b.open),
               str(b.high), str(b.low), str(b.close), str(b.volume), int(b.reset))


def replace_bars(db, symbol, bars, expected, series=SERIES):
    with db:
        db.execute("DELETE FROM bars WHERE symbol=? AND series=? AND end BETWEEN ? AND ?",
                   (symbol, series, expected[0].isoformat(), expected[-1].isoformat()))
        db.executemany("INSERT INTO bars(symbol,series,start,end,open,high,low,close,volume,reset) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       ((symbol, series, *row) for row in records(bars)))


def load_bars(db, symbol, expected, series=SERIES):
    data = db.execute("""SELECT end, open, high, low, close, volume, reset FROM bars
        WHERE symbol=? AND series=? AND end BETWEEN ? AND ? ORDER BY end""",
        (symbol, series, expected[0].isoformat(), expected[-1].isoformat()))
    return [Bar(datetime.fromisoformat(end), Decimal(o), Decimal(h), Decimal(l),
                Decimal(c), Decimal(volume), bool(reset)) for end,o,h,l,c,volume,reset in data]


def digest_bars(bars):
    return hashlib.sha256(json.dumps(list(records(bars))).encode()).hexdigest()


def save_run(db, config, bars, replay, *, digest=None):
    run_id = uuid4().hex
    digest = digest or digest_bars(bars)
    with db:
        db.execute("INSERT INTO runs VALUES(?,?,?,?)",
                   (run_id, json.dumps(config), digest, json.dumps(replay.summary)))
        mode = config.get("storage", "full")
        if mode not in ("full", "trades", "summary"):
            raise ValueError("未知回放存储模式")
        if mode == "summary":
            return run_id
        decisions = replay.decisions
        if mode == "trades":
            decisions = [d for d in decisions if d[1] in ("cross_up", "cross_down", "entry")]
        for table, rows in (("decisions", decisions), ("orders", replay.orders),
                            ("replay_fills", replay.fills), ("order_events", replay.events),
                            ("positions", replay.positions if mode == "full" else [])):
            if rows:
                placeholders = ",".join("?" for _ in range(len(rows[0])+1))
                db.executemany(f"INSERT INTO {table} VALUES({placeholders})",
                               ((run_id, *row) for row in rows))
    return run_id


def save_snapshot(db, run_id, stamp, bars, balance, daily, pending, tick):
    # Caller owns the decision transaction. Never replace an earlier snapshot.
    data = dict(bars=list(records(bars)), position=str(balance.position),
                cash=str(balance.cash), sellable=str(balance.sellable),
                daily=daily, pending=pending, tick=str(tick))
    payload = zlib.compress(json.dumps(data).encode())
    db.execute("INSERT INTO decision_snapshots VALUES(?,?,?,?)",
               (run_id, stamp, payload, hashlib.sha256(payload).hexdigest()))
