#!/usr/bin/env python3
"""
Whale Titan — Quant Research Lab (Multi-Core Edition)
Zero API keys | Zero external pip packages | Safe for any Linux Sandbox/VPS
Uses official public historical archives (data.binance.vision) across all CPU cores.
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
]
MONTHS_BACK = 6
RISK_PCT = 2.0
FEE_LIMIT = 0.0004   # Round-trip Maker + Taker (~0.02% + 0.02%/0.055%)
FEE_MARKET = 0.0011  # Round-trip Taker


def check_env():
    cpus = os.cpu_count() or 1
    ram_gb = 0.0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    ram_gb = round(int(line.split()[1]) / (1024 * 1024), 1)
                    break
    except Exception:
        pass
    bybit_code = "ERR"
    try:
        req = urllib.request.Request(
            "https://api.bybit.com/v5/market/time",
            headers={"User-Agent": "WhaleLab/1.0"},
        )
        with urllib.request.urlopen(req, timeout=6) as r:
            bybit_code = str(r.status)
    except urllib.error.HTTPError as e:
        bybit_code = str(e.code)
    except Exception:
        pass
    print("=" * 68)
    print(f"🐋 WHALE TITAN QUANT LAB | CPUs: {cpus} | RAM: {ram_gb} GB | Bybit HTTP: {bybit_code}")
    if bybit_code == "403":
        print("⚠️  السيرفر محجوب من Bybit (US IP) -> ممتاز للأبحاث والباكتيست فقط، التداول اللايف يفضل على Render!")
    elif bybit_code == "200":
        print("✅  Bybit مفتوح (HTTP 200) — وبنشتغل هنا أبحاث بدون أي مفاتيح حسابات.")
    print("=" * 68)
    return cpus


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


def fetch_month_klines(sym: str, y: int, m: int):
    ym = f"{y:04d}-{m:02d}"
    urls = [
        f"https://data.binance.vision/data/futures/um/monthly/klines/{sym}/1h/{sym}-1h-{ym}.zip",
        f"https://data.binance.vision/data/spot/monthly/klines/{sym}/1h/{sym}-1h-{ym}.zip",
    ]
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "WhaleLab/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                name = zf.namelist()[0]
                text = zf.read(name).decode("utf-8", errors="ignore")
            bars = []
            for row in csv.reader(io.StringIO(text)):
                if not row or not row[0].strip().isdigit():
                    continue
                ts = int(row[0])
                if ts > 10**14:
                    ts //= 1000  # microseconds -> ms
                bars.append((
                    ts,
                    float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])
                ))
            if bars:
                return bars
        except Exception:
            continue
    return []


def fetch_coin_history(sym: str, months: list):
    all_bars = []
    for y, m in months:
        all_bars.extend(fetch_month_klines(sym, y, m))
    # Deduplicate and sort by timestamp
    seen = {}
    for b in all_bars:
        seen[b[0]] = b
    bars = [seen[k] for k in sorted(seen.keys())]
    return sym, bars


def precompute_indicators(bars):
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

    e9 = ema(closes, 9)
    e21 = ema(closes, 21)
    e50 = ema(closes, 50)
    e200 = ema(closes, 200)

    # RSI 14
    rsi = [50.0] * n
    gains, losses = [0.0] * n, [0.0] * n
    for i in range(1, n):
        d = closes[i] - closes[i - 1]
        if d > 0:
            gains[i] = d
        else:
            losses[i] = -d
    ag = sum(gains[1:15]) / 14.0
    al = sum(losses[1:15]) / 14.0
    for i in range(14, n):
        if i > 14:
            ag = (ag * 13.0 + gains[i]) / 14.0
            al = (al * 13.0 + losses[i]) / 14.0
        rs = ag / max(al, 1e-12)
        rsi[i] = 100.0 - (100.0 / (1.0 + rs))

    # ATR 14 & ADX 14
    tr = [0.0] * n
    pdm = [0.0] * n
    ndm = [0.0] * n
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        up = highs[i] - highs[i - 1]
        dn = lows[i - 1] - lows[i]
        pdm[i] = up if (up > dn and up > 0) else 0.0
        ndm[i] = dn if (dn > up and dn > 0) else 0.0

    atr = [0.0] * n
    adx = [0.0] * n
    sm_tr = sum(tr[1:15])
    sm_p = sum(pdm[1:15])
    sm_n = sum(ndm[1:15])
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


def simulate_strategy(bars, ind, start_idx, end_idx, be_pct=75, exit_mode="FULL_TP1", adx_min=16.0, entry_style="LIMIT_PB", rr_tp1=2.0):
    e9, e21, e50, e200 = ind["e9"], ind["e21"], ind["e50"], ind["e200"]
    rsi, atr, adx = ind["rsi"], ind["atr"], ind["adx"]

    equity = 100.0
    peak = 100.0
    max_dd = 0.0
    wins = bes = losses = 0
    gross_win = gross_loss = 0.0
    trade_r_list = []  # (r_mult, utc_hour)

    i = max(205, start_idx)
    fee_rt = FEE_LIMIT if entry_style == "LIMIT_PB" else FEE_MARKET

    while i < end_idx - 2:
        c = bars[i][4]
        a = atr[i]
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
            # Check fill within next 2 bars (2 hours)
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

        utc_hr = datetime.datetime.fromtimestamp(bars[j][0] / 1000.0, tz=datetime.timezone.utc).hour
        be_active = False
        tp1_hit = False
        r_res = 0.0
        max_hold = 18  # 18 hours time-stop

        for k in range(j, min(end_idx, j + max_hold)):
            hi, lo, cl = bars[k][2], bars[k][3], bars[k][4]
            if side == "LONG":
                if lo <= sl:
                    if tp1_hit:
                        r_res = 0.5 * rr_tp1 + 0.5 * ((sl - entry) / sl_dist)
                    else:
                        r_res = (sl - entry) / sl_dist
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
                    if tp1_hit:
                        r_res = 0.5 * rr_tp1 + 0.5 * ((entry - sl) / sl_dist)
                    else:
                        r_res = (entry - sl) / sl_dist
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
            # Time-stop close at last bar close
            cl = bars[min(end_idx - 1, j + max_hold - 1)][4]
            rem_r = ((cl - entry) / sl_dist) if side == "LONG" else ((entry - cl) / sl_dist)
            r_res = (0.5 * rr_tp1 + 0.5 * rem_r) if tp1_hit else rem_r
            j = min(end_idx - 1, j + max_hold - 1)

        # Deduct fees in R terms
        fee_r = fee_rt / max(sl_dist / entry, 1e-6)
        net_r = r_res - fee_r
        trade_r_list.append((net_r, utc_hr))

        pnl_pct = net_r * (RISK_PCT / 100.0)
        equity *= max(0.01, 1.0 + pnl_pct)
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak * 100.0
        if dd > max_dd:
            max_dd = dd

        if net_r > 0.15:
            wins += 1
            gross_win += net_r
        elif net_r < -0.15:
            losses += 1
            gross_loss += abs(net_r)
        else:
            bes += 1

        i = j + 1

    total = wins + bes + losses
    pf = round(gross_win / max(gross_loss, 1e-6), 2) if gross_loss > 0 else (9.99 if gross_win > 0 else 0.0)
    decided = wins + losses
    wr = round((wins / decided) * 100.0, 1) if decided > 0 else 0.0
    ret_pct = round(equity - 100.0, 2)
    return {
        "trades": total, "wins": wins, "bes": bes, "losses": losses,
        "wr": wr, "pf": pf, "ret_pct": ret_pct, "max_dd": round(max_dd, 2),
        "r_list": trade_r_list,
    }


def optimize_coin_worker(args):
    sym, bars = args
    if len(bars) < 600:
        return {"symbol": sym, "error": f"bars={len(bars)}"}
    ind = precompute_indicators(bars)
    split = int(len(bars) * 0.65)

    combos = []
    for be_pct in (50, 75, 100):
        for exit_mode in ("FULL_TP1", "RUNNER"):
            for adx_min in (14.0, 16.0, 20.0, 24.0):
                for entry_style in ("LIMIT_PB", "MARKET_CLOSE"):
                    r_tr = simulate_strategy(bars, ind, 205, split, be_pct, exit_mode, adx_min, entry_style)
                    if r_tr["trades"] >= 8:
                        score = r_tr["pf"] * math.log(max(2, r_tr["trades"])) - (r_tr["max_dd"] * 0.08)
                        combos.append((score, (be_pct, exit_mode, adx_min, entry_style), r_tr))

    if not combos:
        return {"symbol": sym, "error": "no_combos"}
    combos.sort(key=lambda x: x[0], reverse=True)
    _, best_cfg, best_train = combos[0]
    be_pct, exit_mode, adx_min, entry_style = best_cfg
    oos = simulate_strategy(bars, ind, split, len(bars), be_pct, exit_mode, adx_min, entry_style)

    # Also test current live default (BE 75 | FULL_TP1 | ADX 16 | LIMIT_PB) on full period
    def_full = simulate_strategy(bars, ind, 205, len(bars), 75, "FULL_TP1", 16.0, "LIMIT_PB")

    # Last 720 closes for correlation matrix
    tail_c = [b[4] for b in bars[-720:]]
    return {
        "symbol": sym,
        "bars": len(bars),
        "best_cfg": {"be": be_pct, "exit": exit_mode, "adx": adx_min, "entry": entry_style},
        "train": {k: v for k, v in best_train.items() if k != "r_list"},
        "oos": {k: v for k, v in oos.items() if k != "r_list"},
        "oos_r_list": oos["r_list"],
        "default_full": {k: v for k, v in def_full.items() if k != "r_list"},
        "tail_closes": tail_c,
    }


def monte_carlo_2_to_100(r_values, runs=10000, trades_per_run=120):
    if len(r_values) < 10:
        return {}
    rng = random.Random(42)
    finals = []
    dds = []
    ruin_count = 0
    hit_50 = 0
    hit_100 = 0

    for _ in range(runs):
        bal = 2.0
        peak = 2.0
        mdd = 0.0
        for _ in range(trades_per_run):
            # Adaptive Whale Titan risk curve ($2->$50->$100)
            rk = 0.05 if bal < 5.0 else (0.035 if bal < 15.0 else (0.025 if bal < 35.0 else 0.02))
            if peak >= 4.0 and bal < peak * 0.92:
                rk *= 0.65
            r = rng.choice(r_values)
            bal *= max(0.01, 1.0 + r * rk)
            if bal > peak:
                peak = bal
            dd = (peak - bal) / peak * 100.0
            if dd > mdd:
                mdd = dd
            if bal <= 0.40:
                ruin_count += 1
                break
        finals.append(bal)
        dds.append(mdd)
        if bal >= 50.0:
            hit_50 += 1
        if bal >= 100.0:
            hit_100 += 1

    finals.sort()
    dds.sort()
    return {
        "runs": runs,
        "trades_simulated": trades_per_run,
        "median_usd": round(finals[runs // 2], 2),
        "p25_usd": round(finals[int(runs * 0.25)], 2),
        "p75_usd": round(finals[int(runs * 0.75)], 2),
        "p95_max_dd_pct": round(dds[int(runs * 0.95)], 1),
        "risk_of_ruin_pct": round((ruin_count / runs) * 100.0, 2),
        "prob_hit_50_pct": round((hit_50 / runs) * 100.0, 1),
        "prob_hit_100_pct": round((hit_100 / runs) * 100.0, 1),
    }


def compute_top_pairs(results):
    rets = {}
    for r in results:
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
            da = math.sqrt(sum((x - ma) ** 2 for x in a))
            db = math.sqrt(sum((y - mb) ** 2 for y in b))
            corr = num / max(da * db, 1e-12)
            pairs.append((round(corr, 3), syms[i], syms[j]))
    pairs.sort(reverse=True)
    return pairs[:6]


def main():
    t0 = time.time()
    cpus = check_env()
    months = last_completed_months(MONTHS_BACK)
    print(f"📥 تحميل بيانات آخر {MONTHS_BACK} شهور ({months[0][0]}-{months[0][1]:02d} -> {months[-1][0]}-{months[-1][1]:02d}) لـ {len(COINS)} عملة من data.binance.vision...")

    coin_data = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(fetch_coin_history, sym, months) for sym in COINS]
        for f in concurrent.futures.as_completed(futs):
            sym, bars = f.result()
            if len(bars) >= 600:
                coin_data[sym] = bars
                print(f"   ✅ {sym:10s}: {len(bars):4d} شمعة ساعة حقيقية")
            else:
                print(f"   ⚠️ {sym:10s}: بيانات ناقصة ({len(bars)})")

    if not coin_data:
        print("❌ لم يتم تحميل أي بيانات — تأكد من اتصال الإنترنت في السيرفر.")
        sys.exit(1)

    print(f"\n🔥 تشغيل محرك Walk-Forward (48 تركيبة x {len(coin_data)} عملة) على {cpus} أنوية بالتوازي...")
    t_opt = time.time()
    tasks = list(coin_data.items())
    results = []
    with concurrent.futures.ProcessPoolExecutor(max_workers=cpus) as pool:
        for res in pool.map(optimize_coin_worker, tasks):
            if "error" not in res:
                results.append(res)

    results.sort(key=lambda x: (x["oos"]["pf"], x["oos"]["ret_pct"]), reverse=True)
    print(f"⏱️ تم التحسين الكامل في {round(time.time() - t_opt, 2)} ثانية!\n")

    lines = []
    lines.append("🏆 === 1. ترتيب أقوى العملات (اختبار أعمى Walk-Forward Out-of-Sample) ===")
    lines.append(f"{'العملة':10s} | {'OOS PF':6s} | {'OOS عائد':9s} | {'OOS DD':7s} | {'صفقات':5s} | {'أفضل إعداد مخصص'}")
    lines.append("-" * 78)

    all_oos_r = []
    hour_buckets = {h: [] for h in range(24)}
    winners, losers = [], []

    for r in results:
        o = r["oos"]
        c = r["best_cfg"]
        cfg_s = f"BE:{c['be']}% | {c['exit']:8s} | ADX>={int(c['adx'])} | {c['entry']}"
        lines.append(f"{r['symbol']:10s} | {o['pf']:6.2f} | {o['ret_pct']:+8.2f}% | -{o['max_dd']:5.1f}% | {o['trades']:5d} | {cfg_s}")
        if o["pf"] >= 1.30 and o["ret_pct"] > 0 and o["trades"] >= 5:
            winners.append(r["symbol"])
            for rv, hr in r["oos_r_list"]:
                all_oos_r.append(rv)
                hour_buckets[hr].append(rv)
        elif o["pf"] < 0.90 and o["trades"] >= 6:
            losers.append(r["symbol"])

    lines.append("\n✅ العملات الذهبية للتداول (OOS PF >= 1.30): " + (", ".join(winners) if winners else "قليلة"))
    lines.append("⛔ عملات ضعيفة يفضّل استبعادها مؤقتًا: " + (", ".join(losers) if losers else "لا يوجد"))

    # Hourly edge
    hr_stats = []
    for h, arr in hour_buckets.items():
        if len(arr) >= 4:
            avg_r = sum(arr) / len(arr)
            hr_stats.append((avg_r, h, len(arr)))
    hr_stats.sort(reverse=True)
    if hr_stats:
        best_hrs = ", ".join(f"{h:02d}:00({avg:+.2f}R)" for avg, h, _ in hr_stats[:4])
        worst_hrs = ", ".join(f"{h:02d}:00({avg:+.2f}R)" for avg, h, _ in hr_stats[-4:])
        lines.append(f"\n🕒 === 2. تحليل ساعات اليوم (UTC) ===")
        lines.append(f"🟢 أقوى ساعات الربح: {best_hrs}")
        lines.append(f"🔴 أضعف ساعات (فخاخ): {worst_hrs}")

    # Monte Carlo
    mc = monte_carlo_2_to_100(all_oos_r, runs=10000, trades_per_run=120)
    if mc:
        lines.append(f"\n🎲 === 3. محاكاة مونت كارلو (10,000 سيناريو لتحدي 2$ -> 50$ -> 100$ عبر 120 صفقة) ===")
        lines.append(f"• الرصيد الوسيط المتوقع: {mc['median_usd']}$ (النطاق 25%-75%: {mc['p25_usd']}$ - {mc['p75_usd']}$)")
        lines.append(f"• احتمال التصفير (Risk of Ruin): {mc['risk_of_ruin_pct']}% | أسوأ تراجع (95%): -{mc['p95_max_dd_pct']}%")
        lines.append(f"• احتمال الوصول لـ 50$: {mc['prob_hit_50_pct']}% | احتمال الوصول لـ 100$: {mc['prob_hit_100_pct']}%")

    # Pairs
    pairs = compute_top_pairs(results)
    if pairs:
        lines.append(f"\n🔗 === 4. أقوى أزواج الترابط لخطة Pairs Trading (Long القوي / Short الضعيف) ===")
        for corr, s1, s2 in pairs:
            lines.append(f"• {s1} <-> {s2} | ترابط: {corr}")

    report_txt = "\n".join(lines)
    print(report_txt)

    with open("whale_lab_report.txt", "w", encoding="utf-8") as f:
        f.write(report_txt)
    clean_json = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "winners": winners,
        "losers": losers,
        "monte_carlo": mc,
        "top_pairs": pairs,
        "coins": [{k: v for k, v in r.items() if k not in ("oos_r_list", "tail_closes")} for r in results],
    }
    with open("whale_lab_report.json", "w", encoding="utf-8") as f:
        json.dump(clean_json, f, ensure_ascii=False, indent=2)

    print(f"\n💾 تم حفظ التقرير في whale_lab_report.txt و whale_lab_report.json (الزمن الكلي: {round(time.time() - t0, 1)}ث)")
    print("📋 انسخ الجدول اللي فوق وابعتهولي في الشات علشان ندمج الأرقام الفائزة دي في بوت Render فورًا!")


if __name__ == "__main__":
    main()
