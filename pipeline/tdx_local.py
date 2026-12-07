"""本地通达信（TDX）数据读取：板块日线、指数、个股日线。
数据目录：D:\\ruanjianxiazai\\tongdaxin（可用环境变量 TDX_HOME 覆盖）
.day 格式：32 字节/条 = date(u32) open(u32*100) high low close amount(f32 元) vol(u32 股) reserved
"""
from __future__ import annotations
import os
import struct
import glob

CANDIDATES = [
    r"D:\ruanjianxiazai\tongdaxin",
    r"C:\new_tdx",
    r"D:\new_tdx",
    r"D:\tdx",
    r"C:\tdx",
]


def find_root() -> str | None:
    env = os.environ.get("TDX_HOME")
    for p in ([env] if env else []) + CANDIDATES:
        if p and os.path.isdir(os.path.join(p, "vipdoc")):
            return p
    return None


ROOT = find_root()
_NAMES = None


def _gbk(path: str) -> str:
    return open(path, "rb").read().decode("gb18030", "ignore")


def read_day(path: str) -> list[tuple]:
    out = []
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(32)
                if len(b) < 32:
                    break
                d, o, h, l, c, amt, vol, _ = struct.unpack("<IIIIIfII", b)
                out.append((d, o / 100, h / 100, l / 100, c / 100, float(amt), int(vol)))
    except OSError:
        return []
    return out


def _lday(market: str, code: str) -> str:
    return os.path.join(ROOT or "", "vipdoc", market, "lday", f"{market}{code}.day")


def market_of(code: str) -> str:
    c = code.zfill(6)
    if c[0] in "69" or c.startswith("88"):
        return "sh"
    if c[0] in "023" or c[0] in "1":
        return "sz"
    if c[0] in "489":
        return "bj"
    return "sz"


def bars(code: str, limit: int | None = None, market: str | None = None) -> list[dict]:
    market = market or market_of(code)
    rows = read_day(_lday(market, code))
    if limit:
        rows = rows[-limit:]
    out = []
    prev = None
    for d, o, h, l, c, amt, vol in rows:
        chg = ((c / prev - 1) * 100) if prev else 0.0
        out.append({"d": str(d), "date": f"{d//10000:04d}-{d//100%100:02d}-{d%100:02d}",
                    "o": o, "h": h, "l": l, "c": c, "chg": round(chg, 2),
                    "amt": amt, "vol": vol})
        prev = c
    return out


def board_defs() -> list[dict]:
    """tdxzs.cfg：名称|代码|类型|?|?|备注；类型 2=行业 3=地区 4=概念 5=风格"""
    if not ROOT:
        return []
    path = os.path.join(ROOT, "T0002", "hq_cache", "tdxzs.cfg")
    if not os.path.exists(path):
        return []
    kind = {"2": "industry", "3": "region", "4": "concept", "5": "style"}
    out = []
    for ln in _gbk(path).splitlines():
        p = ln.split("|")
        if len(p) < 3:
            continue
        name, code, t = p[0].strip(), p[1].strip(), p[2].strip()
        if not (code.isdigit() and code.startswith("88")):
            continue
        out.append({"code": code, "name": name, "type": t, "kind": kind.get(t, "other")})
    return out


def board_series(limit: int = 30) -> list[dict]:
    """板块日线（880xxx 在 sh/lday 下）：近 limit 日收盘、成交额、成交量 + 当日涨跌。"""
    out = []
    if not ROOT:
        return out
    for b in board_defs():
        rows = bars(b["code"], limit + 1, "sh")
        if not rows:
            continue
        last = rows[-1]
        prev = rows[-2] if len(rows) > 1 else last
        hist = [{"d": r["date"], "c": r["c"], "vol": round(r["vol"] / 1e8, 2), "amt": round(r["amt"] / 1e8, 2)}
                for r in rows[-limit:]]
        amt = last["amt"]
        out.append({
            "code": b["code"], "name": b["name"], "kind": b["kind"],
            "chg": last["chg"],
            "amount": round(amt / 1e8, 2),          # 亿元
            "vol": round(last["vol"] / 1e8, 2),      # 亿股
            "close": last["c"],
            "date": last["date"],
            "amt5": round(sum(r["amt"] for r in rows[-5:]) / 5 / 1e8, 2),
            "amt_ratio": round(amt / max(1.0, sum(r["amt"] for r in rows[-6:-1]) / 5), 2) if len(rows) > 6 else 1.0,
            "history": hist,
        })
    return out


