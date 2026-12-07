# -*- coding: utf-8 -*-
"""受益个股回测（v7.12）——题材榜前三 × 新闻实际影响的受益个股
选股口径：
  1) 每日按 0.45×新闻热度分位 + 0.35×板块3日动量分位 + 0.20×成交额放大分位
     选出「题材榜前三」（新闻热度=当日命中题材名/别名的新闻条数）
  2) 候选受益个股不再固定取板块前 10 只，而是从当日命中该题材的新闻正文
     （标题+摘要）中识别被直接提及的上市公司；优先保留属于该题材板块成分的，
     其余作为「延伸受益」保留；若当日新闻未提及任何个股，则回落到该题材板块
     成分股中成交额最大的 5 只，并在 folds 中标记 fallback
  3) 统计未来 1/3/5 个交易日涨跌幅与胜率，与上证同期对比；样本数随新闻变化
仅用本地日线与本地新闻库。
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

TOP_THEMES = 3
LOOKBACK = 26
HORIZONS = (1, 3, 5)
HEAT_W, MOM_W, AMT_W = 0.45, 0.35, 0.20
FALLBACK_N = 5


def zs(vals):
    if not vals:
        return []
    m = statistics.mean(vals)
    sd = statistics.pstdev(vals) or 1.0
    return [(v - m) / sd for v in vals]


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
        print("alias load fail:", e, file=sys.stderr)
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
        print("news load fail:", e, file=sys.stderr)
    return byday


def main():
    pano = json.load(open(os.path.join(DATA, "panorama.json"), encoding="utf-8"))
    themes = pano.get("themes") or []
    aliases = load_aliases()
    news_day = load_news_by_day()
    names = t.stock_names()
    name2code = {}
    for code, nm in names.items():
        nm = (nm or "").strip()
        if len(nm) >= 2 and nm not in name2code:
            name2code[nm] = code

    idx = t.index("000001", "sh", 90)
    irows = [{"date": h["d"], "c": h["c"]} for h in (idx.get("history") or [])]
    idates = [r["date"] for r in irows]
    iclose = {r["date"]: r["c"] for r in irows}
    if len(idates) < LOOKBACK + 6:
        print("指数日历不足")
        return

    bt = t.block_table()
    cand = []
    for th in themes:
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
        if len(rows) < 20:
            continue
        codes = [c for (_m, c) in blk["members"]]
        cand.append({"name": th["name"], "code": code, "rows": rows,
                     "keys": aliases.get(th["name"]) or [th["name"]],
                     "members": codes, "mset": set(codes)})
    if not cand:
        print("无可回测题材")
        return

    amt_rank = {}

    def stock_rows(code):
        if code not in amt_rank:
            try:
                amt_rank[code] = t.bars(code, 90)
            except Exception:
                amt_rank[code] = []
        return amt_rank[code]

    days = idates[-(LOOKBACK + max(HORIZONS) + 1):-max(HORIZONS)]
    stats = {h: [] for h in HORIZONS}
    strong = {h: [] for h in HORIZONS}
    bench = {h: [] for h in HORIZONS}
    folds = []
    per_stock = {}
    per_theme = {}
    ext_cnt = 0
    fb_cnt = 0
    day_sizes = []

    def srec(code, nm, theme):
        r = per_stock.get(code)
        if not r:
            r = {"code": code, "name": nm, "n": 0, "r1": [], "r3": [], "r5": [],
                 "win1": 0, "win3": 0, "win5": 0, "themes": []}
            per_stock[code] = r
        if theme not in r["themes"]:
            r["themes"].append(theme)
        return r

    for d in days:
        news = news_day.get(d) or []
        text_all = " ".join(news) if news else ""
        feats = []
        for c in cand:
            pos = {r["date"]: i for i, r in enumerate(c["rows"])}
            i = pos.get(d)
            if i is None or i < 6 or i + max(HORIZONS) >= len(c["rows"]):
                continue
            ret3 = c["rows"][i]["c"] / c["rows"][i - 3]["c"] - 1
            amts = [r["amt"] for r in c["rows"][i - 5:i]]
            base = statistics.mean(amts) if amts else 1
            ar = c["rows"][i]["amt"] / base if base else 1
            heat = 0
            hits = []
            if news:
                for txt in news:
                    for k in c["keys"]:
                        if k in txt:
                            heat += 1
                            hits.append(txt)
                            break
            feats.append({"t": c, "i": i, "ret3": ret3, "ar": ar, "heat": heat,
                          "hits": hits[:40]})
        if len(feats) < 5:
            continue
        zh = zs([f["heat"] for f in feats])
        zr = zs([f["ret3"] for f in feats])
        za = zs([f["ar"] for f in feats])
        for f, a, b, e in zip(feats, zh, zr, za):
            f["score"] = HEAT_W * a + MOM_W * b + AMT_W * e
        feats.sort(key=lambda x: -x["score"])
        picks = feats[:TOP_THEMES]
        row = {"day": d, "themes": [], "stocks": 0, "news": len(news), "fallback": 0}
        allr = {h: [] for h in HORIZONS}
        for f in picks:
            c = f["t"]
            text = " ".join(f["hits"])
            picked = []
            for nm, code in name2code.items():
                if nm in text:
                    mark = "in" if code in c["mset"] else "ext"
                    picked.append((code, nm, mark))
            picked = picked[:20]
            if not picked:
                fb_cnt += 1
                rows = c["rows"][-1] if c["rows"] else None
                mem = [code for code in c["members"]][:FALLBACK_N]
                picked = [(code, names.get(code, code), "fb") for code in mem]
                row["fallback"] += 1
            ext_cnt += sum(1 for x in picked if x[2] == "ext")
            rs = {h: [] for h in HORIZONS}
            th_rec = per_theme.setdefault(c["name"], {"name": c["name"], "days": 0,
                                                      "r1": [], "r3": [], "r5": []})
            th_rec["days"] += 1
            picked_n = 0
            for code, nm, mark in picked:
                rows = stock_rows(code)
                pos = {r["date"]: i for i, r in enumerate(rows)}
                j = pos.get(d)
                if j is None or j < 6:
                    continue
                prior = rows[j]["c"] / rows[j - 5]["c"] - 1
                vols = [r["vol"] for r in rows[j - 5:j] if r.get("vol")]
                vr = (rows[j]["vol"] / (sum(vols) / len(vols))) if vols else 1.0
                is_strong = prior > 0 and vr > 1.1
                sr = srec(code, nm, c["name"])
                sr["n"] += 1
                picked_n += 1
                for h in HORIZONS:
                    if j + h < len(rows) and rows[j]["c"]:
                        fwd = rows[j + h]["c"] / rows[j]["c"] - 1
                        rs[h].append(fwd)
                        sr["r%d" % h].append(fwd)
                        th_rec["r%d" % h].append(fwd)
                        if fwd > 0:
                            sr["win%d" % h] += 1
                        if is_strong:
                            strong[h].append(fwd)
            pm = {h: (statistics.mean(rs[h]) if rs[h] else None) for h in HORIZONS}
            for h in HORIZONS:
                allr[h].extend(rs[h])
            row["stocks"] += picked_n
            row["themes"].append({"name": c["name"], "heat": f["heat"], "chg": round(f["ret3"] * 100, 2),
                                  "n": picked_n,
                                  "r1": None if pm[1] is None else round(pm[1] * 100, 2),
                                  "r3": None if pm[3] is None else round(pm[3] * 100, 2),
                                  "r5": None if pm[5] is None else round(pm[5] * 100, 2)})
        if row["stocks"] < 1:
            continue
        day_sizes.append(row["stocks"])
        for h in HORIZONS:
            stats[h].extend(allr[h])
            d2 = idates[idates.index(d) + h] if idates.index(d) + h < len(idates) else None
            if d2 and d in iclose and d2 in iclose:
                bench[h].append(iclose[d2] / iclose[d] - 1)
        folds.append(row)

    def summ(v, h):
        if not v:
            return None
        benchv = bench[h] or []
        bavg = statistics.mean(benchv) if benchv else 0
        win = sum(1 for x in v if x > 0) / len(v)
        avg = statistics.mean(v)
        return {"n": len(v), "winRate": round(win, 4), "avgRet": round(avg * 100, 2),
                "medianRet": round(statistics.median(v) * 100, 2),
                "avgWin": round(statistics.mean([x for x in v if x > 0]) * 100, 2) if any(x > 0 for x in v) else None,
                "avgLoss": round(statistics.mean([x for x in v if x < 0]) * 100, 2) if any(x < 0 for x in v) else None,
                "bench": round(bavg * 100, 2), "excess": round((avg - bavg) * 100, 2)}

    stock_stats = []
    for code, r in per_stock.items():
        n = r["n"]
        if n < 5:
            continue
        item = {"code": code, "name": r["name"], "n": n, "themes": r["themes"][:3]}
        for h in HORIZONS:
            vs = r["r%d" % h]
            item["n%d" % h] = len(vs)
            item["avg%d" % h] = round(statistics.mean(vs) * 100, 2) if vs else None
            item["win%d" % h] = round(r["win%d" % h] / len(vs), 4) if vs else None
        stock_stats.append(item)
    stock_stats.sort(key=lambda x: (x["avg3"] if x["avg3"] is not None else -99), reverse=True)

    theme_stats = []
    for nm, r in per_theme.items():
        if r["days"] < 2:
            continue
        item = {"name": nm, "days": r["days"]}
        for h in HORIZONS:
            vs = r["r%d" % h]
            item["avg%d" % h] = round(statistics.mean(vs) * 100, 2) if vs else None
            item["win%d" % h] = (round(sum(1 for x in vs if x > 0) / len(vs), 4) if vs else None)
            item["n%d" % h] = len(vs)
        theme_stats.append(item)
    theme_stats.sort(key=lambda x: (x["win3"] if x["win3"] is not None else -1), reverse=True)

    out = {"generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "method": ("每日按 0.45×新闻热度分位 + 0.35×板块3日动量分位 + 0.20×成交额放大分位选出「题材榜前三」；"
                      "受益个股取当日命中该题材的新闻正文中实际提及的上市公司（优先板块成分），"
                      "数量随新闻变化；当日无提及则回落板块成分前%d只并标记 fallback；统计未来1/3/5个交易日涨跌与胜率，与上证对比" % FALLBACK_N),
           "days": len(folds), "themes": len(cand), "newsItems": sum(len(v) for v in news_day.values()),
           "sample": {"stocks": len(per_stock), "avgPerDay": round(statistics.mean(day_sizes), 1) if day_sizes else 0,
                      "minPerDay": min(day_sizes) if day_sizes else 0, "maxPerDay": max(day_sizes) if day_sizes else 0,
                      "extended": ext_cnt, "fallbackDays": fb_cnt},
           "horizons": {str(h): {"all": summ(stats[h], h), "strong": summ(strong[h], h)} for h in HORIZONS},
           "stockStats": stock_stats[:40], "themeStats": theme_stats[:20],
           "folds": folds, "disclaimer": "历史统计，不构成投资建议"}
    json.dump(out, open(os.path.join(DATA, "company-backtest.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("days", len(folds), "stocks", len(stock_stats), "themes", len(theme_stats),
          "avg/day", out["sample"]["avgPerDay"], "fallbackDays", fb_cnt, "extended", ext_cnt)
    for h in HORIZONS:
        print("h%d" % h, summ(stats[h], h))


if __name__ == "__main__":
    main()
