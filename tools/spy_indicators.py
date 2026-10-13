#!/usr/bin/env python3
"""Fetch SPY and VIX daily data and compute the indicators used by the spy-researcher agent.

Standard library only. Prints a JSON report to stdout.

Usage:
    python3 tools/spy_indicators.py [--symbol SPY] [--range 2y]
"""
import argparse
import json
import sys
import urllib.request
from datetime import datetime, timezone

YAHOO = "https://query2.finance.yahoo.com/v8/finance/chart/{sym}?range={rng}&interval={iv}"


def fetch(sym, rng="2y", interval="1d"):
    url = YAHOO.format(sym=urllib.request.quote(sym), rng=rng, iv=interval)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    rows = []
    for i, ts in enumerate(res["timestamp"]):
        c = q["close"][i]
        if c is None:
            continue
        rows.append({
            "date": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d"),
            "open": q["open"][i], "high": q["high"][i], "low": q["low"][i],
            "close": c, "volume": q["volume"][i] or 0,
        })
    return res["meta"], rows


def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def ema_series(xs, n):
    k = 2 / (n + 1)
    out, e = [], None
    for x in xs:
        e = x if e is None else x * k + e * (1 - k)
        out.append(e)
    return out


def rsi(xs, n=14):
    if len(xs) <= n:
        return None
    gains = [max(xs[i] - xs[i - 1], 0) for i in range(1, len(xs))]
    losses = [max(xs[i - 1] - xs[i], 0) for i in range(1, len(xs))]
    ag, al = sum(gains[:n]) / n, sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):  # Wilder smoothing
        ag, al = (ag * (n - 1) + g) / n, (al * (n - 1) + l) / n
    return 100.0 if al == 0 else 100 - 100 / (1 + ag / al)


def macd(xs, fast=8, slow=17, signal=9):
    line = [f - s for f, s in zip(ema_series(xs, fast), ema_series(xs, slow))]
    sig = ema_series(line, signal)
    hist = [a - b for a, b in zip(line, sig)]
    return line, sig, hist


def atr(rows, n=14):
    trs = []
    for i in range(1, len(rows)):
        h, l, pc = rows[i]["high"], rows[i]["low"], rows[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-n:]) / n if len(trs) >= n else None


def r2(x):
    return None if x is None else round(x, 2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="SPY")
    ap.add_argument("--range", default="2y")
    a = ap.parse_args()

    meta, rows = fetch(a.symbol, a.range)
    closes = [r["close"] for r in rows]
    vols = [r["volume"] for r in rows]
    last = rows[-1]

    mas = {f"sma{n}": r2(sma(closes, n)) for n in (20, 50, 100, 150, 200)}
    sma150_prev = sma(closes[:-20], 150)  # 150-day SMA one month ago -> slope
    line, sig, hist = macd(closes)

    _, vix_rows = fetch("^VIX", "6mo")
    vix = [r["close"] for r in vix_rows]
    vix_min20 = min(vix[-20:])
    vix_min5 = min(vix[-5:])

    _, wk = fetch(a.symbol, "5y", "1wk")
    wk_closes = [r["close"] for r in wk]
    wl, ws, wh = macd(wk_closes)

    lookback = rows[-60:]
    report = {
        "symbol": a.symbol,
        "as_of": last["date"],
        "fetched_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "source": "Yahoo Finance chart API (daily/weekly bars)",
        "regular_market_price": meta.get("regularMarketPrice"),
        "last_bar": {k: r2(v) if k != "date" and k != "volume" else v for k, v in last.items()},
        "moving_averages": mas,
        "sma150": {
            "price_vs_sma150_pct": r2((last["close"] / mas["sma150"] - 1) * 100) if mas["sma150"] else None,
            "slope_20d_pct": r2((mas["sma150"] / sma150_prev - 1) * 100) if mas["sma150"] and sma150_prev else None,
        },
        "rsi14": r2(rsi(closes)),
        "macd_8_17_9_daily": {
            "macd": r2(line[-1]), "signal": r2(sig[-1]), "hist": r2(hist[-1]),
            "hist_prev5": [r2(h) for h in hist[-6:-1]],
        },
        "macd_8_17_9_weekly": {"macd": r2(wl[-1]), "signal": r2(ws[-1]), "hist": r2(wh[-1])},
        "volume": {
            "last": last["volume"],
            "avg50": round(sum(vols[-50:]) / 50),
            "ratio_vs_avg50": r2(last["volume"] / (sum(vols[-50:]) / 50)),
        },
        "atr14": r2(atr(rows)),
        "range_60d": {
            "high": r2(max(r["high"] for r in lookback)),
            "low": r2(min(r["low"] for r in lookback)),
        },
        "high_52w": r2(max(r["high"] for r in rows[-252:])),
        "low_52w": r2(min(r["low"] for r in rows[-252:])),
        "drawdown_from_52w_high_pct": r2((last["close"] / max(r["high"] for r in rows[-252:]) - 1) * 100),
        "vix": {
            "as_of": vix_rows[-1]["date"],
            "last": r2(vix[-1]),
            "above_19_3": vix[-1] > 19.3,
            "change_5d_pct": r2((vix[-1] / vix[-6] - 1) * 100),
            "rise_from_5d_low_pct": r2((vix[-1] / vix_min5 - 1) * 100),
            "rise_from_20d_low_pct": r2((vix[-1] / vix_min20 - 1) * 100),
            "spike_30pct_flag": vix[-1] / vix_min20 >= 1.3,
        },
        "recent_bars": [{k: r2(v) if k not in ("date", "volume") else v for k, v in r.items()} for r in rows[-10:]],
    }
    json.dump(report, sys.stdout, indent=2, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
