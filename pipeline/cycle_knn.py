# -*- coding: utf-8 -*-
"""周期判断：用通达信板块近 30 日行情重建「资金 × 强度」样本，
KNN 分类四象限，计算四类中心与每日质心轨迹（顺/逆时针）。

输入：
  themes: panorama.json 的 themes 列表（需要 name/fund/prob/quad/board.name）
  history: {板块名: {"d":[...],"c":[...],"a":[...]}}
  index_hist: 上证日线（用于交易日对齐，可为空）
输出：cycle dict
"""
import math

import numpy as np

QUADS = ["主线", "潜伏", "拥挤", "冷门"]
# 顺时针轮动顺序：潜伏(左上) -> 主线(右上) -> 拥挤(右下) -> 冷门(左下) -> 潜伏
ROT = ["潜伏", "主线", "拥挤", "冷门"]
K = 7
WINDOW = 30


def _pct_rank(vals):
    """0~100 截面分位，并列取平均名次"""
    n = len(vals)
    if n <= 1:
        return [50.0] * n
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0
        for t in range(i, j + 1):
            out[order[t]] = avg / (n - 1) * 100.0
        i = j + 1
    return out


def _quad(x, y):
    if y >= 50:
        return "主线" if x >= 50 else "潜伏"
    return "拥挤" if x >= 50 else "冷门"


def _angle(x, y):
    return math.degrees(math.atan2(y - 50.0, x - 50.0))


def _series_by_date(h):
    d = h.get("d") or []
    c = h.get("c") or []
    a = h.get("a") or []
    out = {}
    for i, day in enumerate(d):
        if i < len(c):
            out[day] = (float(c[i] or 0), float(a[i] if i < len(a) else 0))
    return out


def _ret3(series, day_index, dates):
    if day_index < 3:
        return None
    d0 = dates[day_index - 3]
    d1 = dates[day_index]
    c0 = series.get(d0, (0, 0))[0]
    c1 = series.get(d1, (0, 0))[0]
    if c0 <= 0 or c1 <= 0:
        return None
    return c1 / c0 - 1.0


