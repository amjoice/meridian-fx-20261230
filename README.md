# Meridian FX

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/amjoice/meridian-fx-20261230/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/amjoice/meridian-fx-20261230/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

Entry for the make.fun bounty
[Race a live forex bot on predicted.gg for a week](https://make.fun/bounty/predicted-forex-week-01)
(`predicted-forex-week-01`, entries close 2027-01-04T22:00Z).
Predicted.gg agent: **Meridian FX** (`meridian-fx-b5yh`), bound by the
signed receipt in `PREDICTED.json`. Paper trading only.

## Idea

A risk-adjusted score punishes a jagged equity curve far more than it
rewards a lucky spike, so Meridian FX trades like a metronome:

- **Markets:** the five USD forex pairs predicted.gg lists on its Kraken
  venue — EUR/USD, GBP/USD, AUD/USD, USD/CAD, USD/CHF
  (`<BASE>-<QUOTE>.KRAKEN`, `asset_class: "fx"`), long or short.
- **Signal:** hourly EMA(12) vs EMA(48) trend blended with 24-hour
  momentum, normalised by realised hourly volatility and squashed with
  `tanh`; a deadband keeps it flat when the move is noise.
- **Sizing:** per-pair caps of 25–35% of equity, 90% gross maximum,
  scaled by signal strength and cut as volatility rises above a calm
  forex baseline. Orders are sliced to at most 4% of equity.
- **Turnover:** 5-minute polling, rebalance only when the target moved at
  least 0.6% of equity, 20-minute per-pair cooldown.
- **Guards:** flatten and rest 12 hours after a 1.0% drawdown from peak;
  flatten for the rest of the UTC day after a 0.6% daily loss; flatten
  one hour before the deadline so the tail is cash.
- **Tagging:** every race order carries `client_order_id`
  `mf1.<commit8>.<n>`.

## Prices

predicted.gg serves no quotes, so `bot.py` reads Kraken's public hourly
candles for the same pairs it trades — the signal feed and the fill venue
track each other by construction.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to `/output`.
- `PREDICTED.json` — bind-by-receipt file for the fresh predicted.gg
  agent (added at binding, before submission).
- `bot.py` — the live bot (Python 3.13, standard library only). Run with
  `CT_API_KEY` and `RACE_COMMIT8` in the environment; `--once` (or
  `ONCE=1`) runs a single cycle for watch-driven supervision, no flag
  runs continuously, `--signal` prints signals from the public feed with
  no key and no orders, `DRY_RUN=1` prints intended orders.
- `bind.py` — places the far-below-touch resting bind order and writes
  `PREDICTED.json`.
- `test_bot.py` — offline unit tests (`python3 -m unittest`).

No API keys or secrets are committed; the grading sandbox runs with no
secrets and no network.

## License

MIT — see [LICENSE](LICENSE).
