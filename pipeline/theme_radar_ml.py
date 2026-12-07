# -*- coding: utf-8 -*-
"""题材雷达 v4：TF-IDF + 随机森林版（重做核心算法）

v3 使用手工 z-score 规则算“催生概率”；v4 改成真正的机器学习流程：

1. 新闻语料 → 字符 n-gram TF-IDF 文档向量
2. 题材名 → n-gram 归一化向量，与文档向量做余弦投影，得到「题材逐日 TF-IDF 热度」
3. 特征 = TF-IDF 热度 + 新闻质量/权威性/影响 + 板块技术面 + 市场环境
4. 随机森林（numpy 自实现，无 sklearn）以「次日板块相对上证超额收益 > 0.2%」为标签训练，
   输出每个题材的催生概率；walk-forward 做样本外评估
5. 个股：新闻提及 TF-IDF + 技术面 + 市场环境 → 随机森林预测「次日超额收益概率」，
   再与热榜/成交额/新闻提及合成关注度分

数据源：东财快讯/财经导读、新浪 7x24、同花顺快讯（新闻）；同花顺概念板块 K 线（标签与板块特征）；
东财个股 K 线（个股特征）。全部带本地缓存，可 --no-fetch 复用。

用法:
    python theme_radar_ml.py
    python theme_radar_ml.py --no-fetch --news-days 30 --trees 150
"""
import argparse
import json
import os
import math
import os
import random
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import market_ai  # noqa: E402
import theme_radar  # noqa: E402

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "raw")
OUT = os.path.join(DATA, "theme-radar.json")
NEWS_HIST = os.path.join(RAW, "news-hist.json")
BOARD_K_CACHE = os.path.join(RAW, "ths-board-klines.json")
STOCK_K_CACHE = os.path.join(RAW, "stock-klines.json")

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
      "Referer": "http://q.10jqka.com.cn/"}
THS_LINE = "https://d.10jqka.com.cn/v6/line/bk_%s/01/all.js?_=%d"
THS_STOCK_LINE = "https://d.10jqka.com.cn/v6/line/hs_%s/01/all.js?_=%d"

THEME_SUFFIX = ("概念", "指数", "精选", "成分", "板块", "同花顺", "50", "100", "300", "1000")
THEME_FEATURES = [
    "tfidf_mass", "tfidf_share", "doc_count", "avg_authority", "avg_quality", "avg_impact",
    "policy_rate", "source_div", "mass_prev1", "trend_ratio", "mass_5d",
    "board_ret1", "board_ret5", "board_ret20", "board_vol20", "board_ma20_gap", "board_rsi14",
    "rel_ret1", "rel_ret5", "rel_ret20", "news_price_gap",
]
STOCK_FEATURES = [
    "news_mass", "news_docs", "news_authority", "ret1", "ret5", "ret20", "vol20", "rsi14",
    "log_amount", "amount_pct", "idx_ret1", "breadth", "sentiment",
]


def log(msg):
    print("[ml] " + msg, flush=True)


def load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return default


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def http_text(url, headers=None, tries=4, timeout=20):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers or UA)
            return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.5 * (i + 1))
    raise last


# ---------------------------------------------------------------- 新闻
def fetch_news_hist(news_days=30, max_pages=220):
    cache = load_json(NEWS_HIST)
    if cache and cache.get("items"):
        try:
            age = (datetime.now() - datetime.strptime(cache["fetchedAt"], "%Y-%m-%d %H:%M")).total_seconds()
            if age < 8 * 3600:
                log("新闻缓存 %d 条（%s）" % (len(cache["items"]), cache["fetchedAt"]))
                return cache["items"]
        except Exception:  # noqa: BLE001
            pass
    log("抓取新闻历史（%d 天）..." % news_days)
    items = []
    try:
        items += market_ai.fetch_column_news(max_pages=max_pages, days_back=news_days)
    except Exception as e:  # noqa: BLE001
        log("财经导读失败: %s" % str(e)[:70])
    try:
        items += theme_radar.fetch_sina(pages=12)
    except Exception as e:  # noqa: BLE001
        log("新浪快讯失败: %s" % str(e)[:70])
    try:
        items += market_ai.fetch_news(pages=4, days_back=min(news_days, 8))
    except Exception as e:  # noqa: BLE001
        log("东财/同花顺快讯失败: %s" % str(e)[:70])
    seen, uniq = set(), []
    for it in items:
        key = (it.get("title") or it.get("summary") or "")[:40]
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(it)
    uniq.sort(key=lambda x: x.get("time") or "")
    log("新闻 %d 条，%s ~ %s" % (len(uniq), uniq[0]["time"][:10] if uniq else "-", uniq[-1]["time"][:10] if uniq else "-"))
    save_json(NEWS_HIST, {"fetchedAt": datetime.now().strftime("%Y-%m-%d %H:%M"), "items": uniq})
    return uniq


