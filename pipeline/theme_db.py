# -*- coding: utf-8 -*-
"""题材数据库构建器（v5）。

目标
----
1. 把「题材」做成有身份的对象：唯一 id、名称、别名、关键词、所属板块代码、
   成分股（含产业链层级），避免后续切词把题材名词切碎（例如把「固态电池」
   切成「固态/电池」或把「英伟达概念」切成「英伟达/概念」）。
2. 内置产业链穿透规则：对每个题材给出上游/中游/下游的环节词，以及可传导的
   上下游题材，供「受益最大上市公司」排序使用。
3. 输出 data/theme-db.json，供 pipeline/theme_fasttext.py（fastText 语料标注、
   词典优先切词、受益公司排名）与前端页面使用。

数据来源
--------
- 新浪概念/行业板块快照（theme_radar.fetch_sina_boards）
- 同花顺概念名称→代码映射（assets/thsmap.js，456 个，含历史 K 线取数代码）
- 行业词典（market_ai.LEXICON）
- 新浪板块成分股（按成交额降序，带缓存）

用法
----
    python theme_db.py            # 构建（成分股有 12 小时缓存）
    python theme_db.py --no-members   # 只建题材与产业链，不拉成分股
"""
import argparse
import json
import os
import re
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA = os.path.join(ROOT, "data")
RAW = os.path.join(DATA, "raw")
os.makedirs(RAW, exist_ok=True)
sys.path.insert(0, BASE)

import theme_radar as tr  # noqa: E402
import market_ai as ma  # noqa: E402
import theme_radar_ml as ml  # noqa: E402

DB_PATH = os.path.join(DATA, "theme-db.json")
THS_JS = os.path.join(ROOT, "assets", "thsmap.js")
MEM_CACHE = os.path.join(RAW, "theme-members.json")
MEM_TTL = 12 * 3600

log = print

# ------------------------------------------------------------------ 名称工具

_SUFFIX_RE = re.compile(r"(?:概念|指数|精选|成分|板块|同花顺|成分股)$")
_NUM_RE = re.compile(r"(?:50|100|300|1000|50指数)$")
# 板块名里可以去掉、不影响语义的尾巴
_TAIL_RE = re.compile(r"(?:概念|指数|精选|成分|板块|同花顺)$")


def norm_name(s):
    s = (s or "").strip().upper()
    s = s.replace("（", "(").replace("）", ")")
    s = re.sub(r"[\s\-_/·]+", "", s)
    return s


def base_name(name):
    """把「XX概念」「XX指数」归一成核心名，用于跨源匹配。"""
    s = (name or "").strip()
    s = re.sub(r"[(（][^)）]*[)）]", "", s)  # 去掉括号内容
    s = _TAIL_RE.sub("", s)
    s = s.strip()
    return s or name


def name_variants(name):
    """题材名的常见写法：原名、去后缀、去括号、括号内容。"""
    out = []
    s = (name or "").strip()
    if not s:
        return out
    out.append(s)
    for br in re.findall(r"[(（]([^)）]+)[)）]", s):
        out.append(br)
    core = re.sub(r"[(（][^)）]*[)）]", "", s).strip()
    if core and core != s:
        out.append(core)
    trimmed = _TAIL_RE.sub("", core).strip()
    if trimmed:
        out.append(trimmed)
    out2 = []
    for v in out:
        v = v.strip()
        if len(v) >= 2 and v not in out2:
            out2.append(v)
    return out2


