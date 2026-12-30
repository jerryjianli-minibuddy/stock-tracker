"""Build data/alert_plan.json — the swing-ladder price alerts to keep in Robinhood.

Runs after refresh.py + synthesize_pillars.py. A scheduled Claude task reads
this file each weekday afternoon and reconciles Robinhood price alerts with it
(create / move / pause), tracking the alert ids in data/ladder_alerts.json.

Buy alerts  — every tier of a ticker whose ladder passes BOTH gates:
              pillars_passed >= MIN_PILLARS and ladder_rr >= MIN_RR.
Sell alerts — listed for every ticker as `sell_candidates`; the sync task only
              turns them on for tickers actually held in the Robinhood account.
Pinned      — fixed alerts from data/pinned_alerts.json (buy, sell or exit).
              Always on: they are appended to `buy_alerts`, the list the sync
              keeps enabled, and replace the automatic ladder for that symbol.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_PILLARS = 4
MIN_RR = 2.5


def build_plan() -> dict:
    tickers = json.loads((ROOT / "data/tickers.json").read_text())
    snaps = json.loads((ROOT / "data/snapshots.json").read_text())["data"]

    pin_file = ROOT / "data/pinned_alerts.json"
    pinned = json.loads(pin_file.read_text())["alerts"] if pin_file.exists() else []
    pinned_symbols = {p["symbol"] for p in pinned}

    buys, sells, skipped = [], [], []
    for t in tickers:
        sym = t["ticker"]
        if sym in pinned_symbols:
            skipped.append({"ticker": sym, "reason": "pinned levels used instead"})
            continue
        s = snaps.get(sym) or {}
        buy_ladder, sell_ladder = s.get("buy_ladder"), s.get("sell_ladder")
        if not buy_ladder or not sell_ladder:
            skipped.append({"ticker": sym, "reason": "no ladder data"})
            continue
        if s.get("price") is None or not all(
            isinstance(t_.get("price"), (int, float)) and math.isfinite(t_["price"])
            for t_ in buy_ladder + sell_ladder
        ):
            skipped.append({"ticker": sym, "reason": "no price data"})
            continue
        pillars = t.get("pillars_passed") or 0
        rr = s.get("ladder_rr")
        ctx = {
            "price": s.get("price"),
            "pillars": pillars,
            "rr": rr,
            "avg_buy": s.get("ladder_avg_buy"),
            "stop": s.get("ladder_stop"),
        }
        for i, tier in enumerate(sell_ladder, 1):
            sells.append({"key": f"{sym}:sell:{i}", "symbol": sym, "condition_type": "price_above",
                          "threshold": f"{tier['price']:.2f}", "basis": tier["basis"], **ctx})
        if pillars < MIN_PILLARS:
            skipped.append({"ticker": sym, "reason": f"pillars {pillars}/5 < {MIN_PILLARS}"})
            continue
        if rr is None or rr < MIN_RR:
            skipped.append({"ticker": sym, "reason": f"R:R {rr} < {MIN_RR}"})
            continue
        for i, tier in enumerate(buy_ladder, 1):
            buys.append({"key": f"{sym}:buy:{i}", "symbol": sym, "condition_type": "price_below",
                         "threshold": f"{tier['price']:.2f}", "basis": tier["basis"], **ctx})

    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "rules": {"min_pillars": MIN_PILLARS, "min_rr": MIN_RR},
        "ticker_count": len(tickers),
        "buy_alerts": buys + pinned,
        "sell_candidates": sells,
        "skipped_for_buy": skipped,
    }


def main() -> None:
    plan = build_plan()
    no_price = [x["ticker"] for x in plan["skipped_for_buy"] if x["reason"] == "no price data"]
    # Flag a broken refresh so the alert sync leaves Robinhood alone instead of
    # pausing every buy alert because the prices came back blank.
    plan["data_ok"] = len(no_price) * 2 <= plan["ticker_count"]
    if no_price:
        print(f"WARNING: no price data for {', '.join(no_price)}")
    text = json.dumps(plan, indent=2) + "\n"
    for p in ("data/alert_plan.json", "docs/data/alert_plan.json"):
        (ROOT / p).write_text(text)
    names = sorted({b["symbol"] for b in plan["buy_alerts"]})
    print(f"Alert plan: {len(plan['buy_alerts'])} always-on alerts ({', '.join(names) or 'none'}), "
          f"{len(plan['sell_candidates'])} sell candidates")


if __name__ == "__main__":
    main()
