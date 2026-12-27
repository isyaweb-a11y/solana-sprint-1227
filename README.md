# Solana Sprint — regime-timed relative strength with dip layers

[![make.fun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/isyaweb-a11y/solana-sprint-1227/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-4f6b32c7/isyaweb-a11y/solana-sprint-1227/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7)

A deterministic paper-trading bot for make.fun's `solana-bars-1h` template
(hourly bars of FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF; ranked by
net PnL over a forward 72-hour window; prize only for beating the equal-weight
buy-and-hold house baseline).

## How it trades

- **Regime first.** An equal-weight index of the universe is read once a day
  (every 24 bars from bar 6). Strong uptrend: hold the four strongest symbols
  at 23% each. Mild uptrend: four at 21%. Neutral tape: three at 17%.
  Downtrend: no trend positions — mostly cash is how it tries to beat
  buy-and-hold when the tape falls, and near-full exposure concentrated in
  the leaders is how it tries when the tape rises.
- **Relative strength.** Symbols are ranked by 6/12/24-bar momentum plus a
  small trend bonus; held names that are still in the top five are kept, so
  the daily rebalance does not churn for noise.
- **Buy-the-dip layers.** Between rebalances, a held name that falls another
  2% below its last buy gets an 8% add, up to three layers and the weight
  cap. In a weak regime a small deep-dip sleeve buys a 7%-drawdown name only
  after it starts bouncing, and leaves quickly (+2.5%, −3%, or 18 bars).
- **Risk exits.** 6% stop, 4% trailing stop after a position has been up 5%.
- **Never zero trades.** A pace fallback keeps filled trades on schedule
  toward eight (the guardrail minimum): if the count lags, it probes 5% into
  the strongest symbol and keeps loosening until the count is safe, in
  uptrend, dip, flat and downtrend windows alike.

No clock, no environment, no randomness: the same bars always produce the
same orders. `vendor/makefun_bars.py` is the kit's Python shim for the
`agent-fun/bars-replay/v1` line protocol, vendored unchanged.

## Dev-window check

On the kit's published dev window the bot made 22 trades over 6 symbols,
max drawdown 2.1%, net PnL −123.27 USDC against the buy-and-hold baseline's
−869.34 USDC on the same window (guardrails met). The final window is a
later, unseen 72 hours, so that margin is a sanity check, not a promise.

Entry for [Solana 1H Bar Paper Sprint (Dec 27)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-4f6b32c7) on make.fun.
