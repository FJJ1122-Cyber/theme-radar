# -*- coding: utf-8 -*-
"""「手册流程」回测（v7.14）：按 ③ 四象限潜伏抬头 筛选题材，再看受益股未来收益/胜率

可回溯的部分：
  ③ 题材筛选——资金分 30~50、概率分位 50~65、当日排名较前一日上升（刚抬头）
  ⑤ 受益股——当日命中该题材的新闻中提及的上市公司（优先板块成分），否则回落板块成交额前 5
  ⑥ 对照——不做 ③、直接取当日综合排名前三；以及放宽条件组

不可回溯的部分（数据里没有历史官方源）：
  ④ 权威/官方事件过滤——news-hist 仅含 eastmoney-col/sina/eastmoney/ths，无历史官方源，
     故本轮回测不含该条件，只能从今往后积累。

概率使用「当日新闻热度分位」作为催生概率的历史代理（历史真实概率无法回算），已在结果中标注。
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


def pct_ranks(vals):
    n = len(vals)
    if not n:
        return []
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    for r, i in enumerate(order):
        out[i] = r / max(1, n - 1) * 100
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
                       "members": [c for (_m, c) in blk["members"]],
                       "mset": set(c for (_m, c) in blk["members"]),
                       "pos": {r["date"]: i for i, r in enumerate(rows)}})
    if not themes:
        print("无题材")
        return

    scache = {}

    def srows(code):
        if code not in scache:
            try:
                scache[code] = t.bars(code, 90)
            except Exception:
                scache[code] = []
        return scache[code]

    days = idates[-(LOOKBACK + max(HORIZONS) + 1):-max(HORIZONS)]
    cohorts = {"A": {h: [] for h in HORIZONS}, "B": {h: [] for h in HORIZONS}, "C": {h: [] for h in HORIZONS}}
    bench = {h: [] for h in HORIZONS}
    folds = []
    stocksA = {}
    themesA = {}
    prev_rank = {}
    fb = 0
    pick_counts = {"A": 0, "B": 0, "C": 0}

    for d in days:
        news = news_day.get(d) or []
        pts = []
        for th in themes:
            i = th["pos"].get(d)
            if i is None or i < 6:
                continue
            ret3 = th["rows"][i]["c"] / th["rows"][i - 3]["c"] - 1
            amts = [x["amt"] for x in th["rows"][i - 5:i]]
            ar = th["rows"][i]["amt"] / statistics.mean(amts) if amts and statistics.mean(amts) else 1.0
            heat = 0
            for txt in news:
                for k in th["keys"]:
                    if k in txt:
                        heat += 1
                        break
            pts.append({"th": th, "ret3": ret3, "ar": ar, "heat": heat})
        if len(pts) < 8:
            continue
        xs = pct_ranks([p["ar"] for p in pts])
        ys = pct_ranks([p["heat"] for p in pts])
        comp = [0.5 * xs[i] + 0.5 * ys[i] for i in range(len(pts))]
        corder = sorted(range(len(pts)), key=lambda i: -comp[i])
        rank = {pts[i]["th"]["name"]: r + 1 for r, i in enumerate(corder)}
        for p, x, y in zip(pts, xs, ys):
            p["x"], p["y"], p["comp"] = x, y, 0.5 * x + 0.5 * y
            pr = prev_rank.get(p["th"]["name"])
            p["rank"] = rank[p["th"]["name"]]
            p["delta"] = (pr - p["rank"]) if pr is not None else 0
        # 分组
        A = [p for p in pts if 30 <= p["x"] <= 50 and 50 <= p["y"] <= 65 and p["delta"] > 0]
        A.sort(key=lambda p: -p["delta"])
        A = A[:TOPN]
        B = [pts[i] for i in corder[:TOPN]]
        C = [p for p in pts if 20 <= p["x"] <= 60 and 40 <= p["y"] <= 75 and p["delta"] > 0]
        C.sort(key=lambda p: -p["delta"])
        C = C[:TOPN]

        def collect(picks, label):
            vals = {h: [] for h in HORIZONS}
            cnt = 0
            nonlocal fb
            for p in picks:
                th = p["th"]
                hits = [txt for txt in news if any(k in txt for k in th["keys"])]
                text = " ".join(hits)
                picked = []
                for nm, code in name2code.items():
                    if code in th["mset"] and nm in text:
                        picked.append((code, nm))
                picked = picked[:20]
                if not picked:
                    fb += 1
                    picked = [(c, names.get(c, c)) for c in th["members"][:FALLBACK_N]]
                for code, nm in picked:
                    rows = srows(code)
                    pos = {r["date"]: i for i, r in enumerate(rows)}
                    j = pos.get(d)
                    if j is None or j < 6:
                        continue
                    cnt += 1
                    if label == "A":
                        sr = stocksA.setdefault(code, {"code": code, "name": nm, "n": 0, "r1": [], "r3": [], "r5": []})
                        sr["n"] += 1
                        tr = themesA.setdefault(th["name"], {"name": th["name"], "n": 0, "r1": [], "r3": [], "r5": []})
                        tr["n"] += 1
                    for h in HORIZONS:
                        if j + h < len(rows) and rows[j]["c"]:
                            fwd = rows[j + h]["c"] / rows[j]["c"] - 1
                            vals[h].append(fwd)
                            cohorts[label][h].append(fwd)
                            if label == "A":
                                sr["r%d" % h].append(fwd)
                                tr["r%d" % h].append(fwd)
            return vals, cnt

        av, an = collect(A, "A")
        bv, bn = collect(B, "B")
        cv, cn = collect(C, "C")
        for h in HORIZONS:
            d2 = idates[idates.index(d) + h] if idates.index(d) + h < len(idates) else None
            if d2 and d in iclose and d2 in iclose:
                bench[h].append(iclose[d2] / iclose[d] - 1)
        if an:
            pick_counts["A"] += len(A)
        if bn:
            pick_counts["B"] += len(B)
        if cn:
            pick_counts["C"] += len(C)
        folds.append({"day": d,
                      "A": [{"name": p["th"]["name"], "x": round(p["x"], 1), "y": round(p["y"], 1),
                             "delta": p["delta"]} for p in A],
                      "B": [{"name": p["th"]["name"]} for p in B],
                      "nA": an, "nB": bn, "nC": cn})
        prev_rank = rank

    def summ(v, h):
        if not v:
            return None
        b = statistics.mean(bench[h]) if bench[h] else 0
        win = sum(1 for x in v if x > 0) / len(v)
        avg = statistics.mean(v)
        top = sorted(v, reverse=True)
        dec = top[:max(1, len(v) // 10)]
        return {"n": len(v), "winRate": round(win, 4), "avgRet": round(avg * 100, 2),
                "medianRet": round(statistics.median(v) * 100, 2), "bench": round(b * 100, 2),
                "excess": round((avg - b) * 100, 2),
                "pBig5": round(sum(1 for x in v if x >= 0.05) / len(v), 4),
                "pBig10": round(sum(1 for x in v if x >= 0.10) / len(v), 4),
                "pBig20": round(sum(1 for x in v if x >= 0.20) / len(v), 4),
                "topDecile": round(statistics.mean(dec) * 100, 2)}

    def st(v, key):
        out = []
        for code, r in v.items():
            if r["n"] < 3:
                continue
            item = {"code": code, "name": r["name"], "n": r["n"]}
            for h in HORIZONS:
                vs = r["r%d" % h]
                item["avg%d" % h] = round(statistics.mean(vs) * 100, 2) if vs else None
                item["win%d" % h] = round(sum(1 for x in vs if x > 0) / len(vs), 4) if vs else None
            out.append(item)
        out.sort(key=lambda x: (x.get(key) or -99), reverse=True)
        return out

    out = {"generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "method": ("按手册 ③：资金分 30~50 且 概率(新闻热度分位) 50~65 且 当日综合排名较前日上升 → 取上升最快 3 个题材；"
                      "受益股取当日命中该题材的新闻中提及的公司（优先板块成分），无提及回落板块前5只；"
                      "对照 B=当日综合排名前三、C=放宽区间(20~60/40~75)；统计未来1/3/5日涨跌与胜率。"
                      "④ 官方权威事件过滤不可回溯（历史新闻库无官方源），未纳入。概率为新闻热度分位代理。"),
           "days": len(folds), "themes": len(themes), "fallbackDays": fb,
           "picks": pick_counts,
           "horizons": {k: {str(h): summ(cohorts[k][h], h) for h in HORIZONS} for k in ("A", "B", "C")},
           "stockStats": st(stocksA, "avg3")[:25],
           "themeStats": [dict(name=r["name"], n=r["n"],
                               avg1=round(statistics.mean(r["r1"]) * 100, 2) if r["r1"] else None,
                               avg3=round(statistics.mean(r["r3"]) * 100, 2) if r["r3"] else None,
                               avg5=round(statistics.mean(r["r5"]) * 100, 2) if r["r5"] else None,
                               win3=round(sum(1 for x in r["r3"] if x > 0) / len(r["r3"]), 4) if r["r3"] else None)
                        for r in themesA.values() if r["n"] >= 3],
           "folds": folds, "disclaimer": "历史统计，不构成投资建议"}
    out["themeStats"].sort(key=lambda x: (x["win3"] if x["win3"] is not None else -1), reverse=True)
    json.dump(out, open(os.path.join(DATA, "playbook-backtest.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("days", len(folds), "fallback", fb, "picks", pick_counts)
    for k in ("A", "B", "C"):
        print(k, {h: summ(cohorts[k][h], h) for h in HORIZONS})


if __name__ == "__main__":
    main()
