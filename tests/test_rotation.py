"""Pruebas de la rotación semanal (sin red)."""
from __future__ import annotations

from bot import config as C
from bot import rotation


def _closes(start, step, n=260):
    return [start * (1 + step) ** i for i in range(n)]


def _setup(monkeypatch, tmp_path, series, prices):
    monkeypatch.setattr(rotation, "DATA", tmp_path)
    monkeypatch.setattr(rotation, "STATE_FILE", tmp_path / "rotation_state.json")
    monkeypatch.setattr(rotation, "LOG_FILE", tmp_path / "rotation.jsonl")
    pair_to_label = {v: k for k, v in C.ROTATION_PAIRS.items()}
    monkeypatch.setattr(rotation, "complete_closes", lambda pair, today: series[pair_to_label[pair]])
    monkeypatch.setattr(rotation.kraken, "ticker", lambda pair: {"last": prices[pair_to_label[pair]]})


def test_picks_strongest_qualifying_coin(monkeypatch, tmp_path):
    series = {"BTC": _closes(100, 0.001), "ETH": _closes(100, 0.003), "TRX": _closes(100, -0.001),
              "SOL": _closes(100, -0.002), "XRP": _closes(100, 0.0)}
    prices = {k: v[-1] for k, v in series.items()}
    _setup(monkeypatch, tmp_path, series, prices)
    s, ev = rotation.tick("2026-11-28")
    assert s.held == "ETH" and s.cash == 0 and s.trades == 1
    assert abs(s.fees - C.ROTATION_CAPITAL_USD * C.FEE_TAKER) < 1e-9
    assert (tmp_path / "rotation.jsonl").exists()


def test_cash_when_nothing_qualifies_and_weekly_cadence(monkeypatch, tmp_path):
    down = {k: _closes(100, -0.002) for k in C.ROTATION_PAIRS}
    prices = {k: v[-1] for k, v in down.items()}
    _setup(monkeypatch, tmp_path, down, prices)
    s, ev = rotation.tick("2026-11-28")
    assert s.held is None and s.cash == C.ROTATION_CAPITAL_USD and s.trades == 0
    assert "efectivo" in ev[0]
    # antes de 7 días no revisa
    s, ev = rotation.tick("2026-12-04")
    assert ev == []
    s, ev = rotation.tick("2026-12-05")
    assert ev and s.last_review == "2026-12-05"


def test_switch_sells_then_buys(monkeypatch, tmp_path):
    series = {k: _closes(100, -0.002) for k in C.ROTATION_PAIRS}
    series["BTC"] = _closes(100, 0.002)
    prices = {k: v[-1] for k, v in series.items()}
    _setup(monkeypatch, tmp_path, series, prices)
    s, _ = rotation.tick("2026-11-28")
    assert s.held == "BTC"
    series["BTC"] = _closes(100, -0.002)
    series["SOL"] = _closes(100, 0.004)
    s, ev = rotation.tick("2026-12-05")
    assert s.held == "SOL" and s.trades == 3
    assert any("vende BTC" in e for e in ev) and any("compra SOL" in e for e in ev)


def test_short_history_does_not_qualify():
    assert rotation.score([1.0] * 50)["ok"] is False
