# -*- coding: utf-8 -*-
"""题材雷达 v6：把 v3/v4/v5/v5.1 四个视图融合成一个统一数据源。

输入（均已由各自管线生成）：
  data/theme-db.json         题材库（595 题材 + 成分股 + 产业链）
  data/theme-fasttext.json   v5  fastText 热度概率 / 方向概率 / 题材证据
  data/theme-radar.json      v4  TF-IDF + 随机森林 3 日超额概率
  data/event-radar.json      v5.1 政策/产业/社会变化事件 + 受益股
  data/ai-radar.json         AI 市场雷达（上证方向）

输出：data/radar-v6.json  +  data/radar-v6-history.json（最近 30 次排名快照）

用法：
  python radar_v6.py
"""
import argparse
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")

TYPE_LABEL = {"policy": "政策变化", "industry": "产业变化", "social": "社会变化"}

COMPANY_VERBS = ("中标", "获批", "获证", "注册批准", "签订", "签署", "收购", "并购", "回购",
                 "增持", "减持", "定增", "募资", "投产", "扩产", "扩能", "业绩预增", "业绩预告",
                 "新增产能", "出海", "涨价", "提价", "获得订单", "重大合同", "合作", "设立子公司",
                 # 公司重要人事变动
                 "董事长", "副董事长", "总经理", "总裁", "副总裁", "董秘", "董事会秘书", "财务总监",
                 "首席", "高管", "聘任", "任命", "辞职", "辞任", "辞去", "离任", "换届", "换帅",
                 "接任", "提名", "实控人变更", "实际控制人变更", "控制权变更", "法定代表人变更",
                 "股权激励", "员工持股")

DEFAULT_WEIGHTS = {"tfidf": 0.22, "fast": 0.24, "rf": 0.10, "change": 0.18, "fund": 0.18, "chain": 0.08}


def load(name, default=None):
    p = os.path.join(DATA, name)
    if not os.path.exists(p):
        print("  [缺] %s" % name)
        return default
    return json.load(open(p, encoding="utf-8"))


