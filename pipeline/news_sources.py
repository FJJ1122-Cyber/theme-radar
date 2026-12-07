# -*- coding: utf-8 -*-
"""多源新闻抓取与「权威性 / 及时性 / 真实性」评分（v5）。

来源与定位
----------
- xinhua : 新华网财经（news.cn/fortune）—— 央媒，权威最高
- cnfin  : 新华财经（cnfin.com）—— 新华社旗下财经平台
- stcn   : 证券时报网（stcn.com）—— 证监会指定信披媒体，市场敏感度最高
- sina   : 新浪财经 7x24 —— 时效最快，转载为主
- ths    : 同花顺快讯 —— 行情机构视角

三个质量维度（都可追溯到原始信号，不做黑箱）
--------------------------------------------
authority    权威性：来源基础分 + 文中引用的权威机构（新华社/央行/发改委…）+ 政策词
timeliness   及时性：按发布时间距现在的衰减 exp(-age/24h)，列表页无时间戳的按"当日盘中"折算
authenticity 真实性：来源基础分 + 跨源相互印证（标题字符 3-gram Jaccard≥0.55）+ 正式公告措辞
weight       综合权重 = authority × (0.5+0.5·timeliness) × (0.6+0.4·authenticity) × (0.7+0.3·impact)

只做公开页面/接口的只读抓取，不登录、不绕验证码；任何来源失败只降级不影响主流程。
"""
import argparse
import json
import os
import math
import os
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "raw")
os.makedirs(RAW, exist_ok=True)
sys.path.insert(0, BASE)

import theme_radar as tr  # noqa: E402

CACHE = os.path.join(RAW, "news-v5.json")
CACHE_TTL = 900  # 15 分钟

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}

# 来源基础分：权威性 / 真实性
SOURCE_AUTH = {"xinhua": 0.95, "cnfin": 0.90, "stcn": 0.92, "sina": 0.72, "ths": 0.68}
SOURCE_REAL = {"xinhua": 0.92, "cnfin": 0.90, "stcn": 0.90, "sina": 0.70, "ths": 0.66}
SOURCE_LABEL = {"xinhua": "新华网", "cnfin": "新华财经", "stcn": "证券时报", "sina": "新浪财经", "ths": "同花顺"}

NAV_NOISE = re.compile(r"更多|登录|注册|首页|客户端|下载|广告|关于|版权|联系我们|网站地图|意见反馈|"
                       r"English|APP|微信|微博|视频|直播|专题|招聘|帮助|用户协议|隐私")

TIME_FMT = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%m-%d %H:%M", "%Y/%m/%d %H:%M")

log = print


# ------------------------------------------------------------------ HTTP

def http_text(url, headers=None, timeout=20, retries=2):
    h = dict(UA)
    if headers:
        h.update(headers)
    last = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return tr.decode_text(r.read())
        except Exception as e:  # noqa: BLE001
            last = e
            if i < retries:
                time.sleep(1.5 * (i + 1))
    raise RuntimeError(str(last)[:120])


def parse_time(s):
    s = (s or "").strip().replace("/", "-")
    if re.fullmatch(r"\d{10}", s):
        try:
            return datetime.fromtimestamp(int(s))
        except Exception:  # noqa: BLE001
            return None
    for fmt in TIME_FMT:
        try:
            dt = datetime.strptime(s, fmt)
            if fmt.startswith("%m"):
                dt = dt.replace(year=datetime.now().year)
            return dt
        except Exception:  # noqa: BLE001
            continue
    m = re.search(r"(20\d{2})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", s)
    if m:
        try:
            return datetime(*[int(x) for x in m.groups()])
        except Exception:  # noqa: BLE001
            return None
    return None


# ------------------------------------------------------------------ 各来源抓取

def fetch_sina(pages=20):
    out = []
    for it in tr.fetch_sina(pages=pages):
        dt = parse_time(it.get("time"))
        out.append({"title": it.get("title", "")[:80], "summary": it.get("summary", ""),
                    "time": dt, "timePrecision": "minute", "source": "sina",
                    "url": "", "raw": it})
    return out


