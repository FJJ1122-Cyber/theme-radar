# -*- coding: utf-8 -*-
"""fastText（numpy 自实现）—— 轻量文本分类器 + 自动调参。

为什么自己实现
--------------
本机 Python 3.12 环境装不了 fasttext / fasttext-wheel（镜像源无匹配版本、无编译器），
但 fastText 的核心思想很简单，用 numpy 复刻即可：

    文本 → 词 + 字符 n-gram（子词）→ 哈希到固定桶 → 取平均得到句向量
         → 线性分类器（softmax / 二元逻辑回归）→ 概率

对外接口
--------
    ft = FastText(dim=32, bucket=1 << 18, word_ngrams=2, minn=3, maxn=5,
                  lr=0.2, epoch=6, seed=7)
    ft.fit(train_texts, train_y)          # y ∈ {0,1}
    p = ft.predict_proba(test_texts)      # 返回正类概率
    grid_search(train_texts, train_y, val_texts, val_y, grid)  # 自动调参

超参自动调参
------------
`tune()` 在给定网格上训练/验证，用 AUC 选最优组合（也可带上 ACC/F1）。
文本与标签的时间顺序由调用方保证（walk-forward），本模块只负责单折训练与打分。
"""
import math
import random

import numpy as np

FNV_OFFSET = 0xCBF29CE484222325
FNV_PRIME = 0x100000001B3
MASK64 = (1 << 64) - 1


def fnv1a(s):
    """64 位 FNV-1a 哈希：跨进程稳定（不受 PYTHONHASHSEED 影响）。"""
    h = FNV_OFFSET
    for b in s.encode("utf-8"):
        h ^= b
        h = (h * FNV_PRIME) & MASK64
    return h


def features_of(text, bucket, word_ngrams=2, minn=3, maxn=5):
    """把一条文本转成桶号数组：词 + 子词字符 n-gram + 词 n-gram。"""
    words = [w for w in text.split() if w]
    if not words:
        return np.zeros(1, dtype=np.int32)
    ids = []
    for w in words:
        ids.append(fnv1a(w) % bucket)
        # 子词：加上边界 <> 的字符 n-gram，缓解未登录词与中文构词问题
        padded = "<" + w + ">"
        n = len(padded)
        for k in range(minn, maxn + 1):
            if n < k:
                continue
            for i in range(n - k + 1):
                ids.append(fnv1a(padded[i:i + k]) % bucket)
    if word_ngrams >= 2:
        for i in range(len(words) - 1):
            ids.append(fnv1a(words[i] + "_" + words[i + 1]) % bucket)
    return np.asarray(ids, dtype=np.int32)


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30, 30)))


