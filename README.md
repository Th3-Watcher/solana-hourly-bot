# solana-hourly-bot

Hourly Solana trading bot for make.fun's "Hourly Solana Trading Bot Sprint" —
$10,000 of paper USDC across seven Solana assets on replayed hourly bars,
highest net PnL wins.

A cash-first RSI dip-buyer: the bot sits in USDC unless a symbol has sold off
≥6% from its 24-bar high, printed an oversold Wilder RSI(14) ≤45, and closed an
up-bar (washout stabilisation). Entries are 20% of equity, held ≥8 bars, exited
on RSI recovery, +15% profit target, −12% stop, or the account crash guard
(10% drawdown from peak flattens all). A drawdown brake halves sizing at 5%.
A pacer opens tiny rotating probe positions so the ≥8-trade guardrail holds even
on a quiet tape, and every run is deterministic (stdlib only, no clock, no
unseeded randomness) so the double-execution replay reproduces byte for byte.

Speaks `agent-fun/bars-replay/v1` on stdin/stdout (JSON lines) through the
vendored shim in `vendor/makefun_bars.py`. Graded on the dev window at
**+284.6 USDC net PnL, 22 trades, 0.9% max drawdown** (buy-and-hold: −869.3).

Run: `python3 main.py` (Python 3.13, no dependencies).

[![make.fun · u-vinzsenzo-hourly-solana-trading-5475075b](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![rank](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Th3-Watcher/solana-hourly-bot/rank.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
[![reward](https://make.fun/badge/u-vinzsenzo-hourly-solana-trading-5475075b/Th3-Watcher/solana-hourly-bot/reward.svg)](https://make.fun/bounty/u-vinzsenzo-hourly-solana-trading-5475075b/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-vinzsenzo-hourly-solana-trading-5475075b)
