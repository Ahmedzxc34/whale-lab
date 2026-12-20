#!/usr/bin/env python3
"""
Whale Titan — MEGA QUANT LAB (Max-Core Stress Edition)
Squeezes all CPU cores on 12 months of 1h + 15m Binance historical data:
1) 24 Coins x 12 Months x Multi-TF (60m & 15m) Walk-Forward Optimization (96 combos/coin)
2) Hour-of-Day (UTC) + Day-of-Week Edge Matrix
3) 50,000-Run Monte Carlo Stress Test ($2 -> $50 -> $100 across 3 risk profiles)
4) Top 10 Pairs Trading Correlation Matrix
5) Exports ready-to-use `render_config.json` + `mega_report.md` for GitHub!
"""
import concurrent.futures
import csv
import datetime
import io
import json
import math
import os
import random
import sys
import time
import urllib.request
import zipfile

COINS = [
    "SOLUSDT", "XRPUSDT", "DOGEUSDT", "SUIUSDT", "ADAUSDT",
    "LINKUSDT", "AVAXUSDT", "TONUSDT", "NEARUSDT", "LTCUSDT",
    "DOTUSDT", "AAVEUSDT", "UNIUSDT", "BNBUSDT", "APTUSDT",
    "ARBUSDT", "OPUSDT", "INJUSDT", "SEIUSDT", "TIAUSDT",
    "WIFUSDT", "1000PEPEUSDT", "FETUSDT", "ONDOUSDT",
]
MONTHS_1H = 12
MONTHS_15M = 4
FEE_LIMIT = 0.0004
FEE_MARKET = 0.0011


def last_completed_months(n: int):
    now = datetime.datetime.now(datetime.timezone.utc)
    y, m = now.year, now.month
    out = []
    for _ in range(n):
        m -= 1
        if m == 0:
            m = 12
            y -= 1
        out.append((y, m))
    out.reverse()
    return out


def fetch_month_klines(sym: str, interval: str, y: int, m: int):
    ym = f"{y:04d}-{m:02d}"
    urls = [
        f"https://data.binance.vision/data/futures/um/monthly/klines/{sym}/{interval}/{sym}-{interval}-{ym}.zip",
        f"https://data.binance.vision/data/spot/monthly/klines/{sym}/{interval}/{sym}-{interval}-{ym}.zip",
    ]
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "WhaleMegaLab/2.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                text = zf.read(zf.namelist()[0]).decode("utf-8", errors="ignore")
            bars = []
            for row in csv.reader(io.StringIO(text)):
                if not row or not row[0].strip().isdigit():
                    continue
                ts = int(row[0])
                if ts > 10**14:
                    ts //= 1000
                bars.append((ts, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])))
            if bars:
                return bars
        except Exception:
            continue
    return []


def fetch_coin_tf(args):
    sym, interval, months = args
    seen = {}
    for y, m in months:
        for b in fetch_month_klines(sym, interval, y, m):
            seen[b[0]] = b
    return sym, interval, [seen[k] for k in sorted(seen.keys())]


def precompute(bars):
    n = len(bars)
    closes = [b[4] for b in bars]
    highs = [b[2] for b in bars]
    lows = [b[3] for b in bars]

    def ema(vals, p):
        k = 2.0 / (p + 1.0)
        out = [vals[0]] * len(vals)
        for i in range(1, len(vals)):
            out[i] = vals[i] * k + out[i - 1] * (1.0 - k)
        return out

    e9, e21, e50, e200 = ema(closes, 9), ema(closes, 21), ema(closes, 50), ema(closes, 200)

    rsi = [50.0] * n
    gains, losses = [0.0] * n, [0.0] * n
    for i in range(1, n):
        d = closes[i] - closes[i - 1]
        if d > 0:
            gains[i] = d
        else:
            losses[i] = -d
    ag, al = sum(gains[1:15]) / 14.0, sum(losses[1:15]) / 14.0
    for i in range(14, n):
        if i > 14:
            ag = (ag * 13.0 + gains[i]) / 14.0
            al = (al * 13.0 + losses[i]) / 14.0
        rsi[i] = 100.0 - (100.0 / (1.0 + (ag / max(al, 1e-12))))

    tr, pdm, ndm = [0.0] * n, [0.0] * n, [0.0] * n
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        up, dn = highs[i] - highs[i - 1], lows[i - 1] - lows[i]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        ndm[i] = dn if (dn > up and dn > 0) else 0.0

    atr, adx = [0.0] * n, [0.0] * n
    sm_tr, sm_p, sm_n = sum(tr[1:15]), sum(pdm[1:15]), sum(ndm[1:15])
    dx_list = []
    for i in range(14, n):
        if i > 14:
            sm_tr = sm_tr - (sm_tr / 14.0) + tr[i]
            sm_p = sm_p - (sm_p / 14.0) + pdm[i]
            sm_n = sm_n - (sm_n / 14.0) + ndm[i]
        atr[i] = sm_tr / 14.0
        pdi = 100.0 * sm_p / max(sm_tr, 1e-12)
        ndi = 100.0 * sm_n / max(sm_tr, 1e-12)
        dx = 100.0 * abs(pdi - ndi) / max(pdi + ndi, 1e-12)
        dx_list.append(dx)
        if len(dx_list) == 14:
            adx[i] = sum(dx_list) / 14.0
        elif len(dx_list) > 14:
            adx[i] = (adx[i - 1] * 13.0 + dx) / 14.0

    return {"e9": e9, "e21": e21, "e50": e50, "e200": e200, "rsi": rsi, "atr": atr, "adx": adx}


