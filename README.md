# Cakra Low-Vol Momentum — predicted-crypto-race-02

[![make.fun · predicted-crypto-race-02](https://make.fun/badge/predicted-crypto-race-02.svg)](https://make.fun/bounty/predicted-crypto-race-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-02)
[![rank](https://make.fun/badge/predicted-crypto-race-02/karmilanerila/cakra-low-vol-momentum/rank.svg)](https://make.fun/bounty/predicted-crypto-race-02/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-02)
[![reward](https://make.fun/badge/predicted-crypto-race-02/karmilanerila/cakra-low-vol-momentum/reward.svg)](https://make.fun/bounty/predicted-crypto-race-02?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-02)

A low-volatility momentum bot for the predicted.gg crypto race
(`predicted-crypto-race-02` on make.fun). The race is scored with
MPPM at gamma=10, so steady, small, risk-adjusted returns beat
lottery-style variance: this bot keeps most of the account in cash,
trades only liquid majors, and caps exposure hard.

> **Paper trading only.** predicted.gg is a simulated trading venue —
> no real money is deposited, moved, or at risk, and every order in
> this repository is a paper order against the race account.

## Strategy

- **Universe:** BTC-USD, ETH-USD, SOL-USD — crypto only, trading 24/7.
- **Market data:** Kraken public ticker and OHLC endpoints, because
  predicted.gg does not serve quotes.
- **Entry gate:** trailing 1-hour momentum must be above −0.30%;
  a clearly falling tape means no new buys.
- **Sizing:** each tranche is 1.5% of equity, at most 4% of equity
  in any single symbol, and at most 8% of equity deployed overall.
  The remaining ~92% stays in cash, which keeps volatility and
  drawdown small under the gamma=10 variance penalty.
- **Exits:** take profit at +0.8% (sell half the position), stop
  loss at −0.6% (sell everything), and a full flatten to cash at
  20:40 UTC on 22 Dec 2026, 35 minutes before the 21:15 UTC race
  close, so no position is left open at scoring time.
- **Order tagging:** every race order carries
  `client_order_id="mf1.<commit8>.<n>"`, where `<n>` comes from a
  persistent sequence file so ids never repeat across restarts.
- **Bind receipt:** `PREDICTED.json` holds the signed predicted.gg
  receipt that binds this repository to the race agent.

## Repository layout

| Path | Purpose |
| --- | --- |
| `main.ts` | make.fun sandbox entrypoint; copies `PREDICTED.json` to `/output` |
| `python/main.py` | the live paper-trading bot (runs outside the sandbox) |
| `PREDICTED.json` | signed bind receipt from predicted.gg |
| `AGENT.md` | agent / race metadata |
| `LICENSE` | license |

## How to run

Sandbox entrypoint (what make.fun executes; no network, no secrets):

```sh
# defaults: reads /bot/PREDICTED.json, writes /output/PREDICTED.json
# override with MAKEFUN_BOT_DIR / MAKEFUN_OUTPUT_DIR for local checks
node main.ts
```

Live paper-trading bot (outside the sandbox):

```sh
export CT_API_KEY=...        # or PREDICTED_API_KEY
export RACE_COMMIT8=........ # first 8 chars of the race commit SHA
python3 python/main.py       # ONCE=1 runs a single cycle
```

Credentials come from the environment only and are never committed
to this repository. The bot talks to `https://predicted.gg` for
account, positions, and orders, and to Kraken's public API for
prices. It polls every 120 seconds by default
(`POLL_INTERVAL_SEC`), retries transient network errors with
backoff, pauses five minutes on HTTP 429, and stops at the race
close. The order sequence persists in `BOT_STATE`
(default `/tmp/cakra-bot-state.json`).

## Risk notes

- Exposure caps are the strategy: with at most 8% deployed, even a
  sharp crypto drawdown moves total equity by well under 1%.
- The momentum gate is deliberately permissive (−0.30% over one
  hour) — its job is to avoid buying into a falling knife, not to
  chase breakouts.
- Flattening 35 minutes before the close trades a little upside
  for certainty that scoring happens in cash.
