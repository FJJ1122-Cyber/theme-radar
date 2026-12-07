#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 市场雷达 · topic-hotspot-miner 二次开发模块
================================================
在 REA 逆向分析的基础上（见 MODIFICATIONS.md），为原纯前端应用补一层"数据 + 模型"后端：

1. 数据层：东方财富 7x24 快讯 + 同花顺快讯；东方财富指数日 K（上证指数）。
2. 热点层：中文 n-gram + 行业词典 → TF-IDF（词频-逆文档频率）→ 当日题材热度榜。
3. 方向层：技术指标特征 → 自实现随机森林（numpy，无 sklearn 依赖）→ 次日涨跌概率。
4. 校验层：时序 walk-forward（滚动重训练），输出样本外准确率 / 精确率 / 召回率 / AUC。

只依赖 numpy（本机 Python 3.12 + numpy 2.3 已具备，scikit-learn 不可用）。
输出：../data/ai-radar.json（供 ../ai/ai-radar.html 读取渲染）。

用法：
  python market_ai.py                 # 抓数据 → 训练 → 预测 → 写 JSON
  python market_ai.py --no-fetch      # 复用 data/raw/ 缓存，仅重算
  python market_ai.py --news-pages 8  # 抓更多快讯（每页 100 条）
"""
import argparse
import gzip
import json
import math
import os
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

import numpy as np

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "data", "ai-radar.json")
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}
RNG = random.Random(20261201)


# ---------------------------------------------------------------- 网络
def http_get(url, headers=None, retries=3, timeout=20):
    h = dict(UA)
    if headers:
        h.update(headers)
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            return raw
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.8 * (i + 1))
    raise RuntimeError(f"GET failed {url}: {last}")


def http_json(url, headers=None):
    raw = http_get(url, headers)
    for enc in ("utf-8", "gb18030"):
        try:
            return json.loads(raw.decode(enc))
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("decode failed " + url)


# ---------------------------------------------------------------- 行情
SINA_KLINE = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={n}"
)
INDEX_NAMES = {"1.000001": "上证指数", "0.399001": "深证成指", "0.399006": "创业板指"}


def _secid_to_sina(secid):
    mkt, code = secid.split(".")
    return ("sh" if mkt == "1" else "sz") + code


def fetch_kline_sina(secid="1.000001", limit=1200):
    """东财 K 线被限流时的兜底：新浪日线（amount 缺失记 0）。"""
    sym = _secid_to_sina(secid)
    raw = http_get(SINA_KLINE.format(sym=sym, n=limit), {"Referer": "https://finance.sina.com.cn/"})
    lst = json.loads(raw.decode("utf-8", "ignore"))
    out = []
    for it in lst:
        try:
            out.append({
                "date": (it.get("day") or "")[:10],
                "open": float(it["open"]),
                "close": float(it["close"]),
                "high": float(it["high"]),
                "low": float(it["low"]),
                "volume": float(it["volume"]),
                "amount": 0.0,
            })
        except Exception:  # noqa: BLE001
            continue
    return {"code": secid, "name": INDEX_NAMES.get(secid, secid), "rows": out}


def fetch_kline(secid="1.000001", limit=1200):
    url = (
        "https://push2his.eastmoney.com/api/qt/stock/kline/get?"
        f"secid={secid}&fields1=f1,f2,f3,f4,f5,f6&"
        "fields2=f51,f52,f53,f54,f55,f56,f57&klt=101&fqt=1&end=20500101&lmt="
        + str(limit)
    )
    try:
        d = http_json(url, {"Referer": "https://quote.eastmoney.com/"})
        data = d.get("data") or {}
        rows = data.get("klines") or []
        out = []
        for line in rows:
            p = line.split(",")
            if len(p) < 7:
                continue
            out.append({
                "date": p[0],
                "open": float(p[1]),
                "close": float(p[2]),
                "high": float(p[3]),
                "low": float(p[4]),
                "volume": float(p[5]),
                "amount": float(p[6]),
            })
        if out:
            return {"code": data.get("code"), "name": data.get("name"), "rows": out}
        raise RuntimeError("eastmoney empty klines")
    except Exception as e:  # noqa: BLE001
        log(f"  东财 K 线不可用（{e}），切换到新浪日线兜底")
        return fetch_kline_sina(secid, limit)


# ---------------------------------------------------------------- 快讯
EM_NEWS = (
    "https://np-listapi.eastmoney.com/comm/web/getFastNewsList?"
    "client=web&biz=web_news&fastColumn=102&sortEnd=&pageSize={size}&req_trace=1"
)
EM_COL = (
    "https://np-listapi.eastmoney.com/comm/web/getNewsByColumns?"
    "client=web&biz=web_news_col&column=350&order=1&needInteractData=0"
    "&page_index={p}&page_size=50&req_trace=1"
    "&fields=code,showTime,title,mediaName,summary,url,uniqueUrl"
)
THS_NEWS = "http://news.10jqka.com.cn/tapp/news/push/stock/?page={page}&tag=&track=website"


def fetch_column_news(max_pages=50, days_back=6):
    """东财「财经导读」栏目新闻（page_index 分页，可回溯数日），用于多日 TF-IDF 基线。"""
    items, today = [], datetime.now().date()
    oldest = None
    for p in range(1, max_pages + 1):
        try:
            d = http_json(EM_COL.format(p=p), {"Referer": "https://finance.eastmoney.com/"})
        except Exception as e:  # noqa: BLE001
            log(f"  东财导读抓取失败(page {p}): {e}")
            break
        lst = ((d.get("data") or {}).get("list")) or []
        if not lst:
            break
        for it in lst:
            t = it.get("showTime") or ""
            items.append({
                "title": (it.get("title") or "").strip(),
                "summary": (it.get("summary") or "").strip(),
                "time": t,
                "source": "eastmoney-col",
            })
            day = t[:10]
            if day and (oldest is None or day < oldest):
                oldest = day
        time.sleep(0.12)
        if oldest and len(items) > 200:
            try:
                if (today - datetime.strptime(oldest, "%Y-%m-%d").date()).days > days_back:
                    break
            except Exception:  # noqa: BLE001
                pass
    return items


def fetch_news(pages=6, days_back=6):
    """东财 7x24 快讯（最新 3 页）+ 东财财经导读（回溯 days_back 天）+ 同花顺快讯；按标题去重。"""
    items = []
    oldest = None
    today = datetime.now().date()
    for _ in range(min(max(2, pages), 4)):
        url = EM_NEWS.format(size=100)
        try:
            d = http_json(url, {"Referer": "https://kuaixun.eastmoney.com/"})
        except Exception as e:  # noqa: BLE001
            log(f"  东财快讯抓取失败: {e}")
            break
        data = d.get("data") or {}
        lst = data.get("fastNewsList") or []
        if not lst:
            break
        for it in lst:
            items.append({
                "title": (it.get("title") or "").strip(),
                "summary": (it.get("summary") or "").strip(),
                "time": it.get("showTime") or "",
                "source": "eastmoney",
            })
        break  # 快讯接口不翻页，单页 100 条足够覆盖当日最新
    # 多日基线：财经导读
    col = fetch_column_news(max_pages=45, days_back=days_back)
    items.extend(col)
    # 同花顺补充
    for page in range(1, min(9, max(2, pages))):
        try:
            d = http_json(THS_NEWS.format(page=page), {"Referer": "https://news.10jqka.com.cn/"})
            lst = ((d.get("data") or {}).get("list")) or []
        except Exception as e:  # noqa: BLE001
            log(f"  同花顺快讯抓取失败: {e}")
            break
        for it in lst:
            ts = it.get("rtime") or it.get("ctime")
            t = ""
            if ts:
                try:
                    t = datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M:%S")
                except Exception:  # noqa: BLE001
                    t = ""
            items.append({
                "title": (it.get("title") or "").strip(),
                "summary": (it.get("digest") or it.get("short") or "").strip(),
                "time": t,
                "source": "ths",
            })
        time.sleep(0.25)
    # 去重
    seen, uniq = set(), []
    for it in items:
        key = it["title"][:40] or it["summary"][:40]
        if not key or key in seen:
            continue
        seen.add(key)
        uniq.append(it)
    return uniq


# ---------------------------------------------------------------- 文本
STOP = set("""
的 了 在 是 和 与 及 或 对 为 将 已 也 都 而 并 但 被 从 到 后 前 中 上 下 内 外 个 家 只 号 月 日 年 时 分 秒
我们 他们 你们 记者 报道 消息 表示 显示 称 据 近日 目前 今日 昨日 今天 明天 本周 上周 今年 去年 明年 以来 相关 有关 方面 情况 工作 问题 发布 宣布 进行 表示 认为 指出 强调 介绍 提到 根据 数据 显示 同比 环比 增长 下降 上升 达到 超过 不足 左右 约 已 将 会 可能 有望 预计 计划 拟 推进 加快 深化 加强 完善 提升
""".split())
# 行业/题材词典：命中即视为"可解释题材词"，权重加成
LEXICON = """
光伏 硅料 硅片 电池片 组件 逆变器 储能 锂电 锂电池 电解液 隔膜 正极 负极 固态电池 钠离子 氢能 燃料电池 核电 核聚变 风电 海上风电 绿电 电力 电网 特高压 虚拟电厂
半导体 芯片 晶圆 封测 光刻 光刻机 存储 存储芯片 算力 智算 AI 人工智能 大模型 智能体 机器人 人形机器人 减速器 灵巧手 工业母机 机床 传感器 激光 光模块 CPO 液冷 数据中心 IDC 服务器 云计算 边缘计算 信创 国产软件 操作系统 网络安全 数据要素 数字经济
军工 商业航天 卫星 低空经济 无人机 航空 大飞机 船舶 航运 港口 轨交 高铁 基建 城市更新 水利 水泥 建材 钢铁 有色 铜 铝 黄金 稀土 小金属 化工 石油 天然气 煤炭 油服
地产 房地产 物业 银行 券商 保险 多元金融 金融科技 并购重组 国企改革 中特估 高股息 红利 破净 化债
白酒 啤酒 食品 饮料 乳业 调味品 预制菜 农业 种业 猪肉 养殖 饲料 化肥 农药 零售 免税 旅游 酒店 航空机场 餐饮 消费 家电 白电 小家电 家居 轻工 纺服 服装 纺织 造纸 包装 珠宝 教育 养老 生育 医美
医药 创新药 CXO 中药 医疗器械 疫苗 生物医药 生物制品 生物制造 合成生物 药店 医疗 流感 减肥药 脑机接口
汽车 新能源车 整车 零部件 智能驾驶 自动驾驶 车路云 充电桩 换电 固态 车企 出海 特斯拉 比亚迪 华为 小米 苹果 英伟达 特斯拉 宁德 茅台
传媒 游戏 影视 短剧 出版 广告 IP 谷子 潮玩 元宇宙 VR AR 脑机
跨境电商 出口 关税 制裁 美联储 降息 加息 降准 央行 汇率 人民币 黄金 避险 地缘 冲突 停火 疫情 流感 台风 地震
涨价 提价 中标 订单 审批 IPO 再融资 减持 增持 回购 分红 质押 立案 处罚 退市 警示 亏损 预增 预减 超预期 业绩 财报 三季报 年报 一季报
""".split()

POS_WORDS = """
利好 上涨 大涨 涨停 涨 突破 新高 创新高 增持 回购 中标 订单 超预期 预增 盈利 增长 提速 加速 提价 涨价 涨价函 供不应求 放量 回暖 复苏 改善 盈利上调 买入 推荐 获批 批准 落地 中标 签订 签约 合作 投产 扩产 景气 需求旺盛 抢筹 净买入 上调 政策支持 补贴 降准 降息
""".split()
NEG_WORDS = """
利空 下跌 大跌 跌停 跌 跌破 新低 减持 处罚 立案 调查 退市 警示 亏损 预减 下滑 不及预期 降价 缩量 低迷 收紧 制裁 关税 风险 违约 爆雷 逾期 下调 卖出 承压 萎缩 分化 承压 净卖出 高估 泡沫 解禁 减仓
""".split()
# 短语脚手架词：包含这些片段的 n-gram 基本都是噪音（"期货涨""涨幅扩大"之类）
BLACK_PARTIAL = [
    "涨幅", "跌幅", "扩大", "涨超", "跌超", "涨逾", "跌逾", "涨了", "跌了", "涨跌",
    "期货", "合约", "主力", "收盘", "开盘", "盘中", "早盘", "午盘", "尾盘", "盘前", "盘后",
    "收涨", "收跌", "报收", "上涨", "下跌", "涨停", "跌停", "亿元", "万股", "万元",
    "同比", "环比", "公司", "股票", "股价", "市场", "资金", "板块", "概念", "亿美元",
    "美元", "美股", "港股", "原油", "布伦特", "纽约", "伦敦", "美元指数",
    "分别", "其中", "预计", "表示", "认为", "相关", "进行", "实现", "目标", "完成",
    "伦特", "董事长", "总经理", "高管", "公告称", "记者", "报道",
    "不超过", "股东", "购股", "回购股", "股东大", "召开", "审议", "通过", "发布", "披露",
]


BLACK = set("""
公司 股价 市场 资金 概念 板块 今日 收盘 开盘 上涨 下跌 涨停 跌停 亿元 万元 万股 涨幅 跌幅 指数 股票 投资 交易 基金 报告 数据 消息 记者 时间 月份 同比 环比 千万 未来 目前 继续 关注 影响 认为 表示 分析 显示 规模 增长 下降 提升 公告 股份 集团 有限 业绩 财报 预期 目标 价格 产品 业务 领域 行业 发展 政策 措施 会议 美元 人民币 汇率 国债 美股 港股 股市 行情 走势 趋势 机构 分析师 评级 目标价 定增 配股 主力 净流 流入 流出 亿元 成交 成交量 换手率 市盈率 市净率 估值 华泰 中信 国泰 海通 申万 招商 广发 兴业 民生 光大 中金 公司 有限 控股 科技 股份 上市 新股 首发 申购 中签 缴款 解禁 亿元 千万 百万 万亿 百分点 个基点 单日 日内 盘中 早盘 午盘 尾盘 开盘 收盘 年 月 日 季度 半年 全年
""".split())



def tokenize(text):
    """中文无分词依赖：字符 n-gram(2~4) + 词典词命中，过滤停用词与数字串。"""
    toks = []
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[【】\[\]（）()“”\"'‘’、，。！？；：,.:!?;·…—\-_/|]", " ", text)
    for seg in text.split(" "):
        seg = seg.strip()
        if len(seg) < 2:
            continue
        if seg in LEXICON or seg in STOP:
            continue
        if re.fullmatch(r"[\d.%+\-]+", seg):
            continue
        for n in (2, 3, 4):
            for i in range(0, len(seg) - n + 1):
                toks.append(seg[i:i + n])
    return toks


def lexicon_hits(text):
    return [w for w in LEXICON if w in text]


def tfidf_hotspots(news, top_k=30):
    """按天聚合快讯 → TF-IDF 提取题材热点。"""
    by_day = {}
    for it in news:
        day = (it["time"] or "")[:10]
        if not day:
            continue
        by_day.setdefault(day, []).append(it)
    days = sorted(by_day)
    if not days:
        return [], {}

    # 文档 = 单条快讯（标题 + 摘要）
    docs, meta = [], []
    for day in days:
        for it in by_day[day]:
            txt = (it["title"] + " " + it["summary"]).strip()
            if len(txt) < 8:
                continue
            toks = tokenize(txt)
            # 词典命中额外加权：复现 3 次，保证重要性
            for w in lexicon_hits(txt):
                toks.extend([w] * 3)
            docs.append(toks)
            meta.append(day)
    if not docs:
        return [], {}

    df = {}
    for toks in docs:
        for t in set(toks):
            df[t] = df.get(t, 0) + 1
    n_docs = len(docs)
    idf = {t: math.log((1 + n_docs) / (1 + c)) + 1 for t, c in df.items()}

    # 每日词权重（同一词在多条快讯中累加）
    day_w, day_cnt = {}, {}
    for toks, day in zip(docs, meta):
        tf = {}
        for t in toks:
            tf[t] = tf.get(t, 0) + 1
        length = max(1, len(toks))
        if day not in day_w:
            day_w[day] = {}
            day_cnt[day] = {}
        for t, c in tf.items():
            w = (c / length) * idf.get(t, 1.0)
            day_w[day][t] = day_w[day].get(t, 0.0) + w
            day_cnt[day][t] = day_cnt[day].get(t, 0) + c

    today = days[-1]
    prev = [d for d in days if d < today][-5:]
    cur = day_w.get(today, {})
    base = {}
    for d in prev:
        for t, w in day_w.get(d, {}).items():
            base[t] = base.get(t, 0.0) + w
    for t in base:
        base[t] /= max(1, len(prev))

    scored = []
    for t, w in cur.items():
        if len(t) < 2 or t in STOP or t in BLACK or re.search(r"\d", t):
            continue
        is_lex = t in LEXICON
        if not is_lex:
            # 非词典词：只要纯中文且 ≥3 字，且不含短语脚手架片段
            if not re.fullmatch(r"[\u4e00-\u9fff]{3,}", t):
                continue
            if any(p in t for p in BLACK_PARTIAL):
                continue
        b = base.get(t, 0.0)
        trend = (w / b) if b > 1e-12 else 9.99
        trend = min(trend, 99.0)
        # 题材词加成；泛词降权
        bonus = 1.35 if is_lex else 0.8
        score = w * bonus * (1.0 + min(2.0, trend / 3.0))
        scored.append({
            "term": t,
            "tfidf": round(w, 6),
            "count": day_cnt.get(today, {}).get(t, 0),
            "trend": round(trend, 3),
            "score": round(score, 6),
            "isLexicon": is_lex,
        })
    scored.sort(key=lambda x: (-x["score"], -x["count"]))
    # 去重：短词被长词包含时剔除（保留更长、更具解释性的词）
    picked, used_terms = [], []
    for s in scored:
        # 短词若被已选长词包含 → 丢弃；长词若只是已选词的扩展且非词典词 → 也丢弃
        if any(s["term"] != u and s["term"] in u for u in used_terms):
            continue
        if not s["isLexicon"] and any(u in s["term"] for u in used_terms):
            continue
        picked.append(s)
        used_terms.append(s["term"])
        if len(picked) >= top_k:
            break
    return picked, days


# ---------------------------------------------------------------- 特征
FEATURES = ["ret1", "ret3", "ret5", "ret10", "ma5_gap", "ma20_gap", "ma60_gap",
            "vol20", "range", "vol_ratio", "amt_ratio", "rsi14", "macd_hist",
            "bb_pos", "up_days5", "gap_open"]


def build_dataset(rows):
    c = np.array([r["close"] for r in rows], dtype=float)
    o = np.array([r["open"] for r in rows], dtype=float)
    h = np.array([r["high"] for r in rows], dtype=float)
    lo = np.array([r["low"] for r in rows], dtype=float)
    v = np.array([r["volume"] for r in rows], dtype=float)
    amt = np.array([r["amount"] for r in rows], dtype=float)
    n = len(c)

    def ret(k):
        out = np.full(n, np.nan)
        out[k:] = c[k:] / c[:-k] - 1.0
        return out

    def sma(x, k):
        out = np.full(n, np.nan)
        cs = np.cumsum(np.insert(x, 0, 0))
        out[k - 1:] = (cs[k:] - cs[:-k]) / k
        return out

    ret1 = ret(1)
    ma5, ma20, ma60 = sma(c, 5), sma(c, 20), sma(c, 60)
    vol20 = np.full(n, np.nan)
    for i in range(20, n):
        vol20[i] = float(np.std(ret1[i - 19:i + 1]))
    vol_ma20 = sma(v, 20)
    amt_ma20 = sma(amt, 20)

    # RSI14
    rsi = np.full(n, np.nan)
    gain, loss = np.zeros(n), np.zeros(n)
    for i in range(1, n):
        d = c[i] - c[i - 1]
        gain[i] = max(d, 0)
        loss[i] = max(-d, 0)
    ag, al = sma(gain, 14), sma(loss, 14)
    rsi = 100 - 100 / (1 + ag / np.maximum(al, 1e-9))

    ema12 = np.full(n, np.nan)
    ema26 = np.full(n, np.nan)
    ema12[0], ema26[0] = c[0], c[0]
    for i in range(1, n):
        ema12[i] = ema12[i - 1] + 2 / 13 * (c[i] - ema12[i - 1])
        ema26[i] = ema26[i - 1] + 2 / 27 * (c[i] - ema26[i - 1])
    dif = ema12 - ema26
    dea = np.full(n, np.nan)
    dea[0] = dif[0]
    for i in range(1, n):
        dea[i] = dea[i - 1] + 2 / 10 * (dif[i] - dea[i - 1])
    macd_hist = (dif - dea) / np.maximum(c, 1e-9)

    std20 = np.full(n, np.nan)
    for i in range(20, n):
        std20[i] = float(np.std(c[i - 19:i + 1]))
    bb_pos = (c - ma20) / np.maximum(2 * std20, 1e-9)

    up5 = np.full(n, np.nan)
    for i in range(5, n):
        up5[i] = float(np.sum(ret1[i - 4:i + 1] > 0))

    X = np.column_stack([
        ret1, ret(3), ret(5), ret(10),
        c / ma5 - 1, c / ma20 - 1, c / ma60 - 1,
        vol20, (h - lo) / np.maximum(c, 1e-9),
        v / np.maximum(vol_ma20, 1e-9), amt / np.maximum(amt_ma20, 1e-9),
        rsi, macd_hist, bb_pos, up5, o / np.maximum(np.roll(c, 1), 1e-9) - 1,
    ])
    y = np.full(n, np.nan)
    y[:-1] = (c[1:] > c[:-1]).astype(float)

    valid_feat = np.isfinite(X).all(axis=1)
    train = valid_feat & np.isfinite(y)
    idx = np.where(train)[0]
    feat_pos = np.where(valid_feat)[0]
    last_pos = int(feat_pos[-1]) if len(feat_pos) else None
    x_last = X[last_pos] if last_pos is not None else None
    return X[idx], y[idx], c, idx, x_last, last_pos


# ---------------------------------------------------------------- 随机森林
class DecisionTree:
    def __init__(self, max_depth=8, min_leaf=6, mtry=None, rng=None):
        self.max_depth = max_depth
        self.min_leaf = min_leaf
        self.mtry = mtry
        self.rng = rng or random
        self.root = None
        self.importance = None

    def fit(self, X, y):
        p = X.shape[1]
        self.mtry = self.mtry or max(1, int(math.sqrt(p)))
        self.importance = np.zeros(p)
        self.root = self._grow(X, y, 0, list(range(p)))
        if self.importance.sum() > 0:
            self.importance = self.importance / self.importance.sum()
        return self

    def _gini(self, y):
        if len(y) == 0:
            return 0.0
        p = float(np.mean(y))
        return 2.0 * p * (1.0 - p)

    def _grow(self, X, y, depth, feats):
        n = len(y)
        node = {"leaf": False, "prob": float(np.mean(y)) if n else 0.5}
        if depth >= self.max_depth or n < 2 * self.min_leaf or len(np.unique(y)) < 2:
            node["leaf"] = True
            return node
        cand = feats if len(feats) <= self.mtry else self.rng.sample(feats, self.mtry)
        best_g, best_f, best_thr = None, None, None
        base = 2.0 * float(np.mean(y)) * (1.0 - float(np.mean(y)))
        y2 = y * y
        cand_idx = np.arange(self.min_leaf, n - self.min_leaf)
        if len(cand_idx) == 0:
            node["leaf"] = True
            return node
        nl = cand_idx.astype(float)
        nr = (n - cand_idx).astype(float)
        for f in cand:
            xv = X[:, f]
            order = np.argsort(xv, kind="quicksort")
            xs = xv[order]
            cum = np.cumsum(y[order])
            cum2 = np.cumsum(y2[order])
            tot, tot2 = cum[-1], cum2[-1]
            sl = cum[cand_idx - 1]
            sl2 = cum2[cand_idx - 1]
            sr = tot - sl
            sr2 = tot2 - sl2
            pl = sl / nl
            pr = sr / nr
            gl = 2.0 * pl * (1.0 - pl)
            gr = 2.0 * pr * (1.0 - pr)
            g = (nl * gl + nr * gr) / n
            valid = xs[cand_idx] != xs[cand_idx - 1]
            if not valid.any():
                continue
            gi = np.where(valid, g, np.inf)
            k = int(np.argmin(gi))
            if best_g is None or gi[k] < best_g - 1e-12:
                i = int(cand_idx[k])
                best_g = float(gi[k])
                best_f = f
                best_thr = float((xs[i - 1] + xs[i]) / 2.0)
        if best_f is None:
            node["leaf"] = True
            return node
        self.importance[best_f] += (base - best_g) * n
        mask = X[:, best_f] <= best_thr
        node.update({"leaf": False, "feat": best_f, "thr": best_thr,
                     "left": self._grow(X[mask], y[mask], depth + 1, feats),
                     "right": self._grow(X[~mask], y[~mask], depth + 1, feats)})
        return node

    def _predict_one(self, x):
        node = self.root
        while not node["leaf"]:
            node = node["left"] if x[node["feat"]] <= node["thr"] else node["right"]
        return node["prob"]


class RandomForest:
    def __init__(self, n_trees=200, max_depth=8, min_leaf=6, mtry=None, seed=42):
        self.n_trees = n_trees
        self.max_depth = max_depth
        self.min_leaf = min_leaf
        self.mtry = mtry
        self.seed = seed
        self.trees = []
        self.importance = None

    def fit(self, X, y):
        rng = random.Random(self.seed)
        n, p = X.shape
        self.mtry = self.mtry or max(1, int(math.sqrt(p)))
        imp = np.zeros(p)
        self.trees = []
        for _ in range(self.n_trees):
            boot = [rng.randrange(n) for _ in range(n)]
            t = DecisionTree(self.max_depth, self.min_leaf, self.mtry, rng)
            t.fit(X[boot], y[boot])
            self.trees.append(t)
            if t.importance is not None:
                imp += t.importance
        self.importance = imp / max(1, len(self.trees))
        return self

    def predict_proba(self, X):
        probs = np.zeros(X.shape[0])
        for t in self.trees:
            probs += np.array([t._predict_one(x) for x in X])
        return probs / max(1, len(self.trees))


# ---------------------------------------------------------------- 评测
def walk_forward(X, y, start=280, step=10, n_trees=80, max_depth=7):
    probs, trues = [], []
    i = start
    while i < len(X):
        m = RandomForest(n_trees=n_trees, max_depth=max_depth, seed=1000 + i)
        m.fit(X[:i], y[:i])
        probs.append(float(m.predict_proba(X[i:i + 1])[0]))
        trues.append(int(y[i]))
        i += step
    return np.array(probs), np.array(trues)


def metrics(probs, trues):
    pred = (probs >= 0.5).astype(int)
    acc = float(np.mean(pred == trues))
    tp = int(np.sum((pred == 1) & (trues == 1)))
    fp = int(np.sum((pred == 1) & (trues == 0)))
    fn = int(np.sum((pred == 0) & (trues == 1)))
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    # AUC（Mann-Whitney）
    pos = probs[trues == 1]
    neg = probs[trues == 0]
    if len(pos) and len(neg):
        auc = float(np.mean([(p > q) + 0.5 * (p == q) for p in pos for q in neg]))
    else:
        auc = 0.5
    return {"acc": round(acc, 4), "precision": round(prec, 4),
            "recall": round(rec, 4), "auc": round(auc, 4), "n": int(len(trues))}


# ---------------------------------------------------------------- 主流程
def next_trading_day(date_str):
    """近似下一交易日：跳过周末（未包含法定节假日，节假日会偏 1~N 天）。"""
    d = datetime.strptime(date_str, "%Y-%m-%d") + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def log(msg):
    print(msg, flush=True)


def load_json(path):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return None


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def sentiment(news):
    pos = neg = 0
    for it in news:
        txt = it["title"] + it["summary"]
        pos += sum(1 for w in POS_WORDS if w in txt)
        neg += sum(1 for w in NEG_WORDS if w in txt)
    total = max(1, len(news))
    score = (pos - neg) / total
    return {"positive": pos, "negative": neg,
            "score": round(score, 4),
            "label": "偏多" if score > 0.3 else ("偏空" if score < -0.3 else "中性")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--news-pages", type=int, default=6)
    ap.add_argument("--trees", type=int, default=300)
    ap.add_argument("--wf-step", type=int, default=20, help="walk-forward 重训练步长（交易日）")
    ap.add_argument("--wf-trees", type=int, default=40, help="walk-forward 每次重训练的树数")
    ap.add_argument("--wf-depth", type=int, default=7, help="walk-forward 树深")
    args = ap.parse_args()

    t0 = time.time()
    log("[1/5] 抓取行情与快讯 …")
    kpath = os.path.join(RAW, "kline_000001.json")
    npath = os.path.join(RAW, "news.json")
    if args.no_fetch and os.path.exists(kpath):
        kl = load_json(kpath)
        news = load_json(npath) or []
        log(f"  复用缓存: K线 {len(kl['rows'])} 根, 快讯 {len(news)} 条")
    else:
        kl = fetch_kline("1.000001", 1200)
        news = fetch_news(args.news_pages)
        save_json(kpath, kl)
        save_json(npath, news)
        spans = sorted({(n.get("time") or "")[:10] for n in news if (n.get("time") or "")[:10]})
        span = (spans[0] + " ~ " + spans[-1]) if spans else "?"
        log(f"  上证指数 {len(kl['rows'])} 根日K（{kl['rows'][0]['date']} ~ {kl['rows'][-1]['date']}），"
            f"快讯 {len(news)} 条，覆盖 {len(spans)} 天（{span}）")

    rows = kl["rows"]
    log("[2/5] 构造特征与标签 …")
    X, y, close, idx, x_last, last_pos = build_dataset(rows)
    log(f"  样本 {len(y)} 天，正样本占比 {float(np.mean(y)):.3f}；最新特征日 {rows[last_pos]['date']}")

    log("[3/5] TF-IDF 题材热点 …")
    hotspots, days = tfidf_hotspots(news, top_k=28)
    senti = sentiment(news)
    log(f"  快讯覆盖 {len(days)} 天，今日热点前五: " + "、".join([h["term"] for h in hotspots[:5]]))
    log(f"  情绪: {senti['label']} (score={senti['score']})")

    log("[4/5] 随机森林 walk-forward 验证 …")
    t1 = time.time()
    wf_probs, wf_true = walk_forward(
        X, y,
        start=min(300, max(120, len(y) - 200)),
        step=args.wf_step,
        n_trees=args.wf_trees,
        max_depth=args.wf_depth,
    )
    m_all = metrics(wf_probs, wf_true)
    m_recent = metrics(wf_probs[-min(len(wf_probs), 120):], wf_true[-min(len(wf_true), 120):])
    log(f"  walk-forward: acc={m_all['acc']:.3f} auc={m_all['auc']:.3f} n={m_all['n']} "
        f"（{time.time() - t1:.1f}s）；近120个点 acc={m_recent['acc']:.3f}")

    log("[5/5] 训练最终模型并预测 …")
    rf = RandomForest(n_trees=args.trees, max_depth=8, min_leaf=6, seed=42)
    rf.fit(X, y)
    last_prob = float(rf.predict_proba(x_last[None, :])[0])
    last_row = rows[last_pos]
    target_date = next_trading_day(last_row["date"])
    close_now = float(close[last_pos])
    prev_close = float(close[last_pos - 1])
    change_pct = (close_now / prev_close - 1) * 100

    imp = [{"name": FEATURES[i], "value": round(float(v), 3)}
           for i, v in sorted(enumerate(rf.importance), key=lambda kv: -kv[1])]

    out = {
        "generatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "index": {
            "code": kl.get("code") or "000001",
            "name": kl.get("name") or "上证指数",
            "asOf": last_row["date"],
            "close": round(close_now, 2),
            "changePct": round(float(change_pct), 2),
            "days": len(rows),
        },
        "model": {
            "name": "RandomForest（自实现，numpy，200~300 棵树）",
            "features": FEATURES,
            "walkForward": {"all": m_all, "recent120": m_recent},
            "featureImportance": imp,
            "trainSamples": int(len(y)),
        },
        "prediction": {
            "targetDate": target_date,
            "upProbability": round(last_prob, 4),
            "downProbability": round(1 - last_prob, 4),
            "label": "看多" if last_prob >= 0.55 else ("看空" if last_prob <= 0.45 else "中性"),
            "confidence": round(abs(last_prob - 0.5) * 2, 3),
        },
        "news": {
            "count": len(news),
            "days": len(days),
            "firstDay": days[0] if days else None,
            "lastDay": days[-1] if days else None,
            "sentiment": senti,
        },
        "hotspots": hotspots,
        "disclaimer": "模型仅用于研究学习，不构成投资建议。随机森林输出为概率，非确定性预测。",
    }
    save_json(OUT, out)
    log(f"  已写入 {OUT}（耗时 {time.time() - t0:.1f}s）")
    log(f"  预测 {out['prediction']['targetDate']} 上涨概率 {last_prob:.3f} → {out['prediction']['label']}")


if __name__ == "__main__":
    sys.exit(main())
