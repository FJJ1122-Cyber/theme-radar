# -*- coding: utf-8 -*-
"""题材概率预测 v5：词典优先切词 + fastText 自动调参 + 产业穿透选受益股。

整体流程
--------
1. 题材数据库（theme_db.py 产出的 data/theme-db.json）加载 595 个题材、别名、
   成分股与产业链规则。
2. 多源新闻（news_sources.py：新华网/新华财经/证券时报/新浪 7x24/同花顺）
   带权威性、及时性、真实性权重。
3. 切词：**词典优先最长匹配**——先把题材名/别名整体识别成 "[T:题材]" 受保护 token，
   剩下的文本才做字符 n-gram（2~3），避免「固态电池」被切成「固态/电池」。
4. 样本构造：每个（交易日, 题材）一条样本，文本=当日提及该题材的新闻 token 串，
   标签=未来 3 个交易日题材相对上证的超额收益是否排进当日题材前 1/3（平衡标签）。
5. fastText：numpy 自实现（词 + 子词字符 n-gram + 词 n-gram 哈希 → 平均向量 →
   线性 softmax），网格搜索在 walk-forward 验证集上自动调参（AUC 选优），
   再对最近若干交易日做滚动样本外评估。
6. 用全量样本训练最终模型，对最新一个交易日的题材样本出概率。
7. 产业穿透：对高概率题材按「上游/中游/下游」链路与成分股层级打分，
   给出受益最大的上市公司（含理由），并输出可传导的上下游题材。

用法
----
    python theme_fasttext.py                # 抓新闻 + 自动调参 + 预测
    python theme_fasttext.py --no-fetch     # 复用新闻缓存
    python theme_fasttext.py --no-tune      # 跳过网格搜索（用默认超参，快）
"""
import argparse
import json
import io
import math
import os
import re
import sys
import time
from datetime import datetime

import numpy as np

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "raw")
os.makedirs(RAW, exist_ok=True)
sys.path.insert(0, BASE)

import market_ai as ma  # noqa: E402
import theme_radar as tr  # noqa: E402
import theme_radar_ml as ml  # noqa: E402
import news_sources as ns  # noqa: E402
from fasttext_np import FastText, tune as ft_tune, metrics_of, auc_score  # noqa: E402

DB_PATH = os.path.join(DATA, "theme-db.json")
OUT = os.path.join(DATA, "theme-fasttext.json")
log = print

STOP_CHARS = set("的了在是和与及或对为将已也都而并但被从到后前中上下内外个家只号月日年时分秒")
# 历史新闻缓存（v4 的 data/raw/news-hist.json），用于补足标签样本天数
HIST_NEWS = os.path.join(RAW, "news-hist.json")
SRC_AUTH_EXT = {"xinhua": 0.95, "cnfin": 0.90, "stcn": 0.92, "sina": 0.72,
                "ths": 0.68, "eastmoney": 0.66, "eastmoney-col": 0.62}
SRC_LABEL_EXT = {"xinhua": "新华网", "cnfin": "新华财经", "stcn": "证券时报",
                 "sina": "新浪财经", "ths": "同花顺", "eastmoney": "东方财富",
                 "eastmoney-col": "东方财富"}


def load_history_news():
    """读 v4 新闻历史缓存并补齐权重字段（跨源印证从略，标记 from=history）。"""
    try:
        items = json.load(open(HIST_NEWS, "r", encoding="utf-8")).get("items") or []
    except Exception:  # noqa: BLE001
        return []
    now = datetime.now()
    out = []
    for it in items:
        title = (it.get("title") or "").strip()
        if not title:
            continue
        src = it.get("source") or "eastmoney"
        try:
            dt = ns.parse_time(it.get("time") or "")
        except Exception:  # noqa: BLE001
            dt = None
        age_h = max(0.0, (now - dt).total_seconds() / 3600.0) if dt else None
        tl = max(0.15, math.exp(-age_h / 24.0)) if age_h is not None else 0.5
        auth = SRC_AUTH_EXT.get(src, 0.6)
        real = 0.6
        text = title + " " + (it.get("summary") or "")
        quality = tr.quality_of(text)
        impact = tr.impact_of(text)
        weight = auth * (0.5 + 0.5 * tl) * (0.6 + 0.4 * real) * (0.7 + 0.3 * min(1.0, impact))
        out.append({
            "title": title, "summary": it.get("summary") or "",
            "source": src, "sourceLabel": SRC_LABEL_EXT.get(src, src),
            "time": dt.strftime("%Y-%m-%d %H:%M:%S") if dt else (it.get("time") or ""),
            "authority": round(auth, 3), "timeliness": round(tl, 3), "authenticity": real,
            "quality": round(float(quality), 3), "impact": round(float(min(1.0, impact)), 3),
            "weight": round(weight, 4), "from": "history",
        })
    return out