def pct_rank(values):
    n = len(values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values[order[j + 1]] == values[order[i]]:
            j += 1
        pos = (i + j) / 2.0 / max(1, n - 1) * 100.0
        for k in range(i, j + 1):
            ranks[order[k]] = pos
        i = j + 1
    return ranks


def pct(x):
    return max(0.0, min(1.0, float(x)))


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def build(weights=None):
    t0 = time.time()
    weights = weights or DEFAULT_WEIGHTS
    db = load("theme-db.json", {"themes": []})
    fast = load("theme-fasttext.json", {})
    rf = load("theme-radar.json", {})
    ev = load("event-radar.json", {})
    ai = load("ai-radar.json", {})

    db_themes = {t["name"]: t for t in db.get("themes", [])}
    fast_themes = {t["name"]: t for t in fast.get("themes", [])}
    rf_themes = {t["name"]: t for t in rf.get("themes", [])}
    ev_themes = {t["name"]: t for t in ev.get("themes", [])}
    names = list(dict.fromkeys(list(fast_themes) + list(ev_themes) + list(rf_themes)))

    # ---- 资金动向代理：成分股成交额 / 涨跌 / 换手 ----
    fund_raw = {}
    for name in names:
        d = db_themes.get(name) or {}
        members = d.get("members") or []
        amount = sum(float(m.get("amount", 0) or 0) for m in members) if members else 0.0
        board = d.get("sina") or {}
        if not amount and board:
            amount = float(board.get("amount", 0) or 0)
        chgs = [float(m.get("chg", 0) or 0) for m in members if m.get("chg") is not None]
        avg_chg = sum(chgs) / len(chgs) if chgs else float((board or {}).get("chg", 0) or 0)
        turns = [float(m.get("turnover", 0) or 0) for m in members if m.get("turnover") is not None]
        avg_turn = sum(turns) / len(turns) if turns else 0.0
        fund_raw[name] = {"amount": amount, "chg": avg_chg, "turnover": avg_turn,
                          "members": len(members)}
    name_list = list(fund_raw)
    amt_pct = dict(zip(name_list, pct_rank([fund_raw[n]["amount"] for n in name_list])))
    chg_pct = dict(zip(name_list, pct_rank([fund_raw[n]["chg"] for n in name_list])))
    turn_pct = dict(zip(name_list, pct_rank([fund_raw[n]["turnover"] for n in name_list])))

    # ---- 各分项归一 ----
    fast_max = max([fast_themes[n].get("weight", 0) or 0 for n in fast_themes] or [1]) or 1
    change_max = max([ev_themes[n].get("change", 0) or 0 for n in ev_themes] or [100]) or 100

    theme_rows = []
    for name in names:
        f = fast_themes.get(name) or {}
        e = ev_themes.get(name) or {}
        r = rf_themes.get(name) or {}
        d = db_themes.get(name) or {}

        tfidf = clamp((f.get("weight", 0) or 0) / fast_max) if f else 0.0
        fast_p = clamp(f.get("prob", 0) or 0)
        rf_p = clamp((r.get("prob", 0) or 0) / 100.0) if r else 0.0
        change = clamp((e.get("change", 0) or 0) / change_max) if e else 0.0
        fund = 0.55 * (amt_pct.get(name, 0) / 100.0) + 0.30 * (chg_pct.get(name, 0) / 100.0) \
            + 0.15 * (turn_pct.get(name, 0) / 100.0)
        chain = (1.0 if d.get("chain") else 0.45) if d else (0.8 if f.get("chain") else 0.3)
        members = d.get("members") or []

        comp = {"tfidf": round(tfidf, 4), "fast": round(fast_p, 4), "rf": round(rf_p, 4),
                "change": round(change, 4), "fund": round(fund, 4), "chain": round(chain, 4)}
        score = 100.0 * sum(weights[k] * comp[k] for k in weights)

        board = f.get("board") or {}
        if not board and d.get("sina"):
            board = {"code": d["sina"].get("code"), "name": d["sina"].get("name"),
                     "chg": d["sina"].get("chg"), "amount": d["sina"].get("amount")}
        chain_obj = d.get("chain") or f.get("chain") or {}
        evidence = (f.get("evidence") or e.get("evidence") or [])[:4]

        theme_rows.append({
            "name": name,
            "score": round(score, 2),
            "components": comp,
            "prob": fast_p if f else None,
            "retProb": (f.get("retProb") if f else None),
            "rfProb": round(rf_p * 100, 1) if r else None,
            "newsCount": (f.get("n") if f else (e.get("n") if e else (r.get("newsCount") if r else 0))),
            "weight": round(f.get("weight", 0) or 0, 3),
            "change": {"score": round(e.get("change", 0) or 0, 1), "n": e.get("n", 0),
                       "types": e.get("types", [])} if e else None,
            "fund": {"amount": round(fund_raw[name]["amount"], 1), "chg": round(fund_raw[name]["chg"], 2),
                     "turnover": round(fund_raw[name]["turnover"], 2),
                     "amountPct": round(amt_pct.get(name, 0), 1),
                     "chgPct": round(chg_pct.get(name, 0), 1)},
            "board": {"code": board.get("code"), "name": board.get("name"),
                      "chg": round(float(board.get("chg", 0) or 0), 2),
                      "amount": round(float(board.get("amount", 0) or 0), 1)} if board else None,
            "chain": {"up": (chain_obj.get("up") or [])[:6], "mid": (chain_obj.get("mid") or [])[:6],
                      "down": (chain_obj.get("down") or [])[:6]},
            "members": [{"code": m.get("code"), "name": m.get("name"), "tier": m.get("tier", "中游"),
                         "chg": round(float(m.get("chg", 0) or 0), 2),
                         "amount": round(float(m.get("amount", 0) or 0), 1)}
                        for m in members[:6]],
            "evidence": evidence,
        })

    theme_rows.sort(key=lambda x: -x["score"])

    # ---- 动态排名（与上一快照对比）----
    hist_path = os.path.join(DATA, "radar-v6-history.json")
    history = []
    if os.path.exists(hist_path):
        try:
            history = json.load(open(hist_path, encoding="utf-8"))
        except Exception:
            history = []
    prev_ranks = {}
    if history:
        prev_ranks = history[-1].get("ranks", {}) if isinstance(history[-1], dict) else {}
    for i, t in enumerate(theme_rows):
        t["rank"] = i + 1
        old = prev_ranks.get(t["name"])
        t["rankDelta"] = (old - (i + 1)) if old else None
    history.append({"generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "ranks": {t["name"]: t["rank"] for t in theme_rows[:80]}})
    history = history[-30:]
    json.dump(history, open(hist_path, "w", encoding="utf-8"), ensure_ascii=False)

    # ---- 受益公司（事件雷达股 + fastText 股，去重融合）----
    stock_map = {}
    tier_w = {"上游": 1.0, "中游": 0.95, "下游": 0.82}

    def add_stock(code, name, theme, tier, chg, amount, src, base, reason):
        key = code or name
        theme_score = next((x["score"] for x in theme_rows if x["name"] == theme), 40.0)
        s = base or 0.0
        score = 0.50 * theme_score / 100.0 + 0.20 * clamp(s) + 0.15 * tier_w.get(tier, 0.9) * 0.6 \
            + 0.15 * clamp((amount or 0) / 3e10)
        item = {"code": code, "name": name, "theme": theme, "tier": tier,
                "chg": round(float(chg or 0), 2), "amount": round(float(amount or 0), 1),
                "score": round(score, 4), "themeScore": round(theme_score, 1),
                "source": src, "reason": reason}
        if key in stock_map and stock_map[key]["score"] >= item["score"]:
            return
        stock_map[key] = item

    for s in ev.get("stocks", []):
        add_stock(s.get("code"), s.get("name"), s.get("theme"), s.get("tier", "中游"),
                  s.get("chg"), s.get("amount"), "事件穿透",
                  (s.get("score") or 0) * 0.9, s.get("reason", ""))
    for s in fast.get("stocks", []):
        add_stock(s.get("code"), s.get("name"), s.get("theme"), s.get("tier", "中游"),
                  s.get("chg"), s.get("amount"), "热度概率",
                  s.get("score") or 0, s.get("reason", ""))
    stocks = sorted(stock_map.values(), key=lambda x: -x["score"])[:60]

    # ---- 四类变化事件 ----
    changes = {"policy": [], "industry": [], "social": [], "company": []}
    for e in ev.get("events", []):
        title = e.get("title", "")
        is_company = any(v in title for v in COMPANY_VERBS) or ("公告" in title and "：" in title)
        row = {"title": title, "summary": (e.get("summary") or "")[:160],
               "time": e.get("time", ""), "source": e.get("source", ""), "url": e.get("url", ""),
               "type": e.get("type", ""), "change": e.get("change", 0),
               "tags": e.get("tags", []), "themes": e.get("themes", [])[:4],
               "authority": e.get("authority", 0), "authenticity": e.get("authenticity", 0)}
        added = False
        if is_company:
            changes["company"].append(row)
            added = True
        k = e.get("typeKey")
        if k in ("policy", "industry", "social"):
            changes[k].append(row)
        elif k == "company" and not added:
            changes["company"].append(row)
    for k in changes:
        changes[k].sort(key=lambda x: -(x.get("change") or 0))

    # ---- 市场方向 ----
    pred = (ai.get("prediction") or {})
    index = (ai.get("index") or {})
    up = float(pred.get("upProbability", 0) or 0)
    hot_probs = [t["prob"] for t in theme_rows[:40] if t.get("prob") is not None]
    heat_share = (sum(1 for p in hot_probs if p >= 0.40) / len(hot_probs)) if hot_probs else 0.0
    label = "看多" if up >= 0.58 else ("看空" if up <= 0.42 else "震荡")
    direction = {"targetDate": pred.get("targetDate", ""), "upProbability": up,
                 "downProbability": round(1 - up, 4), "label": label,
                 "confidence": round(abs(up - 0.5) * 2, 4),
                 "heatShare": round(heat_share, 4),
                 "heatLabel": ("题材活跃" if heat_share >= 0.6 else ("结构性活跃" if heat_share >= 0.3 else "题材偏冷")),
                 "model": "fastText 题材热度 + 随机森林指数方向（融合）"}

    # ---- 回测指标 ----
    fw = ((fast.get("model") or {}).get("walkForward") or {})
    folds = fw.get("folds") or []
    if isinstance(folds, dict):
        folds = [folds]
    if not folds:
        folds = [fw]

    def _mean(key):
        vals = [float(f.get(key, 0) or 0) for f in folds if isinstance(f, dict)]
        return sum(vals) / len(vals) if vals else 0.0

    rfw = (((rf.get("model") or {}).get("themeRf") or {}).get("walkForward") or {})
    rstock = (((rf.get("model") or {}).get("stockRf") or {}).get("walkForward") or {})
    backtest = {
        "fasttext": {"acc": round(_mean("acc"), 4), "auc": round(_mean("auc"), 4),
                     "top10Hit": round(_mean("top10Hit"), 4),
                     "baseRate": round(_mean("baseRate") or _mean("posRate"), 4),
                     "folds": len(folds), "label": "题材热度 3 日延续（fastText）"},
        "rfTheme": {"acc": round(float(rfw.get("acc", 0) or 0), 4),
                    "auc": round(float(rfw.get("auc", 0) or 0), 4),
                    "top10Hit": round(float(rfw.get("top10_hit", 0) or 0), 4),
                    "baseRate": round(float(rfw.get("posRate", 1.0 / 3.0) or 1.0 / 3.0), 4),
                    "folds": int(rfw.get("days", 0) or 0), "label": "题材 3 日超额（TF-IDF+随机森林）"},
        "rfStock": {"acc": round(float(rstock.get("acc", 0) or 0), 4),
                    "auc": round(float(rstock.get("auc", 0) or 0), 4),
                    "top10Hit": round(float(rstock.get("top10_hit", 0) or 0), 4),
                    "baseRate": round(float(rstock.get("posRate", 1.0 / 3.0) or 1.0 / 3.0), 4),
                    "folds": int(rstock.get("days", 0) or 0), "label": "个股次日超额（13 维特征）"},
        "note": "walk-forward：逐日只用当日之前的数据训练、预测当日，样本外滚动；命中率对比每日基准。",
    }

    # ---- 数据质量与来源 ----
    news_quality = ev.get("newsQuality") or (fast.get("stats") or {}).get("newsQuality") or {}
    sources = (ev.get("stats") or {}).get("sources") or {}

    # ---- AI 一键热点报告（模板生成，前端可下载）----
    top_themes = theme_rows[:10]
    top_stocks = stocks[:10]
    report_lines = []
    report_lines.append("# 题材雷达 · 一键热点报告")
    report_lines.append("")
    report_lines.append("生成时间：%s ｜ 预测交易日：%s" % (time.strftime("%Y-%m-%d %H:%M"), direction["targetDate"] or "—"))
    report_lines.append("")
    report_lines.append("## 一、市场方向")
    report_lines.append("- %s（%s）收盘 %.2f（%+.2f%%），模型给出下一交易日上涨概率 %.1f%%（%s），题材广度：%s（%.0f%% 的题材方向概率 > 50%%）。"
                        % (index.get("name", "上证指数"), index.get("asOf", "—"), float(index.get("close", 0) or 0),
                           float(index.get("changePct", 0) or 0), up * 100, direction["label"],
                           direction["heatLabel"], heat_share * 100))
    report_lines.append("")
    report_lines.append("## 二、热度榜 Top10（综合分 = TF-IDF %.0f%% + fastText %.0f%% + 随机森林 %.0f%% + 变化强度 %.0f%% + 资金 %.0f%% + 产业链 %.0f%%）"
                        % tuple(weights[k] * 100 for k in ("tfidf", "fast", "rf", "change", "fund", "chain")))
    for t in top_themes:
        delta = t.get("rankDelta")
        mark = "（↑%d）" % delta if delta and delta > 0 else ("（↓%d）" % -delta if delta and delta < 0 else "（—）")
        report_lines.append("%2d. %s %.1f 分 %s ｜ 热度概率 %.0f%% ｜ 变化强度 %.0f ｜ 新闻 %s 条"
                            % (t["rank"], t["name"], t["score"], mark,
                               (t["prob"] or 0) * 100, (t["change"] or {}).get("score", 0) or 0, t.get("newsCount") or 0))
    report_lines.append("")
    report_lines.append("## 三、四类变化（政策 / 产业 / 社会 / 公司）")
    for key, label in (("policy", "政策变化"), ("industry", "产业变化"), ("social", "社会变化"), ("company", "公司产业变化")):
        rows = changes[key][:3]
        if not rows:
            report_lines.append("- %s：本期无显著事件" % label)
            continue
        report_lines.append("- %s：" % label)
        for r in rows:
            report_lines.append("  · %s（%s，%s）" % (r["title"][:56], r["source"], (r["time"] or "")[5:16]))
    report_lines.append("")
    report_lines.append("## 四、资金动向（成交额 / 涨幅 / 换手 代理）")
    fund_top = sorted(theme_rows, key=lambda x: -(x["fund"]["amountPct"] or 0))[:5]
    report_lines.append("- 成交额分位最高：" + "、".join("%s(%.0f)" % (x["name"], x["fund"]["amountPct"]) for x in fund_top))
    chg_top = sorted(theme_rows, key=lambda x: -(x["fund"]["chgPct"] or 0))[:5]
    report_lines.append("- 涨幅分位最高：" + "、".join("%s(%+.2f%%)" % (x["name"], x["fund"]["chg"]) for x in chg_top))
    report_lines.append("")
    report_lines.append("## 五、产业穿透与受益公司")
    for t in top_themes[:5]:
        chain = t.get("chain") or {}
        if chain.get("up") or chain.get("mid"):
            report_lines.append("- %s：上游 %s → 中游 %s → 下游 %s"
                                % (t["name"], "/".join(chain.get("up", [])[:3]) or "—",
                                   "/".join(chain.get("mid", [])[:3]) or "—",
                                   "/".join(chain.get("down", [])[:3]) or "—"))
    for s in top_stocks:
        report_lines.append("- %s（%s）%s · %s · 受益分 %.3f · %+.2f%%"
                            % (s["name"], s["code"], s["theme"], s["tier"], s["score"], s["chg"]))
    report_lines.append("")
    report_lines.append("## 六、回测与风险")
    report_lines.append("- fastText 热度：AUC %.3f（%d 折，Top10 命中 %.0f%% vs 基准 %.0f%%）"
                        % (backtest["fasttext"]["auc"], backtest["fasttext"]["folds"],
                           backtest["fasttext"]["top10Hit"] * 100, backtest["fasttext"]["baseRate"] * 100))
    report_lines.append("- TF-IDF+随机森林：AUC %.3f（Top10 命中 %.0f%% vs 基准 %.0f%%）"
                        % (backtest["rfTheme"]["auc"], backtest["rfTheme"]["top10Hit"] * 100,
                           backtest["rfTheme"]["baseRate"] * 100))
    report_lines.append("- 新闻三性：权威 %.2f / 及时 %.2f / 真实 %.2f（%d 条变化事件）"
                        % (float(news_quality.get("authority", 0)), float(news_quality.get("timeliness", 0)),
                           float(news_quality.get("authenticity", 0)), int(news_quality.get("count", 0))))
    report_lines.append("- 风险：模型基于历史统计，不构成投资建议；涨停/连板与突发消息不在模型覆盖范围内。")
    report_md = "\n".join(report_lines)

    out = {
        "meta": {
            "version": "v6",
            "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
            "news": (ev.get("stats") or {}).get("news") or (fast.get("stats") or {}).get("news"),
            "sources": sources,
            "newsQuality": news_quality,
            "predictionDay": (fast.get("stats") or {}).get("predictionDay"),
            "labelDays": (fast.get("stats") or {}).get("labelDays"),
            "weights": weights,
            "counts": {"themes": len(theme_rows), "stocks": len(stocks),
                       "events": sum(len(v) for v in changes.values()),
                       "changes": {k: len(v) for k, v in changes.items()}},
        },
        "market": {"index": index, "direction": direction},
        "changes": changes,
        "themes": theme_rows,
        "stocks": stocks,
        "backtest": backtest,
        "report": {"generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"), "markdown": report_md},
        "method": {
            "rank": "综合分 = %.0f%%×TF-IDF 热度 + %.0f%%×fastText 热度概率 + %.0f%%×随机森林超额概率 + %.0f%%×事件变化强度 + %.0f%%×资金强度 + %.0f%%×产业链完整度（可在页面拖动权重实时重排）"
                    % tuple(weights[k] * 100 for k in ("tfidf", "fast", "rf", "change", "fund", "chain")),
            "quality": "新闻三性：权威性（来源分 + 权威机构引用）、及时性（exp(-age/24h)）、真实性（跨源标题互证 + 正式措辞）",
            "change": "四类变化：政策 / 产业 / 社会 / 公司；强政策词优先，汇总与评论类新闻剔除",
            "tokenize": "题材库 595 题材 / 752 词，词典优先最长匹配，防止「人形机器人」「算力租赁」被切碎",
            "fund": "东财 clist 限流期用「成分股成交额 + 涨幅 + 换手」做资金代理，恢复后自动切换为板块主力净额",
            "deviation": "产业穿透按题材库产业链规则（上游/中游/下游）给受益层级权重：上游 1.00 / 中游 0.95 / 下游 0.82",
        },
        "disclaimer": "仅供研究参考，不构成投资建议。",
    }
    return out, round(time.time() - t0, 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="radar-v6.json")
    args = ap.parse_args()
    out, sec = build()
    p = os.path.join(DATA, args.out)
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("写出 %s（%.1f KB，用时 %.1fs）" % (p, os.path.getsize(p) / 1024.0, sec))
    print("  题材 %d / 个股 %d / 事件 %d / 变化 %s"
          % (len(out["themes"]), len(out["stocks"]), out["meta"]["counts"]["events"],
             out["meta"]["counts"]["changes"]))
    print("  方向：%s（上涨概率 %.1f%%）" % (out["market"]["direction"]["label"],
                                          out["market"]["direction"]["upProbability"] * 100))
    print("  热度 Top5：" + "、".join("%s %.1f" % (t["name"], t["score"]) for t in out["themes"][:5]))


if __name__ == "__main__":
    main()
