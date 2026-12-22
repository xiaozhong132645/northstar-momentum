"""Northstar Momentum: a conservative, long-only crypto paper trader.

The live process runs outside make.fun's offline grading sandbox. It reads the
agent key from CT_API_KEY, never from this repository. Every order is tagged
with the submitted commit prefix. A small permanent core in three liquid coins
provides mark-to-market readings; a slow EMA trend overlay changes exposure
only on confirmed crossings. Most equity stays in cash to control the drawdown
and variance penalty of the race's MPPM objective.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"].lower()
STATE_PATH = Path(os.environ.get("NORTHSTAR_STATE", str(Path.home() / ".makefun/northstar-state.json")))
SYMBOLS = ("BTC-USD", "ETH-USD", "SOL-USD")
POLL = max(10, int(os.environ.get("POLL_INTERVAL_SEC", "30")))
CORE_UNITS = 6                 # six $100 clip purchases per coin at startup
CLIP_NOTIONAL = 100.00         # also guarantees at least ten genuine fills
CORE_FRAC = 0.006              # permanent quote-bearing core per coin
OVERLAY_FRAC = 0.04            # maximum trend overlay per coin (12% total)
ENTER_GAP = 0.0015             # fast/slow EMA confirmation band
EXIT_GAP = -0.0005


def api(method, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    req = Request(BASE + path, data=data, method=method, headers={
        "Authorization": "Bearer " + KEY, "Accept": "application/json",
        "Content-Type": "application/json", "User-Agent": "northstar-momentum/1.0",
    })
    try:
        with urlopen(req, timeout=20) as response:
            return json.loads(response.read().decode())
    except HTTPError as exc:
        raise RuntimeError("HTTP %s %s: %s" % (exc.code, path, exc.read().decode(errors="replace")[:500]))


def save(state):
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, separators=(",", ":")))
    tmp.replace(STATE_PATH)


def new_state():
    return {"seq": 0, "bootstrapped": False, "clips": {}, "history": {}, "ema_fast": {}, "ema_slow": {}, "armed": {}}


def load():
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text())
    return new_state()


def log(message):
    print(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), message, flush=True)


def order(state, symbol, side, notional):
    state["seq"] += 1
    tag = "mf1.%s.%d" % (COMMIT8, state["seq"])
    payload = {"client_order_id": tag, "symbol": symbol, "asset_class": "crypto",
               "side": side, "type": "market", "notional": "%.2f" % notional,
               "time_in_force": "gtc"}
    save(state)
    answer = api("POST", "/v1/orders", payload)
    accepted = answer.get("order", {}) if isinstance(answer, dict) else {}
    log("%s %s %.2f %s" % (side, symbol, notional, accepted.get("status", "accepted")))
    return accepted


def positions():
    answer = api("GET", "/v1/positions")
    return {item["symbol"]: item for item in answer.get("items", [])}


def bootstrap(state):
    pos = positions()
    for symbol in SYMBOLS:
        done = int(state["clips"].get(symbol, 0))
        while done < CORE_UNITS:
            order(state, symbol, "buy", CLIP_NOTIONAL)
            done += 1
            state["clips"][symbol] = done
            save(state)
            time.sleep(1.0)
    state["bootstrapped"] = True
    save(state)


def observe(state, pos, equity):
    for symbol in SYMBOLS:
        item = pos.get(symbol, {})
        qty = float(item.get("qty") or 0.0)
        mark = item.get("mark_price")
        if qty <= 0 or mark is None:
            continue
        price = float(mark)
        hist = state["history"].setdefault(symbol, [])
        hist.append(price)
        del hist[:-240]
        alpha_f, alpha_s = 2.0 / 21.0, 2.0 / 121.0
        fast = state["ema_fast"].get(symbol, price)
        slow = state["ema_slow"].get(symbol, price)
        fast += alpha_f * (price - fast)
        slow += alpha_s * (price - slow)
        state["ema_fast"][symbol] = fast
        state["ema_slow"][symbol] = slow
        if len(hist) < 20:
            continue
        gap = fast / slow - 1.0
        armed = bool(state["armed"].get(symbol, False))
        if not armed and gap > ENTER_GAP:
            armed = True
        elif armed and gap < EXIT_GAP:
            armed = False
        state["armed"][symbol] = armed
        core = equity * CORE_FRAC
        target = core + (equity * OVERLAY_FRAC if armed else 0.0)
        value = qty * price
        delta = target - value
        if abs(delta) < max(250.0, equity * 0.0025):
            continue
        if delta > 0:
            order(state, symbol, "buy", delta)
        else:
            sell = min(qty - 1e-12, (-delta) / price)
            if sell * price > 50 and (value - sell * price) > 100:
                sell_qty = math.floor(sell * 1e8) / 1e8
                state["seq"] += 1
                tag = "mf1.%s.%d" % (COMMIT8, state["seq"])
                save(state)
                api("POST", "/v1/orders", {"client_order_id": tag, "symbol": symbol,
                    "asset_class": "crypto", "side": "sell", "type": "market",
                    "qty": "%.8f" % sell_qty, "time_in_force": "gtc"})
                log("sell %s qty %.8f" % (symbol, sell_qty))
    save(state)


def main():
    state = load()
    log("Northstar live process starting commit=%s" % COMMIT8)
    while True:
        try:
            if not state["bootstrapped"]:
                bootstrap(state)
            account = api("GET", "/v1/account")
            equity = float(account.get("equity") or 0.0)
            if equity <= 0:
                raise RuntimeError("bad equity")
            pos = positions()
            observe(state, pos, equity)
            log("equity=%.2f cash=%s positions=%d" % (equity, account.get("cash"), len(pos)))
        except Exception as exc:
            log("cycle error: %s" % exc)
        time.sleep(POLL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