def index(code: str = "000001", market: str = "sh", limit: int = 120) -> dict:
    rows = bars(code, limit, market)
    if not rows:
        return {}
    last = rows[-1]
    return {
        "code": code, "close": last["c"], "chg": last["chg"], "date": last["date"],
        "amount": round(last["amt"] / 1e8, 2),
        "history": [{"d": r["date"], "c": r["c"]} for r in rows],
    }


def stock_snapshot(codes: list[str]) -> dict[str, dict]:
    out = {}
    for c in codes:
        c6 = c.zfill(6)
        rows = bars(c6, 2)
        if not rows:
            continue
        last = rows[-1]
        out[c6] = {"code": c6, "chg": last["chg"], "amount": round(last["amt"] / 1e8, 2),
                   "vol": round(last["vol"] / 1e8, 2), "close": last["c"], "date": last["date"]}
    return out


def stock_names() -> dict:
    """代码 → 股票名（T0002/hq_cache/infoharbor_ex.code，格式 代码|名称|别名）"""
    global _NAMES
    if _NAMES is not None:
        return _NAMES
    path = os.path.join(ROOT, "T0002", "hq_cache", "infoharbor_ex.code")
    out = {}
    if os.path.exists(path):
        for line in _gbk(path).splitlines():
            parts = line.split("|")
            if len(parts) >= 2 and len(parts[0].strip()) == 6 and parts[0].strip().isdigit():
                out[parts[0].strip()] = parts[1].strip()
    _NAMES = out
    return out


def block_table() -> dict:
    """通达信板块成分：T0002/hq_cache/infoharbor_block.dat

    返回 {880xxx 板块代码: {"name": 板块名, "members": [(market, code), ...]}}
    """
    path = os.path.join(ROOT, "T0002", "hq_cache", "infoharbor_block.dat")
    if not os.path.exists(path):
        return {}
    txt = _gbk(path)
    out, cur = {}, None
    for line in txt.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            parts = line[1:].split(",")
            if len(parts) < 3:
                cur = None
                continue
            name = parts[0]
            if name.startswith("GN_"):
                name = name[3:]
            cur = parts[2].strip()
            out.setdefault(cur, {"name": name, "members": []})
        elif cur:
            for tok in line.split(","):
                tok = tok.strip()
                if "#" not in tok:
                    continue
                mk, _, cd = tok.partition("#")
                cd = cd.strip()
                if len(cd) == 6 and cd.isdigit():
                    out[cur]["members"].append((mk, cd))
    return out


def block_members(index_code: str, limit: int | None = None) -> list[str]:
    t = block_table()
    ent = t.get(str(index_code).strip())
    if not ent:
        return []
    codes = [c for _m, c in ent["members"]]
    return codes[:limit] if limit else codes


def stock_history(code: str, limit: int = 40) -> list[dict]:
    c6 = code.zfill(6)
    rows = bars(c6, limit)
    return [{"d": r["date"], "c": r["c"], "vol": round(r["vol"] / 1e8, 3)} for r in rows]


if __name__ == "__main__":
    print("TDX_ROOT =", ROOT)
    if ROOT:
        print("boards:", len(board_series()))
        print("index:", index()["date"], index()["close"], index()["chg"])
        print("sample:", board_series()[0]["name"], board_series()[0]["chg"], board_series()[0]["amount"])


def stock_metrics(codes, days: int = 25):
    """派生指标：close / ret5 / ret20 / volRatio / high20 / ma20gap（基于本地日线）"""
    out = {}
    for code in codes:
        try:
            rows = stock_history(code, days)
        except Exception:
            continue
        if not rows or len(rows) < 6:
            continue
        cs = [float(r.get("c") or 0) for r in rows]
        vs = [float(r.get("vol") or 0) for r in rows]
        last = cs[-1]
        if last <= 0:
            continue

        def ret(n):
            if len(cs) <= n or cs[-1 - n] <= 0:
                return None
            return round((last / cs[-1 - n] - 1.0) * 100.0, 2)

        vol5 = sum(vs[-6:-1]) / 5.0 if len(vs) >= 6 else 0.0
        ma20 = sum(cs[-20:]) / 20.0 if len(cs) >= 20 else 0.0
        out[code] = {
            "close": round(last, 2),
            "ret5": ret(5),
            "ret20": ret(20),
            "volRatio": round(vs[-1] / vol5, 2) if vol5 > 0 else None,
            "high20": round(max(cs[-20:]), 2) if len(cs) >= 20 else None,
            "ma20gap": round((last / ma20 - 1.0) * 100.0, 2) if ma20 > 0 else None,
        }
    return out
