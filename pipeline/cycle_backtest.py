# -*- coding: utf-8 -*-
"""向质心移动的题材回测（v7.13）

思路：把每个题材每天投影到「资金—动量」平面（x=当日成交额截面分位，y=当日 3 日涨幅截面分位），
用当日「主线」点群（x≥50 且 y≥50）的均值作为主线质心；若某题材当日与质心距离比前一日缩短，
说明它正在向主线质心靠拢（“向质心移动”）。每日取“靠拢幅度最大”的前 3 个作为实验组，
取“远离幅度最大”的前 3 个作为对照组，分别用新闻提及的受益个股做未来 1/3/5 日回测。

样本口径与 v7.12 一致：从当日命中该题材的新闻正文中识别被提及的上市公司（优先板块成分），
当日无提及则回落该题材板块成交额前 5 只并标记 fallback。
"""
import json, os, sys, statistics
from collections import defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
DATA = os.path.join(BASE, "data")
RAW = os.path.join(DATA, "raw")
sys.path.insert(0, HERE)
import tdx_local as t  # noqa: E402

LOOKBACK = 26
HORIZONS = (1, 3, 5)
TOPN = 3
FALLBACK_N = 5
CONVERGE_EPS = 1.5


def pct_ranks(vals):
    n = len(vals)
    if not n:
        return []
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    for rank, i in enumerate(order):
        out[i] = rank / max(1, n - 1) * 100
    return out


def load_aliases():
    out = {}
    try:
        db = json.load(open(os.path.join(DATA, "theme-db.json"), encoding="utf-8"))
        for th in db.get("themes") or []:
            keys = [th.get("name") or ""]
            keys += [a for a in (th.get("aliases") or []) if a]
            keys += [k for k in (th.get("keywords") or []) if k]
            out[th.get("name") or ""] = [k for k in set(keys) if k and len(k) >= 2]
    except Exception as e:
        print("alias fail:", e, file=sys.stderr)
    return out


def load_news_by_day():
    byday = defaultdict(list)
    try:
        items = (json.load(open(os.path.join(RAW, "news-hist.json"), encoding="utf-8")).get("items") or [])
        for it in items:
            tm = (it.get("time") or "")[:10]
            if tm:
                byday[tm].append(((it.get("title") or "") + " " + (it.get("summary") or "")).strip())
    except Exception as e:
        print("news fail:", e, file=sys.stderr)
    return byday