def merge_history(fresh):
    """新鲜新闻在前、历史缓存补后，按标题归一化去重。"""
    hist = load_history_news()
    if not hist:
        return fresh
    seen, merged = set(), []
    for it in list(fresh) + hist:
        key = re.sub(r"[\s\W_]+", "", it.get("title") or "")[:26]
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(it)
    log("  合并历史新闻 %d 条（新增 %d）" % (len(hist), len(merged) - len(fresh)))
    return merged


# ------------------------------------------------------------------ 题材匹配器

def build_matcher(themes):
    """词典优先匹配器：term → 题材名，按首字分桶、长度降序，保证最长匹配。"""
    terms = {}
    for t in themes:
        variants = [t["name"]] + list(t.get("aliases") or [])
        for v in variants:
            v = (v or "").strip()
            if 2 <= len(v) <= 16:
                terms.setdefault(v, t["name"])
    buckets = {}
    for term, theme in terms.items():
        buckets.setdefault(term[0], []).append((term, theme))
    for k in buckets:
        buckets[k].sort(key=lambda x: -len(x[0]))
        buckets[k] = buckets[k][:80]
    log("切词词典：%d 个题材词" % len(terms))
    return buckets


def tokenize(text, buckets):
    """词典优先最长匹配 + 剩余片段字符 n-gram。"""
    text = re.sub(r"\s+", "", text or "")
    text = re.sub(r"[【】\[\]（）()“”\"'‘’、，。！？；：,.:!?;·…—\-_/|%+*=~`<>]", "", text)
    out = []
    leftovers = []
    buf = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        hit = None
        for term, theme in buckets.get(ch, ()):
            if text.startswith(term, i):
                hit = (term, theme)
                break
        if hit:
            if buf:
                leftovers.append("".join(buf))
                buf = []
            out.append("[T:%s]" % hit[1])
            i += len(hit[0])
        else:
            buf.append(ch)
            i += 1
    if buf:
        leftovers.append("".join(buf))
    # 剩余片段：2~3 字中文 n-gram，过滤纯数字/停用词
    for seg in leftovers:
        seg = re.sub(r"[0-9A-Za-z]+", " ", seg)
        for part in seg.split(" "):
            part = part.strip()
            if len(part) < 2:
                continue
            if re.fullmatch(r"[\d.%]+", part):
                continue
            for k in (2, 3):
                for j in range(0, len(part) - k + 1):
                    gram = part[j:j + k]
                    if gram[0] in STOP_CHARS and gram[-1] in STOP_CHARS:
                        continue
                    out.append(gram)
    return out


def _theme_mentions(tokens):
    return [t[3:-1] for t in tokens if t.startswith("[T:") and t.endswith("]")]


# ------------------------------------------------------------------ 行情与标签

def load_board_series(themes):
    """同花顺板块日 K → {题材名: {date: close}}，复用 v4 的 K 线缓存。"""
    ths_map = ml.load_ths_map()
    boards = ml.fetch_board_klines(ths_map)
    out = {}
    for t in themes:
        code = (t.get("ths") or {}).get("code")
        name = (t.get("ths") or {}).get("name") or t["name"]
        b = boards.get(name)
        if not b:
            continue
        closes = dict(zip(b["dates"], b["closes"]))
        out[t["name"]] = closes
    log("板块序列：%d 个题材有日 K" % len(out))
    return out