# 手工别名：把同一题材的不同叫法归并（也用于切词保护）
MANUAL_ALIAS = {
    "算力租赁": ["算力租赁", "算力", "AI算力", "智算"],
    "人形机器人": ["人形机器人", "机器人", "具身智能", "人形机器人概念"],
    "固态电池": ["固态电池", "固态锂电池", "全固态电池"],
    "英伟达概念": ["英伟达", "英伟达概念", "NVIDIA"],
    "DeepSeek概念": ["DeepSeek", "深度求索"],
    "CPO": ["共封装光学", "CPO", "光模块"],
    "AI应用": ["AI应用", "AIGC", "人工智能应用"],
    "AI智能体": ["AI智能体", "智能体", "Agent"],
    "低空经济": ["低空经济", "eVTOL", "飞行汽车"],
    "商业航天": ["商业航天", "卫星互联网", "火箭"],
    "创新药": ["创新药", "创新药概念", "生物医药"],
    "减肥药": ["减肥药", "GLP-1", "司美格鲁肽"],
    "黄金": ["黄金", "金价", "黄金概念"],
    "稀土": ["稀土", "稀土永磁", "稀土概念"],
    "半导体": ["半导体", "芯片", "集成电路"],
    "光伏": ["光伏", "太阳能", "光伏概念"],
    "储能": ["储能", "新型储能", "储能概念"],
    "军工": ["军工", "国防军工", "军事"],
    "白酒": ["白酒", "白酒概念", "白酒股"],
    "证券": ["证券", "券商", "证券公司"],
    "银行": ["银行", "银行股"],
    "机器人": ["机器人", "机器人概念", "工业机器人"],
    "华为": ["华为", "华为概念", "鸿蒙"],
    "特斯拉": ["特斯拉", "Tesla"],
    "苹果": ["苹果", "Apple"],
    "机器人概念": ["机器人概念", "机器人", "工业机器人"],
}

# 通用题材词（来自行业词典），作为每个题材的关键词池与切词保护
LEXICON = [w for w in ma.LEXICON if len(w) >= 2]

