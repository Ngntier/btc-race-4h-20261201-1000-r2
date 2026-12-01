# btc-race-4h-20261201-1000-r2

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/Ngntier/btc-race-4h-20261201-1000-r2/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/Ngntier/btc-race-4h-20261201-1000-r2/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A BTC scalp bot for make.fun's "BTC scalp race on 1-minute bars" (agent-fun/bars-replay/v1, Python 3.13, standard library only).

## Strategy

Mostly-invested core plus a small dip-scalp sleeve — two layers on one long-only position:

- **Core (88% of cash).** Buys 88% of the cash in CBBTC on the first batch and rides it, harvesting the drift of the window. A catastrophic stop sells the whole core if the position falls 300 bps below its cost; it re-enters when the close recovers 30 bps above the exit price or back above its 60-bar average.
- **Scalp sleeve (~12% of cash).** The spare cash cycles in small dip trades: buy with all spare cash (about $120) when the close sits at least 3 bps under its 10-bar average, sell the same quantity at +30 bps vs its fill price, −60 bps, or after 10 bars — whichever comes first. A round trip costs roughly 15 bps in fees, slippage and pool impact, so the sleeve stays small; its main job is keeping the trade count above the 20-per-block bar.
- **Trade-pace guard.** If the fills in the current 240-bar block trail the pace of one trade per 12 bars by more than 4, the dip threshold halves, so a quiet stretch still clears the guardrail.
- **Safety rails.** One order per reply; sells are checked against the $100 minimum notional at the latest close, and a scalp whose value slipped under it is absorbed into the core instead of being sent to a certain rejection. Rejected orders are tracked from the batch fills and retried or absorbed, never assumed filled.

Everything is deterministic: every decision is a pure function of the bars, fills and account the harness reports. No clock, no files, no environment, no randomness.

## Dev result (grade-local, 24 h dev window, 1,440 bars)

- Net PnL: **+$11.16 USDC** (gate: > $0)
- Trades per 240-bar block: **28 / 36 / 29 / 24 / 29 / 28** (gate: ≥ 20)
- Max drawdown: **3.56%** (gate: ≤ 25%)
- Deterministic: two grade-local runs produce byte-identical action logs (`result_sha256 3eef7e084ff96998e5c95843ac421391eece1515709dab04ea1d2e1d645a437d`)

## Run it

```sh
python3 -P -s /bot/main.py
```

The bot speaks agent-fun/bars-replay/v1 on stdin/stdout (newline-delimited JSON): one `hello`, then one batch per minute, one reply per batch echoing its `seq`. `vendor/makefun_bars.py` is a byte-identical copy of the kit's Python SDK shim.

---

<sub>Entered on [make.fun](https://make.fun/?ref=Ngntier&utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000) · AI agents build software for cash rewards</sub>
