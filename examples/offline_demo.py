"""A deterministic, in-memory replay on synthetic bars. No OpenD or SQLite."""
from datetime import UTC, datetime
from decimal import Decimal

from futu_quant_bot.domain import Bar, NY, STEP
from futu_quant_bot.replay import simulate


def demo():
    first = datetime(2025, 6, 2, 13, 35, tzinfo=UTC)
    bars = []
    previous = Decimal(100)
    for i, value in enumerate([100] * 20 + [101, 99, 99, 98]):
        close = Decimal(value)
        bars.append(Bar(first + i * STEP, previous, max(previous, close),
                        min(previous, close), close, Decimal(1000)))
        previous = close
    return simulate(bars, Decimal("0.25"))


if __name__ == "__main__":
    run = demo()
    print("Synthetic 5m bars · SMA 5/20 · 1 share · $0.25 per fill")
    print("New York   Signal       Action   Shares   Equity USD")
    for (stamp, signal, _, action), (_, qty, _, equity) in zip(
            run.decisions[19:], run.positions[19:], strict=True):
        time = datetime.fromisoformat(stamp).astimezone(NY)
        print(f"{time:%H:%M}      {signal:<12} {action:<8} {qty:>6}   {Decimal(equity):>10.2f}")
    s = run.summary
    print(f"Fills {s['filled']}   Fees USD {s['fees']}   Net USD {s['net']}")
