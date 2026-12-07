/* ============ 题材雷达 · 模型原理讲解 交互脚本 ============ */
(function () {
  'use strict';

  /* ---------- 阅读进度 & 侧栏高亮 ---------- */
  var progress = document.getElementById('progress');
  var links = Array.prototype.slice.call(document.querySelectorAll('#railNav a'));
  var sections = links.map(function (a) { return document.querySelector(a.getAttribute('href')); });

  function onScroll() {
    var h = document.documentElement;
    var max = h.scrollHeight - h.clientHeight;
    progress.style.width = (max > 0 ? (h.scrollTop / max) * 100 : 0) + '%';
  }
  document.addEventListener('scroll', onScroll, { passive: true });
  onScroll();

  if ('IntersectionObserver' in window) {
    var spy = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) {
        if (!en.isIntersecting) return;
        var idx = sections.indexOf(en.target);
        if (idx < 0) return;
        links.forEach(function (a, i) { a.classList.toggle('active', i === idx); });
      });
    }, { rootMargin: '-20% 0px -70% 0px', threshold: 0 });
    sections.forEach(function (s) { if (s) spy.observe(s); });
  }

  /* ---------- 工具 ---------- */
  function clamp(x, a, b) { return Math.max(a, Math.min(b, x)); }
  function pct(x, digits) { return (x * 100).toFixed(digits == null ? 1 : digits) + '%'; }
  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  // 与 pipeline 一致：只保留中文的 2~4 字 n-gram
  function ngrams(text, ns) {
    var out = [];
    var clean = String(text).replace(/\s+/g, '');
    (ns || [2, 3, 4]).forEach(function (n) {
      for (var i = 0; i <= clean.length - n; i++) {
        var seg = clean.slice(i, i + n);
        if (/^[\u4e00-\u9fa5]+$/.test(seg)) out.push(seg);
      }
    });
    return out;
  }

  /* ================= 演示 ① TF-IDF 计算器 ================= */
  var corpus = [
    { id: 'D1', src: '东财 7×24', text: '上市公司宣布回购股份，拟回购金额不超过十亿元，用于员工持股计划。' },
    { id: 'D2', src: '同花顺快讯', text: '人形机器人量产进度超预期，机器人产业链公司集体走强。' },
    { id: 'D3', src: '新浪 7×24', text: '公司发布公告，董事会同意开展回购，回购价格上限为二十元。' },
    { id: 'D4', src: '东财 7×24', text: '工信部印发机器人产业创新发展指导意见，支持人形机器人研发。' },
    { id: 'D5', src: '东财导读', text: '今日市场震荡，三大指数涨跌互现，公司层面消息较为平淡。' },
    { id: 'D6', src: '同花顺快讯', text: '机器人概念股涨停潮涌现，多只个股涨停，成交额明显放大。' }
  ];

  var prepped = corpus.map(function (d) {
    var toks = ngrams(d.text);
    return { id: d.id, src: d.src, text: d.text, toks: toks, tfmap: countMap(toks) };
  });

  function countMap(arr) {
    var m = Object.create(null);
    arr.forEach(function (t) { m[t] = (m[t] || 0) + 1; });
    return m;
  }

  var dfMap = Object.create(null);
  prepped.forEach(function (d) {
    var seen = Object.create(null);
    d.toks.forEach(function (t) { seen[t] = 1; });
    Object.keys(seen).forEach(function (t) { dfMap[t] = (dfMap[t] || 0) + 1; });
  });
  var N = prepped.length;
  function idfOf(t) {
    var df = dfMap[t] || 0;
    return Math.log((1 + N) / (1 + df)) + 1;
  }

  var tfTable = document.getElementById('tfTable');
  var tfNote = document.getElementById('tfNote');
  var tfWord = document.getElementById('tfWord');

  function calcTfidf(word) {
    word = String(word || '').trim();
    if (!word) { tfNote.textContent = '先输入一个词。'; return; }
    if (!/^[\u4e00-\u9fa5]+$/.test(word)) {
      tfNote.textContent = '演示只处理中文（与管线一致：只保留中文 n-gram）。';
      return;
    }
    if (word.length > 6) { tfNote.textContent = '演示词长限制 6 字以内。'; return; }

    var rows = prepped.map(function (d) {
      var total = d.toks.length || 1;
      var c = d.tfmap[word] || 0;
      var tf = c / total;
      var idf = idfOf(word);
      var raw = tf * idf;
      // 文档向量 L2 归一化后，该词在此文档中的真实占比
      var norm = 0;
      Object.keys(d.tfmap).forEach(function (t) {
        var w = (d.tfmap[t] / total) * idfOf(t);
        norm += w * w;
      });
      norm = Math.sqrt(norm) || 1;
      var share = raw / norm;
      return { id: d.id, src: d.src, c: c, tf: tf, idf: idf, raw: raw, share: share, text: d.text };
    });

    var maxShare = Math.max.apply(null, rows.map(function (r) { return r.share; }));
    tfTable.innerHTML = rows.map(function (r) {
      var w = maxShare > 0 ? (r.share / maxShare) * 100 : 0;
      return '<div class="tf-row">' +
        '<span class="tf-id">' + esc(r.id) + '</span>' +
        '<span class="tf-bar"><i style="width:' + w.toFixed(1) + '%"></i></span>' +
        '<span class="tf-val">' + r.share.toFixed(3) + '</span>' +
        '<span class="tf-doc">' + esc(r.src) + ' · 「' + esc(word) + '」出现 ' + r.c +
        ' 次 · tf=' + r.tf.toFixed(4) + ' × idf=' + r.idf.toFixed(2) + ' = ' + r.raw.toFixed(4) + '</span>' +
        '</div>';
    }).join('');
    tfNote.innerHTML = '语料共 <b>' + N + '</b> 篇，词「' + esc(word) + '」出现在 <b>' + (dfMap[word] || 0) +
      '</b> 篇中 → df=' + (dfMap[word] || 0) + '，idf=' + idfOf(word).toFixed(3) +
      '（出现越少，idf 越大）。条长 = 归一化后的真实权重占比。';
  }

  document.getElementById('tfCalc').addEventListener('click', function () { calcTfidf(tfWord.value); });
  tfWord.addEventListener('keydown', function (e) { if (e.key === 'Enter') calcTfidf(tfWord.value); });
  Array.prototype.forEach.call(document.querySelectorAll('#tfChips button'), function (b) {
    b.addEventListener('click', function () {
      tfWord.value = b.getAttribute('data-w');
      calcTfidf(tfWord.value);
    });
  });
  calcTfidf('回购');

  /* ================= 演示 ② 基尼分裂 ================= */
  // 固定数据：横轴 = 特征值 0~100，颜色 = 标签（绿=涨，红=跌）
  var points = [
    { x: 6, y: 1 }, { x: 11, y: 0 }, { x: 17, y: 1 }, { x: 22, y: 1 },
    { x: 28, y: 0 }, { x: 33, y: 0 }, { x: 38, y: 1 }, { x: 43, y: 1 },
    { x: 47, y: 0 }, { x: 53, y: 1 }, { x: 58, y: 1 }, { x: 62, y: 0 },
    { x: 66, y: 0 }, { x: 70, y: 1 }, { x: 74, y: 1 }, { x: 79, y: 1 },
    { x: 84, y: 0 }, { x: 89, y: 1 }, { x: 93, y: 1 }, { x: 97, y: 1 }
  ];

  var gRange = document.getElementById('giniRange');
  var gVal = document.getElementById('giniVal');
  var gPlot = document.getElementById('giniPlot');
  var gLeft = document.getElementById('gLeft');
  var gRight = document.getElementById('gRight');
  var gWeighted = document.getElementById('gWeighted');
  var gBest = document.getElementById('gBest');
  var gNote = document.getElementById('giniNote');
  var BEST = bestSplit(points);

  function giniOf(arr) {
    if (!arr.length) return 0;
    var p = arr.reduce(function (s, v) { return s + v.y; }, 0) / arr.length;
    return 2 * p * (1 - p);
  }
  function splitGini(t) {
    var L = [], R = [];
    points.forEach(function (p) { (p.x <= t ? L : R).push(p); });
    var n = points.length;
    var gl = giniOf(L), gr = giniOf(R);
    var w = (L.length / n) * gl + (R.length / n) * gr;
    return { L: L, R: R, gl: gl, gr: gr, w: w, t: t };
  }
  function bestSplit(pts) {
    var best = null;
    for (var t = 1; t <= 99; t++) {
      var L = [], R = [];
      pts.forEach(function (p) { (p.x <= t ? L : R).push(p); });
      if (!L.length || !R.length) continue;
      var n = pts.length;
      var w = (L.length / n) * giniOf(L) + (R.length / n) * giniOf(R);
      if (!best || w < best.w - 1e-9) best = { t: t, w: w };
    }
    return best || { t: 50, w: 0.5 };
  }

  function renderGini(t) {
    var s = splitGini(t);
    gVal.textContent = '阈值 = ' + t;
    gLeft.textContent = s.gl.toFixed(2);
    gRight.textContent = s.gr.toFixed(2);
    gWeighted.textContent = s.w.toFixed(2);
    gBest.textContent = String(BEST.t);
    gPlot.innerHTML = points.map(function (p) {
      return '<span class="g-point ' + (p.y ? 'up' : 'down') + '" style="left:' + p.x + '%"></span>';
    }).join('') +
      '<span class="g-thr" style="left:' + t + '%"></span>' +
      '<span class="g-best" style="left:' + BEST.t + '%"></span>' +
      '<div class="g-axis"><span>特征值 0</span><span>50</span><span>100</span></div>';

    var same = Math.abs(t - BEST.t) <= 2;
    gNote.innerHTML = same
      ? '当前就是最优阈值：加权基尼 <b style="color:var(--gold)">' + s.w.toFixed(3) +
        '</b>（绿色=上涨样本，红色=下跌样本；金色虚线=扫描出的最优切分）。'
      : '当前加权基尼 <b>' + s.w.toFixed(3) + '</b>，最优阈值是 <b style="color:var(--gold)">' + BEST.t +
        '</b>（' + BEST.w.toFixed(3) + '）。树会遍历所有候选阈值，取最小。';
  }
  gRange.addEventListener('input', function () { renderGini(+gRange.value); });
  renderGini(+gRange.value);

  /* ================= 演示 ③ 森林投票（示意） ================= */
  var features = [
    { k: 'tfidf_mass', v: 0.92 },
    { k: 'board_rsi14', v: 0.71 },
    { k: 'board_ret5', v: 0.34 },
    { k: 'board_vol20', v: 0.86 },
    { k: 'news_price_gap', v: 0.63 },
    { k: 'rel_ret5', v: 0.55 }
  ];
  var voteGrid = document.getElementById('voteGrid');
  var voteBar = document.getElementById('voteBar');
  var voteProb = document.getElementById('voteProb');
  var voteCall = document.getElementById('voteCall');

  function sigmoid(x) { return 1 / (1 + Math.exp(-x)); }
  function rnd(a, b) { return a + Math.random() * (b - a); }

  function reroll() {
    var trees = [];
    for (var i = 0; i < 5; i++) {
      // 每棵树随机看 2~3 个特征（对应 mtry < p）
      var pool = features.slice().sort(function () { return Math.random() - 0.5; });
      var used = pool.slice(0, 2 + (Math.random() < 0.5 ? 1 : 0));
      var thr = rnd(0.42, 0.72);
      var avg = used.reduce(function (s, f) { return s + f.v; }, 0) / used.length;
      var prob = clamp(sigmoid(4.2 * (avg - thr)), 0.02, 0.98);
      trees.push({ used: used.map(function (f) { return f.k; }), thr: thr, prob: prob });
    }
    voteGrid.innerHTML = trees.map(function (t, i) {
      var c = t.prob >= 0.5 ? 'var(--green)' : 'var(--red)';
      return '<div class="vote-row">' +
        '<span class="vt-name">树 ' + (i + 1) + '</span>' +
        '<span class="vt-bar"><i style="width:' + (t.prob * 100).toFixed(1) + '%;background:' + c + '"></i></span>' +
        '<span class="vt-val" style="color:' + c + '">' + t.prob.toFixed(2) + '</span>' +
        '</div>' +
        '<div class="tf-doc">用了 ' + esc(t.used.join(' + ')) + ' · 阈值 ' + t.thr.toFixed(2) + '</div>';
    }).join('');

    var p = trees.reduce(function (s, t) { return s + t.prob; }, 0) / trees.length;
    voteBar.style.width = (p * 100).toFixed(1) + '%';
    voteProb.textContent = p.toFixed(3);
    voteCall.textContent = p >= 0.5 ? '偏向上涨' : '偏向下跌';
    voteCall.style.color = p >= 0.5 ? 'var(--green)' : 'var(--red)';
  }
  document.getElementById('voteReroll').addEventListener('click', reroll);
  reroll();
})();