def simulate(bars, ind, start_idx, end_idx, be_pct, exit_mode, adx_min, entry_style, rr_tp1, max_hold=18):
    e9, e21, e50, e200 = ind["e9"], ind["e21"], ind["e50"], ind["e200"]
    rsi, atr, adx = ind["rsi"], ind["atr"], ind["adx"]
    equity = peak = 100.0
    max_dd = 0.0
    wins = bes = losses = 0
    gw = gl = 0.0
    r_events = []  # (net_r, utc_hour, weekday)

    i = max(205, start_idx)
    fee_rt = FEE_LIMIT if entry_style == "LIMIT_PB" else FEE_MARKET

    while i < end_idx - 2:
        c, a = bars[i][4], atr[i]
        if a <= 0 or adx[i] < adx_min:
            i += 1
            continue

        side = None
        if c > e200[i] and e9[i] > e21[i] > e50[i] and 42.0 <= rsi[i] <= 66.0 and bars[i][4] > bars[i][1]:
            side = "LONG"
        elif c < e200[i] and e9[i] < e21[i] < e50[i] and 34.0 <= rsi[i] <= 58.0 and bars[i][4] < bars[i][1]:
            side = "SHORT"

        if not side:
            i += 1
            continue

        sl_dist = max(a * 1.45, c * 0.0065)
        if entry_style == "LIMIT_PB":
            pb = min(a * 0.25, c * 0.0022)
            entry = c - pb if side == "LONG" else c + pb
            filled_at = None
            for k in (i + 1, i + 2):
                if k >= end_idx:
                    break
                if (side == "LONG" and bars[k][3] <= entry) or (side == "SHORT" and bars[k][2] >= entry):
                    filled_at = k
                    break
            if filled_at is None:
                i += 1
                continue
            j = filled_at
        else:
            entry = c
            j = i + 1

        sl = entry - sl_dist if side == "LONG" else entry + sl_dist
        tp1 = entry + sl_dist * rr_tp1 if side == "LONG" else entry - sl_dist * rr_tp1
        tp2 = entry + sl_dist * (rr_tp1 * 1.75) if side == "LONG" else entry - sl_dist * (rr_tp1 * 1.75)
        be_lvl = entry + (tp1 - entry) * (be_pct / 100.0)
        be_sl = entry * (1.0012 if side == "LONG" else 0.9988)

        dt_obj = datetime.datetime.fromtimestamp(bars[j][0] / 1000.0, tz=datetime.timezone.utc)
        be_active = tp1_hit = False
        r_res = 0.0

        for k in range(j, min(end_idx, j + max_hold)):
            hi, lo = bars[k][2], bars[k][3]
            if side == "LONG":
                if lo <= sl:
                    r_res = (0.5 * rr_tp1 + 0.5 * ((sl - entry) / sl_dist)) if tp1_hit else ((sl - entry) / sl_dist)
                    j = k
                    break
                if (not be_active) and be_pct < 100 and hi >= be_lvl:
                    be_active = True
                    sl = max(sl, be_sl)
                if (not tp1_hit) and hi >= tp1:
                    if exit_mode == "FULL_TP1":
                        r_res = rr_tp1
                        j = k
                        break
                    tp1_hit = True
                    sl = max(sl, be_sl)
                if tp1_hit and hi >= tp2:
                    r_res = 0.5 * rr_tp1 + 0.5 * (rr_tp1 * 1.75)
                    j = k
                    break
            else:
                if hi >= sl:
                    r_res = (0.5 * rr_tp1 + 0.5 * ((entry - sl) / sl_dist)) if tp1_hit else ((entry - sl) / sl_dist)
                    j = k
                    break
                if (not be_active) and be_pct < 100 and lo <= be_lvl:
                    be_active = True
                    sl = min(sl, be_sl)
                if (not tp1_hit) and lo <= tp1:
                    if exit_mode == "FULL_TP1":
                        r_res = rr_tp1
                        j = k
                        break
                    tp1_hit = True
                    sl = min(sl, be_sl)
                if tp1_hit and lo <= tp2:
                    r_res = 0.5 * rr_tp1 + 0.5 * (rr_tp1 * 1.75)
                    j = k
                    break
        else:
            cl = bars[min(end_idx - 1, j + max_hold - 1)][4]
            rem_r = ((cl - entry) / sl_dist) if side == "LONG" else ((entry - cl) / sl_dist)
            r_res = (0.5 * rr_tp1 + 0.5 * rem_r) if tp1_hit else rem_r
            j = min(end_idx - 1, j + max_hold - 1)

        net_r = r_res - (fee_rt / max(sl_dist / entry, 1e-6))
        r_events.append((net_r, dt_obj.hour, dt_obj.weekday()))
        equity *= max(0.01, 1.0 + net_r * 0.02)
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak * 100.0
        if dd > max_dd:
            max_dd = dd

        if net_r > 0.15:
            wins += 1
            gw += net_r
        elif net_r < -0.15:
            losses += 1
            gl += abs(net_r)
        else:
            bes += 1
        i = j + 1

    tot = wins + bes + losses
    pf = round(gw / max(gl, 1e-6), 2) if gl > 0 else (9.99 if gw > 0 else 0.0)
    wr = round((wins / max(wins + losses, 1)) * 100.0, 1) if (wins + losses) else 0.0
    return {
        "trades": tot, "wins": wins, "bes": bes, "losses": losses,
        "wr": wr, "pf": pf, "ret_pct": round(equity - 100.0, 2), "max_dd": round(max_dd, 2),
        "r_events": r_events,
    }