def main():
    pano = json.load(open(os.path.join(DATA, "panorama.json"), encoding="utf-8"))
    aliases = load_aliases()
    news_day = load_news_by_day()
    names = t.stock_names()
    name2code = {}
    for code, nm in names.items():
        nm = (nm or "").strip()
        if len(nm) >= 2 and nm not in name2code:
            name2code[nm] = code

    idx = t.index("000001", "sh", 90)
    idates = [h["d"] for h in (idx.get("history") or [])]
    iclose = {h["d"]: h["c"] for h in (idx.get("history") or [])}
    if len(idates) < LOOKBACK + 8:
        print("指数不足")
        return

    bt = t.block_table()
    themes = []
    for th in pano.get("themes") or []:
        b = th.get("board") or {}
        code = (b.get("code") or "").strip()
        if not code.startswith("88"):
            continue
        blk = bt.get(code)
        if not blk or not blk.get("members"):
            continue
        try:
            rows = t.bars(code, 90, "sh")
        except Exception:
            continue
        if len(rows) < 25:
            continue
        themes.append({"name": th["name"], "code": code, "rows": rows,
                       "keys": aliases.get(th["name"]) or [th["name"]],
                       "members": [c for (_m, c) in blk["members"]], "mset": set(c for (_m, c) in blk["members"])})
    if not themes:
        print("无题材")
        return

    def pos_of(th):
        return {r["date"]: i for i, r in enumerate(th["rows"])}

    for th in themes:
        th["pos"] = pos_of(th)

    def geo(th, d):
        i = th["pos"].get(d)
        if i is None or i < 4:
            return None
        r = th["rows"]
        ret3 = r[i]["c"] / r[i - 3]["c"] - 1
        amts = [x["amt"] for x in r[i - 5:i]]
        ar = (r[i]["amt"] / statistics.mean(amts)) if amts and statistics.mean(amts) else 1.0
        return {"ret3": ret3, "ar": ar}

    days = idates[-(LOOKBACK + max(HORIZONS) + 1):-max(HORIZONS)]
    scache = {}

    def srows(code):
        if code not in scache:
            try:
                scache[code] = t.bars(code, 90)
            except Exception:
                scache[code] = []
        return scache[code]

    bench = {h: [] for h in HORIZONS}
    coh = {"toward": {h: [] for h in HORIZONS}, "away": {h: [] for h in HORIZONS}}
    folds = []
    stocks_toward = {}
    themes_toward = {}
    fb_days = 0

    for di, d in enumerate(days):
        prev = idates[idates.index(d) - 1]
        pts = []
        for th in themes:
            g = geo(th, d)
            gp = geo(th, prev)
            if not g or not gp:
                continue
            pts.append({"th": th, "ret3": g["ret3"], "ar": g["ar"], "p_ret3": gp["ret3"]})
        if len(pts) < 8:
            continue
        xr = pct_ranks([p["ar"] for p in pts])
        yr = pct_ranks([p["ret3"] for p in pts])
        xp = pct_ranks([p["p_ret3"] for p in pts])
        for p, x, y in zip(pts, xr, yr):
            p["x"], p["y"] = x, y
        # 主线质心（x>=50 且 y>=50），不足则取全样本均值
        core = [(p["x"], p["y"]) for p in pts if p["x"] >= 50 and p["y"] >= 50]
        if len(core) >= 3:
            cx = statistics.mean([c[0] for c in core])
            cy = statistics.mean([c[1] for c in core])
        else:
            cx = statistics.mean([p["x"] for p in pts])
            cy = statistics.mean([p["y"] for p in pts])
        # 前一日质心用前一日点群近似：以 p_ret3 作为 y、成交额分位近似不变
        import math
        scored = []
        for p, xpct in zip(pts, xp):
            dist = math.hypot(p["x"] - cx, p["y"] - cy)
            dist_prev = math.hypot(p["x"] - cx, xpct - cy)
            p["dist"], p["delta"] = dist, dist_prev - dist
            # 已在质心附近的不作为“移动”候选
            if dist < 12:
                p["delta"] = None
            scored.append(p)
        movers = [p for p in scored if p["delta"] is not None]
        if len(movers) < 6:
            continue
        toward = sorted(movers, key=lambda p: -p["delta"])[:TOPN]
        away = sorted(movers, key=lambda p: p["delta"])[:TOPN]

        def collect(picks, label):
            vals = {h: [] for h in HORIZONS}
            cnt = 0
            for p in picks:
                th = p["th"]
                news = news_day.get(d) or []
                hits = [txt for txt in news if any(k in txt for k in th["keys"])]
                text = " ".join(hits)
                picked = []
                for nm, code in name2code.items():
                    if code in th["mset"] and nm in text:
                        picked.append((code, nm))
                for nm, code in name2code.items():
                    if len(picked) >= 20:
                        break
                    if code not in th["mset"] and nm in text:
                        picked.append((code, nm))
                picked = picked[:20]
                if not picked:
                    nonlocal fb_days
                    fb_days += 1
                    picked = [(c, names.get(c, c)) for c in th["members"][:FALLBACK_N]]
                rec = themes_toward.setdefault(th["name"], {"name": th["name"], "n": 0, "r1": [], "r3": [], "r5": [],
                                                            "toward": 0}) if label == "toward" else None
                if rec is not None:
                    rec["toward"] += 1
                for code, nm in picked:
                    rows = srows(code)
                    pos = {r["date"]: i for i, r in enumerate(rows)}
                    j = pos.get(d)
                    if j is None or j < 6:
                        continue
                    cnt += 1
                    if label == "toward":
                        sr = stocks_toward.setdefault(code, {"code": code, "name": nm, "n": 0, "r1": [], "r3": [], "r5": []})
                        sr["n"] += 1
                    for h in HORIZONS:
                        if j + h < len(rows) and rows[j]["c"]:
                            fwd = rows[j + h]["c"] / rows[j]["c"] - 1
                            vals[h].append(fwd)
                            coh[label][h].append(fwd)
                            if label == "toward":
                                sr["r%d" % h].append(fwd)
                            if rec is not None:
                                rec["r%d" % h].append(fwd)
            return vals, cnt

        tv, tn = collect(toward, "toward")
        av, an = collect(away, "away")
        for h in HORIZONS:
            d2 = idates[idates.index(d) + h] if idates.index(d) + h < len(idates) else None
            if d2 and d in iclose and d2 in iclose:
                bench[h].append(iclose[d2] / iclose[d] - 1)
        folds.append({"day": d,
                      "centroid": [round(cx, 1), round(cy, 1)],
                      "toward": [{"name": p["th"]["name"], "delta": round(p["delta"], 1),
                                  "x": round(p["x"], 1), "y": round(p["y"], 1),
                                  "r1": None if not tv[1] else round(statistics.mean(tv[1]) * 100, 2)} for p in toward],
                      "away": [{"name": p["th"]["name"], "delta": round(p["delta"], 1),
                                "x": round(p["x"], 1), "y": round(p["y"], 1)} for p in away],
                      "n": tn, "nAway": an})

    def summ(v, h):
        if not v:
            return None
        b = statistics.mean(bench[h]) if bench[h] else 0
        win = sum(1 for x in v if x > 0) / len(v)
        avg = statistics.mean(v)
        return {"n": len(v), "winRate": round(win, 4), "avgRet": round(avg * 100, 2),
                "medianRet": round(statistics.median(v) * 100, 2), "bench": round(b * 100, 2),
                "excess": round((avg - b) * 100, 2)}

    stock_stats = []
    for code, r in stocks_toward.items():
        if r["n"] < 3:
            continue
        item = {"code": code, "name": r["name"], "n": r["n"]}
        for h in HORIZONS:
            vs = r["r%d" % h]
            item["avg%d" % h] = round(statistics.mean(vs) * 100, 2) if vs else None
            item["win%d" % h] = round(sum(1 for x in vs if x > 0) / len(vs), 4) if vs else None
        stock_stats.append(item)
    stock_stats.sort(key=lambda x: (x["avg3"] if x["avg3"] is not None else -99), reverse=True)

    theme_stats = []
    for nm, r in themes_toward.items():
        if r["toward"] < 2:
            continue
        item = {"name": nm, "days": r["toward"]}
        for h in HORIZONS:
            vs = r["r%d" % h]
            item["avg%d" % h] = round(statistics.mean(vs) * 100, 2) if vs else None
            item["win%d" % h] = round(sum(1 for x in vs if x > 0) / len(vs), 4) if vs else None
        theme_stats.append(item)
    theme_stats.sort(key=lambda x: (x["win3"] if x["win3"] is not None else -1), reverse=True)

    out = {"generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "method": ("每日把题材投影到「成交额分位—3日动量分位」平面，以主线区（x/y≥50）均值作质心；"
                      "取与质心距离比前一日缩短最多的前3个题材为「向质心移动」组，取远离最多的前3个为对照组；"
                      "两组都用当日新闻实际提及的受益个股（优先板块成分，无提及则回落板块前5只）统计未来1/3/5日涨跌与胜率"),
           "days": len(folds), "themes": len(themes), "fallbackDays": fb_days,
           "horizons": {"toward": {str(h): summ(coh["toward"][h], h) for h in HORIZONS},
                        "away": {str(h): summ(coh["away"][h], h) for h in HORIZONS}},
           "stockStats": stock_stats[:30], "themeStats": theme_stats[:15],
           "folds": folds, "disclaimer": "历史统计，不构成投资建议"}
    json.dump(out, open(os.path.join(DATA, "cycle-backtest.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("days", len(folds), "fallbackDays", fb_days)
    for k in ("toward", "away"):
        print(k, {h: summ(coh[k][h], h) for h in HORIZONS})


if __name__ == "__main__":
    main()
