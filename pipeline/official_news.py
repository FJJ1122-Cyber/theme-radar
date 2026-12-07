# -*- coding: utf-8 -*-
"""官方信息源（第一手）：国务院、发改委、工信部、证监会、央行、财政部、统计局。
抓列表页 → 抽 <a> 标题 + 就近日期 → 返回统一新闻条目（authority=1.0，标记 official=True）
站点结构各异、且可能改版：解析失败时静默跳过，不阻断主流程。
"""
import os
import re
import time
import urllib.request
import json
import gzip
import io

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
RAW = os.path.join(DATA, "raw")
CACHE = os.path.join(RAW, "official-news.json")

SOURCES = [
    {"id": "gov", "name": "中国政府网", "url": "https://www.gov.cn/zhengce/zuixin/",
     "base": "https://www.gov.cn", "authority": 1.0},
    {"id": "ndrc", "name": "国家发改委", "url": "https://www.ndrc.gov.cn/xwdt/xwfb/",
     "base": "https://www.ndrc.gov.cn", "authority": 0.98},
    {"id": "csrc", "name": "中国证监会", "url": "http://www.csrc.gov.cn/csrc/c100028/common_list.shtml",
     "base": "http://www.csrc.gov.cn", "authority": 0.98},
    {"id": "pbc", "name": "中国人民银行", "url": "http://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html",
     "base": "http://www.pbc.gov.cn", "authority": 0.97},
    {"id": "mof", "name": "财政部", "url": "https://www.mof.gov.cn/zhengwuxinxi/caizhengxinwen/",
     "base": "https://www.mof.gov.cn", "authority": 0.97},
    {"id": "stats", "name": "国家统计局", "url": "https://www.stats.gov.cn/sj/zxfb/",
     "base": "https://www.stats.gov.cn", "authority": 0.96},
    {"id": "miit", "name": "工业和信息化部", "url": "https://www.miit.gov.cn/jgsj/index.html",
     "base": "https://www.miit.gov.cn", "authority": 0.96},
]

A_TAG = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.S)
DATE = re.compile(r'(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})')
TAG_CLEAN = re.compile(r'<[^>]+>')
SPACE = re.compile(r'\s+')


def clean(s):
    return SPACE.sub(" ", TAG_CLEAN.sub("", s or "")).strip()


def fetch(url, timeout=15):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Encoding": "gzip", "Accept": "text/html,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.GzipFile(fileobj=io.BytesIO(raw)).read()
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", "ignore")


def parse_dates_near(html, start, radius=500):
    seg = html[max(0, start - radius): start + radius]
    m = DATE.search(seg)
    if not m:
        return ""
    y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
    return "%s-%02d-%02d" % (y, mo, d)


def parse(src, html):
    items, seen = [], set()
    for m in A_TAG.finditer(html):
        href, inner = m.group(1), m.group(2)
        title = clean(inner)
        if not (8 <= len(title) <= 70):
            continue
        if any(x in title for x in ("首页", "更多", "下一页", "上一页", "网站地图", "English", "登录")):
            continue
        if not re.search(r'[\u4e00-\u9fa5]{6,}', title):
            continue
        if href.startswith("javascript") or href.startswith("#"):
            continue
        url = href if href.startswith("http") else src["base"] + ("" if href.startswith("/") else "/") + href
        key = (src["id"], title)
        if key in seen:
            continue
        seen.add(key)
        date = parse_dates_near(html, m.start())
        items.append({
            "title": title, "url": url, "source": src["name"], "sourceId": src["id"],
            "date": date, "authority": src["authority"], "official": True,
            "fetchedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        })
        if len(items) >= 25:
            break
    return items


def fetch_all(use_cache=True, max_age_min=30):
    if use_cache and os.path.exists(CACHE):
        try:
            c = json.load(io.open(CACHE, "r", encoding="utf-8"))
            if time.time() - c.get("ts", 0) < max_age_min * 60:
                return c.get("items") or []
        except Exception:
            pass
    items, errors = [], []
    for src in SOURCES:
        try:
            html = fetch(src["url"])
            got = parse(src, html)
            if not got:
                errors.append("%s:0" % src["id"])
            items.extend(got)
        except Exception as e:
            errors.append("%s:%s" % (src["id"], str(e)[:40]))
        time.sleep(0.2)
    items.sort(key=lambda x: (x.get("date") or "", x.get("authority") or 0), reverse=True)
    os.makedirs(RAW, exist_ok=True)
    io.open(CACHE, "w", encoding="utf-8").write(json.dumps({"ts": time.time(), "items": items, "errors": errors},
                                                           ensure_ascii=False))
    return items


if __name__ == "__main__":
    rows = fetch_all(use_cache=False)
    print("official items:", len(rows))
    for r in rows[:12]:
        print(r["date"], "|", r["source"], "|", r["title"][:46])
