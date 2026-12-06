# Strategy: BTC Ledger keeper

The score is the final BTC times one minus the worst drawdown of the equity curve, and an entry with no
filled trade ranks below every entry that traded. So the bot has two jobs, in this order: do not give BTC
back, and be invested when the alt/BTC ratios genuinely trend up. Fees are 0.3% per trade and every trade
is at least 20% of total holdings, so churn is the enemy: the kit's own momentum baseline trades 440 times
on the practice window and keeps only about 0.79 BTC.

## What the bot tracks

The bot keeps an exact internal copy of the ledger in integer pBTC arithmetic — BTC balance, per-asset
quantities, waiting orders and their fill rules (an order fills at the open of the asset's next candle, or
not at all when that candle is missing) — so at every line it knows its own holdings, equity and filled
trade count. Per asset it also tracks the closes, an 8-candle and a 32-candle EMA, and the 32-candle EMA's
slope over its last 8 candles.

## Entries

A position opens only when all of these hold for that asset:

- the close is above the slow (32-candle) EMA and the fast (8-candle) EMA is above the slow EMA;
- the slow EMA itself is rising (positive slope over its last 8 candles), which keeps the bot out of the
  long, shallow sags where price hovers over a flat EMA while bleeding;
- the close breaks the highest close of the previous 40 candles (a 10-hour Donchian breakout).

One position targets 34% of total holdings, all positions together stay under 95%, and a buy is reduced to
what the BTC balance covers after the buys still waiting to fill. No new position opens after step 272 of
288. If a window somehow produced no filled trade by step 235, the bot takes one small 20% safety trade
(on a show of strength, or on any candle from step 262) so the entry clears the one-trade bar; on a
perfectly flat practice-shaped window that costs about 0.12% in fees instead of ranking below every trader.

## Exits

A position is sold in full when the regime breaks — the close and the fast EMA both back under the slow
EMA — or when the close falls 8% under the position's peak mark. Nothing faster: shallow pullbacks inside
a rising regime are held, which is what keeps the trade count (17 on the practice window) and the fee drag
low.

## Practice-window result

On the kit's frozen practice window (2026-12-01 to 2026-12-04, 288 steps), replayed with the harness's own
arithmetic: final 1.054014 BTC, worst drawdown 2.73%, score 1.025200 BTC over 17 filled trades. The hold
baseline keeps 1.000000 BTC with no drawdown but no trade (below the bar); the momentum baselines finish at
0.787967 BTC with a 21.20% worst drawdown (score 0.620892). The same bot on synthetic stress windows stays
near 1.00 in a steady 13% decline (0.9934) and captures most of a steady 13% rally (1.1487); its weak case
is a choppy, mean-reverting downtrend (0.9150 on the practice window mirrored), where counter-rallies trigger
breakouts that fail.

Everything is a deterministic function of the candle lines seen so far: no randomness, no clock, no network,
standard library only.
