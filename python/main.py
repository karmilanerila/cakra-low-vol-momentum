"""Cakra Low-Vol Momentum: live paper-trading bot for predicted-crypto-race-02.

Race context
------------
predicted.gg runs a paper-trading race (no real money ever moves) scored
with MPPM at gamma=10, which punishes variance hard. This bot therefore
trades small and rarely: most of the account sits in cash, entries are
gated on short-term momentum not being clearly negative, exposure caps
are tight, and every position is flattened well before the deadline.

Strategy summary
----------------
* Universe: BTC-USD, ETH-USD, SOL-USD (crypto trades 24/7).
* Market data: Kraken public ticker and OHLC endpoints, because
  predicted.gg itself does not serve quotes.
* Entry gate: trailing 1-hour momentum must be above -0.30%.
* Sizing: one tranche is 1.5% of equity; at most 4% of equity may sit
  in a single symbol and at most 8% may be deployed in total.
* Exits: take profit at +0.8% by selling half the position, stop loss
  at -0.6% by selling everything, and flatten all positions to cash
  at 20:40 UTC on 22 Dec 2026 (35 minutes before the 21:15 UTC close).

Order tagging and credentials
-----------------------------
Every order carries ``client_order_id="mf1.<RACE_COMMIT8>.<n>"`` where
``<n>`` comes from a small JSON state file, so the sequence survives
restarts and never repeats. The API key is read from the environment
(``CT_API_KEY``, falling back to ``PREDICTED_API_KEY``) and is never
written to disk or logged. The API base is https://predicted.gg.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

API_BASE = "https://predicted.gg"
KRAKEN_BASE = "https://api.kraken.com/0/public"

API_KEY = os.environ.get("CT_API_KEY") or os.environ.get("PREDICTED_API_KEY", "")
RACE_COMMIT8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
STATE_PATH = Path(os.environ.get("BOT_STATE", "/tmp/cakra-bot-state.json"))
POLL_INTERVAL_SEC = int(os.environ.get("POLL_INTERVAL_SEC", "120"))
RUN_ONCE = os.environ.get("ONCE") == "1"

# Race clock (UTC). Trading stops being useful after the close; the
# flatten point leaves a safety margin for fills to settle.
FLATTEN_AT = datetime(2026, 12, 22, 20, 40, tzinfo=timezone.utc)
RACE_CLOSE = datetime(2026, 12, 22, 21, 15, tzinfo=timezone.utc)

# Universe: predicted.gg symbol -> Kraken pair name used for quotes.
UNIVERSE: dict[str, str] = {
    "BTC-USD": "XBTUSD",
    "ETH-USD": "ETHUSD",
    "SOL-USD": "SOLUSD",
}
# Kraken answers with its own canonical pair names; map them back.
KRAKEN_CANONICAL: dict[str, str] = {
    "XXBTZUSD": "BTC-USD",
    "XETHZUSD": "ETH-USD",
    "SOLUSD": "SOL-USD",
}

# Risk parameters, all expressed as fractions unless noted otherwise.
MOMENTUM_GATE = -0.0030        # enter only if 1h momentum > -0.30%
TRANCHE_FRACTION = 0.015       # each buy is 1.5% of equity
MAX_PER_SYMBOL = 0.04          # at most 4% of equity in one symbol
MAX_DEPLOYED = 0.08            # at most 8% of equity deployed overall
TAKE_PROFIT = 0.008            # +0.8%: sell half
STOP_LOSS = -0.006             # -0.6%: sell everything
MIN_NOTIONAL_USD = 100.0       # skip dust-sized tranches


def log(message: str) -> None:
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"[{stamp}] {message}", flush=True)


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------

class RateLimited(RuntimeError):
    """Raised on HTTP 429 so the caller can back off hard."""


def http_json(
    url: str,
    payload: Optional[dict[str, Any]] = None,
    *,
    authenticated: bool = False,
    timeout: float = 30.0,
) -> tuple[int, dict[str, Any]]:
    """Perform a JSON GET (payload=None) or POST and return (status, body)."""
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "cakra-low-vol-momentum/1.0",
    }
    if authenticated:
        headers["Authorization"] = f"Bearer {API_KEY}"
    request = urllib.request.Request(
        url,
        data=body,
        headers=headers,
        method="POST" if payload is not None else "GET",
    )
    # Transient network blips (DNS hiccup, reset connection) should not
    # kill a whole cycle: retry a few times with growing backoff.
    # HTTP errors are real answers, so they are not retried here; a 429
    # is escalated immediately so the main loop can pause much longer.
    last_network_error: Optional[Exception] = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                return response.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as err:
            if err.code == 429:
                raise RateLimited(f"HTTP 429 from {url}") from err
            try:
                return err.code, json.loads(err.read() or b"{}")
            except (ValueError, OSError):
                return err.code, {}
        except (urllib.error.URLError, TimeoutError, OSError) as err:
            last_network_error = err
            if attempt < 2:
                delay = 2.0 * (attempt + 1)
                log(
                    f"network error on {url} "
                    f"(attempt {attempt + 1}/3): {err}; retrying in {delay:.0f}s"
                )
                time.sleep(delay)
    raise RuntimeError(
        f"network failure after 3 attempts: {url}: {last_network_error}"
    )


# --------------------------------------------------------------------------
# Market data (Kraken public API)
# --------------------------------------------------------------------------

@dataclass
class Quote:
    last: float
    vwap_24h: Optional[float]


def fetch_quotes() -> dict[str, Quote]:
    """Latest trade price and 24h VWAP for every symbol in the universe."""
    pairs = ",".join(UNIVERSE.values())
    _, doc = http_json(f"{KRAKEN_BASE}/Ticker?pair={pairs}")
    quotes: dict[str, Quote] = {}
    for pair_name, row in (doc.get("result") or {}).items():
        symbol = KRAKEN_CANONICAL.get(pair_name)
        if symbol is None or not row.get("c"):
            continue
        vwap = None
        vwap_series = row.get("p") or []
        if len(vwap_series) > 1:
            vwap = float(vwap_series[1])
        quotes[symbol] = Quote(last=float(row["c"][0]), vwap_24h=vwap)
    return quotes


def momentum_1h(kraken_pair: str) -> float:
    """Trailing one-hour return from 5-minute OHLC closes.

    Thirteen closes span exactly one hour (12 intervals of 5 minutes).
    Returns 0.0 when Kraken gives us too little history to judge.
    """
    _, doc = http_json(f"{KRAKEN_BASE}/OHLC?pair={kraken_pair}&interval=5")
    result = doc.get("result") or {}
    candles: list[Any] = []
    for key, value in result.items():
        if key != "last":
            candles = value
            break
    closes = [float(candle[4]) for candle in candles[-13:]]
    if len(closes) != 13 or closes[0] <= 0:
        return 0.0
    return closes[-1] / closes[0] - 1.0


# --------------------------------------------------------------------------
# Persistent order sequence
# --------------------------------------------------------------------------

def load_state() -> dict[str, int]:
    try:
        state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return {"seq": int(state.get("seq", 0))}
    except (OSError, ValueError, AttributeError):
        return {"seq": 0}


def save_state(state: dict[str, int]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state), encoding="utf-8")


# --------------------------------------------------------------------------
# Order placement
# --------------------------------------------------------------------------

def place_order(
    state: dict[str, int],
    symbol: str,
    side: str,
    *,
    qty: Optional[float] = None,
    notional: Optional[float] = None,
) -> tuple[int, dict[str, Any]]:
    """Submit one market order tagged mf1.<commit8>.<seq> and persist seq."""
    if (qty is None) == (notional is None):
        raise ValueError("exactly one of qty / notional must be given")
    state["seq"] += 1
    client_order_id = f"mf1.{RACE_COMMIT8}.{state['seq']}"
    payload: dict[str, Any] = {
        "client_order_id": client_order_id,
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
    }
    if notional is not None:
        payload["notional"] = f"{notional:.2f}"
        size_desc = f"${notional:.2f}"
    else:
        payload["qty"] = f"{qty:.8f}".rstrip("0").rstrip(".")
        size_desc = f"qty={payload['qty']}"
    # Persist before submitting: a crash must never reuse a sequence number.
    save_state(state)
    status, doc = http_json(
        f"{API_BASE}/v1/orders", payload, authenticated=True
    )
    order = doc.get("order") or {}
    log(
        f"{side} {symbol} {size_desc} cid={client_order_id} "
        f"http={status} status={order.get('status')} "
        f"filled={order.get('filled_qty')}"
    )
    return status, order


# --------------------------------------------------------------------------
# One trading cycle
# --------------------------------------------------------------------------

def run_cycle(state: dict[str, int]) -> None:
    now = datetime.now(timezone.utc)

    _, account = http_json(f"{API_BASE}/v1/account", authenticated=True)
    equity = float(account.get("equity") or 0)
    cash = float(account.get("cash") or 0)
    if equity <= 0:
        log(f"account has no equity yet; keys={sorted(account)[:10]}")
        return

    _, positions_doc = http_json(f"{API_BASE}/v1/positions", authenticated=True)
    positions = {
        item["symbol"]: item
        for item in positions_doc.get("items", [])
        if item.get("symbol") in UNIVERSE
    }
    quotes = fetch_quotes()
    if not quotes:
        log("no Kraken quotes this cycle; standing pat")
        return

    def held_value(symbol: str) -> float:
        item = positions.get(symbol) or {}
        qty = float(item.get("qty") or 0)
        quote = quotes.get(symbol)
        return qty * quote.last if quote else 0.0

    deployed = sum(held_value(symbol) for symbol in positions)
    price_line = ",".join(
        f"{symbol}:{quotes[symbol].last:g}" for symbol in sorted(quotes)
    )
    log(
        f"equity={equity:.2f} cash={cash:.2f} deployed={deployed:.2f} "
        f"({deployed / equity:.2%} of equity) prices {price_line}"
    )

    # --- exits first: flatten, stop loss, then take profit -------------
    for symbol, item in list(positions.items()):
        qty = float(item.get("qty") or 0)
        if qty <= 0 or symbol not in quotes:
            continue
        avg_entry = float(
            item.get("avg_entry_price") or item.get("average_price") or 0
        )
        ret = quotes[symbol].last / avg_entry - 1.0 if avg_entry > 0 else 0.0
        if now >= FLATTEN_AT:
            log(f"{symbol} flattening before deadline (ret={ret:+.3%})")
            place_order(state, symbol, "sell", qty=qty)
        elif ret <= STOP_LOSS:
            log(f"{symbol} stop loss hit (ret={ret:+.3%}); selling all")
            place_order(state, symbol, "sell", qty=qty)
        elif ret >= TAKE_PROFIT:
            log(f"{symbol} take profit hit (ret={ret:+.3%}); selling half")
            place_order(state, symbol, "sell", qty=qty / 2)

    if now >= FLATTEN_AT:
        log("past flatten time; no new entries")
        return

    # --- entries: momentum-gated, tightly capped tranches --------------
    for symbol, kraken_pair in UNIVERSE.items():
        if symbol not in quotes:
            continue
        if deployed >= equity * MAX_DEPLOYED:
            log("deployment cap reached; no further entries")
            break
        held = held_value(symbol)
        if held >= equity * MAX_PER_SYMBOL:
            continue
        mom = momentum_1h(kraken_pair)
        quote = quotes[symbol]
        above_vwap = bool(quote.vwap_24h and quote.last > quote.vwap_24h)
        log(
            f"  {symbol} mom1h={mom:+.4%} above_vwap24={above_vwap} "
            f"held=${held:.0f}"
        )
        if mom <= MOMENTUM_GATE:
            continue
        notional = min(
            equity * TRANCHE_FRACTION,
            equity * MAX_PER_SYMBOL - held,
            equity * MAX_DEPLOYED - deployed,
            cash * 0.5,
        )
        if notional < MIN_NOTIONAL_USD:
            continue
        place_order(state, symbol, "buy", notional=notional)
        deployed += notional
        cash -= notional


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def main() -> int:
    if not API_KEY:
        print(
            "missing API key: set CT_API_KEY or PREDICTED_API_KEY",
            file=sys.stderr,
        )
        return 1
    if len(RACE_COMMIT8) != 8:
        print(
            "missing RACE_COMMIT8: set it to the first 8 chars of the "
            "race commit SHA so orders can be tagged mf1.<commit8>.<n>",
            file=sys.stderr,
        )
        return 1

    state = load_state()
    log(
        f"cakra low-vol momentum starting; commit8={RACE_COMMIT8} "
        f"next_seq={state['seq'] + 1} flatten_at={FLATTEN_AT.isoformat()} "
        f"race_close={RACE_CLOSE.isoformat()}"
    )
    while True:
        try:
            run_cycle(state)
        except RateLimited:
            log("rate limited (429); backing off for 5 minutes")
            time.sleep(300)
        except Exception as err:  # keep the bot alive through blips
            log(f"cycle error: {type(err).__name__}: {str(err)[:300]}")
        if RUN_ONCE or datetime.now(timezone.utc) >= RACE_CLOSE:
            break
        time.sleep(POLL_INTERVAL_SEC)
    log("bot finished")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
