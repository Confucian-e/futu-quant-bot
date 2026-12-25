from decimal import Decimal

from examples.offline_demo import demo


def test_synthetic_round_trip(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = demo()
    assert [row[-1] for row in result.decisions[20:24]] == ["BUY", "none", "SELL", "none"]
    assert [row[1] for row in result.positions[20:24]] == [0, 1, 1, 0]
    assert result.summary["filled"] == 2
    assert Decimal(result.summary["net"]) == Decimal("-2.50")
    assert not list(tmp_path.iterdir())