def daily_returns(closes):
    days = sorted(closes)
    ret = {}
    for i in range(1, len(days)):
        c0, c1 = closes[days[i - 1]], closes[days[i]]
        if c0 > 0:
            ret[days[i]] = c1 / c0 - 1.0
    return ret


def index_returns():
    import os as _os, json as _json
    if _os.environ.get("PANORAMA_STALE_OK") == "1":
        try:
            _c = _json.load(io.open(r"D:\Deep Seek Harness\插件安装\topic-hotspot-miner-v2\data\raw\kline_000001.json", encoding="utf-8"))
            _rows = _c.get("rows") or []
            if len(_rows) > 1:
                _ret = {}
                for _i in range(1, len(_rows)):
                    _c0, _c1 = _rows[_i - 1]["close"], _rows[_i]["close"]
                    if _c0:
                        _ret[_rows[_i]["date"]] = _c1 / _c0 - 1.0
                return _ret
        except Exception:
            pass
    try:
        rows = ma.fetch_kline("1.000001", 120).get("rows") or []
    except Exception as e:  # noqa: BLE001
        log("上证指数失败: %s" % str(e)[:80])
        return {}
    ret = {}
    for i in range(1, len(rows)):
        c0, c1 = rows[i - 1]["close"], rows[i]["close"]
        if c0:
            ret[rows[i]["date"]] = c1 / c0 - 1.0
    return ret


def build_samples(themes, news, buckets):
    """(交易日, 题材) 样本：文本 token 串 + 3 日前瞻超额收益。"""
    theme_days = {}   # (day, theme) -> [items]
    for it in news:
        day = (it.get("time") or "")[:10]
        if not day:
            continue
        tokens = tokenize((it.get("title") or "") + " " + (it.get("summary") or ""), buckets)
        for th in set(_theme_mentions(tokens)):
            theme_days.setdefault((day, th), []).append((it, tokens))
    log("(日,题材) 提及组合：%d 个" % len(theme_days))

    boards = load_board_series(themes)
    bret = {name: daily_returns(series) for name, series in boards.items()}
    iret = index_returns()

    # 每日 (题材) 新闻强度：条数与权重和 → 「炒作热度延续」标签
    mass = {}
    for (day, th), items in theme_days.items():
        mass[(day, th)] = (len(items), sum(it.get("weight", 0) for it, _ in items))

    calendar = sorted(iret)
    idx_pos = {d: i for i, d in enumerate(calendar)}

    samples = []
    for (day, theme), items in theme_days.items():
        p = idx_pos.get(day)
        fwd = None
        if p is not None and theme in bret and p + 3 < len(calendar):
            acc, ok = 0.0, True
            for k in (1, 2, 3):
                dk = calendar[p + k]
                if dk in iret and dk in bret[theme]:
                    acc += bret[theme][dk] - iret[dk]
                else:
                    ok = False
                    break
            fwd = round(acc, 5) if ok else None

        fut_att = None
        if p is not None and p + 3 < len(calendar):
            att = 0.0
            for k in (1, 2, 3):
                dk = calendar[p + k]
                if (dk, theme) in mass:
                    att += mass[(dk, theme)][1]
            fut_att = round(att, 3)
        fut1 = None
        if p is not None and p + 1 < len(calendar):
            fut1 = mass.get((calendar[p + 1], theme), (0, 0.0))[1]

        items_sorted = sorted(items, key=lambda x: x[0].get("weight", 0), reverse=True)[:8]
        text = "[T:%s] " % theme + " ".join(" ".join(toks) for _, toks in items_sorted)
        cur_w = sum(it.get("weight", 0) for it, _ in items)
        src_n = len({it.get("sourceLabel") or it.get("source") for it, _ in items})
        prev_w = mass.get((calendar[p - 1], theme), (0, 0.0))[1] if p and p > 0 else 0.0
        if cur_w > prev_w * 1.15:
            dtok = "DUP"
        elif cur_w < prev_w * 0.85:
            dtok = "DDN"
        else:
            dtok = "DFLAT"
        pseudo = "N%d W%d S%d %s" % (min(6, len(items)), min(5, int(cur_w)), min(4, src_n), dtok)
        text = (pseudo + " " + text)[:1300]
        samples.append({
            "day": day, "theme": theme, "text": text,
            "exc3": fwd, "fut_att": fut_att, "fut_att1": fut1,
            "n": len(items), "srcN": src_n, "prevW": round(prev_w, 3),
            "weight": round(cur_w, 3),
            "evidence": [{"title": it.get("title", ""), "time": it.get("time", ""),
                          "source": it.get("sourceLabel", it.get("source", "")),
                          "weight": round(it.get("weight", 0), 3)} for it, _ in items_sorted[:3]],
        })

    def _label_by(rows, key, label_key):
        by_day = {}
        for s in rows:
            if s.get(key) is not None:
                by_day.setdefault(s["day"], []).append(s)
        for day, group in by_day.items():
            if len(group) < 8:
                continue
            vals = np.array([r[key] for r in group])
            threshold = np.quantile(vals, 2.0 / 3.0)
            for r in group:
                r[label_key] = 1 if r[key] >= threshold else 0

    _label_by(samples, "exc3", "label")            # 方向标签：3 日超额前 1/3
    _label_by(samples, "fut_att", "label_hype")    # 热度标签：未来 3 日新闻强度前 1/3
    _label_by(samples, "fut_att1", "label_hype1")  # 热度标签（次日）：次日新闻强度前 1/3

    n_ret = sum(1 for s in samples if "label" in s)
    n_hype = sum(1 for s in samples if "label_hype" in s)
    n_hype1 = sum(1 for s in samples if "label_hype1" in s)
    log("样本 %d 条：收益标签 %d、热度标签(3日) %d、热度标签(次日) %d（%d 个交易日）" % (
        len(samples), n_ret, n_hype, n_hype1,
        len({s['day'] for s in samples if 'label_hype' in s})))
    return samples