def mega_worker(args):
    sym, interval, bars = args
    if len(bars) < 700:
        return {"symbol": sym, "tf": interval, "error": f"bars={len(bars)}"}
    ind = precompute(bars)
    split = int(len(bars) * 0.65)
    max_hold = 18 if interval == "1h" else 24

    combos = []
    for be_pct in (50, 75, 100):
        for exit_mode in ("FULL_TP1", "RUNNER"):
            for adx_min in (14.0, 16.0, 20.0, 24.0):
                for entry_style in ("LIMIT_PB", "MARKET_CLOSE"):
                    for rr in (1.8, 2.2):
                        r_tr = simulate(bars, ind, 205, split, be_pct, exit_mode, adx_min, entry_style, rr, max_hold)
                        if r_tr["trades"] >= 10:
                            sc = r_tr["pf"] * math.log(max(2, r_tr["trades"])) - (r_tr["max_dd"] * 0.07)
                            combos.append((sc, (be_pct, exit_mode, adx_min, entry_style, rr), r_tr))

    if not combos:
        return {"symbol": sym, "tf": interval, "error": "no_combos"}
    combos.sort(key=lambda x: x[0], reverse=True)
    _, cfg, tr_res = combos[0]
    be_pct, exit_mode, adx_min, entry_style, rr = cfg
    oos = simulate(bars, ind, split, len(bars), be_pct, exit_mode, adx_min, entry_style, rr, max_hold)

    tail_c = [b[4] for b in bars[-720:]] if interval == "1h" else []
    return {
        "symbol": sym, "tf": interval, "bars": len(bars),
        "best_cfg": {"be": be_pct, "exit": exit_mode, "adx": adx_min, "entry": entry_style, "rr": rr},
        "train": {k: v for k, v in tr_res.items() if k != "r_events"},
        "oos": {k: v for k, v in oos.items() if k != "r_events"},
        "oos_events": oos["r_events"],
        "tail_closes": tail_c,
    }