# ------------------------------------------------------------------ 产业链规则
#
# up  上游：材料/资源/设备（"卖铲人"，弹性大）
# mid 中游：制造/器件/整机（确定性高）
# down 下游：应用/运营/终端（弹性小，看场景）
# transmit：产业穿透——该题材景气时，通常先/后传导到的关联题材
CHAIN_RULES = [
    (r"半导体|芯片|集成电路|晶圆|封测|光刻|存储|先进封装|CPO|光模块|MLCC|PCB",
     {"up": ["半导体设备", "半导体材料", "光刻胶", "电子特气", "硅片", "靶材"],
      "mid": ["芯片设计", "晶圆制造", "封装测试", "光模块", "PCB", "存储模组"],
      "down": ["消费电子", "汽车电子", "AI服务器", "算力"],
      "transmit": {"up": ["半导体设备", "半导体材料", "电子特气"], "down": ["消费电子", "算力租赁", "AI手机"]}}),
    (r"固态电池|锂电池|锂电|电池|钠离子|钒电池|电解液|隔膜|正极|负极|PET铜箔",
     {"up": ["锂矿", "锂盐", "正极材料", "负极材料", "电解液", "隔膜", "铜箔"],
      "mid": ["电芯制造", "电池PACK", "电池设备"],
      "down": ["新能源车", "储能", "消费电子", "低空经济"],
      "transmit": {"up": ["锂矿", "锂盐", "正极材料"], "down": ["新能源车", "储能"]}}),
    (r"人形机器人|机器人|减速器|灵巧手|丝杠|伺服",
     {"up": ["精密减速器", "伺服电机", "滚珠丝杠", "传感器", "轴承"],
      "mid": ["本体制造", "关节模组", "灵巧手", "控制器"],
      "down": ["工业自动化", "服务机器人", "具身智能"],
      "transmit": {"up": ["精密减速器", "伺服电机"], "down": ["工业自动化", "具身智能"]}}),
    (r"光伏|硅料|硅片|组件|逆变器|钙钛矿|TOPCON|BC电池|HJT",
     {"up": ["多晶硅", "硅片", "光伏玻璃", "银浆", "EVA胶膜", "石英坩埚"],
      "mid": ["电池片", "组件", "逆变器", "支架"],
      "down": ["光伏电站", "绿电", "储能"],
      "transmit": {"up": ["多晶硅", "硅片", "光伏玻璃"], "down": ["光伏电站", "储能"]}}),
    (r"储能|虚拟电厂|电网|特高压|智能电网|电力|绿电|核电|核聚变|可控核聚变",
     {"up": ["储能电池", "PCS", "变压器", "电力设备", "核岛设备"],
      "mid": ["储能系统", "电网设备", "发电运营"],
      "down": ["电力运营", "虚拟电厂", "数据中心"],
      "transmit": {"up": ["储能电池", "变压器"], "down": ["虚拟电厂", "数据中心"]}}),
    (r"AI|人工智能|大模型|算力|智能体|多模态|AIGC|ChatGPT|DeepSeek|智谱|华为昇腾|液冷|数据中心|IDC|服务器|云计算",
     {"up": ["AI芯片", "光模块", "液冷", "服务器", "PCB", "存储"],
      "mid": ["大模型", "云计算", "数据中心", "算力租赁"],
      "down": ["AI应用", "AI智能体", "传媒", "游戏", "办公软件", "AI教育"],
      "transmit": {"up": ["AI芯片", "光模块", "液冷"], "down": ["AI应用", "AI智能体", "传媒"]}}),
    (r"创新药|医药|CXO|减肥药|生物医药|生物制品|合成生物|生物制造|中药|疫苗|医疗器械|脑机接口",
     {"up": ["原料药", "CXO", "科研试剂", "生物酶"],
      "mid": ["创新药", "制剂", "疫苗", "医疗器械"],
      "down": ["药店", "医疗服务", "医药流通"],
      "transmit": {"up": ["原料药", "CXO"], "down": ["药店", "医疗服务"]}}),
    (r"军工|商业航天|卫星|低空经济|无人机|大飞机|航空|船舶",
     {"up": ["军工电子", "航空材料", "卫星制造", "发动机"],
      "mid": ["整机", "总装", "雷达", "通信设备"],
      "down": ["军工信息化", "卫星互联网", "低空运营"],
      "transmit": {"up": ["军工电子", "航空材料"], "down": ["卫星互联网", "低空经济"]}}),
    (r"汽车|新能源车|智能驾驶|自动驾驶|零部件|充电桩|换电|智能座舱|小米汽车|长安汽车",
     {"up": ["锂矿", "汽车芯片", "传感器", "激光雷达", "一体化压铸"],
      "mid": ["整车", "电池", "电机", "电控", "零部件"],
      "down": ["汽车经销", "充电桩", "汽车后市场", "智能驾驶"],
      "transmit": {"up": ["汽车芯片", "激光雷达"], "down": ["充电桩", "智能驾驶"]}}),
    (r"传媒|游戏|影视|短剧|IP|谷子|潮玩|文化|出版|广告|AIGC概念",
     {"up": ["IP授权", "内容制作", "算力"],
      "mid": ["游戏研发", "影视制作", "出版"],
      "down": ["平台运营", "广告营销", "院线"],
      "transmit": {"up": ["IP授权", "内容制作"], "down": ["广告营销", "院线"]}}),
    (r"白酒|食品|饮料|消费|零售|免税|旅游|酒店|餐饮|家电|家居|服装|纺织",
     {"up": ["农产品", "包装", "原材料"],
      "mid": ["食品加工", "酿造", "家电制造", "纺织制造"],
      "down": ["零售", "电商", "免税", "餐饮", "旅游"],
      "transmit": {"up": ["农产品", "包装"], "down": ["零售", "免税", "旅游"]}}),
    (r"黄金|稀土|有色|铜|铝|锂|煤炭|石油|天然气|钢铁|化工|小金属|磷化工|氟化工",
     {"up": ["矿产资源", "矿山开采", "冶炼"],
      "mid": ["冶炼加工", "化工材料", "金属制品"],
      "down": ["新能源", "军工", "电子", "建筑"],
      "transmit": {"up": ["矿产资源", "矿山开采"], "down": ["新能源", "军工"]}}),
    (r"信创|国产软件|操作系统|网络安全|数据要素|数字经济|数据确权|财税数字化",
     {"up": ["基础软件", "数据库", "中间件", "芯片"],
      "mid": ["应用软件", "系统集成", "网络安全"],
      "down": ["政务信息化", "行业数字化", "数据交易"],
      "transmit": {"up": ["基础软件", "数据库"], "down": ["政务信息化", "数据交易"]}}),
    (r"低空经济|eVTOL|飞行汽车",
     {"up": ["航空材料", "飞控系统", "电池", "电机"],
      "mid": ["整机", "无人机", "通航运营"],
      "down": ["低空基础设施", "空管系统", "物流配送"],
      "transmit": {"up": ["航空材料", "飞控系统"], "down": ["低空基础设施", "物流配送"]}}),
]

