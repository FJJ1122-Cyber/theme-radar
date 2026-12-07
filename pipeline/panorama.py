#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""全景看板数据合成 v4
- 行情/板块/历史：本地通达信（vipdoc/*.day），不再依赖同花顺/新浪
- 题材：radar-v6 融合分 + 催生概率；x=资金(成交额代理)、y=概率 两维
- 新闻：事件流（政策/产业/社会/公司）+ 官方第一手源（国务院/发改委/证监会/央行/财政部/统计局/工信部）
输出 data/panorama.json
"""
import io
import json
import os
import sys
import time
import re

import cycle_knn
import tdx_local as tdx
import official_news
import news_events as ne

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def load(name):
    p = os.path.join(DATA, name)
    return json.load(io.open(p, "r", encoding="utf-8")) if os.path.exists(p) else None


def num(v, d=0.0):
    try:
        return float(v)
    except Exception:
        return d


def pct_rank(values):
    n = len(values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: values[i])
    out = [0.0] * n
    for pos, i in enumerate(order):
        out[i] = pos / (n - 1) if n > 1 else 0.5
    return out


def stem(name):
    s = str(name or "")
    for suf in ("概念", "板块", "指数", "精选", "成分", "主题", "行业", "基金", "ETF", "-", " "):
        s = s.replace(suf, "")
    return s.strip()


def main():
    r6 = load("radar-v6.json")
    db = load("theme-db.json") or {}
    if not r6:
        raise SystemExit("radar-v6.json 缺失")
    themes = r6.get("themes") or []
    stocks = r6.get("stocks") or []
    changes = r6.get("changes") or {}

    # ---------- 1. 本地通达信行情 ----------
    if not tdx.ROOT:
        raise SystemExit("未找到本地通达信目录，请设置 TDX_HOME")
    bseries = tdx.board_series(30)
    idx = tdx.index("000001", "sh", 120)
    boards = {k: [] for k in ("industry", "concept", "style")}
    fund_raw = {}
    hist_src = {}
    for b in bseries:
        grp = {"industry": "industry", "concept": "concept", "style": "style",
               "region": "style"}.get(b["kind"], "concept")
        b["group"] = grp
        fund_raw[b["name"]] = num(b.get("amount"))
        hist_src[b["name"]] = b.get("history") or []
        boards[grp].append({"name": b["name"], "code": b["code"], "group": grp,
                            "chg": b["chg"], "amount": b["amount"], "vol": b["vol"],
                            "close": b["close"], "date": b["date"], "amt_ratio": b.get("amt_ratio")})
    # 资金分：成交额截面分位 60% + 成交额/5日均 分位 40%（均为成交活跃度代理）
    amt_vals = []
    ratio_vals = []
    order = []
    for g in boards.values():
        for b in g:
            order.append(b)
            amt_vals.append(num(b["amount"]))
            ratio_vals.append(num(b.get("amt_ratio"), 1.0))
    pr_amt = pct_rank(amt_vals)
    pr_ratio = pct_rank(ratio_vals)
    for i, b in enumerate(order):
        b["fund"] = round(100 * (0.6 * pr_amt[i] + 0.4 * pr_ratio[i]), 1)
    for g in boards.values():
        g.sort(key=lambda x: x["amount"], reverse=True)
    fund_by_name = {b["name"]: b for b in order}
    # 指数历史（用于顶栏）
    market = {
        "index": {"code": "000001", "name": "上证指数", "close": idx.get("close"), "chg": idx.get("chg"),
                  "date": idx.get("date"), "amount": idx.get("amount"),
                  "history": idx.get("history") or []},
        "direction": (r6.get("market") or {}).get("direction") or {},
        "localDate": idx.get("date"), "source": "通达信本地库",
    }
    history = {}
    for b in order:
        h = hist_src.get(b["name"]) or []
        if h:
            history[b["name"]] = {"d": [r["d"] for r in h], "c": [r["c"] for r in h],
                                  "v": [r.get("vol") for r in h], "a": [r.get("amt") for r in h]}

    # ---------- 2. 新闻：官方第一手 + 事件流 ----------
    official = official_news.fetch_all()
    theme_names = [t["name"] for t in themes]
    theme_tokens = {}
    for t in themes:
        toks = {stem(t["name"])} | set(stem(k) for k in (t.get("aliases") or []))
        theme_tokens[t["name"]] = [x for x in toks if len(x) >= 2]

    def ev_themes(title):
        hit = []
        low = (title or "").lower()
        for name in theme_names:
            for tk in theme_tokens[name]:
                if tk and (tk in title or tk.lower() in low):
                    hit.append(name)
                    break
        return hit[:3]

    events = {"policy": [], "industry": [], "social": [], "company": []}
    for typ, rows in changes.items():
        for e in rows or []:
            if typ in events:
                events[typ].append({"title": e.get("title"), "time": e.get("time"), "source": e.get("source"),
                                    "change": e.get("change"), "tags": (e.get("tags") or [])[:3],
                                    "themes": (e.get("themes") or [])[:3], "official": False,
                                    "type": typ, "link": e.get("link") or ""})
    off_types = {"policy": 0, "industry": 0, "social": 0}
    official = [it for it in official if it.get("date") and it["date"] >= "2026-09-01"]

    for it in official:
        title = it["title"]
        age_h = 999
        try:
            y, m, d = [int(x) for x in it["date"].split("-")]
            ts = time.mktime((y, m, d, 9, 0, 0, 0, 0, -1))
            age_h = max(0.0, (time.time() - ts) / 3600.0)
        except Exception:
            pass
        item = {"authority": 1.0, "impact": 0.55, "timeliness": round(max(0.05, min(1.0, 1 - age_h / 48)), 3)}
        etype, score, tags = ne.classify(title, item)
        if etype == "none" or score < 0.30 or ne.hits(title, ne.NOISE):
            continue
        events.setdefault(etype, []).append({
            "title": title, "time": it.get("date"), "source": it["source"], "change": score,
            "tags": tags + ["官方"], "themes": ev_themes(title), "official": True,
            "type": etype, "link": it.get("url", ""),
        })
        off_types[etype] = off_types.get(etype, 0) + 1
    def ev_key(e):
        base = num(e.get("change")) * (2.4 if e.get("official") else 1.0)
        tags = e.get("tags") or []
        if any(t in ("人事", "贸易/制裁") for t in tags):
            base *= 1.45
        return base

    for k in list(events.keys()):
        seen, rows, off = set(), [], 0
        for e in sorted(events[k], key=ev_key, reverse=True):
            key = stem(e.get("title"))[:24]
            if key in seen:
                continue
            if e.get("official"):
                if off >= 6:
                    continue
                off += 1
            seen.add(key)
            rows.append(e)
        if k == "company":
            promo = [e for e in rows if "人事" in (e.get("tags") or [])][:2]
        elif k == "policy":
            hard = ("制裁", "实体清单", "出口管制", "关税", "国产替代", "断供", "禁售", "反倾销")
            promo = [e for e in rows if "贸易/制裁" in (e.get("tags") or []) and any(w in (e.get("title") or "") for w in hard)][:3]
        else:
            promo = []
        events[k] = promo + [e for e in rows if e not in promo]
    ev_by_theme = {}
    for typ, rows in events.items():
        for e in rows:
            for t in (e.get("themes") or []):
                ev_by_theme.setdefault(t, []).append(e)
    for k in list(ev_by_theme.keys()):
        ev_by_theme[k].sort(key=lambda x: (x.get("weight") or 0), reverse=True)

    # ---------- 3. 题材：概率 + 资金 + 象限 ----------
    def lcs(a, b, cap=8):
        if not a or not b:
            return 0
        best = 0
        for i in range(len(a)):
            for j in range(len(b)):
                k = 0
                while i + k < len(a) and j + k < len(b) and a[i + k] == b[j + k] and k < cap:
                    k += 1
                best = max(best, k)
        return best

    def match_board(name):
        if name in fund_by_name:
            return fund_by_name[name]
        st = stem(name)
        for bname, b in fund_by_name.items():
            bst = stem(bname)
            if st and (st == bst or st in bst or bst in st):
                return b
        best, best_l = None, 0
        for bname, b in fund_by_name.items():
            bst = stem(bname)
            l = lcs(st, bst, 4)
            if l >= 2 and (l > best_l or (l == best_l and best is not None and (b.get("fund") or 0) > (best.get("fund") or 0))):
                best, best_l = b, l
        return best

    def blend(t):
        comp = t.get("components") or {}
        p = 0.55 * num(comp.get("fast")) + 0.30 * min(1.0, num(t.get("change"))) + 0.15 * num(comp.get("tfidf"))
        return round(min(0.95, max(0.02, p)), 4)

    out_themes = []
    for t in themes[:80]:
        name = t["name"]
        b = match_board(name)
        fund = b["fund"] if b else 50.0
        prob = blend(t)  # 原始概率（fastText 热度 0.55 + 变化 0.30 + tfidf 0.15）
        out_themes.append({
            "name": name, "prob": prob, "fund": fund, "quad": "",
            "score": round(num(t.get("score")), 1),
            "fast": round(num((t.get("components") or {}).get("fast")), 4),
            "change": round(num(t.get("change")), 3),
            "tfidf": round(num((t.get("components") or {}).get("tfidf")), 3),
            "news": t.get("newsCount") or 0,
            "rank": t.get("rank"), "rankDelta": t.get("rankDelta") or 0,
            "chain": t.get("chain") or {},
            "board": ({"name": b["name"], "code": b["code"], "group": b["group"], "chg": b["chg"],
                       "amount": b["amount"], "fund": b["fund"], "date": b["date"]} if b else
                      {"name": name, "chg": num((t.get("board") or {}).get("chg")), "amount": None, "fund": fund}),
            "events": (ev_by_theme.get(name) or []),
            "newsList": (t.get("evidence") or [])[:8],
            "members": [],
            "hasHistory": bool(b and b["name"] in history),
        })
    # v7.7：题材新闻派生「相关事件」 + 时效衰减
    import datetime as _dt
    def _hours(txt):
        try:
            ts = _dt.datetime.strptime(txt, "%Y-%m-%d %H:%M")
            return max(0.0, (_dt.datetime.now() - ts).total_seconds() / 3600.0)
        except Exception:
            return None
    for th in out_themes:
        nl = th.get("newsList") or []
        ages = [x for x in (_hours(n.get("time") or "") for n in nl) if x is not None]
        fresh = 1.0
        if ages:
            avg = sum(ages) / len(ages)
            fresh = max(0.0, min(1.0, 2.718 ** (-avg / 48.0)))
        th["fresh"] = round(fresh * 100, 1)
        # 新闻派生的轻事件（补齐事件桶截断造成的「有热度无新闻」）
        if not th.get("events"):
            derived = []
            for n in nl[:4]:
                etype, score, tags = ne.classify(n.get("title") or "", {"authority": 0.8, "impact": 0.5, "timeliness": 0.5})
                _low = (n.get("title") or "").lower()
                if etype in ("none", "industry") and any(o in _low for o in getattr(ne, "COMPANY_ORGS", [])):
                    etype = "company"
                if etype == "none":
                    etype = "industry"
                derived.append({"title": n.get("title"), "time": n.get("time"), "source": n.get("source"),
                                "change": round(max(0.3, min(0.9, float(n.get("weight") or 0.4))), 3),
                                "tags": (tags or [])[:2], "themes": [th["name"]], "official": False,
                                "type": etype, "link": "", "derived": True,
                                "heat": round(max(0.3, min(0.9, float(n.get("weight") or 0.4))) * 100)})
            th["events"] = derived
        # 时效调整概率：越新权重越高，最多下调 18%
        th["prob"] = round(min(0.95, max(0.02, th["prob"] * (0.82 + 0.28 * fresh))), 4)

    db_by_name = {t["name"]: t for t in (db.get("themes") or [])}
    db_stems = {stem(t["name"]): t for t in (db.get("themes") or [])}

    def db_lookup(name):
        t = db_by_name.get(name)
        if t:
            return t
        st = stem(name)
        if st in db_stems:
            return db_stems[st]
        for k, v in db_stems.items():
            if st and (st in k or k in st):
                return v
        return {}

    for th in out_themes:
        dbt = db_lookup(th["name"])
        th["members"] = [{"name": m.get("name"), "code": m.get("code"), "tier": m.get("tier"),
                          "chg": round(num(m.get("chg")), 2)} for m in (dbt.get("members") or [])[:6]]
    # 概率截面校准：原始概率是「热度延续」的绝对概率，普遍偏低；映射到截面分位（5%~95%），
    # 表示「相对全市场题材，催生主线的相对概率」，页面上明确标注口径
    raws = [th["prob"] for th in out_themes]
    ranks = pct_rank(raws)
    for th, rk in zip(out_themes, ranks):
        th["probRaw"] = th["prob"]
        th["prob"] = round(0.05 + 0.90 * rk, 4)
        th["quad"] = ("主线" if (th["prob"] >= 0.5 and th["fund"] >= 50) else
                      "潜伏" if th["prob"] >= 0.5 else
                      "拥挤" if th["fund"] >= 50 else "冷门")
    out_themes.sort(key=lambda x: x["prob"], reverse=True)
    for i, th in enumerate(out_themes):
        th["rankNew"] = i + 1


    # ---------- 新闻三性评分（权威 / 及时 / 真实） ----------
    SOURCE_AUTH = {"中国政府网": 1.0, "国家发改委": 0.98, "中国证监会": 0.98, "中国人民银行": 0.97,
                   "财政部": 0.97, "国家统计局": 0.96, "工业和信息化部": 0.96,
                   "证券时报": 0.92, "新华网": 0.95, "新华财经": 0.90,
                   "财联社": 0.72, "东方财富": 0.68, "同花顺": 0.66, "新浪财经": 0.62, "新浪": 0.62}
    TRUSTED = {"财联社", "证券时报", "新华网", "新华财经", "中国政府网", "国家发改委", "中国证监会",
               "中国人民银行", "财政部", "国家统计局", "工业和信息化部"}

    def now_ts():
        return time.mktime(time.localtime())

    def parse_ts(t):
        t = str(t or "").strip()
        m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{1,2}))?", t)
        if not m:
            return None
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        hh = int(m.group(4) or 9)
        mm = int(m.group(5) or 0)
        try:
            return time.mktime((y, mo, d, hh, mm, 0, 0, 0, -1))
        except Exception:
            return None

    def tri_attr(e):
        src = e.get("source") or ""
        auth = 1.0 if e.get("official") else SOURCE_AUTH.get(src, 0.65)
        ts = parse_ts(e.get("time"))
        if ts:
            age_h = max(0.0, (now_ts() - ts) / 3600.0)
        else:
            age_h = 72.0
        timeliness = max(0.05, min(1.0, 1.0 / (1.0 + age_h / 48.0)))
        authent = 0.98 if e.get("official") else (0.88 if src in TRUSTED else 0.76)
        e.update({"auth": round(auth, 2), "timeliness": round(timeliness, 2),
                  "authent": round(authent, 2),
                  "weight": round(auth * 0.45 + timeliness * 0.30 + authent * 0.25, 3)})
        return e

    for k in list(events.keys()):
        events[k] = [tri_attr(e) for e in events[k]]
        for e in events[k]:
            e["type"] = k
            e["heat"] = round(100.0 * (0.65 * num(e.get("weight")) + 0.35 * min(1.0, num(e.get("change")))), 1)

    official_out = []
    for it in official:
        e = {"title": it["title"], "time": it.get("date"), "source": it["source"],
             "link": it.get("url", ""), "official": True}
        tri_attr(e)
        ctype, cscore, ctags = ne.classify(it["title"], {"authority": 1.0, "impact": 0.55, "timeliness": 0.6})
        if ctype == "none":
            ctype, cscore = "policy", max(0.28, min(0.6, 0.3 * e["weight"]))
        e.update({"type": ctype, "change": round(cscore, 3), "tags": (ctags or [])[:3],
                  "heat": round(100.0 * (0.7 * num(e.get("weight")) + 0.3 * cscore), 1)})
        official_out.append(e)
    official_out.sort(key=lambda x: (x.get("time") or "", x.get("weight") or 0), reverse=True)
    official_out = official_out[:40]

    # ---------- 4. 个股：本地行情快照 + 近 40 日走势 ----------
    out_stocks = []
    codes = []
    for s in stocks[:40]:
        if s.get("code"):
            codes.append(str(s["code"]).zfill(6))
    for m in db_by_name.values():
        for mm in (m.get("members") or [])[:2]:
            if mm.get("code"):
                codes.append(str(mm["code"]).zfill(6))
    codes = list(dict.fromkeys(codes))[:180]
    met = tdx.stock_metrics(codes)
    snap = tdx.stock_snapshot(codes)
    for s in stocks[:40]:
        c = str(s.get("code") or "").zfill(6)
        q = snap.get(c) or {}
        tier = s.get("tier") or ""
        th = next((x for x in out_themes if x["name"] == s.get("theme")), None)
        base = num(s.get("score"))
        sc = 0.5 * (th["prob"] if th else 0.3) + 0.2 * base + 0.15 * {"上游": 1.0, "中游": 0.95, "下游": 0.82}.get(tier, 0.9) * 0.6 \
             + 0.15 * min(1.0, num(q.get("amount")) / 30.0)
        out_stocks.append({"code": c, "name": s.get("name"), "theme": s.get("theme"), "tier": tier,
                           "prob": (th["prob"] if th else 0.3), "score": round(sc, 3),
                           "chg": q.get("chg", num(s.get("chg"))), "amount": q.get("amount"), "close": q.get("close"),
                           "tierWeight": {"上游": 1.0, "中游": 0.95, "下游": 0.82}.get(tier, 0.9),
                           "ret5": (met.get(c) or {}).get("ret5"), "ret20": (met.get(c) or {}).get("ret20"),
                           "volRatio": (met.get(c) or {}).get("volRatio"), "ma20gap": (met.get(c) or {}).get("ma20gap"),
                           "_hist": [{"d": r["d"], "c": r["c"], "v": r.get("vol")} for r in tdx.stock_history(c, 30)]})
    out_stocks.sort(key=lambda x: x["score"], reverse=True)

    # 题材 → 板块成分 / 产业链公司 / 新闻受益公司（通达信板块成分 + 本地快照）
    names = tdx.stock_names()
    blocks = tdx.block_table()
    tier_by_code = {}
    for th in out_themes:
        for m in (th.get("members") or []):
            cd = str(m.get("code") or "").zfill(6)
            if cd and cd != "000000":
                tier_by_code[cd] = m.get("tier") or ""

    theme_codes, all_codes = {}, []
    for th in out_themes:
        b = th.get("board") or {}
        ent = blocks.get(str(b.get("code") or "")) or {}
        mem = [c for _m, c in (ent.get("members") or [])][:80]
        theme_codes[th["name"]] = mem
        all_codes.extend(mem)
    uniq = list(dict.fromkeys(all_codes))
    bsnap = tdx.stock_snapshot(uniq) if uniq else {}
    _mcodes = list(dict.fromkeys(list(bsnap.keys()) + [str(x.get("code") or "").zfill(6) for x in out_stocks if x.get("code")]))
    met.update(tdx.stock_metrics(_mcodes))

    st_by_theme = {}
    for s in out_stocks:
        st_by_theme.setdefault(s.get("theme") or "", []).append(s)

    for th in out_themes:
        mem = theme_codes.get(th["name"]) or []
        rows = []
        for c in mem:
            q = bsnap.get(c) or {}
            m = met.get(c) or {}
            rows.append({"code": c, "name": names.get(c) or "", "chg": q.get("chg"),
                         "amount": q.get("amount"), "tier": tier_by_code.get(c) or "",
                         "close": q.get("close") if q.get("close") is not None else m.get("close"),
                         "ret5": m.get("ret5"), "ret20": m.get("ret20"),
                         "volRatio": m.get("volRatio"), "ma20gap": m.get("ma20gap"), "high20": m.get("high20")})
        rows.sort(key=lambda x: x.get("amount") or 0, reverse=True)
        rows = rows[:14]
        th["boardStocks"] = rows
        th["stockList"] = [{"code": r["code"], "name": r["name"], "chg": r["chg"], "amount": r["amount"],
                            "score": next((x["score"] for x in (st_by_theme.get(th["name"]) or []) if x["code"] == r["code"]), None),
                            "tier": r["tier"], "theme": th["name"],
                            "close": r.get("close"), "ret5": r.get("ret5"), "ret20": r.get("ret20"),
                            "volRatio": r.get("volRatio"), "ma20gap": r.get("ma20gap")} for r in rows[:10]]
        by = {"上游": [], "中游": [], "下游": []}
        for r in rows:
            t = r["tier"] if r["tier"] in by else ""
            if t:
                by[t].append(r)
        for r in rows:
            if any(r is x for v in by.values() for x in v):
                continue
            by["中游"].append(r)
        if not by["上游"] and not by["中游"] and not by["下游"]:
            by["中游"] = rows[:10]
        th["chainStocks"] = by
        th["chainLabels"] = {"up": (th.get("chain") or {}).get("up") or [],
                             "mid": (th.get("chain") or {}).get("mid") or [],
                             "down": (th.get("chain") or {}).get("down") or []}
        th["boardMemberCount"] = len(mem)

    name_to_theme = {th["name"]: th for th in out_themes}
    for th in out_themes:
        labels = th.get("chainLabels") or {}
        extra = {"上游": [], "下游": []}
        for side, key in (("上游", "up"), ("下游", "down")):
            for lab in (labels.get(key) or [])[:3]:
                core = lab.replace("材料", "").replace("设备", "").replace("应用", "").replace("制造", "").strip()
                if len(core) < 2:
                    continue
                cand = [x for x in out_themes
                        if x["name"] != th["name"] and (core in x["name"] or x["name"] in core or core in stem(x["name"]))]
                for c in cand[:2]:
                    for r in (c.get("boardStocks") or [])[:2]:
                        if r.get("code") and not any(x.get("code") == r["code"] for x in extra[side]):
                            extra[side].append(dict(r, fromTheme=c["name"]))
        if extra["上游"]:
            th["chainStocks"]["上游"] = extra["上游"][:6]
        if extra["下游"]:
            th["chainStocks"]["下游"] = extra["下游"][:6]

    for k in list(events.keys()):
        for e in events[k]:
            ns = [n for n in (e.get("themes") or []) if n in name_to_theme]
            if not ns:
                ns = [n for n in ev_themes(e.get("title") or "") if n in name_to_theme]
            e["themes"] = ns[:3]
            ben = []
            for n in ns[:2]:
                th = name_to_theme.get(n) or {}
                for s in (th.get("boardStocks") or [])[:4]:
                    if s.get("code") and not any(b.get("code") == s["code"] for b in ben):
                        ben.append({"code": s["code"], "name": s.get("name"), "theme": n,
                                    "score": next((x["score"] for x in (st_by_theme.get(n) or []) if x["code"] == s["code"]), None),
                                    "chg": s.get("chg"), "close": s.get("close"), "ret5": s.get("ret5"),
                                    "ret20": s.get("ret20"), "amount": s.get("amount"),
                                    "prob": round((th.get("prob") or 0) * 100, 1)})
                for s in (st_by_theme.get(n) or [])[:2]:
                    if not any(b.get("code") == s["code"] for b in ben):
                        ben.append({"code": s["code"], "name": s["name"], "theme": n,
                                    "score": s["score"], "chg": s["chg"], "close": s.get("close"),
                                    "ret5": s.get("ret5"), "ret20": s.get("ret20"), "amount": s.get("amount"),
                                    "prob": round((th.get("prob") or 0) * 100, 1)})
            e["benefit"] = ben[:6]

    # ---------- 5. 回测 ----------
    f5 = load("theme-fasttext.json") or {}
    m5 = f5.get("model") or {}
    wf = m5.get("walkForward") or {}
    folds = wf.get("folds") or []
    rows, cum = [], 0.0
    for f in folds:
        hit, base = num(f.get("top10Hit")), num(f.get("baseRate"))
        cum += (hit - base)
        rows.append({"day": f.get("day"), "hit": round(hit, 3), "base": round(base, 3),
                     "acc": round(num(f.get("acc")), 3), "auc": round(num(f.get("auc")), 3), "cum": round(cum, 3)})
    mean = wf.get("mean") or {}
    stat5 = f5.get("stats") or {}
    backtest = {
        "current": {
            "model": "fastText（numpy 自实现：子词哈希 + 线性 softmax + 网格自动调参）",
            "params": m5.get("params") or {},
            "autotune": (m5.get("autotune") or {}),
            "label": m5.get("label") or "",
            "generatedAt": f5.get("generatedAt"),
            "news": stat5.get("news"),
            "themes": stat5.get("themes") or len(out_themes),
            "samples": stat5.get("labeledSamples"),
            "totalSamples": stat5.get("totalSamples"),
            "labelDays": stat5.get("labelDays"),
            "predictionDay": stat5.get("predictionDay"),
            "folds": rows,
            "mean": {"acc": num(mean.get("acc")), "auc": num(mean.get("auc")),
                     "precision": num(mean.get("precision")), "recall": num(mean.get("recall")),
                     "top10Hit": num(mean.get("top10Hit")), "baseRate": num(mean.get("baseRate")),
                     "folds": mean.get("folds") if isinstance(mean.get("folds"), int) else len(folds),
                     "samples": mean.get("samples")},
            "avgHit": round(sum(r["hit"] for r in rows) / len(rows), 3) if rows else 0,
            "avgBase": round(sum(r["base"] for r in rows) / len(rows), 3) if rows else 0,
            "cumExcess": round(cum, 3),
            "note": "仅保留当前线上模型（fastText 题材热度概率）的 walk-forward 回测；随机森林对照实验已下线归档。",
        }
    }

    # ---------- 6. 输出 ----------
    counts = dict((r6.get("meta") or {}).get("counts") or {})
    nq = dict((r6.get("meta") or {}).get("newsQuality") or {})
    nq["official"] = len(official)
    # v5.3 全部个股近 30 日收盘序列（供弹窗走势图）
    _hd = [x["d"] for x in (market.get("index", {}).get("history") or [])]
    _codes = set()
    for th in out_themes:
        for x in (th.get("boardStocks") or [])[:14]:
            if x.get("code"):
                _codes.add(str(x["code"]).zfill(6))
        for x in (th.get("stockList") or [])[:10]:
            if x.get("code"):
                _codes.add(str(x["code"]).zfill(6))
        for x in (th.get("chainStocks") or {}).get("中游", [])[:10]:
            if x.get("code"):
                _codes.add(str(x["code"]).zfill(6))
    _hist = {}
    if _hd:
        for _c in _codes:
            try:
                rows = tdx.stock_history(_c, len(_hd))
            except Exception:
                continue
            m = {r["d"]: r["c"] for r in rows}
            _hist[_c] = [m.get(d) for d in _hd]

    company_backtest = None
    try:
        _cbp = os.path.join(DATA, "company-backtest.json")
        if os.path.exists(_cbp):
            company_backtest = json.load(open(_cbp, encoding="utf-8"))
    except Exception as _e:
        print("companyBacktest skip:", _e, file=sys.stderr)

    out = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "predictionDay": (r6.get("meta") or {}).get("predictionDay"),
        "news": (r6.get("meta") or {}).get("news"),
        "counts": counts,
        "newsQuality": nq,
        "market": market,
        "boards": boards,
        "history": history,
        "themes": out_themes,
        "histDates": _hd,
        "stockHist": _hist,
        "stocks": out_stocks,
        "events": events,
        "officialNews": official_out,
        "official": {"count": len(official), "byType": off_types,
                     "sources": sorted({o["source"] for o in official})},
        "backtest": backtest,
        "companyBacktest": company_backtest,
        "cycleBacktest": (json.load(open(os.path.join(DATA, "cycle-backtest.json"), encoding="utf-8")) if os.path.exists(os.path.join(DATA, "cycle-backtest.json")) else None),
        "playbookBacktest": (json.load(open(os.path.join(DATA, "playbook-backtest.json"), encoding="utf-8")) if os.path.exists(os.path.join(DATA, "playbook-backtest.json")) else None),
        "method": dict(r6.get("method") or {}, source="行情：通达信本地库；新闻：融合事件流 + 官方第一手源"),
        "disclaimer": r6.get("disclaimer"),
    }
    try:
        out["cycle"] = cycle_knn.compute_cycle(out["themes"], history, (market.get("index") or {}).get("history"))
    except Exception as e:
        out["cycle"] = None
        sys.stderr.write("cycle failed: %r\n" % (e,))
    p = os.path.join(DATA, "panorama.json")
    io.open(p, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    sys.stderr.write("panorama v4 %.1f KB | industry=%d concept=%d style=%d hist=%d themes=%d stocks=%d "
                     "official=%d events=%s\n" % (
                         os.path.getsize(p) / 1024.0, len(boards["industry"]), len(boards["concept"]),
                         len(boards["style"]), len(history), len(out_themes), len(out_stocks), len(official),
                         {k: len(v) for k, v in events.items()}))


if __name__ == "__main__":
    main()