# ------------------------------------------------------------------ 训练与滚动评估

def split_by_day(samples, cut, key="label"):
    train = [s for s in samples if key in s and s["day"] < cut]
    val = [s for s in samples if key in s and s["day"] == cut]
    return train, val


def walk_forward_eval(samples, params, days, key="label"):
    """滚动样本外评估：逐日训练（只用当日之前数据）→ 当日验证。"""
    folds = []
    for cut in days:
        train, val = split_by_day(samples, cut, key)
        if len(train) < 120 or len(val) < 40:
            continue
        ft = FastText(**params).fit([s["text"] for s in train], [s[key] for s in train])
        p = ft.predict_proba([s["text"] for s in val])
        y = np.array([s[key] for s in val])
        m = metrics_of(y, p)
        # 概率阈值随当日基准率自适应，避免预测值都低于 0.5 时 precision/recall 归零
        thr = float(np.quantile(p, 1.0 - float(y.mean()))) if len(p) else 0.5
        pred = (p >= thr).astype(int)
        tp = int(((pred == 1) & (y == 1)).sum())
        fp = int(((pred == 1) & (y == 0)).sum())
        fn = int(((pred == 0) & (y == 1)).sum())
        m["precision"] = round(tp / (tp + fp), 4) if tp + fp else 0.0
        m["recall"] = round(tp / (tp + fn), 4) if tp + fn else 0.0
        # Top10 命中率（当日按概率取前 10 个题材，验证是否正样本）
        k = min(10, len(val))
        top = np.argsort(-p)[:k]
        m["top10Hit"] = round(float(y[top].mean()), 4)
        m["baseRate"] = round(float(y.mean()), 4)
        m["day"] = cut
        folds.append(m)
        log("  样本外 %s：AUC %.4f ACC %.4f Top10命中 %.3f（基准 %.3f）" %
            (cut, m["auc"], m["acc"], m["top10Hit"], m["baseRate"]))
    if not folds:
        return {"folds": [], "mean": {}}
    mean = {k: round(float(np.mean([f[k] for f in folds])), 4)
            for k in ("acc", "auc", "precision", "recall", "top10Hit", "baseRate")}
    mean["folds"] = len(folds)
    mean["samples"] = int(sum(f["n"] for f in folds))
    return {"folds": folds, "mean": mean}


DEFAULT_PARAMS = dict(dim=32, bucket=1 << 18, word_ngrams=2, minn=3, maxn=5,
                      lr=0.2, epoch=6, seed=7)