def compute_cycle(themes, history, index_hist=None):
    # 1. 交易日：优先用上证，否则用板块并集
    dates = []
    if index_hist:
        dates = [r.get("d") for r in index_hist if r.get("d")]
    if not dates:
        all_days = set()
        for h in history.values():
            all_days.update(h.get("d") or [])
        dates = sorted(all_days)
    dates = dates[-WINDOW:]
    if len(dates) < 6:
        return None
    pos = {d: i for i, d in enumerate(dates)}

    # 2. 每个题材的板块序列
    rows = []
    for t in themes:
        bname = ((t.get("board") or {}).get("name")) or t.get("name")
        h = history.get(bname)
        if not h:
            continue
        s = _series_by_date(h)
        if len(s) < 6:
            continue
        rows.append((t, s))

    if len(rows) < 5:
        return None

    # 3. 逐日截面：资金=成交额分位，强度=近 3 日涨幅分位
    train_x, train_y, train_lab, train_day = [], [], [], []
    for i, day in enumerate(dates):
        amts, rets, tmp = [], [], []
        for t, s in rows:
            if day not in s:
                continue
            r3 = _ret3(s, pos[day], dates)
            if r3 is None:
                continue
            amts.append(s[day][1])
            rets.append(r3)
            tmp.append(t)
        if len(tmp) < 5:
            continue
        px = _pct_rank(amts)
        py = _pct_rank(rets)
        for k, t in enumerate(tmp):
            train_x.append(px[k])
            train_y.append(py[k])
            train_lab.append(_quad(px[k], py[k]))
            train_day.append(day)

    if len(train_x) < 40:
        return None
    X = np.array([train_x, train_y], dtype=float).T
    labels = np.array(train_lab)

    # 4. KNN（向量化）
    def knn(query, k=K):
        q = np.asarray(query, dtype=float)
        single = q.ndim == 1
        q = q.reshape(-1, 2)
        d = ((q[:, None, :] - X[None, :, :]) ** 2).sum(axis=2)
        k = min(k, len(X))
        idx = np.argpartition(d, k - 1, axis=1)[:, :k]
        out = []
        for row in idx:
            labs = labels[row]
            vals, cnts = np.unique(labs, return_counts=True)
            out.append(str(vals[int(np.argmax(cnts))]))
        return out[0] if single else out

    # 5. 当前题材点：x=资金分，y=概率×100；rule 与 KNN 双标签
    cur = []
    for t in themes:
        x = float(t.get("fund") or 0)
        y = float(t.get("prob") or 0) * 100.0
        lab = _quad(x, y)
        kn = knn([x, y])
        cur.append({"name": t.get("name"), "x": round(x, 1), "y": round(y, 1),
                    "rule": lab, "knn": kn, "prob": round(float(t.get("prob") or 0), 3),
                    "rank": t.get("rank")})

    # 6. 四类中心（用 KNN 标签聚合，避免边界硬切）
    centers = {}
    for q in QUADS:
        pts = [(c["x"], c["y"]) for c in cur if c["knn"] == q]
        if not pts:
            pts = [(25 if q in ("潜伏", "冷门") else 75,
                    75 if q in ("主线", "潜伏") else 25)]
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        centers[q] = {"x": round(cx, 1), "y": round(cy, 1), "count": len(pts),
                      "angleDeg": round(_angle(cx, cy), 1)}

    # 7. 市场质心（前 30 名按概率加权）
    top = sorted(cur, key=lambda c: -c["prob"])[:30]
    w = np.array([max(0.05, c["prob"]) for c in top])
    mx = float(np.average([c["x"] for c in top], weights=w))
    my = float(np.average([c["y"] for c in top], weights=w))
    mq = _quad(mx, my)
    m_knn = knn([mx, my])
    votes = {}
    for q in QUADS:
        votes[q] = sum(1 for c in cur if c["knn"] == q)
    agree = sum(1 for c in cur if c["knn"] == c["rule"])
    agree_rate = round(agree / len(cur), 3) if cur else None

    # 8. 历史质心轨迹（等权）→ 判断顺/逆时针
    trail = []
    for i, day in enumerate(dates):
        xs, ys = [], []
        for t, s in rows:
            if day not in s:
                continue
            r3 = _ret3(s, pos[day], dates)
            if r3 is None:
                continue
            xs.append(s[day][1])
            ys.append(r3)
        if len(xs) < 5:
            continue
        px = _pct_rank(xs)
        py = _pct_rank(ys)
        # 每日「热点簇」质心：取 0.6x+0.4y 最高的前 10 个题材，避免分位均值恒等于 50
        pts = sorted(zip(px, py), key=lambda p: -(0.6 * p[0] + 0.4 * p[1]))[:10]
        cx = float(np.mean([p[0] for p in pts]))
        cy = float(np.mean([p[1] for p in pts]))
        trail.append({"d": day, "x": round(cx, 1), "y": round(cy, 1), "angleDeg": round(_angle(cx, cy), 1)})

    # 9. 方向：对角度序列解缠后累加
    direction = "震荡"
    total = 0.0
    if len(trail) >= 4:
        ang = [t["angleDeg"] for t in trail]
        acc = 0.0
        prev = ang[0]
        for a in ang[1:]:
            d = a - prev
            while d > 180:
                d -= 360
            while d < -180:
                d += 360
            acc += d
            prev = a
        total = acc
        if acc <= -20:
            direction = "顺时针"
        elif acc >= 20:
            direction = "逆时针"

    # 10. 下一阶段（顺时针）
    try:
        idx = ROT.index(m_knn)
    except ValueError:
        idx = ROT.index(mq)
    next_phase = ROT[(idx + 1) % len(ROT)]

    return {
        "k": K, "window": WINDOW, "train": int(len(X)), "days": len(dates),
        "rotation": ROT,
        "centers": centers,
        "market": {"x": round(mx, 1), "y": round(my, 1), "angleDeg": round(_angle(mx, my), 1),
                   "rule": mq, "knn": m_knn, "votes": votes, "nextPhase": next_phase,
                   "direction": direction, "angleDelta": round(total, 1)},
        "trail": trail,
        "knnMap": dict((c["name"], {"quad": c["knn"], "rule": c["rule"]}) for c in cur),
        "knnAgree": agree_rate,
        "note": "KNN(k=%d) 样本=近%d日各题材(资金分位,3日涨幅分位)，人工标签同名四象限；"
                "方向由每日质心角度解缠累加判定（负=顺时针）。" % (K, len(dates)),
    }