def fetch_ths(pages=10):
    out = []
    for p in range(1, pages + 1):
        try:
            txt = http_text("https://news.10jqka.com.cn/tapp/news/push/stock/?page=%d&tag=&track=website" % p,
                            {"Referer": "https://news.10jqka.com.cn/"})
            d = json.loads(txt)
        except Exception as e:  # noqa: BLE001
            log("  同花顺失败(page %d): %s" % (p, str(e)[:80]))
            break
        lst = ((d.get("data") or {}).get("list")) or []
        if not lst:
            break
        for it in lst:
            title = (it.get("title") or "").strip()
            if not title:
                continue
            out.append({"title": title[:80], "summary": (it.get("digest") or title)[:200],
                        "time": parse_time(str(it.get("rtime") or "")), "timePrecision": "minute",
                        "source": "ths", "url": (it.get("url") or ""), "raw": {}})
        time.sleep(0.2)
    return out


def parse_links(html, href_pat, max_items=120):
    """通用列表页解析：返回 (title, href) 列表。"""
    rows = []
    for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        href, inner = m.group(1), m.group(2)
        if not re.search(href_pat, href):
            continue
        title = re.sub(r"<[^>]+>", "", inner)
        title = re.sub(r"\s+", "", title).strip()
        if len(title) < 8 or len(title) > 70:
            continue
        if not re.search(r"[\u4e00-\u9fa5]{6,}", title):
            continue
        if NAV_NOISE.search(title):
            continue
        rows.append((title, href))
        if len(rows) >= max_items:
            break
    return rows


def fetch_xinhua():
    try:
        html = http_text("https://www.news.cn/fortune/index.htm")
    except Exception as e:  # noqa: BLE001
        log("  新华网失败: %s" % str(e)[:80])
        return []
    now = datetime.now()
    out = []
    for title, href in parse_links(html, r"(?:/fortune/|/politics/|20\d{2})"):
        if not href.startswith("http"):
            href = "https://www.news.cn" + href if href.startswith("/") else href
        out.append({"title": title, "summary": title, "time": now - timedelta(hours=4),
                    "timePrecision": "day", "source": "xinhua", "url": href, "raw": {}})
    return out


def fetch_cnfin():
    try:
        html = http_text("https://www.cnfin.com/news/index.html")
    except Exception as e:  # noqa: BLE001
        log("  新华财经失败: %s" % str(e)[:80])
        return []
    now = datetime.now()
    out = []
    for title, href in parse_links(html, r"/detail|/news/|/hangye/"):
        if not href.startswith("http"):
            href = "https://www.cnfin.com" + href if href.startswith("/") else href
        out.append({"title": title, "summary": title, "time": now - timedelta(hours=6),
                    "timePrecision": "day", "source": "cnfin", "url": href, "raw": {}})
    return out


def fetch_stcn():
    try:
        html = http_text("https://www.stcn.com/")
    except Exception as e:  # noqa: BLE001
        log("  证券时报失败: %s" % str(e)[:80])
        return []
    now = datetime.now()
    out = []
    for title, href in parse_links(html, r"/article/detail/"):
        if not href.startswith("http"):
            href = "https://www.stcn.com" + href
        out.append({"title": title, "summary": title, "time": now - timedelta(hours=3),
                    "timePrecision": "day", "source": "stcn", "url": href, "raw": {}})
    return out


# ------------------------------------------------------------------ 评分

def _norm_title(t):
    return re.sub(r"[\s\W_]+", "", t or "")


