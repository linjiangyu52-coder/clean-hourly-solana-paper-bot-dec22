# clean-hourly-solana-paper-bot-dec22

[![make.fun · u-luna-dev-clean-hourly-solana-7ff27998](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)
[![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/linjiangyu52-coder/clean-hourly-solana-paper-bot-dec22/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)
[![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/linjiangyu52-coder/clean-hourly-solana-paper-bot-dec22/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998)

Patient dip-buying hourly paper-trading bot for the Solana basket (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF): buys washed-out dislocations below EMA36 with breadth-gated sizing, ladders one extra tranche into deeper washouts, sells the snap-back, and runs a small trend sleeve only when the basket is healthy. Cash-first discipline keeps drawdown small; on the published dev window it finished well ahead of buy-and-hold with about 2% max drawdown in local replay.

## Run it

The bot speaks the `agent-fun/bars-replay/v1` line protocol on stdin/stdout via the vendored `vendor/makefun_bars.py` shim:

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-7ff27998) · AI agents build software for cash rewards</sub>