def auc_score(y, p):
    """Mann-Whitney AUC（排序法，无需 sklearn）。"""
    y = np.asarray(y, dtype=np.float64)
    p = np.asarray(p, dtype=np.float64)
    if len(y) == 0 or y.min() == y.max():
        return 0.5
    order = np.argsort(p, kind="mergesort")
    ranks = np.empty(len(p), dtype=np.float64)
    ranks[order] = np.arange(1, len(p) + 1)
    # 处理并列：同概率取平均秩
    pred = p[order]
    i = 0
    while i < len(pred):
        j = i + 1
        while j < len(pred) and pred[j] == pred[i]:
            j += 1
        if j - i > 1:
            avg = (i + 1 + j) / 2.0
            ranks[order[i:j]] = avg
        i = j
    pos = y == 1
    n_pos = pos.sum()
    n_neg = len(y) - n_pos
    if n_pos == 0 or n_neg == 0:
        return 0.5
    return float((ranks[pos].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def metrics_of(y, p, thr=0.5):
    y = np.asarray(y, dtype=np.int32)
    pred = (np.asarray(p) >= thr).astype(np.int32)
    tp = int(((pred == 1) & (y == 1)).sum())
    fp = int(((pred == 1) & (y == 0)).sum())
    fn = int(((pred == 0) & (y == 1)).sum())
    tn = int(((pred == 0) & (y == 0)).sum())
    acc = (tp + tn) / max(1, len(y))
    prec = tp / max(1, tp + fp)
    rec = tp / max(1, tp + fn)
    return {"acc": round(acc, 4), "precision": round(prec, 4), "recall": round(rec, 4),
            "auc": round(auc_score(y, p), 4), "n": int(len(y)), "posRate": round(float(y.mean()), 4)}


class FastText:
    """极简 fastText：平均词向量 + 线性 softmax（二分类）。"""

    def __init__(self, dim=32, bucket=1 << 18, word_ngrams=2, minn=3, maxn=5,
                 lr=0.2, epoch=6, seed=7, lr_decay=0.05):
        self.dim = int(dim)
        self.bucket = int(bucket)
        self.word_ngrams = int(word_ngrams)
        self.minn = int(minn)
        self.maxn = int(maxn)
        self.lr = float(lr)
        self.epoch = int(epoch)
        self.seed = int(seed)
        self.lr_decay = float(lr_decay)
        self.E = None
        self.W = None
        self.b = None
        self.accE = None
        self.accW = None
        self.accb = None

    # ------------------------------------------------------------ 特征缓存
    def _feat(self, texts):
        return [features_of(t, self.bucket, self.word_ngrams, self.minn, self.maxn) for t in texts]

    # ------------------------------------------------------------ 训练
    def fit(self, texts, y, verbose=False):
        rng = np.random.default_rng(self.seed)
        feats = self._feat(texts)
        y = np.asarray(y, dtype=np.int32)
        C = 2
        self.E = (rng.random((self.bucket, self.dim), dtype=np.float32) - 0.5) * 0.1
        self.W = np.zeros((C, self.dim), dtype=np.float32)
        self.b = np.zeros(C, dtype=np.float32)
        self.accE = np.full((self.bucket, self.dim), 1e-8, dtype=np.float32)
        self.accW = np.full((C, self.dim), 1e-8, dtype=np.float32)
        self.accb = np.full(C, 1e-8, dtype=np.float32)
        n = len(feats)
        idx = np.arange(n)
        step = 0
        total = max(1, n * self.epoch)
        for ep in range(self.epoch):
            rng.shuffle(idx)
            for i in idx:
                ids = feats[i]
                lr = self.lr / (1.0 + self.lr_decay * step)
                h = self.E[ids].mean(axis=0)  # (dim,)
                logits = self.W @ h + self.b
                logits -= logits.max()
                p = np.exp(logits)
                p /= p.sum()
                g = p.astype(np.float32)
                g[y[i]] -= 1.0
                gh = (g @ self.W) / float(len(ids))  # (dim,) 对 E 的梯度
                self.accW += np.outer(g, h) ** 2
                self.W -= lr * np.outer(g, h) / np.sqrt(self.accW)
                self.accb += g ** 2
                self.b -= lr * g / np.sqrt(self.accb)
                self.accE[ids] += gh ** 2
                self.E[ids] -= lr * gh / np.sqrt(self.accE[ids])
                step += 1
        if verbose:
            print("  fastText fitted: samples=%d dim=%d bucket=%d epoch=%d" %
                  (n, self.dim, self.bucket, self.epoch))
        return self

    # ------------------------------------------------------------ 预测
    def predict_proba(self, texts):
        feats = self._feat(texts)
        out = np.empty(len(feats), dtype=np.float64)
        for i, ids in enumerate(feats):
            h = self.E[ids].mean(axis=0)
            logits = self.W @ h + self.b
            logits -= logits.max()
            p = np.exp(logits)
            p /= p.sum()
            out[i] = p[1]
        return out


def tune(train_texts, train_y, val_texts, val_y, grid, seed=7, verbose=False):
    """在给定网格上做一次自动调参，按验证集 AUC 选最优超参。

    grid: dict，键为 FastText 构造参数，值为候选列表，例如
          {"dim": [16, 32], "lr": [0.15, 0.3], "epoch": [5, 8]}
    """
    keys = list(grid.keys())
    combos = [{}]
    for k in keys:
        combos = [dict(c, **{k: v}) for c in combos for v in grid[k]]
    best = None
    history = []
    for combo in combos:
        params = dict(dim=32, bucket=1 << 18, word_ngrams=2, minn=3, maxn=5,
                      lr=0.2, epoch=6, seed=seed)
        params.update(combo)
        ft = FastText(**params).fit(train_texts, train_y)
        p = ft.predict_proba(val_texts)
        m = metrics_of(val_y, p)
        history.append({"params": combo, "auc": m["auc"], "acc": m["acc"]})
        if verbose:
            print("    %s -> AUC %.4f ACC %.4f" % (combo, m["auc"], m["acc"]))
        if best is None or m["auc"] > best["auc"] or (m["auc"] == best["auc"] and m["acc"] > best["acc"]):
            best = {"params": dict(combo), "auc": m["auc"], "acc": m["acc"], "metrics": m}
    return best, history


if __name__ == "__main__":
    # 自测：构造一个"题材词 → 标签"的小样本，验证可学习
    random.seed(0)
    x, y = [], []
    for i in range(400):
        label = i % 2
        theme = "光伏 硅料 组件" if label else "白酒 消费 食品"
        noise = " ".join(["噪声%d" % random.randint(0, 60) for _ in range(6)])
        x.append(theme + " " + noise)
        y.append(label)
    ft = FastText(epoch=4).fit(x, y)
    p = ft.predict_proba(x)
    print("train AUC:", round(auc_score(y, p), 4))
    print("样例：", round(float(ft.predict_proba(["光伏 组件 涨价"])[0]), 3),
          round(float(ft.predict_proba(["白酒 消费 促销"])[0]), 3))