GRID = {"dim": [24, 48], "lr": [0.15, 0.3], "epoch": [5, 9]}


# ------------------------------------------------------------------ 产业穿透与受益股

TIER_WEIGHT = {"上游": 1.00, "中游": 0.95, "下游": 0.82, "中游": 0.95}


def _pct_rank(values):
    n = len(values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: values[i])
    ranks = [0.0] * n
    for pos, i in enumerate(order):
        ranks[i] = pos / (n - 1) if n > 1 else 0.5
    return ranks


def rank_beneficiaries(theme_rows, db_themes, top_themes=12, per_theme=5):
    """题材 → 成分股 → 受益评分（主题概率 + 量价 + 产业链位置）。"""
    by_name = {t["name"]: t for t in db_themes}
    out_themes, all_stocks = [], {}
    for row in theme_rows[:top_themes]:
        t = by_name.get(row["name"]) or {}
        members = t.get("members") or []
        if not members:
            continue
        amounts = [m.get("amount", 0.0) or 0.0 for m in members]
        chgs = [m.get("chg", 0.0) or 0.0 for m in members]
        pr_amt = _pct_rank(amounts)
        pr_chg = _pct_rank(chgs)
        scored = []
        for i, m in enumerate(members):
            tier = m.get("tier", "中游")
            score = (0.50 * row["prob"]
                     + 0.20 * pr_amt[i]
                     + 0.15 * pr_chg[i]
                     + 0.15 * TIER_WEIGHT.get(tier, 0.95))
            scored.append({
                "code": m.get("code", ""), "name": m.get("name", ""), "tier": tier,
                "score": round(score, 4), "chg": round(float(m.get("chg", 0.0)), 2),
                "amount": round(float(m.get("amount", 0.0)), 2),
                "tierWeight": TIER_WEIGHT.get(tier, 0.95),
            })
        scored.sort(key=lambda x: -x["score"])
        top = scored[:per_theme]
        chain = t.get("chain") or {}
        out_themes.append({
            "name": row["name"], "prob": row["prob"], "board": row.get("board"),
            "chain": {"up": chain.get("up", []), "mid": chain.get("mid", []),
                      "down": chain.get("down", []),
                      "transmit": chain.get("transmit", {})},
            "evidence": row.get("evidence", []),
            "members": top,
        })
        for s in top:
            cur = all_stocks.get(s["code"])
            if not cur or s["score"] > cur["score"]:
                all_stocks[s["code"]] = dict(s, theme=row["name"], themeProb=row["prob"],
                                             chainUp=chain.get("up", [])[:3],
                                             chainDown=chain.get("down", [])[:3])
    stocks = sorted(all_stocks.values(), key=lambda x: -x["score"])
    for s in stocks:
        tier = s["tier"]
        s["reason"] = "%s环节 · %s 概率 %.0f%% · 成交额分位靠前" % (
            tier, s["theme"], s["themeProb"] * 100)
    return out_themes, stocks