# 个股产业链层级的词表（按名称判断，规则透明可审计）
TIER_UP_WORDS = ["材料", "资源", "矿业", "矿", "设备", "仪器", "气体", "化学", "化工", "硅", "锂", "稀土",
                 "铜", "铝", "钢", "碳", "膜", "粉", "靶材", "磁材", "晶", "光刻", "电子特", "能源", "油",
                 "煤", "冶炼", "开采", "原料"]
TIER_MID_WORDS = ["科技", "技术", "智能", "制造", "精密", "机电", "电机", "通信", "电子", "软件", "信息",
                  "网络", "数据", "生物", "医药", "新材", "器件", "模组", "芯", "半导体", "激光", "光电",
                  "数控", "重工", "机械", "自动化", "传感"]
TIER_DOWN_WORDS = ["应用", "传媒", "文化", "游戏", "影视", "零售", "服务", "电力", "运营", "物流", "汽车",
                   "家居", "家电", "食品", "旅游", "教育", "医疗", "能源", "环保", "水务", "燃气", "交通",
                   "商贸", "百货", "电商", "平台"]


def tier_of(stock_name):
    """按名称关键词粗分产业链层级；命中多个时按 上游 > 中游 > 下游 的确定性优先级。"""
    n = stock_name or ""
    if any(w in n for w in TIER_UP_WORDS):
        return "上游"
    if any(w in n for w in TIER_MID_WORDS):
        return "中游"
    if any(w in n for w in TIER_DOWN_WORDS):
        return "下游"
    return "中游"


def chain_for(theme_name):
    for pat, chain in CHAIN_RULES:
        if re.search(pat, theme_name):
            return chain
    return {"up": ["原材料", "设备"], "mid": ["制造", "服务"], "down": ["应用", "终端"],
            "transmit": {"up": [], "down": []}}


# ------------------------------------------------------------------ 数据加载

def load_ths_map():
    """解析 assets/thsmap.js 里的 window.THS_MAP。"""
    try:
        txt = open(THS_JS, "r", encoding="utf-8", errors="ignore").read()
        m = re.search(r"window\.THS_MAP\s*=\s*(\{.*\})", txt, re.S)
        if not m:
            return {}
        return json.loads(m.group(1))
    except Exception as e:  # noqa: BLE001
        log("thsmap 解析失败: %s" % e)
        return {}


