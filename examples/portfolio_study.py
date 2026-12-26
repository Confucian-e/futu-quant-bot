"""Monthly and quarterly allocation comparisons on the locked research interval."""
import json
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal as D
from pathlib import Path
from tempfile import mkdtemp

from futu_quant_bot.portfolio import Settings, compare, load
from futu_quant_bot.portfolio_chart import curves


def study(data, symbols, digests):
    rows = []
    for period in ("monthly", "quarterly"):
        for cap in (D(1), D(".40")):
            result = compare(data, symbols, Settings(frequency=period, cap=cap))
            if not rows:
                chart = curves(result)
            rows.append(dict(settings=result["settings"],
                             summaries={name:r["summary"] for name,r in result["runs"].items()}))
    days = result["runs"]["spy"]["daily"]
    return dict(digests=digests, correlation=result["correlation"], start=days[0]["day"],
                end=days[-1]["day"], days=len(days), scenarios=rows), chart


if __name__ == "__main__":
    symbols = ["US.AAPL", "US.QQQ", "US.SPY"]
    with closing(sqlite3.connect("file:data/bot.sqlite3?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        data, digests = load(db, symbols, date(2023,1,1), date(2026,12,24), datetime.now(UTC))
    summary, svg = study(data, symbols, digests)
    Path("data/reports").mkdir(parents=True, exist_ok=True)
    folder = Path(mkdtemp(prefix="weights-", dir="data/reports"))
    (folder/"portfolio.json").write_text(json.dumps(summary, default=str, indent=2), encoding="utf-8")
    (folder/"portfolio.svg").write_text(svg, encoding="utf-8")
    print(folder)
