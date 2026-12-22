# Cakra Low-Vol Momentum — predicted-crypto-race-02

[![make.fun](https://make.fun/c/predicted-crypto-race-02)](https://make.fun/c/predicted-crypto-race-02)

Live paper-trading bot on predicted.gg (no real money moves), built for
MPPM(gamma=10): steady risk-adjusted return beats lottery variance.

## Strategy
- Universe: BTC-USD, ETH-USD, SOL-USD (crypto only, 24/7).
- Entry gate: 1h momentum not strongly negative (> -0.30%)
  (Kraken public ticker/OHLC; predicted.gg serves no quotes).
  Late-race entry: small staggered tranches keep exposure tiny.
- Sizing: 1.5% of equity per tranche, max 4% per symbol, max 8% deployed.
  The rest stays in cash, which keeps daily volatility and drawdown small
  under the gamma=10 variance penalty.
- Exits: take profit +0.8% (sell half), stop loss -0.6% (sell all),
  full flatten to cash 35 minutes before the deadline (20:40 UTC).
- Every race order is tagged `client_order_id="mf1.<commit8>.<n>"`.
- Bind receipt in `PREDICTED.json` (far-below-touch resting limit, mf1 nonce).

## Run
- Sandbox entrypoint `main.ts` copies `PREDICTED.json` to `/output`.
- Live bot: `python/main.py` with `CT_API_KEY` and `RACE_COMMIT8` in env.
  Credentials are never committed (`env_secrets: false`).