def load_member_cache():
    if os.path.exists(MEM_CACHE):
        try:
            return json.load(open(MEM_CACHE, "r", encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def save_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def fetch_members_cached(code, limit, cache):
    cur = cache.get(code)
    now = time.time()
    if cur and now - cur.get("ts", 0) < MEM_TTL and cur.get("members"):
        return cur["members"]
    try:
        rows = tr.fetch_sina_members(code, limit)
    except Exception as e:  # noqa: BLE001
        log("  成分股失败 %s: %s" % (code, str(e)[:60]))
        rows = []
    cache[code] = {"ts": now, "members": rows}
    return rows


# ------------------------------------------------------------------ 主流程

def build(no_members=False):
    log("[1/4] 拉取新浪概念/行业板块…")
    sina = tr.fetch_sina_boards()
    log("  新浪板块 %d 个" % len(sina))

    log("[2/4] 解析同花顺概念映射…")
    ths = load_ths_map()
    log("  同花顺概念 %d 个" % len(ths))

    # 以新浪板块为主干，用归一化名称把同花顺概念挂上去；未匹配的同花顺概念单独成条目
    sina_by_norm = {}
    for code, b in sina.items():
        for v in name_variants(b["name"]):
            sina_by_norm.setdefault(norm_name(v), (code, b))
    ths_by_norm = {norm_name(k): (k, v) for k, v in ths.items()}

    themes = []
    used_ths = set()

    def ths_match(name):
        for v in name_variants(name):
            key = norm_name(v)
            if key in ths_by_norm:
                return ths_by_norm[key]
        # 核心名互相包含（如「半导体概念」 vs 「半导体」）
        core = norm_name(base_name(name))
        if len(core) >= 2:
            for k, v in ths_by_norm.items():
                if k.startswith(core) or core.startswith(k):
                    return (v[0], v[1])
        return None

    cache = load_member_cache()
    for code, b in sina.items():
        name = b["name"]
        m = ths_match(name)
        ths_code = None
        if m:
            used_ths.add(m[0])
            ths_code = m[1]
        aliases = name_variants(name)
        for extra in MANUAL_ALIAS.get(name, []) + MANUAL_ALIAS.get(base_name(name), []):
            if extra not in aliases:
                aliases.append(extra)
        keywords = [w for w in LEXICON if w in name]
        members = []
        if not no_members:
            rows = fetch_members_cached(code, 40, cache)
            for r in rows:
                members.append({
                    "code": r.get("code", ""), "name": r.get("name", ""),
                    "chg": r.get("chg", 0.0), "amount": r.get("amount", 0.0),
                    "turnover": r.get("turnover", 0.0), "tier": tier_of(r.get("name", "")),
                })
        themes.append({
            "id": norm_name(name),
            "name": name,
            "aliases": aliases,
            "keywords": keywords,
            "sina": {"code": code, "name": name, "chg": b.get("chg", 0.0), "amount": b.get("amount", 0.0)},
            "ths": {"code": ths_code, "name": m[0]} if ths_code else None,
            "members": members,
            "chain": chain_for(name),
        })

    # 未匹配进新浪板块的同花顺概念（很多细分概念如「AI视频」「智谱AI」）
    for name, code in ths.items():
        if name in used_ths:
            continue
        aliases = name_variants(name)
        for extra in MANUAL_ALIAS.get(name, []) + MANUAL_ALIAS.get(base_name(name), []):
            if extra not in aliases:
                aliases.append(extra)
        themes.append({
            "id": norm_name(name), "name": name, "aliases": aliases,
            "keywords": [w for w in LEXICON if w in name],
            "sina": None,
            "ths": {"code": code, "name": name},
            "members": [],
            "chain": chain_for(name),
        })

    log("[3/4] 统计…")
    with_members = sum(1 for t in themes if t["members"])
    with_kline = sum(1 for t in themes if t["ths"])
    with_chain = sum(1 for t in themes if t["chain"]["transmit"]["up"] or t["chain"]["transmit"]["down"])
    log("  题材 %d 个：有成分股 %d、有同花顺K线 %d、有产业链穿透 %d" % (len(themes), with_members, with_kline, with_chain))

    log("[4/4] 写盘 %s" % DB_PATH)
    db = {
        "builtAt": time.strftime("%Y-%m-%d %H:%M:%S"),
        "stats": {"themes": len(themes), "withMembers": with_members, "withKline": with_kline, "withChain": with_chain},
        "themes": themes,
    }
    save_json(DB_PATH, db)
    save_json(MEM_CACHE, cache)
    log("  完成：%s" % DB_PATH)
    return db


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-members", action="store_true", help="不拉成分股（快速重建）")
    args = ap.parse_args()
    build(no_members=args.no_members)


if __name__ == "__main__":
    main()
