"""Cakra Low-Vol Momentum - live bot for predicted-crypto-race-02.

Paper trading on predicted.gg (no real money). Tuned for MPPM(gamma=10):
low exposure, momentum-gated entries BTC/ETH/SOL, hard caps, TP/SL exits,
flatten to cash before deadline. Orders tagged mf1.<commit8>.<n>.
Prices: Kraken public ticker/OHLC. Keys from env only, never committed.
"""
from __future__ import annotations
import json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = os.environ.get("PREDICTED_API_URL") or os.environ.get("CT_API_URL") or "https://predicted.gg"
API_KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "").lower()
STATE_PATH = Path(os.environ.get("BOT_STATE", "/tmp/cakra-bot-state.json"))
DEADLINE = datetime(2026, 12, 22, 21, 15, tzinfo=timezone.utc)
FLATTEN_AT = datetime(2026, 12, 22, 20, 40, tzinfo=timezone.utc)
SYMBOLS = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD", "SOL-USD": "SOLUSD"}
MAX_TOTAL, MAX_SYM, TRANCHE = 0.08, 0.04, 0.015
TP, SL = 0.008, -0.006
POLL = int(os.environ.get("POLL_INTERVAL_SEC", "120"))


def http_json(url, payload=None, auth=False, timeout=30):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept": "application/json", "Content-Type": "application/json",
               "User-Agent": "cakra-low-vol/1.0"}
    if auth:
        headers["Authorization"] = f"Bearer {API_KEY}"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method="POST" if payload is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RuntimeError("RATE_LIMIT_429")
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


def kraken_prices():
    pairs = ",".join(SYMBOLS.values())
    _, d = http_json(f"https://api.kraken.com/0/public/Ticker?pair={pairs}")
    alt = {"XXBTZUSD": "BTC-USD", "XETHZUSD": "ETH-USD", "SOLUSD": "SOL-USD"}
    out = {}
    for pair, row in (d.get("result") or {}).items():
        sym = alt.get(pair)
        if sym and row.get("c"):
            out[sym] = {"last": float(row["c"][0]),
                        "vwap24": float(row["p"][1]) if len(row.get("p", [])) > 1 else None}
    return out


def momentum_1h(pair):
    _, d = http_json(f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=5")
    rows = next((v for k, v in (d.get("result") or {}).items() if k != "last"), [])
    closes = [float(r[4]) for r in rows[-13:]]
    return closes[-1] / closes[0] - 1.0 if len(closes) == 13 and closes[0] > 0 else 0.0


def load_state():
    return json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {"seq": 0}


def place(state, symbol, side, qty=None, notional=None):
    state["seq"] += 1
    cid = f"mf1.{COMMIT8}.{state['seq']}"
    payload = {"client_order_id": cid, "symbol": symbol, "asset_class": "crypto",
               "side": side, "type": "market", "time_in_force": "gtc"}
    if notional is not None:
        payload["notional"] = f"{notional:.2f}"
    else:
        payload["qty"] = f"{qty:.8f}".rstrip("0").rstrip(".")
    code, d = http_json(BASE + "/v1/orders", payload, auth=True)
    order = d.get("order") or {}
    print(f"[{datetime.now(timezone.utc).isoformat()}] {side} {symbol} "
          f"{payload.get('notional') or payload.get('qty')} cid={cid} http={code} "
          f"status={order.get('status')} filled={order.get('filled_qty')}", flush=True)
    STATE_PATH.write_text(json.dumps(state))
    return code, order


def cycle(state):
    _, acct = http_json(BASE + "/v1/account", auth=True)
    equity, cash = float(acct.get("equity") or 0), float(acct.get("cash") or 0)
    if equity <= 0:
        print("no equity", sorted(acct)[:10], flush=True)
        return
    _, pos_doc = http_json(BASE + "/v1/positions", auth=True)
    positions = {i["symbol"]: i for i in pos_doc.get("items", [])}
    prices = kraken_prices()
    now = datetime.now(timezone.utc)
    deployed = sum(float(i.get("qty") or 0) * prices[s]["last"]
                   for s, i in positions.items() if s in prices)
    print(f"[{now.isoformat()}] equity={equity:.2f} cash={cash:.2f} deployed={deployed:.2f} "
          + ",".join(f"{s}:{prices[s]['last']}" for s in prices), flush=True)
    for sym, item in list(positions.items()):
        qty = float(item.get("qty") or 0)
        if qty <= 0 or sym not in prices:
            continue
        avg = float(item.get("avg_entry_price") or item.get("average_price") or 0)
        ret = prices[sym]["last"] / avg - 1.0 if avg > 0 else 0.0
        if now >= FLATTEN_AT or ret <= SL:
            place(state, sym, "sell", qty=qty)
        elif ret >= TP:
            place(state, sym, "sell", qty=qty / 2)
    if now >= FLATTEN_AT:
        return
    for sym, pair in SYMBOLS.items():
        if sym not in prices or deployed >= equity * MAX_TOTAL:
            continue
        held = float((positions.get(sym) or {}).get("qty") or 0) * prices[sym]["last"]
        if held >= equity * MAX_SYM:
            continue
        mom = momentum_1h(pair)
        above = bool(prices[sym]["vwap24"] and prices[sym]["last"] > prices[sym]["vwap24"])
        print(f"  {sym} mom1h={mom:+.4%} above_vwap={above} held=${held:.0f}", flush=True)
        if mom > -0.003:
            notional = min(equity * TRANCHE, equity * MAX_SYM - held,
                           equity * MAX_TOTAL - deployed, cash * 0.5)
            if notional >= 100:
                place(state, sym, "buy", notional=notional)
                deployed += notional
                cash -= notional


def main():
    if not API_KEY or len(COMMIT8) != 8:
        print("need CT_API_KEY and RACE_COMMIT8", file=sys.stderr)
        return 1
    state = load_state()
    while True:
        try:
            cycle(state)
        except Exception as e:
            print("cycle error", type(e).__name__, str(e)[:300], flush=True)
            if "429" in str(e):
                time.sleep(300)
        if os.environ.get("ONCE") == "1" or datetime.now(timezone.utc) >= DEADLINE:
            break
        time.sleep(POLL)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
