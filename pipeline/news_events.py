# -*- coding: utf-8 -*-
"""新闻质量闸门 + 变化事件识别 → 受益题材 / 受益个股。

思路：
1) 只保留「政策变化 / 产业变化 / 社会变化」类新闻，剔除复盘、涨跌点评、传闻、股吧类噪声；
2) 给每条新闻打「变化强度」分（类型词 + 变化动词 + 首次性 + 数字规模 + 权威/影响/时效 + 三性）；
3) 用题材库做词典优先匹配（防切错），按事件强度聚合到题材；
4) 题材 → 成分股 → 受益分（题材变化强度 × 量价 × 产业链层级），输出受益公司。

输出：data/event-radar.json
用法：python pipeline/news_events.py [--min-change 0.5] [--top 30]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time

import numpy as np

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
sys.path.insert(0, BASE)

import news_sources as ns          # noqa: E402
import theme_fasttext as tf        # noqa: E402

DB_PATH = os.path.join(ROOT, "data", "theme-db.json")
OUT = os.path.join(ROOT, "data", "event-radar.json")

log = tf.log

POLICY_STRONG = ["政策", "规划", "意见", "通知", "办法", "条例", "规定", "试点", "补贴", "退税",
                 "减税", "降税", "降准", "降息", "专项债", "特别国债", "发改委", "工信部", "财政部",
                 "央行", "证监会", "国务院", "部委", "主席令", "关税", "出口管制", "配额", "许可证",
                 "立法", "修订", "审批", "备案", "核准", "牌照", "白名单", "碳达峰", "碳中和", "改革",
                 "试点城市", "示范区", "试点方案", "监管", "整治",
                 # 国际贸易与制裁（政策变化：如美国制裁催生国产替代）
                 "制裁", "实体清单", "长臂管辖", "反倾销", "反补贴", "贸易摩擦", "贸易战", "贸易额",
                 "进出口", "外贸", "关税豁免", "加征关税", "断供", "禁售", "技术封锁", "国产替代",
                 "国产化替代", "自主可控", "自贸协定", "贸易协定", "232调查", "301调查"]
POLICY_WEAK = ["标准", "目录", "放开", "鼓励", "支持", "限制", "禁止", "推广", "实施", "落地"]
POLICY = POLICY_STRONG + POLICY_WEAK

INDUSTRY = ["量产", "投产", "扩产", "产能", "涨价", "提价", "降价", "订单", "中标", "签约", "并购",
            "收购", "重组", "增资", "定增", "IPO", "上市", "研发", "技术突破", "突破", "专利", "新品",
            "发布", "合作", "战略合作", "供货", "独家", "国产化", "出口", "进口", "库存", "供需",
            "龙头", "满载", "满产", "停工", "检修", "替代", "迭代", "开工", "建成", "通车", "交付",
            "装机", "并网", "临床试验", "获批上市", "供应链", "产业链"]

SOCIAL_STRONG = ["人口", "出生率", "老龄化", "票房", "旅游", "出行", "养老", "生育", "银发", "宠物",
                 "潮玩", "就业", "教育", "医疗", "健康", "消费趋势", "文化消费", "情绪价值", "单身",
                 "结婚", "育儿", "疫苗", "食品安全", "文旅", "演出", "演唱会", "赛事", "体育", "夜经济",
                 "养生", "健身", "预制菜", "外卖", "直播电商", "宠物经济", "银发经济", "研学", "生育率",
                 # v7.5 扩充：消费/民生/社会事件
                 "以旧换新", "消费券", "生育补贴", "育儿补贴", "托育", "医保", "集采", "药价", "房租",
                 "住房", "就业率", "失业", "薪资", "工资", "高温", "寒潮", "暴雨", "台风", "地震", "流感",
                 "疫情", "暑期档", "春节档", "电影", "游戏版号", "版号", "微短剧", "短剧", "谷子", "二次元",
                 "情绪消费", "冰雪", "免签", "入境游", "自驾", "演唱会经济", "赛事经济", "银发旅游", "康养",
                 "托老", "托幼", "彩礼", "离婚率", "结婚登记", "人口流动", "学生", "校园", "霸凌", "热搜"]
SOCIAL = ["消费", "人口", "出生率", "老龄化", "旅游", "出行", "餐饮", "票房", "文化", "教育", "医疗",
          "健康", "养老", "就业", "收入", "城镇化", "乡村振兴", "环保", "气候", "能源转型", "舆情",
          "热搜", "直播", "电商", "潮玩", "宠物", "银发", "单身", "家庭", "住房", "生育", "社交",
          "文化消费", "情绪价值", "性价比"]

CHANGE_VERBS = ["首次", "首个", "全球首", "国内首", "首条", "首台", "首家", "首款", "突破", "里程碑",
                "落地", "实施", "出台", "发布", "生效", "签署", "获批", "批准", "通过", "启动",
                "开工", "投产", "下线", "量产", "扩产", "并购", "收购", "重组", "终止", "暂停",
                "取消", "下调", "上调", "加征", "豁免", "试点", "推广", "全面", "禁止", "限制",
                "放开", "开建", "建成", "通车", "发射", "临床", "获批上市", "扩建", "新建"]

NOVELTY = ["首次", "首个", "全球首", "国内首", "首条", "首台", "首家", "首款", "里程碑", "突破",
           "填补空白", "自主可控", "国产替代", "史上", "首例", "第一批", "试点"]

ROLE_WORDS = ["董事长", "副董事长", "总经理", "总裁", "副总裁", "董秘", "董事会秘书", "财务总监",
              "首席", "高管", "实控人", "实际控制人", "法定代表人", "控股股东", "控制权"]
PEOPLE_CHANGE = ["辞职", "辞任", "辞去", "离任", "离职", "聘任", "任命", "换届", "换帅", "接任",
                 "提名", "变更", "免职", "解聘", "退休", "上任", "兼任"]

COMPANY_ORGS = ["deepseek", "深度求索", "openai", "英伟达", "华为", "昇腾", "字节跳动", "阿里巴巴", "腾讯", "百度", "小米", "宁德时代", "比亚迪", "中芯国际", "寒武纪"]

COMPANY_ACTION = ["适配", "接入", "上线", "部署", "开源", "升级", "融合", "联调", "量产", "发布", "推出", "融资", "签约", "合作", "回购", "增持", "减持", "股权激励", "员工持股", "分红", "送转", "业绩预增", "业绩预亏",
                  "预增", "预亏", "扭亏", "中标", "大单", "重大合同", "订单", "收购", "并购", "重组",
                  "资产注入", "分拆", "定增", "可转债", "配股", "质押", "解禁", "立案", "处罚", "问询",
                  "警示函", "退市", "破产", "重整", "停产", "复产", "扩产", "投产", "涨价", "提价", "降价",
                  "裁员", "上市辅导", "过会", "注册生效", "专利", "授权", "获批", "临床"]

TRADE_STRONG = ["制裁", "实体清单", "长臂管辖", "出口管制", "反倾销", "反补贴", "贸易摩擦", "贸易战",
                "贸易额", "进出口总额", "进出口额", "关税", "国产替代", "国产化替代", "断供", "禁售",
                "技术封锁", "自主可控", "232调查", "301调查", "自贸协定", "贸易协定", "加征关税"]

TRADE_TAG = ["制裁", "实体清单", "长臂管辖", "出口管制", "反倾销", "反补贴", "贸易摩擦", "贸易战",
             "关税", "国产替代", "国产化替代", "断供", "禁售", "技术封锁", "232", "301"]

NOISE = ["复盘", "收评", "早盘", "午盘", "盘前", "盘后", "涨停", "跌停", "异动", "龙虎榜", "大宗交易",
         "北向资金", "解禁", "股吧", "传闻", "涨停板", "打板", "竞价", "市值", "股价创", "换手率",
         "收盘", "开盘", "全天", "午后", "盘面", "指数收", "两市成交", "资金流向", "主力净",
         "头版", "主要内容还包括", "速览", "一览", "汇总", "盘点", "早知道", "必读", "要闻", "日报》"]

TYPE_LABEL = {"policy": "政策变化", "industry": "产业变化", "social": "社会变化", "company": "公司变化", "none": "其他"}

AMOUNT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(万亿|亿|万)")
PCT_RE = re.compile(r"\d+(?:\.\d+)?\s*%")


def hits(text, words):
    return sum(1 for w in words if w in text)


def classify(text, item):
    """返回 (type, change_score, tags)。"""
    p_strong = hits(text, POLICY_STRONG)
    p_weak = hits(text, POLICY_WEAK)
    i = hits(text, INDUSTRY)
    s_strong = hits(text, SOCIAL_STRONG)
    v = hits(text, CHANGE_VERBS)
    n = hits(text, NOVELTY)

    role = hits(text, ROLE_WORDS)
    pchg = hits(text, PEOPLE_CHANGE)
    cp = pchg if (pchg and role) else 0
    if not cp and pchg >= 2:
        cp = pchg
    ca = hits(text, COMPANY_ACTION)
    corp = 1 if any(w in text for w in ("公司", "股份", "集团", "控股", "证券", "公告", "科技", "银行")) else 0
    org = 1 if any(w in text.lower() for w in COMPANY_ORGS) else 0
    company_hit = cp > 0 or (ca >= 2 and (corp or org)) or (ca >= 1 and (corp or org) and any(w in text for w in ("公告", "披露", "拟")))
    trade = hits(text, TRADE_STRONG)

    policy_score = p_strong * 1.0 + p_weak * 0.4
    social_score = s_strong * 0.9
    industry_score = i * 0.85
    company_score = cp * 0.9

    etype = "none"
    # 强信号优先：强政策 > 强社会 > 公司人事 > 产业 > 弱政策
    if p_strong:
        etype = "policy"
    elif s_strong:
        etype = "social"
    elif company_hit:
        etype = "company"
    elif i:
        etype = "industry"
    elif p_weak:
        etype = "policy"

    # 变化强度：压缩到更分散的区间（0.3~0.95 常见）
    score = 0.08
    score += {"policy": 0.22, "industry": 0.20, "social": 0.20, "company": 0.20}.get(etype, 0.0)
    score += min(0.18, 0.06 * min(3, v))
    # v7.5：社会强信号与公司动作本身即是变化，适当加分，避免被 0.5 阈值滤掉
    if etype == "social":
        score += min(0.30, 0.15 * s_strong)
    score += min(0.22, 0.11 * ca)
    if n:
        score += 0.06
    if cp:
        score += 0.16
    if hits((item or {}).get("title") or "", TRADE_TAG):
        score += 0.10
    if AMOUNT_RE.search(text):
        score += 0.05
    elif PCT_RE.search(text):
        score += 0.03
    score += max(0.0, float(item.get("authority", 0.6)) - 0.7) * 0.20
    score += max(0.0, float(item.get("impact", 0.2)) - 0.30) * 0.10
    score += 0.05 * float(item.get("timeliness", 0.2))

    text_len = len(text)
    if text_len < 18:
        score *= 0.6
    if text_len > 800:
        score *= 0.9
    if hits(text, NOISE):
        score *= 0.30
    score = max(0.0, min(1.0, round(score, 4)))

    tags = []
    if p_strong:
        tags.append("政策")
    if i:
        tags.append("产业")
    if s_strong:
        tags.append("社会")
    if cp:
        tags.append("人事")
    if hits((item or {}).get("title") or "", TRADE_TAG):
        tags.append("贸易/制裁")
    if n:
        tags.append("首次/突破")
    return etype, score, tags


def tier_weight(tier):
    return {"上游": 1.00, "中游": 0.95, "下游": 0.82}.get(tier, 0.9)


def pct_rank(values):
    n = len(values)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: values[i])
    out = [0.0] * n
    for pos, i in enumerate(order):
        out[i] = pos / (n - 1) if n > 1 else 0.5
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--min-change", type=float, default=0.5)
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--max-events", type=int, default=60)
    a = ap.parse_args()

    t0 = time.time()
    if not os.path.exists(DB_PATH):
        raise SystemExit("缺少 data/theme-db.json，请先运行 python theme_db.py")
    db = json.load(open(DB_PATH, "r", encoding="utf-8"))
    themes = db["themes"]
    by_name = {t["name"]: t for t in themes}

    log("[1/4] 抓取新闻…")
    news = tf.merge_history(ns.fetch_all(use_cache=not a.no_fetch))
    log("  新闻 %d 条" % len(news))

    log("[2/4] 质量闸门 + 变化事件识别…")
    buckets = tf.build_matcher(themes)
    rows = []
    for it in news:
        text = ((it.get("title") or "") + " " + (it.get("summary") or "")).strip()
        if not text:
            continue
        etype, score, tags = classify(text, it)
        toks = tf.tokenize(text, buckets)
        themes_hit = list(dict.fromkeys(tf._theme_mentions(toks)))
        if not themes_hit:
            is_people = (hits(text, ROLE_WORDS) >= 1 and hits(text, PEOPLE_CHANGE) >= 1) or hits(text, PEOPLE_CHANGE) >= 2
            is_trade = hits(text, TRADE_STRONG) >= 1
            if not ((etype == "company" and is_people) or (etype == "policy" and is_trade)):
                continue
        rows.append({
            "title": it.get("title") or "", "summary": (it.get("summary") or "")[:220],
            "time": it.get("time") or "", "source": it.get("sourceLabel") or it.get("source"),
            "url": it.get("url") or "", "type": etype, "change": score, "tags": tags,
            "authority": round(float(it.get("authority", 0)), 3),
            "authenticity": round(float(it.get("authenticity", 0)), 3),
            "timeliness": round(float(it.get("timeliness", 0)), 3),
            "weight": round(float(it.get("weight", 0)), 3),
            "themes": [t for t in themes_hit if t in by_name][:6],
        })
    ROUNDUP = ("主要内容还包括", "头版", "速览", "一览", "早知道", "必读", "早报", "晚报", "午报",
               "新闻联播", "财经日历", "收盘播报", "开盘播报", "复盘", "周报", "月报")
    OPINION = ("评论", "社论", "观察", "述评", "展望", "解读", "专访", "快评", "记者手记", "圆桌")

    def is_noise(r):
        t = r["title"]
        if any(w in t for w in ROUNDUP) or any(w in t for w in OPINION):
            return True
        return t.count("、") >= 6

    change_rows = [r for r in rows if r["type"] != "none" and r["change"] >= a.min_change
                   and not is_noise(r)]

    # 同批事件内相对强度归一：0.50~1.00（便于排序与展示）
    if len(change_rows) > 1:
        raw_vals = [r["change"] for r in change_rows]
        ranks = pct_rank(raw_vals)
        for i, r in enumerate(change_rows):
            r["change"] = round(0.50 + 0.50 * ranks[i], 3)
    log("  有题材命中 %d 条，变化事件 %d 条（阈值 %.2f）" % (len(rows), len(change_rows), a.min_change))
    by_type = {k: sum(1 for r in change_rows if r["type"] == k) for k in ("policy", "industry", "social", "company")}

    log("[3/4] 聚合到题材…")
    agg = {}
    for r in change_rows:
        for th in r["themes"]:
            d = agg.setdefault(th, {"raw": 0.0, "n": 0, "types": set(), "news": []})
            d["raw"] += r["change"] * (0.4 + 0.6 * r["weight"]) * (0.5 + 0.5 * r["authority"])
            d["n"] += 1
            d["types"].add(r["type"])
            d["news"].append(r)
    if not agg:
        raise SystemExit("没有可聚合的题材（可降低 --min-change）")
    max_raw = max(d["raw"] for d in agg.values())
    theme_rows = []
    for name, d in agg.items():
        t = by_name.get(name) or {}
        if d["n"] < 2 and d["raw"] < 0.8:
            continue
        news_sorted = sorted(d["news"], key=lambda r: -r["change"])[:3]
        theme_rows.append({
            "name": name,
            "change": round(d["raw"] / max_raw * 100, 1),
            "n": d["n"],
            "types": sorted(TYPE_LABEL[x] for x in d["types"]),
            "members": (t.get("members") or [])[:5],
            "chain": t.get("chain") or {},
            "evidence": [{"title": r["title"], "source": r["source"], "time": r["time"],
                          "type": TYPE_LABEL[r["type"]], "change": r["change"]} for r in news_sorted],
        })
    theme_rows.sort(key=lambda x: -x["change"])
    theme_rows = theme_rows[: a.top]

    log("[4/4] 题材 → 受益个股…")
    name2row = {t["name"]: t for t in theme_rows}
    stock_map = {}
    for t in theme_rows:
        members = (by_name.get(t["name"]) or {}).get("members") or []
        if not members:
            continue
        amounts = [m.get("amount", 0.0) or 0.0 for m in members]
        chgs = [m.get("chg", 0.0) or 0.0 for m in members]
        pr_amt, pr_chg = pct_rank(amounts), pct_rank(chgs)
        picked_theme = 0
        for i, m in enumerate(members):
            if picked_theme >= 3:
                break
            tier = m.get("tier", "中游")
            score = (0.45 * (t["change"] / 100.0) + 0.20 * pr_amt[i]
                     + 0.15 * pr_chg[i] + 0.20 * tier_weight(tier))
            key = m.get("code") or m.get("name")
            if key in stock_map and stock_map[key]["score"] >= score:
                continue
            reason = "%s｜%s·%s" % ("/".join(t["types"]), t["name"], tier)
            stock_map[key] = {
                "code": m.get("code", ""), "name": m.get("name", ""), "theme": t["name"],
                "tier": tier, "score": round(score, 4),
                "chg": round(float(m.get("chg", 0) or 0), 2),
                "amount": round(float(m.get("amount", 0) or 0), 2),
                "themeChange": t["change"], "reason": reason,
                "evidence": (t["evidence"][0]["title"] if t["evidence"] else ""),
            }
            picked_theme += 1
    stocks = sorted(stock_map.values(), key=lambda s: -s["score"])[:40]

    events = sorted(change_rows, key=lambda r: -r["change"])[: a.max_events]
    ev_out = [{
        "title": r["title"], "summary": r["summary"], "time": r["time"], "source": r["source"],
        "url": r["url"], "type": TYPE_LABEL[r["type"]], "typeKey": r["type"],
        "change": r["change"], "tags": r["tags"], "themes": r["themes"],
        "authority": r["authority"], "authenticity": r["authenticity"],
    } for r in events]

    src_stat = {}
    for r in change_rows:
        src_stat[r["source"]] = src_stat.get(r["source"], 0) + 1

    q_rows = change_rows if change_rows else rows
    news_quality = {
        "authority": round(float(np.mean([r["authority"] for r in q_rows])), 3) if q_rows else 0,
        "timeliness": round(float(np.mean([r.get("timeliness", 0) for r in q_rows])), 3) if q_rows else 0,
        "authenticity": round(float(np.mean([r["authenticity"] for r in q_rows])), 3) if q_rows else 0,
        "count": len(q_rows),
    }
    out = {
        "generatedAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "stats": {
            "news": len(news), "matched": len(rows), "changeNews": len(change_rows),
            "byType": by_type, "events": len(ev_out), "themes": len(theme_rows), "stocks": len(stocks),
            "avgChange": round(float(np.mean([r["change"] for r in change_rows])), 3) if change_rows else 0,
            "sources": src_stat,
            "minChange": a.min_change,
        },
        "newsQuality": news_quality,
        "events": ev_out,
        "themes": theme_rows,
        "stocks": stocks,
        "method": {
            "qualityGate": "只保留命中政策/产业/社会变化词、且变化强度≥阈值的事件；复盘、涨跌点评、传闻、股吧类新闻权重打 3 折",
            "changeScore": "类型词 + 变化动词（首次/落地/获批/投产…）+ 数字规模 + 权威性 + 影响度 + 时效；噪声词惩罚",
            "themeMatch": "题材库 595 个题材 / 752 个词做词典优先最长匹配，防止「人形机器人」「算力租赁」被切碎",
            "benefit": "受益分 = 0.45×题材变化强度 + 0.20×题材内成交额分位 + 0.15×涨幅分位 + 0.20×产业链层级",
        },
        "disclaimer": "仅研究参考，不构成投资建议；新闻来自公开网页，可能存在遗漏与延迟。",
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    log("写出 %s（%.0f KB，用时 %.1fs）" % (OUT, os.path.getsize(OUT) / 1024, time.time() - t0))


if __name__ == "__main__":
    main()
