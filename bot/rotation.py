"""Rotación semanal lenta entre 5 monedas (José, 28 nov 2026: "Apruebo la rotación semanal lenta con BTC, ETH, TRX,
SOL y XRP, con los mismos $50").

Regla (simulación 2 años con precios de Kraken, ver /data/backtest):
  - Cada ROTATION_EVERY_DAYS días se revisan las monedas de ROTATION_PAIRS con el último cierre diario COMPLETO.
  - Califica una moneda si su cierre está sobre su SMA de ROTATION_SMA_DAYS días y subió en los últimos
    ROTATION_MOM_DAYS días.
  - Se tiene UNA sola moneda: la que calificó con el mayor alza de ROTATION_MOM_DAYS días. Si ninguna califica: efectivo.

Por ahora ROTATION_MODE = "paper": solo anota lo que habría hecho (data/rotation_state.json + data/rotation.jsonl)
y avisa por Telegram. NO coloca órdenes. El grid LIVE de TRX sigue igual. Pasar a dinero real requiere que José lo
apruebe por escrito después de ver la práctica.
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import config as C
from . import kraken

DATA = pathlib.Path("data")
STATE_FILE = DATA / "rotation_state.json"
LOG_FILE = DATA / "rotation.jsonl"


@dataclass
class RotState:
    mode: str = "paper"
    cash: float = C.ROTATION_CAPITAL_USD
    held: str | None = None          # etiqueta (BTC, ETH, …) o None = efectivo
    qty: float = 0.0
    entry_price: float = 0.0
    last_review: str | None = None   # fecha ISO de la última revisión semanal
    fees: float = 0.0
    trades: int = 0
    last_value: float = C.ROTATION_CAPITAL_USD
    log: list[str] = field(default_factory=list)


def load_state() -> RotState:
    if STATE_FILE.exists():
        return RotState(**json.loads(STATE_FILE.read_text()))
    return RotState(mode=C.ROTATION_MODE)


def save_state(s: RotState) -> None:
    DATA.mkdir(exist_ok=True)
    s.log = s.log[-50:]
    STATE_FILE.write_text(json.dumps(asdict(s), indent=1))


def due(s: RotState, today: str) -> bool:
    if not s.last_review:
        return True
    return date.fromisoformat(today) >= date.fromisoformat(s.last_review) + timedelta(days=C.ROTATION_EVERY_DAYS)


def score(closes: list[float]) -> dict:
    """Recibe cierres diarios COMPLETOS (sin la vela de hoy). Devuelve sma, momentum y si califica."""
    n, m = C.ROTATION_SMA_DAYS, C.ROTATION_MOM_DAYS
    if len(closes) < max(n, m + 1):
        return {"ok": False, "reason": f"solo {len(closes)} días de historia"}
    last = closes[-1]
    sma = sum(closes[-n:]) / n
    mom = last / closes[-1 - m] - 1
    return {"ok": last > sma and mom > 0, "close": last, "sma": sma, "mom": mom}


def complete_closes(pair: str, today: str) -> list[float]:
    """Cierres diarios de Kraken, sin la vela del día en curso (aún no cierra)."""
    rows = kraken.daily_ohlc(pair, 720)
    cut = [r for r in rows if datetime.fromtimestamp(r["time"], timezone.utc).date() < date.fromisoformat(today)] if rows else []
    return [r["close"] for r in cut]


def pick(scores: dict[str, dict]) -> str | None:
    cand = [(v["mom"], k) for k, v in scores.items() if v.get("ok")]
    return max(cand)[1] if cand else None


def value(s: RotState, prices: dict[str, float]) -> float:
    return s.qty * prices[s.held] if s.held else s.cash


def apply_pick(s: RotState, target: str | None, prices: dict[str, float]) -> list[str]:
    """Ejecución simulada al precio actual con la comisión real (0.4% por lado)."""
    ev: list[str] = []
    if target == s.held:
        return ev
    fee = C.FEE_TAKER
    if s.held:
        gross = s.qty * prices[s.held]
        f = gross * fee
        s.cash, s.fees, s.trades = gross - f, s.fees + f, s.trades + 1
        ev.append(f"vende {s.held} a {prices[s.held]:g} → ${s.cash:.2f}")
        s.held, s.qty, s.entry_price = None, 0.0, 0.0
    if target:
        f = s.cash * fee
        s.qty = (s.cash - f) / prices[target]
        s.fees, s.trades = s.fees + f, s.trades + 1
        ev.append(f"compra {target} a {prices[target]:g} con ${s.cash:.2f}")
        s.held, s.entry_price, s.cash = target, prices[target], 0.0
    return ev


def tick(today: str, force: bool = False) -> tuple[RotState, list[str]]:
    s = load_state()
    if not (force or due(s, today)):
        return s, []
    scores, prices = {}, {}
    for label, pair in C.ROTATION_PAIRS.items():
        try:
            scores[label] = score(complete_closes(pair, today))
            prices[label] = kraken.ticker(pair)["last"]
        except Exception as e:  # noqa: BLE001 — una moneda caída no debe tumbar la revisión
            scores[label] = {"ok": False, "reason": f"error: {str(e)[:60]}"}
    # Si falta el precio de lo que tenemos, no se puede vender: se pospone la revisión al próximo tick.
    if s.held and s.held not in prices:
        return s, [f"ROTACIÓN: sin precio de {s.held}; reviso en la próxima corrida"]
    target = pick(scores)
    if target and target not in prices:
        target = s.held
    ev = apply_pick(s, target, prices)
    s.last_review = today
    s.last_value = value(s, prices)
    head = f"ROTACIÓN ({s.mode}) {today}: " + (f"se queda en {target}" if target else "efectivo")
    if not ev:
        head += " (sin cambio)"
    events = [head] + ev
    s.log += events
    save_state(s)
    rec = {"date": today, "mode": s.mode, "pick": target, "value": round(s.last_value, 2),
           "scores": {k: {kk: (round(vv, 6) if isinstance(vv, float) else vv) for kk, vv in v.items()}
                      for k, v in scores.items()}}
    with LOG_FILE.open("a") as fh:
        fh.write(json.dumps(rec) + "\n")
    return s, events


def status_text(s: RotState) -> str:
    where = f"{s.qty:.6g} {s.held} (entrada {s.entry_price:g})" if s.held else f"efectivo ${s.cash:.2f}"
    pnl = s.last_value - C.ROTATION_CAPITAL_USD
    return (f"Rotación ({s.mode}): valor ${s.last_value:.2f} ({pnl:+.2f} vs ${C.ROTATION_CAPITAL_USD:.0f}), {where}. "
            f"Operaciones {s.trades}, comisiones ${s.fees:.2f}. Última revisión {s.last_review or '—'}.")
