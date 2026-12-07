#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
题材雷达 v3 · 新闻驱动「题材催生概率」 + 市场关注度个股扫描
=============================================================
在 market_ai.py（TF-IDF 热点 + 随机森林方向）之上新增两层：

1. 题材催生概率：对每条新闻计算「来源权威性 × 内容质量 × 市场影响」，
   按题材（行业/概念词典）聚合，再用 logistic 模型映射为「该题材被催生/延续」的概率，
   并给出证据链（驱动新闻）与关联个股。
2. 关注度个股：合并 同花顺热榜 + 全市场成交额榜 + 新闻提及频次，
   计算关注度综合分，并标注所属题材与题材催生概率。

数据来源（服务端抓取，无 CORS 限制）：
  东财 7x24 快讯 / 东财财经导读 / 同花顺快讯（复用 market_ai.fetch_news）
  新浪财经 7x24 直播（zhibo 152）
  东财概念板块实时快照（562 个概念，含主力净额/涨跌家数/5日涨幅）
  东财板块成分股（题材 → 个股映射）
  同花顺热榜（个股人气）

输出：../data/theme-radar.json（供 ../ai/theme-radar.html 读取）
用法：
  python theme_radar.py              # 抓取 + 计算 + 写 JSON
  python theme_radar.py --no-fetch   # 复用 data/raw/theme-news.json 缓存