def monte_carlo_stress(r_vals, runs=50000, trades=200, base_risk=0.05):
    if len(r_vals) < 15:
        return {}
    rng = random.Random(2026)
    finals, dds = [], []
    ruin = hit50 = hit100 = 0
    for _ in range(runs):
        bal = peak = 2.0
        mdd = 0.0
        for _ in range(trades):
            rk = base_risk if bal < 5.0 else (base_risk * 0.7 if bal < 15.0 else (base_risk * 0.5 if bal < 35.0 else 0.02))
            if peak >= 4.0 and bal < peak * 0.92:
                rk *= 0.65
            bal *= max(0.01, 1.0 + rng.choice(r_vals) * rk)
            if bal > peak:
                peak = bal
            dd = (peak - bal) / peak * 100.0
            if dd > mdd:
                mdd = dd
            if bal <= 0.40:
                ruin += 1
                break
        finals.append(bal)
        dds.append(mdd)
        if bal >= 50.0:
            hit50 += 1
        if bal >= 100.0:
            hit100 += 1
    finals.sort()
    dds.sort()
    return {
        "runs": runs, "trades": trades, "base_risk_pct": round(base_risk * 100, 1),
        "median_usd": round(finals[runs // 2], 2),
        "p75_usd": round(finals[int(runs * 0.75)], 2),
        "p90_usd": round(finals[int(runs * 0.90)], 2),
        "p95_dd_pct": round(dds[int(runs * 0.95)], 1),
        "ruin_pct": round(ruin / runs * 100.0, 2),
        "hit50_pct": round(hit50 / runs * 100.0, 1),
        "hit100_pct": round(hit100 / runs * 100.0, 1),
    }


def main():
    t0 = time.time()
    cpus = os.cpu_count() or 1
    os.makedirs("results", exist_ok=True)
    m1h = last_completed_months(MONTHS_1H)
    m15 = last_completed_months(MONTHS_15M)

    print(f"🔥 WHALE MEGA LAB | {cpus} CPUs | {len(COINS)} Coins | 12m (1h) + 4m (15m) | 96 Combos/Coin")
    download_jobs = [(c, "1h", m1h) for c in COINS] + [(c, "15m", m15) for c in COINS]
    datasets = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        for sym, iv, bars in pool.map(fetch_coin_tf, download_jobs):
            if len(bars) >= 700:
                datasets.append((sym, iv, bars))
    print(f"📥 Downloaded {len(datasets)} full datasets in {round(time.time() - t0, 1)}s. Crushing CPUs now...")

    t_opt = time.time()
    results = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=cpus) as pool:
        for r in pool.map(mega_worker, datasets):
            if "error" not in r:
                results.append(r)
    print(f"⚡ Finished {len(results) * 96:,} Walk-Forward simulations in {round(time.time() - t_opt, 1)}s!")

    res_1h = sorted([r for r in results if r["tf"] == "1h"], key=lambda x: (x["oos"]["pf"], x["oos"]["ret_pct"]), reverse=True)
    res_15m = sorted([r for r in results if r["tf"] == "15m"], key=lambda x: (x["oos"]["pf"], x["oos"]["ret_pct"]), reverse=True)

    winners_1h = [r for r in res_1h if r["oos"]["pf"] >= 1.25 and r["oos"]["ret_pct"] > 0 and r["oos"]["trades"] >= 8]
    losers_1h = [r["symbol"] for r in res_1h if r["oos"]["pf"] < 0.90 and r["oos"]["trades"] >= 8]

    all_r = []
    hr_b = {h: [] for h in range(24)}
    wd_b = {d: [] for d in range(7)}
    for r in winners_1h:
        for rv, hr, wd in r["oos_events"]:
            all_r.append(rv)
            hr_b[hr].append(rv)
            wd_b[wd].append(rv)

    hr_rank = sorted([(sum(v) / len(v), h, len(v)) for h, v in hr_b.items() if len(v) >= 5], reverse=True)
    wd_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    wd_rank = sorted([(sum(v) / len(v), wd_names[d], len(v)) for d, v in wd_b.items() if len(v) >= 5], reverse=True)

    mc_5 = monte_carlo_stress(all_r, runs=50000, trades=200, base_risk=0.05)
    mc_7 = monte_carlo_stress(all_r, runs=50000, trades=200, base_risk=0.07)

    # Pairs correlation from 1h tails
    rets = {}
    for r in res_1h:
        c = r.get("tail_closes", [])
        if len(c) >= 300:
            rets[r["symbol"]] = [(c[i] - c[i - 1]) / max(c[i - 1], 1e-9) for i in range(1, len(c))]
    syms = sorted(rets.keys())
    pairs = []
    for i in range(len(syms)):
        for j in range(i + 1, len(syms)):
            a, b = rets[syms[i]], rets[syms[j]]
            m = min(len(a), len(b))
            a, b = a[-m:], b[-m:]
            ma, mb = sum(a) / m, sum(b) / m
            num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
            den = math.sqrt(sum((x - ma) ** 2 for x in a)) * math.sqrt(sum((y - mb) ** 2 for y in b))
            pairs.append((round(num / max(den, 1e-12), 3), syms[i], syms[j]))
    pairs.sort(reverse=True)

    # Build Markdown Report
    md = [
        f"# 🐋 Whale Titan — MEGA QUANT LAB Report (12 Months | {len(results) * 96:,} Backtests)",
        f"- **Generated (UTC):** {datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M')}",
        f"- **Total Runtime:** {round(time.time() - t0, 1)}s on {cpus} vCPUs\n",
        "## 1. 🏆 12-Month Walk-Forward Leaderboard (60m / 1h — Blind Out-of-Sample)",
        "| Coin | OOS PF | OOS Return | Max DD | Trades | WR% | Best Custom Config |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for r in res_1h:
        o, c = r["oos"], r["best_cfg"]
        md.append(f"| `{r['symbol']}` | **{o['pf']}** | {o['ret_pct']:+.1f}% | -{o['max_dd']}% | {o['trades']} | {o['wr']}% | BE:{c['be']}% / {c['exit']} / ADX≥{int(c['adx'])} / {c['entry']} / RR:{c['rr']} |")

    md.append("\n## 2. ⚡ 4-Month Walk-Forward Top 8 (15m Scalping — Blind Out-of-Sample)")
    md.append("| Coin | OOS PF | OOS Return | Max DD | Trades | Best Config |")
    md.append("| :--- | :---: | :---: | :---: | :---: | :--- |")
    for r in res_15m[:8]:
        o, c = r["oos"], r["best_cfg"]
        md.append(f"| `{r['symbol']}` | **{o['pf']}** | {o['ret_pct']:+.1f}% | -{o['max_dd']}% | {o['trades']} | BE:{c['be']}% / {c['exit']} / ADX≥{int(c['adx'])} / {c['entry']} |")

    md.append("\n## 3. 🕒 Best & Worst Trading Hours (UTC) + Days of Week")
    if hr_rank:
        md.append("- **Best UTC Hours:** " + ", ".join(f"`{h:02d}:00` ({v:+.2f}R)" for v, h, _ in hr_rank[:5]))
        md.append("- **Worst Trap Hours:** " + ", ".join(f"`{h:02d}:00` ({v:+.2f}R)" for v, h, _ in hr_rank[-5:]))
    if wd_rank:
        md.append("- **Days Ranking:** " + " | ".join(f"**{d}** ({v:+.2f}R)" for v, d, _ in wd_rank))

    md.append("\n## 4. 🎲 50,000-Run Monte Carlo Stress Test ($2 -> $50 -> $100 over 200 Trades)")
    for mc in (mc_5, mc_7):
        if mc:
            md.append(f"- **Base Risk {mc['base_risk_pct']}%:** Median **`${mc['median_usd']}`** | Top 10%: `${mc['p90_usd']}` | Ruin: `{mc['ruin_pct']}%` | Hit $50: `{mc['hit50_pct']}%` | Hit $100: `{mc['hit100_pct']}%` | 95% DD: `-{mc['p95_dd_pct']}%`")

    md.append("\n## 5. 🔗 Top 10 Pairs Trading Correlations")
    for corr, s1, s2 in pairs[:10]:
        md.append(f"- `{s1}` ↔ `{s2}`: **{corr}**")

    with open("results/mega_report.md", "w", encoding="utf-8") as f:
        f.write("\n".join(md))

    # Ready-to-import config for Render bot
    render_cfg = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "golden_coins": [r["symbol"] for r in winners_1h],
        "blacklist_coins": losers_1h,
        "best_utc_hours": [h for _, h, _ in hr_rank[:5]],
        "trap_utc_hours": [h for _, h, _ in hr_rank[-4:]],
        "per_coin_configs": {r["symbol"]: r["best_cfg"] for r in winners_1h},
        "top_pairs": pairs[:10],
        "monte_carlo_5pct": mc_5,
        "monte_carlo_7pct": mc_7,
    }
    with open("results/render_config.json", "w", encoding="utf-8") as f:
        json.dump(render_cfg, f, ensure_ascii=False, indent=2)

    print("\n✅ Saved results/mega_report.md & results/render_config.json!")
    print("🏆 Golden Coins (12m OOS):", ", ".join(render_cfg["golden_coins"]))
    print("⛔ Blacklist Coins:", ", ".join(render_cfg["blacklist_coins"]))


if __name__ == "__main__":
    main()