# ------------------------------------------------------------------ 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--no-tune", action="store_true")
    ap.add_argument("--tune-folds", type=int, default=2)
    ap.add_argument("--eval-folds", type=int, default=4)
    ap.add_argument("--top", type=int, default=12)
    a = ap.parse_args()

    t0 = time.time()
    log("[1/5] 加载题材数据库…")
    if not os.path.exists(DB_PATH):
        raise SystemExit("缺少 data/theme-db.json，请先运行 python theme_db.py")
    db = json.load(open(DB_PATH, "r", encoding="utf-8"))
    themes = db["themes"]
    log("  题材 %d 个（有成分股 %d、有K线 %d）" %
        (len(themes), sum(1 for t in themes if t["members"]), sum(1 for t in themes if t["ths"])))

    log("[2/5] 抓取多源新闻（权威性/及时性/真实性）…")
    if os.environ.get("PANORAMA_STALE_OK") == "1":
        _p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "raw", "news-v5.json")
        try:
            news = json.load(io.open(_p, encoding="utf-8")).get("items") or []
            log("新闻（缓存复用）：%d 条" % len(news))
        except Exception as _e:
            log("新闻缓存读取失败，改走抓取：%s" % str(_e)[:80])
            news = ns.fetch_all(use_cache=not a.no_fetch)
    else:
        news = ns.fetch_all(use_cache=not a.no_fetch)
    news = merge_history(news)
    if not news:
        raise SystemExit("没有抓到新闻")
    src_stat = {}
    for it in news:
        src_stat[it.get("sourceLabel", "?")] = src_stat.get(it.get("sourceLabel", "?"), 0) + 1
    log("  新闻 %d 条 来源 %s" % (len(news), src_stat))
    q = {k: round(float(np.mean([it.get(k, 0) for it in news])), 3)
         for k in ("authority", "timeliness", "authenticity", "weight")}
    log("  质量均值 %s" % q)

    log("[3/5] 词典优先切词 + 构造样本…")
    buckets = build_matcher(themes)
    samples = build_samples(themes, news, buckets)
    ret_labeled = [s for s in samples if "label" in s]
    hype_labeled = [s for s in samples if "label_hype" in s]
    label_key, labeled = ("label_hype", hype_labeled) if len(hype_labeled) >= 200 else ("label", ret_labeled)
    if not labeled:
        raise SystemExit("没有带标签的样本（检查交易日历/板块K线）")

    days = sorted({s["day"] for s in labeled})
    log("  标签日：%s ~ %s 共 %d 天" % (days[0], days[-1], len(days)))

    params = dict(DEFAULT_PARAMS)
    tune_hist = []
    if not a.no_tune:
        log("[4/5] fastText 自动调参（网格 %s）…" % json.dumps(GRID, ensure_ascii=False))
        tune_days = days[-min(len(days) - 1, a.tune_folds + 1):-1] or days[-2:-1]
        train_parts = [s for s in labeled if s["day"] < tune_days[0]]
        best_overall = None
        for cut in tune_days:
            trn = [s for s in labeled if s["day"] < cut]
            val = [s for s in labeled if s["day"] == cut]
            if len(trn) < 120 or len(val) < 40:
                continue
            best, hist = ft_tune([s["text"] for s in trn], [s[label_key] for s in trn],
                                 [s["text"] for s in val], [s[label_key] for s in val],
                                 GRID, seed=7)
            tune_hist.extend([dict(h, fold=cut) for h in hist])
            log("  fold %s 最优 %s AUC %.4f" % (cut, best["params"], best["auc"]))
            if best_overall is None or best["auc"] > best_overall["auc"]:
                best_overall = best
        if best_overall:
            params.update(best_overall["params"])
            log("  采用超参：%s" % json.dumps({k: params[k] for k in
                                          ("dim", "bucket", "word_ngrams", "lr", "epoch")}, ensure_ascii=False))
    else:
        log("[4/5] 跳过自动调参，使用默认超参")
    log("  超参：dim=%d bucket=%d ngram=%d lr=%.2f epoch=%d" %
        (params["dim"], params["bucket"], params["word_ngrams"], params["lr"], params["epoch"]))

    log("[5/5] walk-forward 样本外评估 + 全量训练 + 预测…")
    eval_days = days[-min(len(days), a.eval_folds):]
    wf = walk_forward_eval(samples, params, eval_days, label_key)
    if wf["mean"]:
        log("  样本外均值（%s）：AUC %.4f ACC %.4f Top10命中 %.3f（基准 %.3f）" % (
            label_key, wf["mean"]["auc"], wf["mean"]["acc"], wf["mean"]["top10Hit"], wf["mean"]["baseRate"]))
    other_key = "label" if label_key == "label_hype" else "label_hype"
    wf_other = walk_forward_eval(samples, params, eval_days, other_key)
    if wf_other["mean"]:
        log("  对照标签（%s）：AUC %.4f ACC %.4f Top10命中 %.3f" % (
            other_key, wf_other["mean"]["auc"], wf_other["mean"]["acc"], wf_other["mean"]["top10Hit"]))

    ft = FastText(**params).fit([s["text"] for s in labeled], [s[label_key] for s in labeled])
    ft_other = None
    other_labeled = [s for s in samples if other_key in s]
    if other_labeled:
        ft_other = FastText(**params).fit([s["text"] for s in other_labeled],
                                          [s[other_key] for s in other_labeled])

    # 最新交易日：无标签样本 → 概率
    last_day = max(s["day"] for s in samples)
    pred_rows = []
    for s in samples:
        if s["day"] != last_day:
            continue
        p = float(ft.predict_proba([s["text"]])[0])
        p2 = float(ft_other.predict_proba([s["text"]])[0]) if ft_other else None
        pred_rows.append({"name": s["theme"], "prob": round(p, 4),
                          "retProb": None if p2 is None else round(p2, 4),
                          "n": s["n"], "weight": s["weight"], "exc3": None,
                          "evidence": s["evidence"]})
    pred_rows.sort(key=lambda r: -r["prob"])
    log("  预测日 %s：题材 %d 个，Top10：%s" % (
        last_day, len(pred_rows), ", ".join("%s %.0f%%" % (r["name"], r["prob"] * 100) for r in pred_rows[:10])))

    # 板块信息（涨跌幅/成交额）从题材库快照补
    by_name = {t["name"]: t for t in themes}
    for r in pred_rows:
        t = by_name.get(r["name"]) or {}
        b = t.get("sina") or {}
        r["board"] = {"code": b.get("code"), "name": b.get("name") or r["name"],
                      "chg": b.get("chg", 0.0), "amount": b.get("amount", 0.0)}

    top_themes, stocks = rank_beneficiaries(pred_rows, themes, top_themes=a.top)

    # 题材卡片：取预测 TopN（不要求有成分股），补产业链与成分股摘要
    card_themes = []
    for r in pred_rows[: a.top]:
        t = by_name.get(r["name"]) or {}
        card = dict(r)
        card["chain"] = t.get("chain") or {}
        card["members"] = (t.get("members") or [])[:5]
        card_themes.append(card)

    out = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "stats": {
            "themes": len(themes), "withMembers": sum(1 for t in themes if t["members"]),
            "withKline": sum(1 for t in themes if t["ths"]),
            "news": len(news), "sources": src_stat,
            "labeledSamples": len(labeled), "totalSamples": len(samples),
            "labeledHype": len(hype_labeled), "labeledRet": len(ret_labeled), "labelKey": label_key,
            "newsQuality": q, "predictionDay": last_day, "labelDays": len(days),
        },
        "model": {
            "name": "fastText（numpy 自实现：词 n-gram + 子词字符 n-gram + 结构化伪特征哈希 + 线性 softmax + 网格自动调参）",
            "params": {k: params[k] for k in ("dim", "bucket", "word_ngrams", "minn", "maxn", "lr", "epoch")},
            "autotune": {"grid": GRID, "history": tune_hist, "picked": {k: params[k] for k in ("dim", "lr", "epoch")}},
            "walkForward": wf,
            "walkForwardRet": wf_other,
            "label": "炒作热度标签：未来 3 个交易日加权新闻提及量进入当日截面前 1/3（含来源数/前日强度/加速度伪特征）；收益标签（3 日超额前 1/3）仅作对照，本模型对收益方向预测力弱",
        },
        "themes": card_themes,
        "stocks": stocks[: a.top],
        "method": {
            "tokenization": "词典优先最长匹配（题材名/别名整体保护为 [T:题材]）+ 剩余片段字符 2~3-gram",
            "newsQuality": "authority=来源基础分+权威机构引用+政策词；timeliness=exp(-年龄/24h)；authenticity=来源基础分+跨源印证+正式措辞；weight 为三者与 impact 的乘积",
            "benefit": "受益分 = 0.50×题材概率 + 0.20×题材内成交额分位 + 0.15×涨幅分位 + 0.15×产业链层级权重（上游1.00/中游0.95/下游0.82）",
            "chain": "上游=材料/设备/资源；中游=制造/器件；下游=应用/运营，按成分股名称词表与题材链规则分类",
        },
        "disclaimer": "模型与排名仅供研究参考，不构成投资建议；新闻数据来自公开网页，存在延迟与遗漏。",
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    log("写出 %s（%.0f KB，用时 %.1fs）" % (OUT, os.path.getsize(OUT) / 1024, time.time() - t0))


if __name__ == "__main__":
    main()
