"""Read-only offline batch inventory and portable summary exports."""
import csv
import json
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import store


def inventory(db, batch=None, export=None):
    rows, seen = [], {}
    for rid, raw, digest, summary in db.execute(
            "SELECT run_id,config,digest,summary FROM runs ORDER BY rowid"):
        cfg = json.loads(raw)
        if "mode" in cfg or (batch and cfg.get("batch") != batch):
            continue
        settings = {k: v for k, v in cfg.items() if k not in ("storage", "batch")}
        key = digest, json.dumps(settings, sort_keys=True)
        duplicate = seen.get(key)
        seen.setdefault(key, rid)
        rows.append(dict(run_id=rid, duplicate_of=duplicate, digest=digest, config=cfg,
                         summary=json.loads(summary)))
    if not rows:
        raise ValueError("未找到该批次的离线记录")
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    size = db.execute("PRAGMA page_size").fetchone()[0]
    print(f"整个主库 {pages*size/2**20:.2f} MiB · 离线结果 {len(rows)} · 重复配置与行情 {len(rows)-len(seen)}")
    for name, count in Counter(r["config"].get("batch") or "未分组" for r in rows).items():
        print(name, count)
    if not export:
        return
    directory = Path("data/reports")
    directory.mkdir(parents=True, exist_ok=True)
    if export == "sqlite":
        if not batch:
            raise ValueError("归档需要指定批次")
        with NamedTemporaryFile(dir=directory, prefix="archive-", suffix=".sqlite3", delete=False) as f:
            path = Path(f.name)
        try:
            with closing(store.connect(path)) as archive, archive:
                for item in rows:
                    for table in ("runs", "decisions", "orders", "order_events", "replay_fills", "positions"):
                        cursor = db.execute(f"SELECT * FROM {table} WHERE run_id=?", (item["run_id"],))
                        marks = ",".join("?" for _ in cursor.description)
                        archive.executemany(f"INSERT INTO {table} VALUES({marks})", cursor)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        print(path)
        return
    with NamedTemporaryFile("w", dir=directory, prefix="experiments-", suffix="."+export,
                            encoding="utf-8", newline="", delete=False) as out:
        if export == "json":
            json.dump(rows, out, ensure_ascii=False, indent=2)
        else:
            writer = csv.writer(out)
            writer.writerow(["run_id", "duplicate_of", "digest", "batch", "symbol", "strategy",
                             "interval", "filled", "net_usd", "return", "max_drawdown", "config"])
            for row in rows:
                c, s = row["config"], row["summary"]
                writer.writerow([row["run_id"], row["duplicate_of"], row["digest"], c.get("batch"),
                                 c["symbol"], c["strategy"], c.get("interval", "5m"), s["filled"],
                                 s["net"], s.get("metrics", {}).get("total_return"), s["max_drawdown"],
                                 json.dumps(c, ensure_ascii=False)])
    print(out.name)