def trading_days():
    try:
        rows = market_ai.fetch_kline("1.000001", 260).get("rows") or []
        return [r["date"] for r in rows]
    except Exception as e:  # noqa: BLE001
        log("交易日历失败: %s" % str(e)[:70])
        return []


# ---------------------------------------------------------------- 板块 K 线
def load_ths_map():
    txt = open(os.path.join(ROOT, "assets", "thsmap.js"), encoding="utf-8").read()
    m = re.search(r"window\.THS_MAP\s*=\s*(\{.*\})\s*;?\s*$", txt.strip(), re.S)
    return json.loads(m.group(1))


def parse_ths_kline(txt):
    m = re.search(r"\((\{.*\})\)\s*;?\s*$", txt.strip(), re.S)
    if not m:
        return [], []
    obj = json.loads(m.group(1))
    ds = str(obj.get("dates") or "").split(",")
    ps = str(obj.get("price") or "").split(",")
    pf = float(obj.get("priceFactor") or 1000)
    yo = []
    for y in obj.get("sortYear") or []:
        try:
            yo += [int(y[0])] * int(y[1])
        except Exception:  # noqa: BLE001
            pass
    dates, closes = [], []
    n = min(len(ps) // 4, len(ds))
    for i in range(n):
        try:
            lo = float(ps[i * 4]) / pf
            c = lo + float(ps[i * 4 + 3]) / pf
        except Exception:  # noqa: BLE001
            continue
        if c <= 0:
            continue
        yr = yo[i] if len(yo) == len(ds) else 0
        if not yr:
            continue
        dates.append("%04d-%s-%s" % (yr, ds[i][:2], ds[i][2:4]))
        closes.append(round(c, 3))
    return dates, closes


def fetch_board_klines(ths_map):
    cache = load_json(BOARD_K_CACHE) or {}
    today = datetime.now().strftime("%Y-%m-%d")
    if cache.get("boards") and os.environ.get("PANORAMA_STALE_OK") == "1":
        log("板块 K 线缓存(允许陈旧) %d 个" % len(cache["boards"]))
        return cache["boards"]
    if cache.get("date") == today and cache.get("boards"):
        log("板块 K 线缓存 %d 个" % len(cache["boards"]))
        return cache["boards"]
    items = list(ths_map.items())
    log("抓取同花顺板块 K 线 %d 个 ..." % len(items))

    def one(pair):
        name, code = pair
        for attempt in range(3):
            try:
                dates, closes = parse_ths_kline(http_text(THS_LINE % (code, random.randint(10000, 99999)), tries=2, timeout=15))
                if len(closes) >= 40:
                    return name, {"code": code, "dates": dates, "closes": closes}
            except Exception:  # noqa: BLE001
                time.sleep(0.4)
        return None

    boards = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for i, r in enumerate(ex.map(one, items)):
            if r:
                boards[r[0]] = r[1]
            if (i + 1) % 100 == 0:
                log("  板块 %d/%d，成功 %d" % (i + 1, len(items), len(boards)))
    save_json(BOARD_K_CACHE, {"date": today, "boards": boards})
    log("板块 K 线完成 %d 个" % len(boards))
    return boards


def fetch_stock_klines(codes, lmt=200):
    cache = load_json(STOCK_K_CACHE) or {}
    today = datetime.now().strftime("%Y-%m-%d")
    if (cache.get("data") or {}).get("000001") and os.environ.get("PANORAMA_STALE_OK") == "1":
        log("个股 K 线缓存(允许陈旧) %d 只" % len(cache["data"]))
        return cache["data"]
    has = cache.get("data") or {}
    if cache.get("date") == today:
        has = cache.get("data") or {}
        todo = [c for c in codes if c not in has]
        log("个股 K 线缓存 %d 只，缺失 %d 只" % (len(has), len(todo)))
        if not todo:
            return has
    else:
        has, todo = {}, list(codes)
    log("抓取个股 K 线 %d 只 ..." % len(todo))

    def one(code):
        secid = ("1." if code[0] in "569" else "0.") + code
        for attempt in range(2):
            try:
                rows = market_ai.fetch_kline(secid, lmt).get("rows") or []
                if len(rows) >= 45:
                    return code, {"dates": [r["date"] for r in rows], "closes": [r["close"] for r in rows],
                                  "amounts": [r["amount"] for r in rows]}
            except Exception:  # noqa: BLE001
                time.sleep(0.3)
        try:
            dates, closes = parse_ths_kline(http_text(THS_STOCK_LINE % (code, random.randint(10000, 99999)),
                                                     headers=UA, tries=2, timeout=15))
            if len(closes) >= 45:
                return code, {"dates": dates, "closes": closes, "amounts": [0.0] * len(closes)}
        except Exception:  # noqa: BLE001
            pass
        return None

    with ThreadPoolExecutor(max_workers=8) as ex:
        for r in ex.map(one, todo):
            if r:
                has[r[0]] = r[1]
    save_json(STOCK_K_CACHE, {"date": today, "data": has})
    log("个股 K 线完成 %d 只" % len(has))
    return has


# ---------------------------------------------------------------- TF-IDF
def norm_name(s):
    s = re.sub(r"[（(][^）)]*[）)]", "", s or "")
    for suf in THEME_SUFFIX:
        if s.endswith(suf) and len(s) > len(suf):
            s = s[: -len(suf)]
    return s.strip()


def theme_tokens(name):
    cores = [name] + re.findall(r"[（(]([^）)]+)[）)]", name or "")
    toks = set()
    for core in cores:
        core = norm_name(core)
        for n in (2, 3, 4):
            for i in range(0, len(core) - n + 1):
                toks.add(core[i:i + n])
    return toks


def tokenize(text):
    text = re.sub(r"\s+", "", text or "")
    toks = []
    for n in (2, 3, 4):
        for i in range(0, len(text) - n + 1):
            seg = text[i:i + n]
            if re.fullmatch(r"[\u4e00-\u9fa5]+", seg):
                toks.append(seg)
    toks += market_ai.lexicon_hits(text) * 2
    return toks


class Tfidf:
    def __init__(self, docs_tokens):
        self.n = len(docs_tokens)
        df = {}
        for toks in docs_tokens:
            for t in set(toks):
                df[t] = df.get(t, 0) + 1
        self.idf = {t: math.log((1.0 + self.n) / (1.0 + c)) + 1.0 for t, c in df.items()}
        self.vocab = len(self.idf)

    def vector(self, toks):
        if not toks:
            return {}
        tf = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        out, norm = {}, 0.0
        for t, c in tf.items():
            w = (c / len(toks)) * self.idf.get(t, 1.0)
            out[t] = w
            norm += w * w
        if norm <= 0:
            return {}
        norm = math.sqrt(norm)
        return {t: w / norm for t, w in out.items()}


def build_docs(news):
    docs = []
    for it in news:
        text = (it.get("title") or "") + "。" + (it.get("summary") or "")
        day = (it.get("time") or "")[:10]
        if not day:
            continue
        docs.append({"text": text, "day": day, "source": it.get("source") or "",
                     "time": it.get("time") or "", "title": it.get("title") or "",
                     "tokens": tokenize(text)})
    tfidf = Tfidf([d["tokens"] for d in docs])
    for d in docs:
        d["vec"] = tfidf.vector(d["tokens"])
        au = theme_radar.authority_of(d["source"], d["text"])
        qu = theme_radar.quality_of(d["text"])
        im = theme_radar.impact_of(d["text"])
        d["authority"], d["quality"], d["impact"] = au, qu, im
        d["weight"] = au * (0.55 + 0.45 * qu) * (0.55 + 0.45 * im)
    return docs, tfidf


def theme_vectors(ths_map):
    out = {}
    for name in ths_map:
        toks = theme_tokens(name)
        n = math.sqrt(len(toks)) or 1.0
        out[name] = {t: 1.0 / n for t in toks}
    return out


def daily_theme_mass(docs, tv):
    acc = {}
    for d in docs:
        day = d["day"]
        vec = d["vec"]
        if not vec:
            continue
        w = d["weight"]
        for name, tvec in tv.items():
            s = 0.0
            for t, ww in tvec.items():
                v = vec.get(t)
                if v:
                    s += v * ww
            if s <= 0:
                continue
            rec = acc.setdefault(name, {}).setdefault(day, [0.0, 0, 0.0, 0.0, 0.0, 0, set()])
            rec[0] += s * w
            rec[1] += 1
            rec[2] += d["authority"] * s
            rec[3] += d["quality"] * s
            rec[4] += d["impact"] * s
            rec[5] += 1 if any(p in d["text"] for p in theme_radar.POLICY_WORDS) else 0
            rec[6].add(d["source"])
    return acc


# ---------------------------------------------------------------- 指标
def rsi(closes, n=14):
    if len(closes) < n + 1:
        return 50.0
    gains = losses = 0.0
    for i in range(len(closes) - n, len(closes)):
        ch = closes[i] - closes[i - 1]
        if ch > 0:
            gains += ch
        else:
            losses -= ch
    if gains + losses <= 0:
        return 50.0
    return 100.0 - 100.0 / (1.0 + gains / max(1e-9, losses))


def series_features(closes):
    """closes: 截至当日的收盘序列（非空），返回技术特征或 None"""
    n = len(closes)
    if n < 26:
        return None
    ret1 = closes[-1] / closes[-2] - 1
    ret5 = closes[-1] / closes[-6] - 1
    ret20 = closes[-1] / closes[-21] - 1
    rets = [closes[i] / closes[i - 1] - 1 for i in range(n - 20, n)]
    mu = sum(rets) / len(rets)
    vol = math.sqrt(sum((r - mu) ** 2 for r in rets) / len(rets))
    ma20 = sum(closes[-20:]) / 20.0
    return [ret1, ret5, ret20, vol, closes[-1] / ma20 - 1.0, rsi(closes) / 100.0]


# ---------------------------------------------------------------- 题材数据集
def build_theme_rows(boards, docs, days, tv, news_days):
    mass = daily_theme_mass(docs, tv)
    day_docs = {}
    for d in docs:
        day_docs[d["day"]] = day_docs.get(d["day"], 0) + 1
    pos = list(getattr(theme_radar, "POS_WORDS", []))
    neg = list(getattr(theme_radar, "NEG_WORDS", []))
    senti = {}
    for d in docs:
        p = sum(1 for w in pos if w in d["text"])
        q = sum(1 for w in neg if w in d["text"])
        rec = senti.setdefault(d["day"], [0, 0])
        rec[0] += p
        rec[1] += q
    try:
        rows = market_ai.fetch_kline("1.000001", 260).get("rows") or []
    except Exception:  # noqa: BLE001
        rows = []
    idx_map = {r["date"]: r["close"] for r in rows}
    idx_dates = [r["date"] for r in rows]
    idx_pos = {d: i for i, d in enumerate(idx_dates)}
    # 对齐板块收盘
    aligned = {}
    for name, b in boards.items():
        m = {d: c for d, c in zip(b["dates"], b["closes"])}
        aligned[name] = m
    # 广度
    breadth = {}
    for name, m in aligned.items():
        prev = None
        for j, day in enumerate(days):
            c = m.get(day)
            if c is not None and prev is not None:
                rec = breadth.setdefault(day, [0, 0])
                rec[0] += 1
                if c > prev:
                    rec[1] += 1
            if c is not None:
                prev = c
    usable = [d for d in days if d in day_docs][-news_days:]
    day_total = {}
    for day in usable:
        day_total[day] = sum((mass.get(n, {}).get(day) or [0.0])[0] for n in boards)
    X, y, meta, unlabeled, exc = [], [], [], [], []
    for day in usable:
        j = days.index(day)
        is_last = j + 1 >= len(days)
        nxt = None if is_last else days[j + 1]
        idx_ret1 = 0.0
        idx_ret5 = 0.0
        idx_ret20 = 0.0
        ip = idx_pos.get(day)
        if ip and ip > 0:
            idx_ret1 = idx_map[day] / idx_map[idx_dates[ip - 1]] - 1
        if ip and ip >= 5:
            idx_ret5 = idx_map[day] / idx_map[idx_dates[ip - 5]] - 1
        if ip and ip >= 20:
            idx_ret20 = idx_map[day] / idx_map[idx_dates[ip - 20]] - 1
        b = breadth.get(day) or [1, 0]
        breadth_v = b[1] / max(1, b[0])
        sp, sn = senti.get(day, [0, 0])
        senti_v = (sp - sn) / max(1.0, sp + sn)
        for name in boards:
            m = aligned[name]
            c_today = m.get(day)
            if c_today is None:
                continue
            closes_until = [m.get(dd) for dd in days[: j + 1]]
            closes_until = [c for c in closes_until if c is not None]
            sf = series_features(closes_until)
            if sf is None:
                continue
            rec = mass.get(name, {}).get(day)
            prev1 = mass.get(name, {}).get(days[j - 1]) if j >= 1 else None
            prev5 = [mass.get(name, {}).get(days[k]) for k in range(max(0, j - 5), j)]
            prev5_mass = [r[0] for r in prev5 if r]
            if rec:
                m_today, docs_n = rec[0], rec[1]
                a = rec[2] / max(1e-9, rec[0])
                q = rec[3] / max(1e-9, rec[0])
                im = rec[4] / max(1e-9, rec[0])
                pol = rec[5] / max(1, rec[1])
                sdiv = math.log1p(len(rec[6]))
            else:
                m_today, docs_n, a, q, im, pol, sdiv = 0.0, 0, 0.5, 0.5, 0.1, 0.0, 0.0
            share = m_today / max(1e-9, day_total.get(day, 0.0))
            prev1_m = prev1[0] if prev1 else 0.0
            avg5 = sum(prev5_mass) / max(1, len(prev5_mass)) if prev5_mass else 0.0
            trend = m_today / max(1e-9, avg5) if avg5 > 0 else 0.0
            mass5 = sum(prev5_mass) + m_today
            rel1 = sf[0] - idx_ret1
            rel5 = sf[1] - idx_ret5
            rel20 = sf[2] - idx_ret20
            feats = [math.log1p(m_today), share, math.log1p(docs_n), a, q, im, pol, sdiv,
                     math.log1p(prev1_m), trend, math.log1p(mass5)] + sf + [rel1, rel5, rel20]
            X.append(feats)
            meta.append((day, name))
            exc.append(0.0)
            H = 3
            fwd = None
            if j + H < len(days):
                tot, ok = 0.0, True
                for h in range(1, H + 1):
                    d0, d1 = days[j + h - 1], days[j + h]
                    c0, c1 = m.get(d0), m.get(d1)
                    if c0 is None or c1 is None:
                        ok = False
                        break
                    ir = (idx_map[d1] / idx_map[d0] - 1) if (d0 in idx_map and d1 in idx_map) else 0.0
                    tot += (c1 / c0 - 1.0 - ir)
                fwd = tot if ok else None
            if fwd is None:
                y.append(0.0)
                unlabeled.append(True)
            else:
                exc[-1] = fwd
                y.append(1.0 if fwd > 0.0 else 0.0)
                unlabeled.append(False)
    return (np.array(X, dtype=float), np.array(y, dtype=float), meta,
            np.array(unlabeled, dtype=bool), aligned, mass, senti, np.array(exc, dtype=float))


# ---------------------------------------------------------------- 个股数据集
def build_stock_rows(cands, klines, docs, days, senti, idx_map, idx_dates):
    mentions = {}
    for d in docs:
        day = d["day"]
        text = d["text"]
        if not text:
            continue
        for code, name in cands:
            if name and len(name) >= 2 and name in text:
                rec = mentions.setdefault(day, {}).setdefault(code, [0.0, 0, 0.0])
                rec[0] += d["weight"]
                rec[1] += 1
                rec[2] += d["authority"]
    idx_pos = {d: i for i, d in enumerate(idx_dates)}
    X, y, meta, unlabeled = [], [], [], []
    usable = [d for d in days if d in mentions]
    for day in usable:
        j = days.index(day)
        is_last = j + 1 >= len(days)
        nxt = days[j + 1] if not is_last else None
        prev = days[j - 1] if j >= 1 else None
        idx_ret1 = 0.0
        ip = idx_pos.get(day)
        if ip and ip > 0:
            idx_ret1 = idx_map[day] / idx_map[idx_dates[ip - 1]] - 1
        sp, sn = senti.get(day, [0, 0])
        senti_v = (sp - sn) / max(1.0, sp + sn)
        amt_today = {}
        for code, _ in cands:
            k = klines.get(code)
            if k:
                amt_today[code] = dict(zip(k["dates"], k["amounts"])).get(day)
        vals = sorted(v for v in amt_today.values() if v)
        amt_pct = {}
        for c, v in amt_today.items():
            if v:
                amt_pct[c] = (sum(1 for q in vals if q < v) / max(1, len(vals) - 1))
        for code, name in cands:
            k = klines.get(code)
            if not k:
                continue
            m = dict(zip(k["dates"], k["closes"]))
            if day not in m:
                continue
            closes_until = [m.get(dd) for dd in days[: j + 1]]
            closes_until = [c for c in closes_until if c is not None]
            sf = series_features(closes_until)
            if sf is None:
                continue
            rec = mentions.get(day, {}).get(code)
            if rec:
                nm, nd, naut = math.log1p(rec[0]), math.log1p(rec[1]), rec[2] / rec[1]
            else:
                nm, nd, naut = 0.0, 0.0, 0.5
            amt = amt_today.get(code) or 0.0
            feats = [nm, nd, naut, sf[0], sf[1], sf[2], sf[3], sf[5], math.log1p(amt / 1e6),
                     amt_pct.get(code, 0.5), idx_ret1, 0.5, senti_v]
            X.append(feats)
            meta.append((day, code))
            if is_last or nxt not in m:
                y.append(0.0)
                unlabeled.append(True)
            else:
                idx_nret = (idx_map[nxt] / idx_map[day] - 1) if (nxt in idx_map and day in idx_map) else 0.0
                y.append(1.0 if (m[nxt] / m[day] - 1 - idx_nret) > 0.002 else 0.0)
                unlabeled.append(False)
    return np.array(X, dtype=float), np.array(y, dtype=float), meta, np.array(unlabeled, dtype=bool)


def walk_forward(X, y, meta, n_trees=100, max_depth=8, min_leaf=10, last_days=8):
    days = sorted(set(m[0] for m in meta))
    oos_days = days[-last_days:]
    probs, trues, day_rows = [], [], []
    for day in oos_days:
        tr = [k for k, m in enumerate(meta) if m[0] < day]
        te = [k for k, m in enumerate(meta) if m[0] == day]
        if len(tr) < 300 or len(set(y[tr])) < 2:
            continue
        rf = market_ai.RandomForest(n_trees=n_trees, max_depth=max_depth, min_leaf=min_leaf, seed=7)
        rf.fit(X[tr], y[tr])
        pr = rf.predict_proba(X[te]).tolist()
        tr = y[te].tolist()
        probs.extend(pr)
        trues.extend(tr)
        day_rows.append((day, pr, tr))
    if not probs:
        return {"days": 0, "acc": 0.0, "auc": 0.5, "precision": 0.0, "recall": 0.0}
    mt = market_ai.metrics(np.array(probs), np.array(trues))
    mt["days"] = len(oos_days)
    mt["oos"] = len(probs)
    hits, bases = [], []
    for _day, ps, ts in day_rows:
        k = 10
        if len(ps) < k + 3:
            continue
        order = np.argsort(-np.array(ps))[:k]
        hits.append(float(np.mean(np.array(ts)[order])))
        bases.append(float(np.mean(ts)))
    if hits:
        mt["top10_hit"] = round(float(np.mean(hits)), 4)
        mt["top10_lift"] = round(float(np.mean(hits) - np.mean(bases)), 4)
    return mt


def cross_sectionalize(X, meta):
    """按交易日做截面百分位归一（0~1），消除不同日 regime 的量纲差异。"""
    by_day = {}
    for k, m in enumerate(meta):
        by_day.setdefault(m[0], []).append(k)
    Xc = np.array(X, dtype=float, copy=True)
    for _day, ks in by_day.items():
        if len(ks) < 8:
            continue
        for f in range(Xc.shape[1]):
            vals = Xc[ks, f]
            order = np.argsort(np.argsort(vals, kind="stable"), kind="stable").astype(float)
            Xc[ks, f] = order / max(1.0, float(len(ks) - 1))
    return Xc


def relabel_top_tercile(exc, meta, unlabeled):
    """每日截面：次日超额收益位于当日前 1/3 记为正样本（平衡标签）。"""
    y = np.array(exc, dtype=float) * 0.0
    by_day = {}
    for k, m in enumerate(meta):
        if unlabeled[k]:
            continue
        by_day.setdefault(m[0], []).append(k)
    for _day, ks in by_day.items():
        vals = np.array([exc[k] for k in ks], dtype=float)
        if len(ks) < 9:
            continue
        thr = float(np.quantile(vals, 2.0 / 3.0))
        for k in ks:
            y[k] = 1.0 if exc[k] >= thr else 0.0
    return y


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--news-days", type=int, default=30)
    ap.add_argument("--trees", type=int, default=150)
    ap.add_argument("--stock-n", type=int, default=160)
    ap.add_argument("--wf-days", type=int, default=12)
    args = ap.parse_args()
    t0 = time.time()

    ths_map = load_ths_map()
    boards = fetch_board_klines(ths_map)
    days = trading_days()
    if not days:
        dayset = set()
        for _b in boards.values():
            dayset.update(_b["dates"])
        days = sorted(dayset)[-260:]
        log("交易日历降级：改用板块 K 线日期 %d 个，最新 %s" % (len(days), days[-1] if days else "-"))
    log("交易日 %d 个，最新 %s" % (len(days), days[-1] if days else "-"))
    news = fetch_news_hist(args.news_days)
    docs, tfidf = build_docs(news)
    log("文档 %d 篇，词表 %d" % (len(docs), tfidf.vocab))
    tv = theme_vectors(ths_map)
    X, y, meta, uly, aligned, mass, senti, exc = build_theme_rows(boards, docs, days, tv, args.news_days)
    X = cross_sectionalize(X, meta)
    X = np.hstack([X, (X[:, 1] - X[:, 11]).reshape(-1, 1)])
    y = relabel_top_tercile(exc, meta, uly)
    lab = ~uly
    log("题材样本 %d 条（有标签 %d，待预测 %d），正样本率 %.3f"
        % (len(X), int(lab.sum()), int((~lab).sum()), float(np.mean(y[lab])) if lab.any() else 0))
    wf = walk_forward(X[lab], y[lab], [m for m, u in zip(meta, uly) if not u], n_trees=min(120, args.trees), last_days=args.wf_days)
    log("题材 RF walk-forward: " + json.dumps(wf, ensure_ascii=False))
    rf = market_ai.RandomForest(n_trees=args.trees, max_depth=9, min_leaf=8, seed=42)
    rf.fit(X[lab], y[lab])
    imp = [{"name": THEME_FEATURES[i], "value": round(float(v), 5)} for i, v in enumerate(rf.importance)]
    imp.sort(key=lambda x: -x["value"])

    # 最新一天的题材
    latest_idx = [k for k, u in enumerate(uly) if u]
    last_day = days[-1]
    latest_idx = [k for k in latest_idx if meta[k][0] == last_day] or latest_idx
    probs = rf.predict_proba(X[latest_idx]) if latest_idx else np.array([])
    # 最新一天新闻里的证据
    ev_by_theme = {}
    for k in latest_idx:
        day, name = meta[k]
        tvec = tv.get(name) or {}
        best = []
        for d in docs:
            if d["day"] != day or not d["vec"]:
                continue
            s = sum(d["vec"].get(t, 0.0) * w for t, w in tvec.items())
            if s <= 0:
                continue
            best.append((s * d["weight"], d["title"], d["source"], d["time"]))
        best.sort(key=lambda x: -x[0])
        ev_by_theme[name] = [{"title": t[:80], "source": s, "time": tm, "weight": round(w, 4)}
                             for w, t, s, tm in best[:3]]

    themes = []
    for k, p in zip(latest_idx, probs):
        day, name = meta[k]
        rec = mass.get(name, {}).get(day)
        b = boards.get(name)
        m = aligned.get(name) or {}
        chg = 0.0
        j = days.index(day)
        if b and j >= 1 and days[j - 1] in m and day in m:
            chg = m[day] / m[days[j - 1]] - 1
        sf = None
        if b:
            cu = [m.get(dd) for dd in days[: j + 1]]
            cu = [c for c in cu if c is not None]
            sf = series_features(cu)
        themes.append({
            "name": name, "prob": round(float(p) * 100, 1),
            "newsCount": rec[1] if rec else 0,
            "weighted": round(rec[0], 4) if rec else 0.0,
            "authority": round(100.0 * rec[2] / max(1e-9, rec[0]), 1) if rec else 0.0,
            "quality": round(100.0 * rec[3] / max(1e-9, rec[0]), 1) if rec else 0.0,
            "impact": round(100.0 * rec[4] / max(1e-9, rec[0]), 1) if rec else 0.0,
            "trend": round(rec[0], 3) if rec else 0.0,
            "policy": round(rec[5] / max(1, rec[1]), 3) if rec else 0.0,
            "sources": None,
            "fundLead": 0.0,
            "board": ({"name": name, "code": b["code"], "chg": round(chg * 100, 2),
                       "ret5": round(sf[1] * 100, 2) if sf else None,
                       "ret20": round(sf[2] * 100, 2) if sf else None} if b else None),
            "stocks": [],
            "evidence": ev_by_theme.get(name, []),
        })
    themes.sort(key=lambda x: -x["prob"])
    log("题材 %d 个，Top: %s" % (len(themes), ", ".join("%s %.0f%%" % (t["name"], t["prob"]) for t in themes[:5])))

    # 个股
    hot = []
    try:
        hot = theme_radar.fetch_ths_hot() or []
    except Exception as e:  # noqa: BLE001
        log("热榜失败: %s" % str(e)[:60])
    cands = []
    seen = set()
    for h in hot:
        code = str(h.get("code") or "")
        if re.fullmatch(r"\d{6}", code) and code not in seen:
            cands.append((code, str(h.get("name") or "")))
            seen.add(code)
    try:
        for r in theme_radar.fetch_sina_rank(300) or []:
            code = str(r.get("code") or "")
            if re.fullmatch(r"\d{6}", code) and code not in seen and len(cands) < args.stock_n:
                cands.append((code, str(r.get("name") or "")))
                seen.add(code)
    except Exception as e:  # noqa: BLE001
        log("成交额榜失败: %s" % str(e)[:60])
    log("个股候选 %d 只" % len(cands))
    klines = fetch_stock_klines([c for c, _ in cands])
    try:
        irows = market_ai.fetch_kline("1.000001", 260).get("rows") or []
        idx_map = {r["date"]: r["close"] for r in irows}
        idx_dates = [r["date"] for r in irows]
    except Exception:  # noqa: BLE001
        idx_map, idx_dates = {}, []
    SX, Sy, Smeta, Suly = build_stock_rows(cands, klines, docs, days, senti, idx_map, idx_dates)
    Slab = ~Suly
    log("个股样本 %d 条（有标签 %d / 待预测 %d），候选 %d 只，K 线 %d 只" % (len(SX), int(Slab.sum()), int((~Slab).sum()), len(cands), len(klines)))
    stock_model, stocks = None, []
    if Slab.sum() > 300:
        swf = walk_forward(SX[Slab], Sy[Slab], [m for m, u in zip(Smeta, Suly) if not u], n_trees=min(120, args.trees))
        log("个股 RF walk-forward: " + json.dumps(swf, ensure_ascii=False))
        srf = market_ai.RandomForest(n_trees=args.trees, max_depth=9, min_leaf=10, seed=43)
        srf.fit(SX[Slab], Sy[Slab])
        simp = [{"name": STOCK_FEATURES[i], "value": round(float(v), 5)} for i, v in enumerate(srf.importance)]
        simp.sort(key=lambda x: -x["value"])
        si = [k for k, u in enumerate(Suly) if u]
        si = [k for k in si if Smeta[k][0] == days[-1]] or si
        prob_map = {}
        if si:
            for k, p in zip(si, srf.predict_proba(SX[si])):
                prob_map[Smeta[k][1]] = float(p)
        stock_model = {"samples": int(Slab.sum()), "walkForward": swf, "featureImportance": simp[:10]}
        hot_rank = {}
        for i, h in enumerate(hot):
            c = str(h.get("code") or "")
            if c:
                hot_rank[c] = int(h.get("rank") or (i + 1))
        today = days[-1]
        amt_today = {}
        for code, _ in cands:
            k = klines.get(code)
            if k:
                v = dict(zip(k["dates"], k["amounts"])).get(today)
                if v:
                    amt_today[code] = v
        vals = sorted(amt_today.values())
        amt_pct = {c: (sum(1 for q in vals if q < v) / max(1, len(vals) - 1)) for c, v in amt_today.items()}
        ment = {}
        for d in docs:
            if d["day"] != today:
                continue
            for code, name in cands:
                if name and name in d["text"]:
                    ment[code] = ment.get(code, 0.0) + d["weight"]
        mmax = max(ment.values()) if ment else 1.0
        name_of = dict(cands)
        prev = days[-2]
        for code, name in cands:
            k = klines.get(code)
            if not k:
                continue
            m = dict(zip(k["dates"], k["closes"]))
            if today not in m:
                continue
            chg = (m[today] / m[prev] - 1) * 100 if prev in m else 0.0
            p = prob_map.get(code, 0.5)
            h = hot_rank.get(code)
            score = 100.0 * (0.55 * p + 0.20 * (ment.get(code, 0.0) / max(1e-9, mmax))
                             + 0.15 * amt_pct.get(code, 0.0) + 0.10 * (1.0 / h if h else 0.0))
            stocks.append({"code": code, "name": name, "score": round(score, 1),
                           "prob": round(p * 100, 1), "mentions": round(ment.get(code, 0.0), 2),
                           "hotRank": h, "chg": round(chg, 2), "amountPct": round(amt_pct.get(code, 0.0) * 100, 1),
                           "themes": [], "probBoost": 0.0})
        stocks.sort(key=lambda x: -x["score"])
        stocks = stocks[:40]
        log("个股 %d 只" % len(stocks))

    out = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "model": {
            "name": "TF-IDF + RandomForest（numpy 自实现，无 sklearn）",
            "tfidf": {"docs": len(docs), "vocab": tfidf.vocab, "days": len(set(d["day"] for d in docs))},
            "themeRf": {"samples": int(lab.sum()), "features": len(THEME_FEATURES), "trees": args.trees,
                        "posRate": round(float(np.mean(y[lab])), 4) if lab.any() else 0.0,
                        "walkForward": wf, "featureImportance": imp[:12]},
            "stockRf": stock_model,
        },
        "stats": {
            "articles": len(docs),
            "sources": {s: sum(1 for d in docs if d["source"] == s) for s in set(d["source"] for d in docs)},
            "boardCount": len(boards), "themeCount": len(themes), "hotCount": len(hot),
            "boardSource": "ths", "boardsStale": False, "stocksStale": False,
        },
        "themes": themes[:60],
        "stocks": stocks,
        "method": {
            "probability": "题材催生概率来自随机森林：特征=TF-IDF 题材热度/新闻质量/权威性/影响/趋势/板块技术面/市场广度与情绪，标签=未来 3 个交易日板块相对上证的累计超额收益位于当日可比板块前 1/3（平衡标签，避开单日噪声），walk-forward 样本外评估。",
            "stock": "关注度分=0.55×随机森林次日超额概率+0.20×新闻提及 TF-IDF+0.15×成交额分位+0.10×热榜分。",
        },
        "disclaimer": "数据来自公开网络，仅供研究，不构成投资建议。",
    }
    save_json(OUT, out)
    log("已写出 %s（题材 %d / 个股 %d），耗时 %.1fs" % (OUT, len(out["themes"]), len(out["stocks"]), time.time() - t0))


if __name__ == "__main__":
    main()
