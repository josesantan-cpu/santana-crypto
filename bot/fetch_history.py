"""Descarga precios históricos públicos de Kraken para simulaciones (no coloca órdenes, no usa llaves).
Guarda en data/backtest/: velas diarias (~720 días) y de 4 h (~120 días) de cada par.
Uso: python -m bot.fetch_history"""
from __future__ import annotations

import json
import pathlib
import time

from . import kraken

PAIRS = ["XBTUSD", "ETHUSD", "TRXUSD", "SOLUSD", "XRPUSD"]
OUT = pathlib.Path("data/backtest")


def fetch(pair: str, interval: int) -> list[list[float]]:
    res = kraken._get("OHLC", {"pair": pair, "interval": interval})
    rows = next(v for k, v in res.items() if k != "last")
    return [[int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[6])] for r in rows]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for pair in PAIRS:
        for interval, tag in ((1440, "1d"), (240, "4h")):
            rows = fetch(pair, interval)
            (OUT / f"{pair}_{tag}.json").write_text(json.dumps(rows))
            print(pair, tag, len(rows), "velas")
            time.sleep(1.5)


if __name__ == "__main__":
    main()