"""
import argparse
import json
import math
import os
import re
import time
from datetime import datetime

from market_ai import fetch_news, http_get, http_json, lexicon_hits, LEXICON

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "data", "theme-radar.json")
NEWS_CACHE = os.path.join(RAW, "theme-news.json")

UA_REF = {"Referer": "https://finance.eastmoney.com/"}

# 数据源是否退化为本地缓存（东财 clist 偶发 WAF 重置连接时）
STALE = {"boards": False, "stocks": False}
BOARD_SOURCE = {"value": "eastmoney"}  # eastmoney / sina / cache / none

# ---------------------------------------------------------------- 权威性与内容打分

SOURCE_AUTH = {"eastmoney": 0.68, "eastmoney-col": 0.66, "ths": 0.65, "sina": 0.72}

AUTH_CITATIONS = [
    "新华社", "人民日报", "央视", "证券时报", "中国证券报", "上海证券报", "证券日报",
    "经济日报", "第一财经", "财联社", "中国政府网", "国务院", "国家发改委", "发改委",
    "工信部", "财政部", "商务部", "央行", "中国人民银行", "证监会", "国家能源局",
    "能源局", "药监局", "网信办", "外交部", "国防部", "新闻联播",
]
POLICY_WORDS = [
    "政策", "规划", "补贴", "试点", "招标", "开工", "投产", "量产", "核准", "获批",
    "批准", "立项", "专项", "指导意见", "行动方案", "顶层设计", "国家队", "产业基金",
    "国产替代", "自主可控", "首台套", "十五五", "纲要", "规划纲要",
]
ACTION_WORDS = [
    "发布", "推出", "签订", "签约", "中标", "订单", "扩产", "投产", "量产", "涨价",
    "提价", "上调", "突破", "落地", "开工", "并购", "重组", "入股", "增持", "回购",
    "出海", "采购", "合作", "战略合作", "试产", "送样", "认证", "招标",
]
SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(万亿|亿元|亿|百亿|十亿)")
NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
GENERIC_PENALTY = ["收盘", "收评", "早盘", "午评", "收盘播报", "综述", "晚报", "盘前必读",
                   "三大指数", "指数收", "两市成交", "涨跌互现", "震荡整理"]

log = print


def decode_text(raw):
    """优先 UTF-8 严格解码，失败再退回 gb18030（新浪/同花顺接口混用两种编码）。"""
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return raw.decode("utf-8", "replace")



def jget(url, headers=None, tries=5, timeout=20):
    """带指数退避的 JSON GET：东财偶发 WAF 重置连接，退避后可恢复。"""
    last = None
    for i in range(tries):
        try:
            raw = http_get(url, headers, retries=1, timeout=timeout)
            for enc in ("utf-8", "gb18030"):
                try:
                    return json.loads(raw.decode(enc))
                except Exception:  # noqa: BLE001
                    continue
            raise RuntimeError("decode failed")
        except Exception as e:  # noqa: BLE001
            last = e
            if i + 1 < tries:
                wait = min(15.0, 2.0 * (i + 1))
                log("  retry %d/%d in %.0fs: %s" % (i + 1, tries, wait, str(e)[:90]))
                time.sleep(wait)
    raise RuntimeError("GET failed after %d tries %s: %s" % (tries, url, last))


def fetch_sina(pages=4):
    """新浪财经 7x24 直播。"""
    out = []
    for p in range(1, pages + 1):
        try:
            d = http_json(
                "https://zhibo.sina.com.cn/api/zhibo/feed?page=%d&page_size=100&zhibo_id=152&tag_id=0&dire=f&dpc=1" % p,
                {"Referer": "https://finance.sina.com.cn/7x24/"},
            )
        except Exception as e:  # noqa: BLE001
            log("  新浪 7x24 抓取失败(page %d): %s" % (p, e))
            break
        lst = (((d.get("result") or {}).get("data") or {}).get("feed") or {}).get("list") or []
        if not lst:
            break
        for it in lst:
            txt = re.sub(r"<[^>]+>", "", it.get("rich_text") or it.get("content") or "").strip()
            if not txt:
                continue
            out.append({
                "title": txt[:70],
                "summary": txt,
                "time": it.get("create_time") or "",
                "source": "sina",
            })
        time.sleep(0.2)
    return out


CLIST = "https://push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3"


def _clist(fs, fields, max_pages=8):
    """东财 clist 分页（单页上限 100 条）。"""
    rows, total = [], None
    for pn in range(1, max_pages + 1):
        url = CLIST % pn + "&fs=" + fs + "&fields=" + fields
        try:
            d = jget(url, {"Referer": "https://quote.eastmoney.com/"})
        except Exception as e:  # noqa: BLE001
            log("  分页抓取失败(pn=%d): %s" % (pn, str(e)[:120]))
            break
        data = d.get("data") or {}
        total = data.get("total") or total
        part = data.get("diff") or []
        if isinstance(part, dict):
            part = list(part.values())
        if not part:
            break
        rows.extend(part)
        if total and len(rows) >= total:
            break
        time.sleep(0.35)
    return rows


def _cache_file(name):
    return os.path.join(RAW, name)


def _save_cache(name, obj):
    try:
        os.makedirs(RAW, exist_ok=True)
        with open(_cache_file(name), "w", encoding="utf-8") as f:
            json.dump({"ts": time.time(), "data": obj}, f, ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass


def _load_cache(name, max_age=None):
    try:
        with open(_cache_file(name), encoding="utf-8") as f:
            blob = json.load(f)
        if max_age and time.time() - float(blob.get("ts") or 0) > max_age:
            return None
        return blob.get("data")
    except Exception:  # noqa: BLE001
        return None


def fetch_concepts():
    """东财概念板块实时快照；东财被限流时退到新浪板块，再退到本地缓存。"""
    out = {}
    rows = _clist("m:90+t:3", "f2,f3,f6,f8,f12,f14,f20,f62,f104,f105,f109,f164,f165", max_pages=6)
    if rows:
        _save_cache("boards.json", rows)
        STALE["boards"] = False
        BOARD_SOURCE["value"] = "eastmoney"
        for r in rows:
            code = str(r.get("f12") or "").strip()
            if not code:
                continue
            out[code] = _board_from_em(r, "eastmoney")
        return out

    sina = fetch_sina_boards()
    if sina:
        STALE["boards"] = True
        BOARD_SOURCE["value"] = "sina"
        log("  东财板块不可用，改用新浪板块（%d 个，无主力净额字段）" % len(sina))
        return sina

    cached = _load_cache("boards.json")
    if cached:
        STALE["boards"] = True
        BOARD_SOURCE["value"] = "cache"
        log("  概念板块使用本地缓存（%d 条）" % len(cached))
        for r in cached:
            code = str(r.get("f12") or "").strip()
            if code:
                out[code] = _board_from_em(r, "eastmoney")
        return out
    BOARD_SOURCE["value"] = "none"
    return out


def _board_from_em(r, source):
    return {
        "code": str(r.get("f12") or "").strip(),
        "name": str(r.get("f14") or "").strip(),
        "chg": _f(r.get("f3")),
        "amount": _f(r.get("f6")),
        "turnover": _f(r.get("f8")),
        "mcap": _f(r.get("f20")),
        "main": _f(r.get("f62")),
        "up": _f(r.get("f104")),
        "down": _f(r.get("f105")),
        "chg5": _f(r.get("f109")),
        "main5": _f(r.get("f164")),
        "main5Ratio": _f(r.get("f165")),
        "source": source,
    }


SINA_BOARD_URLS = [
    "https://vip.stock.finance.sina.com.cn/q/view/newFLJK.php?param=class",
    "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php",
]


def fetch_sina_boards():
    """新浪概念/行业板块快照（字段：code,name,家数,均价,涨跌额,涨跌幅%,量,额,领涨股…）。"""
    out = {}
    for url in SINA_BOARD_URLS:
        try:
            raw = http_get(url, {"Referer": "https://finance.sina.com.cn/"}, retries=2, timeout=20)
            txt = decode_text(raw)
            i, j = txt.find("{"), txt.rfind("}")
            data = json.loads(txt[i:j + 1])
        except Exception as e:  # noqa: BLE001
            log("  新浪板块抓取失败: %s" % str(e)[:80])
            continue
        for code, s in data.items():
            parts = str(s).split(",")
            if len(parts) < 8:
                continue
            out[code] = {
                "code": code,
                "name": parts[1].strip(),
                "chg": _f(parts[5]),
                "amount": _f(parts[7]),
                "turnover": 0.0,
                "mcap": 0.0,
                "main": 0.0,
                "up": 0.0,
                "down": 0.0,
                "chg5": 0.0,
                "main5": 0.0,
                "main5Ratio": 0.0,
                "source": "sina",
            }
    return out


def fetch_sina_members(node, limit=6):
    """新浪板块成分股（按成交额降序）。"""
    url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           "Market_Center.getHQNodeData?page=1&num=%d&sort=amount&asc=0&node=%s&symbol=&_s_r_a=page" % (limit, node))
    try:
        raw = http_get(url, {"Referer": "https://finance.sina.com.cn/"}, retries=2, timeout=15)
        rows = json.loads(decode_text(raw))
    except Exception:  # noqa: BLE001
        return []
    return [{
        "code": str(r.get("code") or ""),
        "name": str(r.get("name") or ""),
        "chg": _f(r.get("changepercent")),
        "amount": _f(r.get("amount")),
        "turnover": _f(r.get("turnoverratio")),
        "main": 0.0,
    } for r in rows]


def fetch_sina_rank(limit=300):
    """新浪全市场成交额榜（分页 100/页）。"""
    rows = []
    page = 1
    while len(rows) < limit and page <= 4:
        url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
               "Market_Center.getHQNodeData?page=%d&num=100&sort=amount&asc=0&node=hs_a&symbol=&_s_r_a=page" % page)
        try:
            raw = http_get(url, {"Referer": "https://finance.sina.com.cn/"}, retries=2, timeout=20)
            part = json.loads(decode_text(raw))
        except Exception as e:  # noqa: BLE001
            log("  新浪成交额榜抓取失败(page %d): %s" % (page, str(e)[:70]))
            break
        if not part:
            break
        rows.extend(part)
        page += 1
        time.sleep(0.3)
    return [{
        "code": str(r.get("code") or ""),
        "name": str(r.get("name") or ""),
        "chg": _f(r.get("changepercent")),
        "amount": _f(r.get("amount")),
        "turnover": _f(r.get("turnoverratio")),
        "main": 0.0,
    } for r in rows[:limit]]


def board_members(board, limit=6):
    if not board:
        return []
    if board.get("source") == "sina":
        return fetch_sina_members(board["code"], limit)
    if STALE["boards"]:
        return []
    return fetch_members(board["code"], limit)


def fetch_members(bk, limit=10):
    """板块成分股（按成交额降序）。"""
    url = (
        "https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=%d&po=1&np=1&fltt=2&invt=2&fid=f6"
        "&fs=b:%s&fields=f2,f3,f6,f8,f12,f14,f20,f62" % (limit, bk)
    )
    try:
        d = jget(url, {"Referer": "https://quote.eastmoney.com/"}, tries=4)
    except Exception:  # noqa: BLE001
        return []
    rows = ((d.get("data") or {}).get("diff")) or []
    if isinstance(rows, dict):
        rows = list(rows.values())
    return [{
        "code": str(r.get("f12") or ""),
        "name": str(r.get("f14") or ""),
        "chg": _f(r.get("f3")),
        "amount": _f(r.get("f6")),
        "turnover": _f(r.get("f8")),
        "main": _f(r.get("f62")),
    } for r in rows]


def fetch_stock_rank(limit=300):
    """全市场个股按成交额排序（关注度基数），分页取；失败时用缓存兜底。"""
    pages = max(1, math.ceil(limit / 100))
    rows = _clist("m:0+t:6,m:0+t:13,m:0+t:80,m:1+t:2,m:1+t:23",
                  "f2,f3,f6,f8,f12,f14,f20,f62", max_pages=pages)[:limit]
    STALE["stocks"] = False
    if rows:
        _save_cache("stock-rank.json", rows)
    else:
        sina_rows = fetch_sina_rank(limit)
        if sina_rows:
            STALE["stocks"] = True
            log("  东财成交额榜不可用，改用新浪成交额榜（%d 只）" % len(sina_rows))
            return sina_rows
        cached = _load_cache("stock-rank.json")
        if cached:
            rows = cached[:limit]
            STALE["stocks"] = True
            log("  成交额榜使用本地缓存（%d 只）" % len(rows))
    return [{
        "code": str(r.get("f12") or ""),
        "name": str(r.get("f14") or ""),
        "chg": _f(r.get("f3")),
        "amount": _f(r.get("f6")),
        "turnover": _f(r.get("f8")),
        "main": _f(r.get("f62")),
    } for r in rows]


def fetch_ths_hot():
    """同花顺小时热榜 → 人气排名。"""
    try:
        raw = http_get(
            "https://dq.10jqka.com.cn/fuyao/hot_list_data/out/hot_list/v1/stock"
            "?stock_type=a&type=hour&list_type=normal",
            {"Referer": "https://eq.10jqka.com.cn/"},
        )
        d = json.loads(decode_text(raw))
    except Exception as e:  # noqa: BLE001
        log("  同花顺热榜抓取失败: %s" % e)
        return []
    lst = ((d.get("data") or {}).get("stock_list")) or []
    return [{
        "code": str(x.get("code") or ""),
        "name": str(x.get("name") or ""),
        "chg": _f(x.get("rise_and_fall")),
        "hotRate": _f(x.get("rate")),
    } for x in lst]


def _f(v):
    try:
        return float(v)
    except Exception:  # noqa: BLE001
        return 0.0


# ---------------------------------------------------------------- 文本判断

def authority_of(src, text):
    base = SOURCE_AUTH.get(src, 0.6)
    cit = sum(1 for w in AUTH_CITATIONS if w in text)
    return min(1.0, base + 0.12 * min(3, cit))


def quality_of(text):
    n = len(text)
    num = len(NUM_RE.findall(text))
    size = len(SIZE_RE.findall(text))
    q = 0.35 * min(1.0, n / 140.0) + 0.25 * min(1.0, num / 6.0) + 0.2 * min(1.0, size / 2.0)
    q += 0.2 * (1.0 if n >= 60 and "，" in text else 0.5)
    if any(w in text for w in GENERIC_PENALTY):
        q *= 0.6
    return min(1.0, q)


def impact_of(text):
    pol = sum(1 for w in POLICY_WORDS if w in text)
    act = sum(1 for w in ACTION_WORDS if w in text)
    sizes = SIZE_RE.findall(text)
    big = 0.0
    for num, unit in sizes:
        try:
            v = float(num)
        except Exception:  # noqa: BLE001
            v = 0.0
        mult = {"万亿": 10000.0, "亿元": 1.0, "亿": 1.0, "百亿": 100.0, "十亿": 10.0}.get(unit, 1.0)
        big = max(big, v * mult)
    s = 0.30 * min(1.0, pol / 3.0) + 0.40 * min(1.0, act / 4.0)
    if big > 0:
        s += 0.30 * min(1.0, math.log10(big + 1) / 3.0)
    else:
        s += 0.05
    return min(1.0, s)


def norm_name(s):
    return re.sub(r"[\s·・()（）\[\]【】]", "", s or "").replace("概念", "").replace("指数", "").replace("板块", "").replace("行业", "").replace("主题", "")


def match_board(theme, boards):
    """题材词 → 东财概念板块（BK）。"""
    t = norm_name(theme)
    best, best_score = None, 0
    for bk, b in boards.items():
        n = norm_name(b["name"])
        if not n:
            continue
        if n == t:
            return b
        if t in n or n in t:
            score = 50 + min(len(t), len(n)) - abs(len(t) - len(n))
            if score > best_score:
                best, best_score = b, score
    return best


# ---------------------------------------------------------------- 概率模型

def sigmoid(z):
    z = max(-30.0, min(30.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def _z(arr):
    n = max(1, len(arr))
    m = sum(arr) / n
    sd = (sum((x - m) ** 2 for x in arr) / n) ** 0.5 or 1.0
    return [(x - m) / sd for x in arr]


def emergence_probs(feats):
    """横截面标准化后的 logistic 打分（权重归一化，避免全部顶到上限）。"""
    if not feats:
        return []
    keys = [
        ("lw", 0.85, lambda f: math.log1p(f["weighted"])),
        ("auth", 0.55, lambda f: f["authority"]),
        ("imp", 0.70, lambda f: f["impact"]),
        ("ltrend", 0.45, lambda f: math.log1p(f["trend"])),
        ("ln", 0.35, lambda f: math.log1p(f["newsCount"])),
        ("pol", 0.55, lambda f: f["policy"]),
        ("sd", 0.25, lambda f: f["sourceDiv"]),
        ("fund", 0.45, lambda f: f["fundLead"]),
    ]
    zs = [(_z([fn(f) for f in feats]), w) for _, w, fn in keys]
    norm = math.sqrt(sum(w * w for _, w in zs)) or 1.0
    comp = [sum(w * z[i] for z, w in zs) / norm for i in range(len(feats))]
    # 再对合成分做一次横截面标准化：特征高度相关时可直接拉开概率区间
    zc = _z(comp)
    return [0.08 + 0.84 * sigmoid(1.7 * max(-3.0, min(3.0, z))) for z in zc]


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true", help="复用缓存新闻")
    ap.add_argument("--news-pages", type=int, default=4)
    ap.add_argument("--top-themes", type=int, default=20)
    ap.add_argument("--top-stocks", type=int, default=30)
    args = ap.parse_args()

    os.makedirs(RAW, exist_ok=True)
    log("[1/5] 抓取新闻…")
    if args.no_fetch and os.path.exists(NEWS_CACHE):
        with open(NEWS_CACHE, "r", encoding="utf-8") as f:
            news = json.load(f)
        log("  复用缓存 %d 条" % len(news))
    else:
        news = fetch_news(pages=args.news_pages, days_back=3)
        log("  东财/同花顺 %d 条" % len(news))
        sina = fetch_sina(pages=args.news_pages)
        log("  新浪 7x24 %d 条" % len(sina))
        seen = set(it["title"][:40] for it in news)
        for it in sina:
            if it["title"][:40] not in seen:
                seen.add(it["title"][:40])
                news.append(it)
        with open(NEWS_CACHE, "w", encoding="utf-8") as f:
            json.dump(news, f, ensure_ascii=False)
        log("  合并去重后 %d 条" % len(news))

    log("[2/5] 抓取行情结构…")
    boards = fetch_concepts()
    log("  概念板块 %d 个" % len(boards))
    stock_rank = fetch_stock_rank(300)
    log("  成交额榜 %d 只" % len(stock_rank))
    hot = fetch_ths_hot()
    log("  同花顺热榜 %d 只" % len(hot))

    log("[3/5] 新闻打分与题材聚合…")
    # 每条新闻打三个分，并把命中的词典题材记到该条上
    scored = []
    for it in news:
        txt = (it["title"] + " " + it["summary"]).strip()
        if len(txt) < 10:
            continue
        auth = authority_of(it["source"], txt)
        qual = quality_of(txt)
        imp = impact_of(txt)
        hits = lexicon_hits(txt)
        scored.append({
            "title": it["title"], "summary": it["summary"][:200], "time": it["time"],
            "source": it["source"], "authority": auth, "quality": qual, "impact": imp,
            "weight": auth * (0.55 + 0.45 * qual) * (0.55 + 0.45 * imp),
            "themes": hits,
        })
    log("  有效新闻 %d 条" % len(scored))

    # 按题材聚合
    agg = {}
    for s in scored:
        if not s["themes"]:
            continue
        w = s["weight"]
        for th in set(s["themes"]):
            a = agg.setdefault(th, {"items": [], "newsCount": 0, "weighted": 0.0,
                                    "recent": 0.0, "earlier": 0.0, "sources": set(),
                                    "policy": 0, "authSum": 0.0, "impactSum": 0.0})
            a["items"].append(s)
            a["newsCount"] += 1
            a["weighted"] += w
            a["authSum"] += s["authority"]
            a["impactSum"] += s["impact"]
            a["sources"].add(s["source"])
            a["policy"] += sum(1 for p in POLICY_WORDS if p in (s["title"] + s["summary"]))
            day = (s["time"] or "")[:10]
            today = datetime.now().strftime("%Y-%m-%d")
            if day == today or not day:
                a["recent"] += w
            else:
                a["earlier"] += w

    # 资金先行度：概念板块主力净额占比分位 − 价格消化分位
    rank_fund = _pct_rank([(boards[b]["main"] / boards[b]["amount"]) if boards[b]["amount"] > 0 else 0 for b in boards])
    rank_absorb = _pct_rank([boards[b]["chg"] + boards[b]["turnover"] * 0.06 for b in boards])
    fund_lead = {}
    for i, bk in enumerate(boards):
        fund_lead[bk] = (rank_fund[i] - rank_absorb[i]) / 100.0

    # 先横截面标准化了再算概率，避免所有题材都顶到 90%+
    rows = []
    for name, a in agg.items():
        board = match_board(name, boards)
        f = {
            "weighted": round(a["weighted"], 4),
            "authority": round(a["authSum"] / max(1, a["newsCount"]), 3),
            "impact": round(a["impactSum"] / max(1, a["newsCount"]), 3),
            "trend": max(0.0, a["recent"] / max(0.25, a["earlier"])),
            "newsCount": a["newsCount"],
            "policy": min(1.0, a["policy"] / max(1, a["newsCount"])),
            "sourceDiv": len(a["sources"]),
            "fundLead": max(0.0, fund_lead.get(board["code"], 0.0)) if board else 0.0,
        }
        rows.append({"name": name, "a": a, "board": board, "f": f})
    probs = emergence_probs([r["f"] for r in rows])
    for r, p in zip(rows, probs):
        r["prob"] = p
    rows.sort(key=lambda r: -r["prob"])

    themes = []
    for r in rows[:args.top_themes]:
        name, a, board, f = r["name"], r["a"], r["board"], r["f"]
        evid = sorted(a["items"], key=lambda x: -x["weight"])[:3]
        linked = board_members(board, 6)
        themes.append({
            "name": name,
            "prob": round(r["prob"] * 100, 1),
            "newsCount": a["newsCount"],
            "weighted": round(a["weighted"], 3),
            "authority": round(f["authority"] * 100, 1),
            "quality": round(sum(x["quality"] for x in a["items"]) / max(1, a["newsCount"]) * 100, 1),
            "impact": round(f["impact"] * 100, 1),
            "trend": round(f["trend"], 2),
            "policy": round(f["policy"] * 100, 0),
            "sources": sorted(a["sources"]),
            "fundLead": round(f["fundLead"] * 100, 1),
            "board": {
                "code": board["code"], "name": board["name"], "chg": board["chg"],
                "amount": board["amount"], "main": board["main"],
            } if board else None,
            "stocks": linked[:5],
            "evidence": [{
                "title": e["title"], "source": e["source"], "time": e["time"],
                "weight": round(e["weight"], 3),
            } for e in evid],
        })

    log("[4/5] 关注度个股…")
    # 新闻提及频次（用热榜+成交额榜的名称做匹配）
    cand = {}
    for rank, s in enumerate(hot):
        cand.setdefault(s["code"], {"code": s["code"], "name": s["name"], "hotRank": rank + 1,
                                    "chg": s["chg"], "amount": 0.0, "main": 0.0, "turnover": 0.0,
                                    "mentions": 0, "themes": []})
    amount_map = {s["code"]: s for s in stock_rank}
    for code, c in cand.items():
        src = amount_map.get(code)
        if src:
            c["chg"] = src["chg"]
            c["amount"] = src["amount"]
            c["turnover"] = src["turnover"]
            c["main"] = src["main"]
    for s in stock_rank:
        if s["code"] not in cand:
            cand[s["code"]] = {"code": s["code"], "name": s["name"], "hotRank": 0,
                               "chg": s["chg"], "amount": s["amount"], "main": s["main"],
                               "turnover": s["turnover"], "mentions": 0, "themes": []}
    # 提及计数
    names = [(c["code"], c["name"]) for c in cand.values() if len(c["name"]) >= 3]
    texts = [(x["title"] + " " + x["summary"]) for x in scored]
    for code, nm in names:
        c = cand[code]
        for t in texts:
            if nm in t:
                c["mentions"] += 1
    # 题材归属
    for th in themes[:20]:
        for st in th["stocks"]:
            if st["code"] in cand:
                cand[st["code"]]["themes"].append(th["name"])

    amt_pct = _pct_rank([c["amount"] for c in cand.values()])
    chg_pct = _pct_rank([c["chg"] for c in cand.values()])
    hot_n = max(1, len(hot))
    stocks = []
    for i, c in enumerate(cand.values()):
        hot_s = 100.0 * (1.0 - (c["hotRank"] - 1) / hot_n) if c["hotRank"] else 0.0
        mention_s = min(100.0, c["mentions"] * 12.0)
        score = 0.40 * hot_s + 0.25 * mention_s + 0.20 * amt_pct[i] + 0.15 * chg_pct[i]
        stocks.append({
            "code": c["code"], "name": c["name"], "score": round(score, 1),
            "hotRank": c["hotRank"], "mentions": c["mentions"],
            "chg": c["chg"], "amount": c["amount"], "turnover": c["turnover"], "main": c["main"],
            "themes": c["themes"][:3],
            "probBoost": round(max([0.0] + [t["prob"] for t in themes[:20] if t["name"] in c["themes"]]), 1),
        })
    stocks.sort(key=lambda x: -(x["score"] + 0.2 * x["probBoost"]))
    stocks = stocks[:args.top_stocks]

    src_count = {}
    for s in scored:
        src_count[s["source"]] = src_count.get(s["source"], 0) + 1

    payload = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stats": {
            "articles": len(scored),
            "sources": src_count,
            "boardCount": len(boards),
            "themeCount": len(themes),
            "hotCount": len(hot),
            "avgAuthority": round(sum(x["authority"] for x in scored) / max(1, len(scored)) * 100, 1),
            "avgQuality": round(sum(x["quality"] for x in scored) / max(1, len(scored)) * 100, 1),
            "avgImpact": round(sum(x["impact"] for x in scored) / max(1, len(scored)) * 100, 1),
            "boardsStale": STALE["boards"],
            "stocksStale": STALE["stocks"],
            "boardSource": BOARD_SOURCE["value"],
        },
        "themes": themes[:args.top_themes],
        "stocks": stocks,
        "method": {
            "authority": "来源基础分（新浪0.72/东财0.68、导读0.66、同花顺0.65）+ 权威机构引用命中 ×0.12",
            "quality": "正文长度 + 数字密度 + 金额规模 + 泛复盘文惩罚",
            "impact": "政策词、动作词（中标/获批/量产/涨价…）、金额规模（亿/万亿）",
            "probability": "横截面 z 标准化后加权合成：0.85·ln(加权新闻量)+0.55·权威+0.70·影响+0.45·ln(趋势)+0.35·ln(新闻数)+0.55·政策+0.25·来源广度+0.45·资金先行度，再除以权重平方和开方归一，p=0.10+0.80·sigmoid(1.15·(z−0.10))",
            "attention": "0.40·热榜分 + 0.25·新闻提及 + 0.20·成交额分位 + 0.15·涨幅分位，再按所属题材催生概率加权",
        },
        "disclaimer": "基于公开新闻与行情的启发式打分，概率为模型输出而非真实事件概率；不构成投资建议。",
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    log("[5/5] 已写入 %s（%d 题材 / %d 个股，用时见上）" % (OUT, len(payload["themes"]), len(stocks)))
    log("  最高催生概率: %s %.1f%%" % (themes[0]["name"], themes[0]["prob"]) if themes else "  无题材")


def _pct_rank(values):
    n = len(values)
    if n == 0:
        return []
    if max(values) == min(values):
        return [50.0] * n
    order = sorted(range(n), key=lambda i: values[i])
    out = [0.0] * n
    for rank, i in enumerate(order):
        out[i] = (rank / (n - 1) * 100.0) if n > 1 else 50.0
    return out


if __name__ == "__main__":
    main()