def _trigrams(t):
    t = _norm_title(t)
    return {t[i:i + 3] for i in range(max(0, len(t) - 2))}


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def score_items(items, now=None):
    """对新闻条目逐条打分并合并跨源重复。"""
    now = now or datetime.now()
    # 1) 标题去重 + 跨源合并
    merged = {}
    order = []
    for it in items:
        key = _norm_title(it["title"])[:26]
        if not key:
            continue
        if key in merged:
            m = merged[key]
            if it["source"] not in m["sources"]:
                m["sources"].append(it["source"])
            if len(it.get("summary", "")) > len(m.get("summary", "")):
                m["summary"] = it["summary"]
            if it.get("time") and (m.get("time") is None or it["time"] > m["time"]):
                m["time"] = it["time"]
            continue
        merged[key] = dict(it, key=key, sources=[it["source"]])
        order.append(key)
    rows = [merged[k] for k in order]

    # 2) 跨源印证：标题 trigram 相似度
    grams = [(_trigrams(r["title"]), r) for r in rows]
    for i, (gi, r) in enumerate(grams):
        best = 0.6
        hit = 0
        for j, (gj, other) in enumerate(grams):
            if i == j:
                continue
            if set(r["sources"]) & set(other["sources"]):
                continue
            jac = _jaccard(gi, gj)
            if jac > best:
                best = jac
                hit += 1
        r["corroboration"] = hit
        r["crossSim"] = round(best, 3) if hit else 0.0

    # 3) 逐条打分
    for r in rows:
        src = r["source"]
        text = (r.get("title", "") + " " + r.get("summary", ""))
        auth = SOURCE_AUTH.get(src, 0.6)
        cites = [c for c in tr.AUTH_CITATIONS if c in text]
        if cites:
            auth += 0.05 * min(2, len(cites))
        if any(w in text for w in tr.POLICY_WORDS):
            auth += 0.03
        auth = min(1.0, auth)

        dt = r.get("time")
        if dt is None:
            tl = 0.5
        else:
            age_h = max(0.0, (now - dt).total_seconds() / 3600.0)
            tl = max(0.15, math.exp(-age_h / 24.0))
        r["ageHours"] = round((now - dt).total_seconds() / 3600.0, 1) if dt else None

        real = SOURCE_REAL.get(src, 0.6)
        if r.get("corroboration"):
            real += 0.10 * min(2, r["corroboration"])
        if re.search(r"公告|正式|获批|签约|中标|印发|发布", text):
            real += 0.05
        real = min(1.0, real)

        quality = tr.quality_of(text) if hasattr(tr, "quality_of") else 0.5
        impact = tr.impact_of(text) if hasattr(tr, "impact_of") else 0.3
        weight = auth * (0.5 + 0.5 * tl) * (0.6 + 0.4 * real) * (0.7 + 0.3 * min(1.0, impact))

        r.update({
            "authority": round(auth, 3), "timeliness": round(tl, 3), "authenticity": round(real, 3),
            "quality": round(float(quality), 3), "impact": round(float(min(1.0, impact)), 3),
            "weight": round(weight, 4), "sourceLabel": SOURCE_LABEL.get(src, src),
            "timeStr": dt.strftime("%Y-%m-%d %H:%M") if dt else "",
        })
        # 只保留 JSON 友好字段
        r.pop("raw", None)
        r.pop("time", None) if dt is None else None
        r["time"] = r.get("timeStr", "")
    return rows


def fetch_all(sources=("xinhua", "stcn", "cnfin", "sina", "ths"), use_cache=True):
    if use_cache and os.path.exists(CACHE):
        try:
            c = json.load(open(CACHE, "r", encoding="utf-8"))
            stale_ok = os.environ.get("PANORAMA_STALE_OK") == "1" and c.get("items")
            if stale_ok or time.time() - c.get("ts", 0) < CACHE_TTL:
                return c["items"]
        except Exception:  # noqa: BLE001
            pass
    items = []
    for s in sources:
        t0 = time.time()
        try:
            if s == "xinhua":
                part = fetch_xinhua()
            elif s == "stcn":
                part = fetch_stcn()
            elif s == "cnfin":
                part = fetch_cnfin()
            elif s == "sina":
                part = fetch_sina()
            elif s == "ths":
                part = fetch_ths()
            else:
                part = []
        except Exception as e:  # noqa: BLE001
            log("  [%s] 抓取异常: %s" % (s, str(e)[:100]))
            part = []
        log("  [%s] %d 条，%.1fs" % (s, len(part), time.time() - t0))
        items.extend(part)
    rows = score_items(items)
    rows.sort(key=lambda r: r.get("weight", 0), reverse=True)
    try:
        json.dump({"ts": time.time(), "items": rows}, open(CACHE, "w", encoding="utf-8"),
                  ensure_ascii=False)
    except Exception:  # noqa: BLE001
        pass
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()
    rows = fetch_all(use_cache=not args.no_cache)
    log("总计 %d 条（去重后）" % len(rows))
    from collections import Counter
    c = Counter(r["source"] for r in rows)
    log("来源分布: %s" % dict(c))
    log("权威性均值 %.3f / 及时性均值 %.3f / 真实性均值 %.3f" % (
        sum(r["authority"] for r in rows) / max(1, len(rows)),
        sum(r["timeliness"] for r in rows) / max(1, len(rows)),
        sum(r["authenticity"] for r in rows) / max(1, len(rows))))
    for r in rows[:8]:
        log("  %s[%s/%.2f] %s" % (r["timeStr"], r["sourceLabel"], r["weight"], r["title"][:40]))


if __name__ == "__main__":
    main()
