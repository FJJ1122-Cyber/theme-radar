/* 股票全景看板 v5 —— 因(新闻变化) → 题材(概率/象限) → 果(受益公司)；产业链为题材榜隐藏页 */
(function () {
  'use strict';
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  const TYPE = { policy: '政策', industry: '产业', social: '社会', company: '公司' };
  const QUAD = { 主线: 'main', 潜伏: 'latent', 拥挤: 'crowded', 冷门: 'cold' };
  const TYPE_CLS = { policy: 'policy', industry: 'industry', social: 'social', company: 'company' };
  let D = null;
  const S = {
    mid: 'themes', selTheme: null, chainTheme: null,
    evType: 'all', newsType: 'all', newsQ: '', sortMode: 'default',
    boardKind: 'industry', boardQ: '', boardTail: false, ftTheme: null,
    timer: null
  };
  let charts = {};

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const pct = (v, d) => (v == null || isNaN(v) ? '—' : (v > 0 ? '+' : '') + Number(v).toFixed(d == null ? 2 : d) + '%');
  const money = (v) => (v == null ? '—' : Number(v) >= 1000 ? (Number(v) / 1000).toFixed(1) + '千亿' : Number(v).toFixed(0) + '亿');
  const cls = (v) => (v == null ? 'flat' : v > 0 ? 'up' : v < 0 ? 'down' : 'flat');
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const typeLabel = (t) => TYPE[t] || (t === 'none' ? '未归类' : t || '—');
  const heatLabel = (h) => (h == null ? '—' : h >= 75 ? '高' : h >= 55 ? '中' : '低');

  /* ---- 轻量反馈：吐司 + 脉冲高亮 ---- */
  let toastTimer = null;
  function toast(msg) {
    let el = document.getElementById('toast');
    if (!el) { el = document.createElement('div'); el.id = 'toast'; el.className = 'toast'; document.body.appendChild(el); }
    el.textContent = msg;
    el.classList.add('on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('on'), 1900);
  }
  function pulse(sel) {
    const el = typeof sel === 'string' ? $(sel) : sel;
    if (!el) return;
    el.classList.remove('pulse');
    void el.offsetWidth;
    el.classList.add('pulse');
    setTimeout(() => el.classList.remove('pulse'), 1100);
  }

  function chart(el) {
    if (!el || !window.echarts) return null;
    if (charts[el.id]) { charts[el.id].dispose(); }
    charts[el.id] = echarts.init(el, null, { renderer: 'canvas' });
    return charts[el.id];
  }
  window.addEventListener('resize', () => { scheduleFit(); Object.values(charts).forEach((c) => c && c.resize()); });

  /* ---------------- 数据 ---------------- */
  function fitColumns() {
    const f = charts && charts['ftMiniChart'];
    if (f) f.resize();
  }
  function scheduleFit() {
    clearTimeout(scheduleFit._t);
    scheduleFit._t = setTimeout(fitColumns, 80);
  }

  async function load() {
    try {
      const r = await fetch('../data/panorama.json?t=' + Date.now(), { cache: 'no-store' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      D = await r.json();
    window.__DATA__ = D;
      renderHead();
    setTimeout(drawCycleOverlay, 200);
      renderCause();
      renderThemes();
      renderChainSelect();
      renderStocks();
      renderFundMini();
      renderOfficial();
      renderNewsPage();
      renderBacktest();
      renderMethod();
      const first = (D.themes || [])[0];
      if (first && !S.chainTheme) { S.chainTheme = first.name; }
      paintSel();
      renderStocks();
      renderChain();
      renderFundMini();
      $('#ts').textContent = '数据 ' + (D.generatedAt || '').replace('T', ' ').slice(0, 16);
      const nm = location.hash.match(/^#news=([a-z]+)-(\d+)$/);
      const sm = location.hash.match(/^#stock=(\d{6})$/);
      if (sm) setTimeout(() => openStockModal(sm[1]), 400);
      const em = location.hash.match(/^#ev=([a-z]+)-(\d+)$/);
      if (em) setTimeout(() => { const ev = ((D.events || {})[em[1]] || [])[+em[2]] || null; if (ev) previewEvent(ev); }, 400);
      if (nm) setTimeout(() => {
        const ev = ((D.events || {})[nm[1]] || [])[+nm[2]] || null;
        if (ev) { previewEvent(ev); openNewsModal(ev); }
      }, 350);
      if (location.hash === '#method') setTimeout(() => switchView('method'), 300);
      const mm = location.hash.match(/^#theme=(.+)$/);
      if (mm) setTimeout(() => openThemeModal(decodeURIComponent(mm[1])), 350);
      $('#btnReload').textContent = '刷新';
      setTimeout(fitColumns, 120);
      setTimeout(fitColumns, 420);
    } catch (e) {
      $('#causeFt').textContent = '数据加载失败：' + e.message + '（先运行 python panorama.py）';
    }
  }

  /* ---------------- 顶部 ---------------- */
  function renderHead() {
    const ix = (D.market && D.market.index) || {};
    const dir = (D.market && D.market.direction) || {};
    $('#idxClose').textContent = ix.close == null ? '—' : Number(ix.close).toFixed(2);
    const ic = $('#idxChg');
    ic.textContent = pct(ix.chg);
    ic.className = cls(ix.chg);
    $('#idxDate').textContent = ix.date || '—';
    if (dir.upProbability != null) {
      $('#dirProb').textContent = (Number(dir.upProbability) * 100).toFixed(1) + '%';
      $('#dirLabel').textContent = dir.label || '';
      $('#dirTarget').textContent = dir.targetDate ? '目标 ' + dir.targetDate.slice(5) : '';
    }
    $('#officialCount').textContent = (D.official && D.official.count) || (D.officialNews || []).length || 0;
    renderQual();
  }
  // 三性动态值：权威 / 及时 / 真实 互相此消彼长（不可能三角）。
  // 选中某一维时该维拉满，另两维按比例回落；默认按语料均值显示。
  function renderQual() {
    const q = (D.newsQuality) || {};
    const A0 = (q.authority || 0) * 100, T0 = (q.timeliness || 0) * 100, R0 = (q.authenticity || 0) * 100;
    let A = A0, T = T0, R = R0;
    const m = S.sortMode;
    if (m === 'auth') { A = 100; T = Math.max(6, T0 * 0.42); R = Math.max(18, R0 * 0.90); }
    else if (m === 'time') { T = 100; A = Math.max(14, A0 * 0.55); R = Math.max(18, R0 * 0.88); }
    else if (m === 'authent') { R = 100; A = Math.max(14, A0 * 0.58); T = Math.max(6, T0 * 0.50); }
    const set = (el, v) => { const e = document.getElementById(el); if (e) e.style.width = Math.round(v) + '%'; };
    set('qAuth', A); set('qTime', T); set('qTrue', R);
  }

  /* ---------------- 左侧：新闻变化 ---------------- */
  function allEvents() {
    const out = [];
    const ev = D.events || {};
    ['policy', 'industry', 'social', 'company'].forEach((k) => (ev[k] || []).forEach((e) => out.push(Object.assign({ _type: k }, e))));
    return out;
  }
  function sortEvents(list) {
    const mode = S.sortMode;
    if (mode === 'time') {
      return list.slice().sort((a, b) => String(b.time || '').localeCompare(String(a.time || '')));
    }
    if (mode === 'authent') {
      return list.slice().sort((a, b) => {
        const aa = a.authent == null ? -1 : a.authent, ba = b.authent == null ? -1 : b.authent;
        if (Math.abs(ba - aa) > 0.001) return ba - aa;
        return String(b.time || '').localeCompare(String(a.time || ''));
      });
    }
    if (mode === 'auth') {
      return list.slice().sort((a, b) => {
        const ao = a.official ? 1 : 0, bo = b.official ? 1 : 0;
        if (ao !== bo) return bo - ao;
        const aa = a.auth == null ? -1 : a.auth, ba = b.auth == null ? -1 : b.auth;
        if (Math.abs(ba - aa) > 0.001) return ba - aa;
        return String(b.time || '').localeCompare(String(a.time || ''));
      });
    }
    return list.slice();
  }
  function sortLabel() {
    if (S.sortMode === 'auth') return '权威优先（官方/权威来源在前）';
    if (S.sortMode === 'time') return '最新优先（按发布时间倒序）';
    if (S.sortMode === 'authent') return '真实优先（跨源印证/可信来源在前）';
    return '默认（政策 → 产业 → 社会 → 公司）';
  }
  function eventsFiltered() {
    let list = allEvents();
    if (S.evType === 'official') list = list.filter((e) => e.official);
    else if (S.evType !== 'all') list = list.filter((e) => (e.type || e._type) === S.evType);
    return sortEvents(list);
  }
  function renderCause() {
    renderQual();
    let list = eventsFiltered();
    const _selT = S.selTheme ? themeByName(S.selTheme) : null;
    if (_selT && (_selT.newsList || []).length) {
      const _seenT = {};
      list.forEach((e) => { _seenT[(e.title || '').slice(0, 40)] = 1; });
      const _relT = (_selT.newsList || [])
        .filter((n) => !_seenT[(n.title || '').slice(0, 40)])
        .slice(0, 6)
        .map((n) => Object.assign(newsPseudoEvent(n, _selT.name), { _rel: true }));
      list = _relT.concat(list);
    }
    window.__evCache = list;
    const ul = $('#causeList');
    $('#causeFt').textContent = '共 ' + allEvents().length + ' 条变化事件 · 显示 ' + list.length + ' 条 · 排序：' + sortLabel();
    ul.innerHTML = list.map((e, i) => {
      const t = e.type || e._type;
      const tags = (e.tags || []).slice(0, 3).map((x) => '<i>' + esc(x) + '</i>').join('');
      return '<li class="ev-item' + (e._rel ? ' rel' : '') + '" data-i="' + i + '">' +
        '<div class="ln1"><em class="ty ' + (TYPE_CLS[t] || '') + '">' + typeLabel(t) + '</em>' +
        (e.official ? '<i class="ty off">官方</i>' : '') + (e._rel ? '<i class="ty rel">相关</i>' : '') +
        '<span>' + esc((e.time || '').slice(5, 16)) + '</span><span>' + esc((e.source || '').slice(0, 8)) + '</span>' +
        '<span class="heat">热度 ' + (e.heat == null ? '—' : Math.round(e.heat)) + '</span></div>' +
        '<div class="tt">' + esc(e.title) + '</div>' +
        (tags ? '<div class="tags">' + tags + '</div>' : '') +
        '</li>';
    }).join('') || '<li class="chain-empty">无匹配事件</li>';
    ul.querySelectorAll('.ev-item').forEach((el) => {
      el.title = (el.querySelector('.tt') ? el.querySelector('.tt').textContent : '') + '（单击联动，双击看详情）';
      el.addEventListener('click', () => {
        const e = list[+el.dataset.i];
        if (!e) return;
        previewEvent(e);
        pulse(el);
        pulse('.col.right');
        const th = relatedThemes(e)[0];
        const n = eventBenefit(e).length;
        toast(th ? ('已联动：' + th.name + (n ? ' · ' + n + ' 家受益公司' : '')) : '已联动相关新闻与公司');
      });
      el.addEventListener('dblclick', () => {
        const e = list[+el.dataset.i];
        if (e) openNewsModal(e);
      });
    });
    if (S.selTheme) highlightNewsByTheme(S.selTheme);
  }

  /* ---------------- 新闻 ↔ 受益公司联动 ---------------- */
  function eventBenefit(e) {
    let list = (e && e.benefit) || [];
    if (!list.length) {
      const th = relatedThemes(e)[0];
      if (th) list = (th.boardStocks || []).slice(0, 4).map((s) => Object.assign({ theme: th.name }, s));
    }
    return list;
  }
  function previewEvent(e) {
    const th = relatedThemes(e)[0];
    if (th) selectTheme(th.name);
    if (th) {
      S.pinTheme = th.name;
      renderThemes();
      pulse('#quadChart');
      pulse('#themeList');
      const tl = $('#themeList');
      if (tl) tl.scrollTop = 0;
    }
    const list = eventBenefit(e);
    const codes = {};
    list.forEach((b) => { if (b.code) codes[b.code] = 1; });
    $$('#stockList .st').forEach((el) => el.classList.toggle('hl', !!codes[el.dataset.code]));
    const bar = document.getElementById('benefitLink');
    const ttl = document.getElementById('blTitle');
    const bl = document.getElementById('blList');
    const hint = document.getElementById('benHint');
    if (bar && ttl && bl) {
      if (list.length) {
        bar.hidden = false;
        ttl.textContent = '来自这条新闻的受益公司 · ' + list.length + ' 家';
        bl.innerHTML = list.map((b) => {
          const dims = [];
          if (b.close != null) dims.push('价 ' + b.close);
          if (b.ret5 != null) dims.push('<i class="' + cls(b.ret5) + '">5日 ' + pct(b.ret5) + '</i>');
          if (b.ret20 != null) dims.push('<i class="' + cls(b.ret20) + '">20日 ' + pct(b.ret20) + '</i>');
          if (b.amount != null) dims.push('额 ' + money(b.amount));
          if (b.prob != null) dims.push('概率 ' + Number(b.prob).toFixed(0) + '%');
          return '<div class="bl-card" data-code="' + esc(b.code) + '">' +
            '<div class="bl-h"><b>' + esc(b.name || b.code) + '</b><em>' + esc(b.code) + '</em>' +
            (b.theme ? '<span>' + esc(b.theme) + '</span>' : '') +
            (b.chg != null ? '<i class="chg ' + cls(b.chg) + '">' + pct(b.chg) + '</i>' : '') + '</div>' +
            '<div class="bl-m">' + dims.map((x) => '<i>' + x + '</i>').join('') + '</div></div>';
        }).join('');
        $$('#blList .bl-co').forEach((el) => el.addEventListener('click', () => openStockModal(el.dataset.code)));
        if (hint) hint.textContent = '已按新闻高亮 ' + list.length + ' 家 · 单击联动、双击看个股详情';
        const first = document.querySelector('#stockList .st.hl');
        if (first) first.scrollIntoView({ block: 'nearest' });
      } else {
        bar.hidden = true;
      }
    }
  }
  function clearBenefit() {
    const bar = document.getElementById('benefitLink');
    if (bar) bar.hidden = true;
    $$('#stockList .st').forEach((el) => el.classList.remove('hl'));
    $$('#causeList .ev-item').forEach((el) => el.classList.remove('hl'));
    const h = document.getElementById('benHint');
    if (h) h.textContent = '单击新闻/公司联动，双击看详情；「回受益公司」恢复默认列表';
  }
  function highlightNewsByTheme(name) {
    if (!name) { $$('#causeList .ev-item').forEach((el) => el.classList.remove('hl')); return 0; }
    const base = name.replace(/概念|板块|指数/g, '');
    let n = 0, first = null;
    $$('#causeList .ev-item').forEach((el) => {
      const e = window.__evCache && window.__evCache[+el.dataset.i];
      let hit = false;
      if (e) {
        hit = (e.themes || []).some((t) => t === name);
        if (!hit && e.title && (e.title.indexOf(name) >= 0 || (base.length >= 2 && e.title.indexOf(base) >= 0))) hit = true;
      }
      el.classList.toggle('hl', hit);
      if (hit) { n += 1; if (!first) first = el; }
    });
    if (first) first.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    return n;
  }
  function highlightEventsByCode(code, name) {
    if (!code) return;
    let first = null;
    $$('#causeList .ev-item').forEach((el) => {
      const e = window.__evCache && window.__evCache[+el.dataset.i];
      let hit = false;
      if (e) {
        hit = (e.benefit || []).some((b) => b.code === code);
        if (!hit && name && e.title && e.title.indexOf(name) >= 0) hit = true;
      }
      el.classList.toggle('hl', hit);
      if (hit && !first) first = el;
    });
    if (first) first.scrollIntoView({ block: 'nearest' });
  }

  function themeByName(n) { return (D.themes || []).find((t) => t.name === n) || null; }
  function themeMatch(text, limit) {
    const arr = (D.themes || []).filter((t) => t.name && text && text.indexOf(t.name) >= 0);
    return arr.slice(0, limit || 3);
  }

  function relatedThemes(e) {
    const direct = ((e.themes || [])).map(themeByName).filter(Boolean);
    if (direct.length) return direct.slice(0, 3);
    const txt = e.title || '';
    const byName = (D.themes || []).filter((t) => t.name && txt.indexOf(t.name) >= 0);
    if (byName.length) return byName.slice(0, 3);
    const byBoard = (D.themes || []).filter((t) => t.board && t.board.name && txt.indexOf(t.board.name) >= 0);
    if (byBoard.length) return byBoard.slice(0, 3);
    const t = e.type || e._type;
    // v7.5：标题/摘要里出现某题材成分股名称时，反向关联到该题材（公司新闻常用）
    const byStock = (D.themes || []).filter((th) => themeAnyStocks(th, 40).some((s) => s && s.name && s.name.length >= 3 && txt.indexOf(s.name) >= 0));
    if (byStock.length) { byStock.sort((a, b) => (b.prob || 0) - (a.prob || 0)); return byStock.slice(0, 3); }
    if (t === 'policy' || e.official) {
      const hint = ['金融', '证券', '银行', '地产', '基建', '消费', '汽车', '新能源', '光伏', '储能', '半导体', '人工智能'];
      const c = (D.themes || []).filter((x) => hint.some((h) => x.name.indexOf(h) >= 0));
      c.sort((a, b) => (b.prob || 0) - (a.prob || 0));
      return c.slice(0, 3);
    }
    return [];
  }

  function themeAnyStocks(t, n) {
    if (!t) return [];
    const out = [], seen = {};
    const push = (arr) => (arr || []).forEach((s) => {
      if (s && s.code && !seen[s.code]) { seen[s.code] = 1; out.push(s); }
    });
    push(t.boardStocks);
    push(t.stockList);
    const cs = t.chainStocks || {};
    ['上游', '中游', '下游'].forEach((k) => push(cs[k]));
    return out.slice(0, n || 8);
  }

  /* ---------------- 新闻弹窗 ---------------- */
  function triBars(e) {
    const rows = [['权威', e.auth], ['及时', e.timeliness], ['真实', e.authent]];
    return '<div class="nw-tri">' + rows.map(([k, v]) =>
      '<div><div class="lb"><span>' + k + '</span><b>' + (v == null ? '—' : Math.round(v * 100)) + '</b></div>' +
      '<div class="bar"><i style="width:' + Math.round(clamp(v || 0, 0, 1) * 100) + '%"></i></div></div>').join('') + '</div>';
  }
  function benefitHtml(list) {
    if (!list || !list.length) return '<div class="nw-empty">暂无自动匹配的受益公司，可在题材详情里查看全部成分股。</div>';
    return '<div class="nw-ben">' + list.map((b) =>
      '<div class="co" data-code="' + esc(b.code) + '"><b>' + esc(b.name || b.code) + '</b><em>' + esc(b.code) + '</em>' +
      '<span class="chg ' + cls(b.chg) + '">' + pct(b.chg) + '</span></div>').join('') + '</div>';
  }
  function stockQuote(code) {
    let hit = null;
    (D.stocks || []).forEach((s) => { if (!hit && s.code === code) hit = s; });
    if (!hit) {
      (D.themes || []).forEach((t) => {
        if (hit) return;
        ['boardStocks', 'stockList'].forEach((k) => (t[k] || []).forEach((s) => { if (!hit && s.code === code) hit = Object.assign({ theme: t.name }, s); }));
        const cs = t.chainStocks || {};
        ['上游', '中游', '下游'].forEach((k) => (cs[k] || []).forEach((s) => { if (!hit && s.code === code) hit = Object.assign({ theme: t.name }, s); }));
      });
    }
    return hit;
  }
  function themeChipsHtml(themes) {
    return themes.length
      ? '<div class="nw-themes">' + themes.map((th) => '<span data-th="' + esc(th.name) + '">' + esc(th.name) + '<b>' + Math.round((th.prob || 0) * 100) + '%</b></span>').join('') + '</div>'
      : '<div class="nw-empty">未匹配到题材（新闻可能偏宏观或非产业链相关）</div>';
  }
  function chainHtmlFor(top) {
    if (!top) return '<div class="nw-empty">该新闻未匹配到题材</div>';
    const c = top.chain || {};
    const cs = top.chainStocks || {};
    const col = (side, key) => {
      const kws = (c[key] || []).slice(0, 4).join(' / ');
      const cos = (cs[side] || []).slice(0, 3).map((x) => x.name || x.code).join('、');
      return '<div><b>' + side + '</b>：' + (kws || '—') + (cos ? '（' + esc(cos) + '）' : '') + '</div>';
    };
    return '<div class="nw-chain">' + col('上游', 'up') + col('中游', 'mid') + col('下游', 'down') + '</div>';
  }
  function newsBenefitHtml(list) {
    if (!list || !list.length) return '<div class="nw-empty">暂无自动匹配的受益公司，可在题材详情里查看全部成分股。</div>';
    return '<div class="nw-ben">' + list.map((b) =>
      '<div class="co" data-code="' + esc(b.code) + '"><b>' + esc(b.name || b.code) + '</b><em>' + esc(b.code) + '</em>' +
      (b.chg == null ? '' : '<span class="chg ' + cls(b.chg) + '">' + pct(b.chg) + '</span>') + '</div>').join('') + '</div>';
  }
  const TYPE_TEXT = { policy: '政策', industry: '产业', social: '社会', company: '公司', none: '一般资讯' };
  function newsLogicHtml(e, themes) {
    const t = e.type || e._type || 'none';
    const top = themes[0] || null;
    const ths = themes.map((x) => x.name).slice(0, 3).join(' / ') || '—';
    const chg = e.change == null ? null : Math.round(e.change * 100);
    const heat = e.heat == null ? null : Math.round(e.heat);
    const tags = (e.tags || []).join('、') || '—';
    const chain = top ? (top.chain || {}) : {};
    const up = (chain.up || []).slice(0, 3).join('、') || '—';
    const mid = (chain.mid || []).slice(0, 3).join('、') || '—';
    const down = (chain.down || []).slice(0, 3).join('、') || '—';
    const cos = (top && themeAnyStocks(top, 3) || []).map((s) => s.name).filter(Boolean).join('、') || '—';
    return '<ol class="nw-logic">' +
      '<li><b>事实层</b>：这是一条「' + TYPE_TEXT[t] + '」类资讯' + (e.official ? '（官方第一手）' : (e.source ? '（来源 ' + esc(e.source) + '）' : '')) +
      (chg == null ? '' : '，变化强度 ' + chg + '/100') + (heat == null ? '' : '，新闻热度 ' + heat) + '；标签：' + esc(tags) + '。</li>' +
      '<li><b>变化层</b>：它改变的不是情绪，而是' + (t === 'policy' ? '规则与成本（补贴/限制/审批会直接改变行业供需与利润分配）' :
        t === 'social' ? '需求侧的形成条件（人口、收入、消费与医保等长期变量，兑现慢但持续）' :
        t === 'company' ? '单个公司的订单、治理或资本动作（影响集中在该公司及其供应链）' :
        '供给与竞争格局（扩产、技术迭代、价格战会重排份额）') + '。</li>' +
      '<li><b>传导层</b>：产业链「' + esc(up) + ' → ' + esc(mid) + ' → ' + esc(down) + '」。' +
      (top ? '题材「' + esc(top.name) + '」位于传导链的承接位置，' : '') +
      '越靠近上游材料/设备，业绩弹性越大但周期也越早；越靠近下游应用，兑现更慢但持续性更强。</li>' +
      '<li><b>受益层</b>：优先看订单/产能/客户能直接对应到这条新闻的公司（如 ' + esc(cos) + '），而非只沾题材名的公司。</li>' +
      '<li><b>验证层</b>：后续跟踪该板块成交额与量能比是否放大、涨停/连板是否出现、龙头是否持续强于指数；若只涨一天、成交额不放大，多是情绪脉冲而非产业变化。</li>' +
      '</ol>';
  }
  function newsPseudoEvent(n, themeName) {
    const q = D.newsQuality || {};
    return { title: n.title, time: n.time, source: n.source, type: 'industry', _type: 'industry',
             change: null, tags: [], themes: [themeName], official: false, link: n.link || '',
             summary: n.summary || '', heat: n.weight != null ? Math.round(n.weight * 100) : null,
             auth: n.weight != null ? Math.min(0.95, Number(n.weight)) : (q.authority || null),
             timeliness: q.timeliness || null, authent: q.authenticity || null };
  }
  function bindNewsClicks() {
    $$('#nwThemes [data-th]').forEach((el) => el.addEventListener('click', () => { closeAll(); selectTheme(el.dataset.th); }));
    $$('#nwBen .co').forEach((el) => el.addEventListener('click', () => { closeAll(); openStockModal(el.dataset.code); }));
    $$('#nwAiBox [data-th]').forEach((el) => el.addEventListener('click', () => { closeAll(); selectTheme(el.dataset.th); }));
    $$('#nwAiBox [data-code]').forEach((el) => el.addEventListener('click', () => { closeAll(); openStockModal(el.dataset.code); }));
  }
  function applyNewsAi(e, out) {
    const nm = stockNameMap();
    const aiThemes = (out.themes || []).map((x) => (D.themes || []).find((t) => t.name === x.name)).filter(Boolean);
    const aiStocks = (out.stocks || []).map((x) => { const q = stockQuote(x.code) || {}; return Object.assign({ code: x.code, name: nm[x.code] || q.name || x.code }, q); });
    const rel = aiThemes.length ? aiThemes : relatedThemes(e);
    const the = document.getElementById('nwThemes');
    if (the && rel.length) the.innerHTML = themeChipsHtml(rel);
    const ch = document.getElementById('nwChain');
    if (ch && rel[0]) ch.innerHTML = chainHtmlFor(rel[0]);
    const ben = document.getElementById('nwBen');
    if (ben && aiStocks.length) ben.innerHTML = newsBenefitHtml(aiStocks);
    const logic = document.getElementById('nwLogic');
    if (logic && out.logic) logic.insertAdjacentHTML('beforeend', '<div class="nw-ai-logic"><b>AI 传导逻辑</b>：' + esc(out.logic) + '</div>');
    bindNewsClicks();
  }

  function openNewsModal(e) {
    if (!e) return;
    const t = e.type || e._type || 'none';
    const themes = relatedThemes(e);
    const top = themes[0];
    let benefit = e.benefit || [];
    if (!benefit.length && top) benefit = themeAnyStocks(top, 6).map((s) => Object.assign({ theme: top.name }, s));
    $('#nwTitle').textContent = e.title || '新闻';
    $('#nwBadges').innerHTML = '<em class="ty ' + (TYPE_CLS[t] || '') + '" style="font-style:normal;padding:1px 8px;border-radius:10px;border:1px solid var(--line)">' + typeLabel(t) + '</em>' +
      (e.official ? '<em style="font-style:normal;color:var(--gold)">官方</em>' : '') +
      '<em style="font-style:normal;color:#ffb46a">新闻热度 ' + (e.heat == null ? '—' : Math.round(e.heat)) + ' / ' + heatLabel(e.heat) + '</em>';
    const chainHtml = top ? (function () {
      const c = top.chain || {};
      const cs = top.chainStocks || {};
      const col = (side, key) => {
        const kws = (c[key] || []).slice(0, 4).join(' / ');
        const cos = (cs[side] || []).slice(0, 3).map((x) => x.name || x.code).join('、');
        return '<div><b>' + side + '</b>：' + (kws || '—') + (cos ? '（' + esc(cos) + '）' : '') + '</div>';
      };
      return '<div class="nw-chain">' + col('上游', 'up') + col('中游', 'mid') + col('下游', 'down') + '</div>';
    })() : '<div class="nw-empty">该新闻未匹配到题材</div>';
    $('#nwBody').innerHTML =
      '<div class="nw-meta"><span>来源 <b>' + esc(e.source || '—') + '</b></span><span>时间 <b>' + esc(e.time || '—') + '</b></span>' +
      '<span>变化强度 <b>' + (e.change == null ? '—' : (e.change * 100).toFixed(0)) + '</b></span>' +
      '<span>类型 <b>' + typeLabel(t) + '</b></span>' +
      (e.link ? '<span><a href="' + esc(e.link) + '" target="_blank" rel="noopener">原文链接 ↗</a></span>' : '') + '</div>' +
      (e.tags && e.tags.length ? '<div class="nw-sec"><h4>变化标签</h4><div class="tag-row">' + e.tags.map((x) => '<span class="chip">' + esc(x) + '</span>').join('') + '</div></div>' : '') +
      '<div class="nw-sec"><h4>新闻质量三性 <small>权威 / 及时 / 真实</small></h4>' + triBars(e) + '</div>' +
      '<div class="nw-sec"><h4>对应题材榜 <small>催生主线概率</small></h4><div id="nwThemes">' + themeChipsHtml(themes) + '</div></div>' +
      '<div class="nw-sec"><h4>产业链（供应链）<small>' + (top ? esc(top.name) : '') + '</small></h4><div id="nwChain">' + chainHtml + '</div></div>' +
      '<div class="nw-sec"><h4>AI 关联题材与个股 <small>解读：新闻 → 题材 → 个股</small></h4>' +
      '<div class="nw-ai" id="nwAiBox">' + newsAiFallback(e) + '</div>' +
      '<div class="th-ai-ft"><button class="mini-btn" id="btnNwAi">AI 关联解读</button><span class="dim" id="nwAiSt"></span></div></div>' +
      '<div class="nw-sec"><h4>受益公司 <small>产业链 / 板块成分 / 新闻匹配</small></h4><div id="nwBen">' + newsBenefitHtml(benefit) + '</div></div>' +
      '<div class="nw-sec"><h4>怎么读这条新闻 <small>底层逻辑：事实 → 变化 → 传导 → 受益 → 验证</small></h4><div id="nwLogic">' + newsLogicHtml(e, themes) + '</div></div>';
    $('#modalNews').hidden = false;
    bindNewsClicks();
    const bAi = document.getElementById('btnNwAi');
    if (bAi) bAi.addEventListener('click', () => genNewsAi(e));
  }

  /* ---------- 新闻 AI 关联：新闻 → 题材 → 个股 ---------- */
  const NW_AI_KEY = 'nw_ai_v1';
  function stockNameMap() {
    const m = {};
    (D.stocks || []).forEach((s) => { if (s && s.code) m[s.code] = s.name; });
    (D.themes || []).forEach((t) => {
      ['boardStocks', 'stockList'].forEach((k) => (t[k] || []).forEach((s) => { if (s && s.code && !m[s.code]) m[s.code] = s.name; }));
      const cs = t.chainStocks || {};
      Object.keys(cs).forEach((k) => (cs[k] || []).forEach((s) => { if (s && s.code && !m[s.code]) m[s.code] = s.name; }));
    });
    return m;
  }
  function newsAiCandidates(e) {
    const rel = relatedThemes(e);
    const names = rel.map((t) => t.name);
    const top = (D.themes || []).slice().sort((a, b) => (b.prob || 0) - (a.prob || 0)).slice(0, 20);
    top.forEach((t) => { if (names.length < 28 && names.indexOf(t.name) < 0) names.push(t.name); });
    const codeSet = {};
    (e.benefit || []).forEach((b) => { if (b && b.code) codeSet[b.code] = 1; });
    rel.forEach((t) => themeAnyStocks(t, 10).forEach((s) => { if (s && s.code) codeSet[s.code] = 1; }));
    top.forEach((t) => themeAnyStocks(t, 3).forEach((s) => { if (s && s.code && Object.keys(codeSet).length < 48) codeSet[s.code] = 1; }));
    const nm = stockNameMap();
    const stocks = Object.keys(codeSet).slice(0, 40).map((c) => ({ code: c, name: nm[c] || c }));
    return { themes: names, stocks };
  }
  function newsAiFallback(e) {
    const ths = relatedThemes(e);
    const nm = stockNameMap();
    let cos = (e.benefit || []).slice(0, 8);
    if (!cos.length && ths[0]) cos = themeAnyStocks(ths[0], 6);
    if (!cos.length && ths[1]) cos = themeAnyStocks(ths[1], 6);
    const tHtml = ths.length
      ? ths.map((t) => '<span class="ai-chip" data-th="' + esc(t.name) + '">' + esc(t.name) + ' <b>' + Math.round((t.prob || 0) * 100) + '%</b></span>').join('')
      : '<span class="dim">规则未能匹配题材，可点右侧 AI 关联解读</span>';
    const cHtml = cos.length
      ? cos.map((x) => '<span class="ai-chip" data-code="' + esc(x.code) + '">' + esc(x.name || nm[x.code] || x.code) + ' <b>' + pct(x.chg) + '</b></span>').join('')
      : '<span class="dim">暂无候选个股</span>';
    return '<div class="ai-grp"><div class="ai-grp-h">题材</div><div class="ai-chips">' + tHtml + '</div></div>' +
      '<div class="ai-grp"><div class="ai-grp-h">个股</div><div class="ai-chips">' + cHtml + '</div></div>' +
      '<div class="th-ai-note">规则版关联；点「AI 关联解读」可用 DeepSeek 生成关联理由。</div>';
  }
  function aiCacheGet(k) { try { const all = JSON.parse(localStorage.getItem(NW_AI_KEY) || '{}'); return all[k]; } catch (e) { return null; } }
  function aiCacheSet(k, v) { try { const all = JSON.parse(localStorage.getItem(NW_AI_KEY) || '{}'); all[k] = v; const ks = Object.keys(all); if (ks.length > 120) delete all[ks[0]]; localStorage.setItem(NW_AI_KEY, JSON.stringify(all)); } catch (e) {} }
  async function genNewsAi(e) {
    const box = document.getElementById('nwAiBox');
    const st = document.getElementById('nwAiSt');
    if (!box) return;
    const key = (aiCfg().key || '').trim();
    if (!key) { if (st) st.textContent = '未配置 DeepSeek Key，已显示规则版'; return; }
    const cand = newsAiCandidates(e);
    const cacheKey = (e.title || '') + '|' + (e.time || '');
    const cached = aiCacheGet(cacheKey);
    if (cached) { renderNewsAiResult(box, cached); applyNewsAi(e, cached); if (st) st.textContent = '已加载缓存'; return; }
    if (st) st.textContent = 'AI 关联中…';
    box.innerHTML = '<div class="ai-loading">正在解读新闻与题材、个股的关联…</div>';
    const sys = '你是 A 股题材研究分析师。基于用户给出的结构化数据，按五层底层逻辑用中文输出：①事实层（新闻发生了什么、来源/时间/类型/标签）；②变化层（它改变的是规则与成本、需求形成条件、供给与竞争格局，还是单公司订单/治理/资本动作）；③传导层（沿产业链上游→中游→下游如何传导，该题材处在哪一环，弹性与兑现节奏）；④受益层（为什么这些公司受益：业务、环节、订单/产能对应关系，优先直接对应的公司）；⑤验证层（后续看成交额/量能比、涨停连板、龙头相对强弱来证实或证伪）。每层 2-3 句，用 ①②③④⑤ 开头，纯文本，只用给定数据，不确定写“数据未给出”，不要编造公司与数字，不给买卖建议，最后一行以“AI 传导逻辑：”开头用一句话总结新闻→环节→公司。';
    try {
      const ac = new AbortController(); const timer = setTimeout(() => ac.abort(), 90000);
      const resp = await fetch((aiCfg().base || 'https://api.deepseek.com').replace(/\/+$/, '') + '/chat/completions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + key },
        body: JSON.stringify({ model: aiCfg().model || 'deepseek-chat', temperature: 0.3, max_tokens: 700, messages: [{ role: 'system', content: sys }, { role: 'user', content: JSON.stringify(payload) }] }),
        signal: ac.signal
      });
      clearTimeout(timer);
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const jr = await resp.json();
      const txt = ((((jr.choices || [])[0] || {}).message || {}).content || '').trim();
      const mm = txt.match(/\{[\s\S]*\}/);
      if (!mm) throw new Error('返回不是 JSON');
      const out = JSON.parse(mm[0]);
      aiCacheSet(cacheKey, out);
      renderNewsAiResult(box, out);
      applyNewsAi(e, out);
      if (st) st.textContent = 'AI 关联完成，已同步题材/产业链/受益公司';
    } catch (err) {
      box.innerHTML = newsAiFallback(e) + '<div class="th-ai-note">AI 失败（' + esc((err && err.message) || 'error') + '），已回退规则版。</div>';
      if (st) st.textContent = '已回退规则版';
    }
  }
  function renderNewsAiResult(box, out) {
    const nm = stockNameMap();
    const ths = (out.themes || []).filter((x) => x && x.name);
    const cos = (out.stocks || []).filter((x) => x && x.code);
    const tHtml = ths.length ? ths.map((x) => '<span class="ai-chip" data-th="' + esc(x.name) + '" title="' + esc(x.reason || '') + '">' + esc(x.name) + '</span>').join('') : '<span class="dim">AI 未给出题材</span>';
    const cHtml = cos.length ? cos.map((x) => '<span class="ai-chip" data-code="' + esc(x.code) + '" title="' + esc(x.reason || '') + '">' + esc(nm[x.code] || x.code) + '</span>').join('') : '<span class="dim">AI 未给出个股</span>';
    box.innerHTML = '<div class="ai-grp"><div class="ai-grp-h">题材（AI）</div><div class="ai-chips">' + tHtml + '</div></div>' +
      '<div class="ai-grp"><div class="ai-grp-h">个股（AI）</div><div class="ai-chips">' + cHtml + '</div></div>' +
      (out.logic ? '<div class="th-ai-note">传导逻辑：' + esc(out.logic) + '</div>' : '');
    $$('#nwAiBox [data-th]').forEach((el) => el.addEventListener('click', () => { closeAll(); selectTheme(el.dataset.th); }));
    $$('#nwAiBox [data-code]').forEach((el) => el.addEventListener('click', () => { closeAll(); openStockModal(el.dataset.code); }));
  }

  /* ---------------- 图表周期标注（KNN 四类中心 + 顺时针圆 + 市场阶段） ---------------- */
  const QCN = { 主线: 'main', 潜伏: 'latent', 拥挤: 'crowded', 冷门: 'cold' };
  function cycleOf() { return (D && D.cycle) || null; }
  function knnChip(t) {
    const cy = cycleOf();
    if (!cy || !cy.centers || !cy.knnMap) return '';
    const hit = cy.knnMap[t.name];
    if (!hit || !hit.quad || hit.quad === t.quad) return '';
    return ' <i class="knn" title="KNN(k=' + cy.k + ') 判定">KNN:' + esc(hit.quad) + '</i>';
  }
  function drawCycleOverlay() {
    const cy = cycleOf();
    const box = document.getElementById('quadAnnot');
    const c = charts['quadChart'];
    if (!box || !c) return;
    if (!cy) { box.innerHTML = ''; return; }
    // 容器隐藏/宽度异常时不要画，否则 convertToPixel 会算出左侧 0 附近的坐标
    if (!c.getWidth() || c.getWidth() < 120 || !c.getHeight()) { box.innerHTML = ''; return; }
    box.innerHTML = '';
    const px = (x, y) => {
      try { return c.convertToPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [x, y]); } catch (e) { return null; }
    };
    let html = '';
    ['主线', '潜伏', '拥挤', '冷门'].forEach((q) => {
      const ce = cy.centers && cy.centers[q];
      if (!ce) return;
      const p = px(ce.x, ce.y);
      if (!p) return;
      html += '<div class="orbit ' + (QCN[q] || '') + '" style="left:' + p[0] + 'px;top:' + p[1] + 'px">' +
        '<div class="ring"></div><div class="kick">↻</div>' +
        '<div class="ol"><b>' + q + '</b> ' + ce.count + '</div></div>';
    });
    const mk = cy.market;
    if (mk) {
      const p = px(mk.x, mk.y);
      if (p) html += '<div class="mkt" style="left:' + p[0] + 'px;top:' + p[1] + 'px"><span>阶段 ' + esc(mk.knn) + '</span></div>';
    }
    const cn = cy.centers || {};
    [['主线', 93, 95], ['潜伏', 7, 95], ['拥挤', 93, 5], ['冷门', 7, 5]].forEach(([q, x, y]) => {
      const p = px(x, y);
      if (!p) return;
      const ce = cn[q] || {};
      html += '<div class="qnote ' + (QCN[q] || '') + '" style="left:' + p[0] + 'px;top:' + p[1] + 'px">' + q +
        '<small>' + (ce.count == null ? '' : ce.count + ' 个 · 均值 ' + Math.round(ce.x) + '/' + Math.round(ce.y)) + '</small></div>';
    });
    const knnMap = cy.knnMap || {};
    const MCOL = { 主线: '#ff5c5c', 潜伏: '#8f7dff', 拥挤: '#ff8a4c', 冷门: '#7c92ad' };
    const arw = (a, b, color) => {
      if (!a || !b) return '';
      const dx = b[0] - a[0], dy = b[1] - a[1];
      const len = Math.sqrt(dx * dx + dy * dy);
      if (len < 22) return '';
      const ang = Math.atan2(dy, dx) * 180 / Math.PI;
      const off = 8;
      const L = Math.min(30, len - off - 10);
      const sx = a[0] + Math.cos(ang * Math.PI / 180) * off;
      const sy = a[1] + Math.sin(ang * Math.PI / 180) * off;
      return '<div class="mv" style="left:' + sx.toFixed(1) + 'px;top:' + sy.toFixed(1) + 'px;width:' + L.toFixed(1) + 'px;transform:rotate(' + ang.toFixed(1) + 'deg);--mc:' + color + ';--len:' + L.toFixed(1) + '"><i></i><b></b></div>';
    };
    const ROT = ['潜伏', '主线', '拥挤', '冷门'];
    const SEL = {};
    (D.themes || []).forEach((t) => {
      const hit = knnMap[t.name];
      const q = (hit && hit.quad) || t.quad;
      if (!SEL[q]) SEL[q] = [];
      if (SEL[q].length < 6) SEL[q].push(t);
    });
    Object.keys(SEL).forEach((q) => {
      SEL[q].forEach((t) => {
        const a = px(t.fund, (t.prob || 0) * 100);
        let ce = (cy.centers || {})[q];
        if (!ce) return;
        let b = px(ce.x, ce.y);
        if (a && b) {
          const d0 = Math.hypot(b[0] - a[0], b[1] - a[1]);
          if (d0 < 24) {
            const nq = ROT[(ROT.indexOf(q) + 1) % 4];
            const ce2 = (cy.centers || {})[nq];
            const b2 = ce2 ? px(ce2.x, ce2.y) : null;
            if (b2) { b = b2; ce = ce2; }
          }
        }
        html += arw(a, b, MCOL[q] || '#ff5c5c');
      });
    });
    box.innerHTML = html;
    const phase = document.getElementById('quadPhase');
    if (phase && mk) {
      phase.innerHTML = 'KNN(k=' + cy.k + ') · 阶段 <b>' + esc(mk.knn) + '</b> → 下一阶段 <b>' + esc(mk.nextPhase) +
        '</b> · 近 ' + cy.trail.length + ' 日质心 <b>' + esc(mk.direction) + '</b>（Δ' + (mk.angleDelta > 0 ? '+' : '') + mk.angleDelta + '°）· 样本 ' + cy.train;
    }
  }

  /* ---------------- 中间：题材榜 ---------------- */
  function renderThemes() {
    const box = $('#quadChart');
    const th = (D.themes || []).slice(0, 80);
    const c = chart(box);
    if (c) {
      const data = th.map((t) => {
        const it = { name: t.name, value: [t.fund, t.prob * 100, t.news || 0, t.quad || ''], raw: t };
        if (S.pinTheme && t.name === S.pinTheme) {
          it.symbolSize = 34;
          it.itemStyle = { borderColor: '#ffffff', borderWidth: 2, shadowBlur: 14, shadowColor: 'rgba(140,215,255,.95)' };
          it.label = { show: true, position: 'top', formatter: t.name, color: '#ffffff', fontSize: 10 };
        }
        return it;
      });
      c.setOption({
        grid: { left: 34, right: 12, top: 14, bottom: 26 },
        xAxis: { min: 0, max: 100, name: '资金(成交额代理)', nameLocation: 'end', nameTextStyle: { color: '#7f93ad', fontSize: 9 }, axisLabel: { color: '#7f93ad', fontSize: 9 }, splitLine: { lineStyle: { color: 'rgba(33,48,72,.5)' } } },
        yAxis: { min: 0, max: 100, name: '催生概率', nameTextStyle: { color: '#7f93ad', fontSize: 9 }, axisLabel: { color: '#7f93ad', fontSize: 9, formatter: '{value}%' }, splitLine: { lineStyle: { color: 'rgba(33,48,72,.5)' } } },
        tooltip: {
          backgroundColor: 'rgba(10,17,30,.95)', borderColor: '#26425f', textStyle: { color: '#dbe8f7', fontSize: 11 },
          formatter: (p) => p.data.name + '<br>概率 ' + p.value[1].toFixed(0) + '% · 资金 ' + p.value[0].toFixed(0) + '<br>象限 ' + (p.data.raw.quad || '—') + ' · 资金 ' + p.value[0].toFixed(0) + ' · 新闻 ' + (p.value[2] | 0) + ' 条'
        },
        series: [{
          type: 'scatter',
          data: (D.cycle && D.cycle.market ? [{ value: [D.cycle.market.x, D.cycle.market.y], name: '市场质心' }] : []),
          symbol: 'star', symbolSize: 18, z: 6,
          itemStyle: { color: '#ffd77a', borderColor: 'rgba(255,215,122,.4)' },
          label: { show: true, formatter: '市场质心', position: 'right', color: '#ffd77a', fontSize: 9 },
          tooltip: { formatter: () => '市场质心（前 30 题材按概率加权）' }
        }, {
          type: 'scatter',
          data: data,
          symbolSize: (v) => 5 + (v[0] || 0) * 0.09 + (v[1] || 0) * 0.11,
          itemStyle: {
            color: (p) => ({ 主线: '#ff5c5c', 潜伏: '#8f7dff', 拥挤: '#ff8a4c', 冷门: '#7c92ad' }[p.data.raw.quad] || '#7c92ad'),
            opacity: 0.88, borderColor: 'rgba(255,255,255,.25)'
          },
          emphasis: { scale: 1.35, label: { show: true, formatter: (p) => p.data.name, color: '#fff', fontSize: 10 } },
          label: { show: false },
          markArea: {
            silent: true,
            itemStyle: { opacity: 0.05 },
            data: [
              [{ xAxis: 50, yAxis: 50, itemStyle: { color: '#ff5c5c' } }, { xAxis: 100, yAxis: 100 }],
              [{ xAxis: 0, yAxis: 50, itemStyle: { color: '#8f7dff' } }, { xAxis: 50, yAxis: 100 }],
              [{ xAxis: 50, yAxis: 0, itemStyle: { color: '#ff8a4c' } }, { xAxis: 100, yAxis: 50 }],
              [{ xAxis: 0, yAxis: 0, itemStyle: { color: '#7c92ad' } }, { xAxis: 50, yAxis: 50 }]
            ]
          }
        }]
      });
      c.off('click');
      if (box.__dblH) box.removeEventListener('dblclick', box.__dblH);
      box.__dblH = (ev) => {
        const rect = box.getBoundingClientRect();
        const mx = ev.clientX - rect.left, my = ev.clientY - rect.top;
        let pt = null;
        try { pt = c.convertFromPixel({ xAxisIndex: 0, yAxisIndex: 0 }, [mx, my]); } catch (e) { pt = null; }
        if (!pt || pt[0] == null || pt[1] == null) return;
        let best = null, bd = 1e9;
        th.forEach((t) => {
          const dx = (t.fund || 0) - pt[0], dy = (t.prob || 0) * 100 - pt[1];
          const d = Math.sqrt(dx * dx + dy * dy);
          if (d < bd) { bd = d; best = t; }
        });
        if (best && bd < 5) { ev.preventDefault(); openThemeModal(best.name); }
      };
      box.addEventListener('dblclick', box.__dblH);
      let lastPt = { name: null, ts: 0 };
      c.on('click', (p) => {
        if (p.seriesIndex !== 1) return;
        const t = th[p.dataIndex];
        if (!t) return;
        const now = Date.now();
        if (lastPt.name === t.name && now - lastPt.ts < 360) {
          lastPt = { name: null, ts: 0 };
          openThemeModal(t.name);
          return;
        }
        lastPt = { name: t.name, ts: now };
        selectTheme(t.name);
        toast('已选中：' + t.name + '（双击看图详情）');
      });
      setTimeout(drawCycleOverlay, 60);
    }
    const ordered = th.slice();
    if (S.pinTheme) {
      const pi = ordered.findIndex((x) => x.name === S.pinTheme);
      if (pi > 0) ordered.unshift(ordered.splice(pi, 1)[0]);
    }
    const show = (S.themeAll ? ordered : ordered.slice(0, 25));
    $('#themeHd').innerHTML = '共 ' + th.length + ' 个题材 · 按催生主线概率排序' + (S.themeAll ? '' : '（Top 25）');
    $('#themeList').innerHTML = show.map((t, i) => {
      const q = QUAD[t.quad] || 'cold';
      const d = t.rankDelta || 0;
      const delta = d === 0 ? '<small class="delta">·</small>' : '<small class="delta ' + (d > 0 ? 'up' : 'down') + '">' + (d > 0 ? '▲' : '▼') + Math.abs(d) + '</small>';
      return '<li class="th' + (t.name === S.selTheme ? ' sel' : '') + (S.pinTheme === t.name ? ' pin' : '') + '" data-name="' + esc(t.name) + '">' +
        '<span class="no">' + String(i + 1).padStart(2, '0') + '</span>' +
        '<span class="nm">' + (S.pinTheme === t.name ? '<span class="lg pin">催化</span> ' : '') + esc(t.name) + ' <span class="lg ' + q + '">' + esc(t.quad || '') + '</span>' +
        (knnChip(t) || '') + delta + '</span>' +
        '<span class="bar"><i style="width:' + Math.round((t.prob || 0) * 100) + '%"></i></span>' +
        '<span class="pc">' + Math.round((t.prob || 0) * 100) + '%</span>' +
        '<span class="q dim fund-link" data-name="' + esc(t.name) + '" title="点击查看成交额趋势">资金 ' + Math.round(t.fund || 0) + ' ▸</span></li>';
    }).join('');
    $('#themeFt').innerHTML = '箭头 = 各点向最近质心的移动方向 · 概率 = 截面校准后的相对概率（0.05 + 0.90×排名分位）；原始分与分项见题材弹窗 · <a href="javascript:void 0" id="btnThemeAll">' + (S.themeAll ? '收起' : '展开全部') + '</a>';
    const ta = $('#btnThemeAll');
    if (ta) ta.addEventListener('click', () => { S.themeAll = !S.themeAll; renderThemes(); });
    $$('#themeList .th').forEach((el) => {
      el.addEventListener('click', (ev) => { if (ev.target.closest('.fund-link')) return; selectTheme(el.dataset.name); });
      el.addEventListener('dblclick', (ev) => { if (ev.target.closest('.fund-link')) return; ev.preventDefault(); openThemeModal(el.dataset.name); });
      el.addEventListener('mouseenter', () => { const cc = charts['quadChart']; if (cc) { const idx = th.findIndex((x) => x.name === el.dataset.name); if (idx >= 0) cc.dispatchAction({ type: 'highlight', seriesIndex: 1, dataIndex: idx }); } });
      el.addEventListener('mouseleave', () => { const cc = charts['quadChart']; if (cc) { cc.dispatchAction({ type: 'downplay', seriesIndex: 1 }); } });
    });
  }

  function paintSel() {
    $$('#themeList .th').forEach((el) => el.classList.toggle('sel', el.dataset.name === S.selTheme));
  }
  function selectTheme(name) {
    const hadPin = !!S.pinTheme;
    S.pinTheme = null;
    S.selTheme = name;
    const tb = $('#btnTopTheme'); if (tb) tb.textContent = '回受益公司';
    const t = themeByName(name);
    if (t) S.chainTheme = name;
    paintSel();
    renderStocks();
    renderFundMini();
    renderCause();
    const nNews = highlightNewsByTheme(name);
    clearBenefit();
    highlightNewsByTheme(name);
    if (t) S.chainTheme = name;
    pulse('.col.right');
    if (nNews) {
      pulse('.col.cause');
      toast('已联动：「' + name + '」' + nNews + ' 条催化新闻');
    } else {
      toast('已选中：' + name + ' · 暂无催化新闻');
    }
    if (hadPin) renderThemes();
  }

  /* ---------------- 右侧：受益公司 ---------------- */
  let MET = null;
  function metricsMap() {
    if (MET) return MET;
    MET = {};
    (D.stocks || []).forEach((s) => { if (s && s.code && !MET[s.code]) MET[s.code] = s; });
    (D.themes || []).forEach((t) => {
      (t.boardStocks || []).forEach((s) => { if (s && s.code && !MET[s.code]) MET[s.code] = s; });
      (t.stockList || []).forEach((s) => { if (s && s.code && !MET[s.code]) MET[s.code] = s; });
      (t.chainStocks ? Object.values(t.chainStocks) : []).forEach((arr) => {
        (arr || []).forEach((s) => { if (s && s.code && !MET[s.code]) MET[s.code] = s; });
      });
    });
    return MET;
  }

  function prob100(p) { return p == null ? null : (p > 1 ? p : p * 100); }
  function newsBenefit() {
    const m = new Map();
    Object.values(D.events || {}).forEach((arr) => (arr || []).forEach((ev) => {
      (ev.benefit || []).forEach((b) => {
        if (!b || !b.code) return;
        const cur = m.get(b.code);
        if (!cur || (b.prob || 0) > (cur.prob || 0)) m.set(b.code, b);
      });
    }));
    return [...m.values()].sort((a, b) => (b.prob || 0) - (a.prob || 0) || (b.amount || 0) - (a.amount || 0));
  }
  function eventsWithBenefit() {
    let n = 0;
    Object.values(D.events || {}).forEach((arr) => (arr || []).forEach((ev) => { if ((ev.benefit || []).length) n++; }));
    return n;
  }
  function stockCards(list, probOf, themeOf) {
    const MET2 = metricsMap();
    return list.map((si) => {
      const s = Object.assign({}, MET2[si.code] || {}, si);
      const p = probOf(s);
      const th = themeOf(s);
      const sc = s.score == null ? '' : ('受益分 ' + (s.score * 100).toFixed(1));
      const dims = [
        { t: '价 ' + (s.close == null ? '—' : s.close) },
        { t: '5日 ' + pct(s.ret5), c: cls(s.ret5) },
        { t: '20日 ' + pct(s.ret20), c: cls(s.ret20) },
        { t: '额 ' + (s.amount == null ? '—' : money(s.amount)) }
      ];
      return '<div class="st" data-code="' + esc(s.code) + '">' +
        '<div class="st-hd"><b>' + esc(s.name || s.code) + '</b><span>' + esc(s.code) + '</span></div>' +
        '<div class="st-meta"><i>' + esc(th || '—') + '</i>' +
        '<b class="st-prob">' + (p == null ? '—' : Math.round(p) + '%') + '</b></div>' +
        '<div class="st-dim">' + dims.map((d) => '<i class="' + (d.c || '') + '">' + esc(d.t) + '</i>').join('') + '</div>' +
        '<div class="st-ft"><span class="' + cls(s.chg) + '">' + pct(s.chg) + '</span><span class="sc">' + sc + '</span></div>' +
        '</div>';
    }).join('');
  }
  function bindStockCards() {
    $$('#stockList .st').forEach((el) => {
      const code = el.dataset.code;
      el.title = '单击联动相关新闻，双击查看个股详情';
      el.addEventListener('click', () => {
        const s = (D.stocks || []).find((x) => x.code === code) || {};
        highlightEventsByCode(code, s.name);
        pulse(el);
        pulse('.col.cause');
        const hits = $$('#causeList .ev-item.hl').length;
        toast(hits ? ('已联动 ' + hits + ' 条相关新闻') : '已联动：未找到直接相关新闻');
      });
      el.addEventListener('dblclick', () => openStockModal(code));
    });
  }
  function renderStocks() {
    const box = $('#stockList');
    if (!box) return;
    const hint = $('#benHint');
    const t = S.selTheme ? themeByName(S.selTheme) : null;
    if (!t) {
      // 默认视图：新闻变化事件里的受益公司，按题材催生概率排序
      const all = newsBenefit();
      $('#stockHd').textContent = '新闻受益公司 · 按概率排序';
      $('#stockHd').title = '来自 ' + eventsWithBenefit() + ' 条带受益公司的变化事件';
      if (hint) hint.textContent = '新闻对应的受益公司，按催生概率排序；单击公司联动新闻，双击看个股详情';
      if (!all.length) { box.innerHTML = '<div class="ben-hint">暂无带受益公司的变化事件</div>'; return; }
      const list = all.slice(0, 12).map((b) => Object.assign({}, b));
      box.innerHTML = stockCards(list, (s) => prob100(s.prob), (s) => s.theme);
      bindStockCards();
      return;
    }
    const p = Math.round((t.prob || 0) * 100);
    $('#stockHd').textContent = t.name + ' · ' + p + '%' + (t.rank ? ' · 排名 ' + t.rank : '');
    $('#stockHd').title = '当前题材：' + t.name + ' · 催生概率 ' + p + '%' + (t.rank ? ' · 排名 ' + t.rank : '');
    const hasEv = !!(t.events && t.events.length);
    const hasNl = !!(t.newsList && t.newsList.length);
    if (!hasEv && !hasNl) {
      if (hint) hint.textContent = '双击题材可看产业链与成分股；「回受益公司」恢复默认列表';
      box.innerHTML = '<div class="ben-empty">该题材暂无<span>相关新闻</span>，暂不展示受益公司。<br>' +
        '<small>可在题材详情里查看产业链与板块成分股，或点「回受益公司」恢复默认列表</small></div>';
      return;
    }
    if (!hasEv && hasNl) {
      if (hint) hint.textContent = '来自该题材相关新闻（未构成催化事件）的成分股；单击公司联动新闻，双击看详情';
      const nlStocks = themeAnyStocks(t, 8);
      if (!nlStocks.length) {
        box.innerHTML = '<div class="ben-hint">该题材暂无成分股映射（题材库未收录）。</div>';
        return;
      }
      box.innerHTML = stockCards(nlStocks, () => p, () => t.name + (t.tier ? ' · ' + t.tier : ''));
      bindStockCards();
      return;
    }
    if (hint) hint.textContent = '当前显示所选题材的受益公司；单击公司联动新闻，双击看个股详情';
    let list = [];
    const seenB = {};
    (t.events || []).forEach((e) => (e.benefit || []).forEach((b) => {
      if (b && b.code && !seenB[b.code]) { seenB[b.code] = 1; list.push(Object.assign({ theme: t.name }, b)); }
    }));
    if (!list.length) list = (t.stockList && t.stockList.length ? t.stockList : (t.boardStocks || []).slice(0, 10));
    if (!list.length) {
      box.innerHTML = '<div class="ben-hint">该题材暂无成分股（题材库未收录板块映射）。</div>';
      return;
    }
    box.innerHTML = stockCards(list, () => p, () => t.name + (t.tier ? ' · ' + t.tier : ''));
    bindStockCards();
  }

  /* ---------------- 产业链隐藏页 ---------------- */
  function renderChainSelect() {
    const sel = $('#chainSelect');
    if (!sel) return;
    const list = (D.themes || []).slice(0, 60);
    sel.innerHTML = list.map((t) => '<option value="' + esc(t.name) + '">' + esc(t.name) + ' · ' + Math.round((t.prob || 0) * 100) + '%</option>').join('');
    sel.value = S.chainTheme && list.some((t) => t.name === S.chainTheme) ? S.chainTheme : (list[0] ? list[0].name : '');
    sel.addEventListener('change', () => { S.chainTheme = sel.value; renderChain(); });
  }
  const UP_HINT = ['半导体','芯片','材料','设备','光刻','封装','存储','元器件','稀土','锂','硅','铜','钢铁','化工','电子特气','靶材','铜箔','覆铜板'];
  const DOWN_HINT = ['应用','算力','服务器','消费','终端','游戏','传媒','汽车','机器人','医疗','金融','云','数据','智能体','PCB','手机','家电','电力','储能','光伏'];
  function sideThemes(t, hints) {
    const c = (D.themes || []).filter((x) => x.name !== t.name && (x.boardStocks || []).length && hints.some((h) => x.name.indexOf(h) >= 0));
    c.sort((a, b) => (b.prob || 0) - (a.prob || 0));
    return c.slice(0, 3);
  }
  function chainExtra(t) {
    const out = { 上游: [], 下游: [] };
    [['上游', UP_HINT], ['下游', DOWN_HINT]].forEach(function (pair) {
      sideThemes(t, pair[1]).forEach(function (th) {
        (th.boardStocks || []).slice(0, 3).forEach(function (x) {
          if (x.code && !out[pair[0]].some(function (y) { return y.code === x.code; })) out[pair[0]].push(Object.assign({ fromTheme: th.name }, x));
        });
      });
    });
    return out;
  }
  function renderChain() {
    if (!$('#chainFlow')) return;
    const name = S.chainTheme || (D.themes && D.themes[0] && D.themes[0].name);
    const t = themeByName(name);
    if (!t) return;
    S.chainTheme = name;
    const cs = t.chainStocks || {};
    const labels = t.chainLabels || t.chain || {};
    const EXTRA = chainExtra(t);
    const col = (side, key, note) => {
      const kws = (labels[key] || []).map((x) => '<span>' + esc(x) + '</span>').join('');
      let items = (cs[side] || []).slice();
      if (!items.length && EXTRA[side]) items = EXTRA[side];
      const rel = side === '中游' ? [] : sideThemes(t, side === '上游' ? UP_HINT : DOWN_HINT);
      const relHtml = rel.length ? '<div class="chain-kw" style="margin:2px 0 5px">' + rel.map(function (x) { return '<span data-th="' + esc(x.name) + '" style="cursor:pointer">相关：' + esc(x.name) + '</span>'; }).join('') + '</div>' : '';
      const cos = items.map((x) =>
        '<div class="chain-co" data-code="' + esc(x.code) + '"><b>' + esc(x.name || x.code) + '</b><em>' + esc(x.code) + '</em>' +
        '<span class="chg ' + cls(x.chg) + '">' + pct(x.chg) + '</span>' +
        (x.fromTheme ? '<span class="from" title="来自 ' + esc(x.fromTheme) + '">' + esc(x.fromTheme) + '</span>' : '') + '</div>').join('');
      return '<div class="chain-col' + (side === '中游' ? ' mid' : '') + '">' +
        '<h4>' + side + ' <small>' + note + '</small><span class="side">' + esc((labels[key] || []).join(' / ') || '—') + '</span></h4>' +
        (kws ? '<div class="chain-kw">' + kws + '</div>' : '') +
        relHtml +
        '<div class="chain-cos">' + (cos || '<div class="chain-empty">题材库暂无该环节公司映射，仅展示环节关键词。</div>') + '</div></div>';
    };
    $('#chainHint').textContent = '概率 ' + Math.round((t.prob || 0) * 100) + '% · 成分 ' + (t.boardMemberCount || 0) + ' 只 · 板块 ' + esc((t.board && t.board.name) || '—');
    $('#chainFlow').innerHTML = col('上游', 'up', '原材料 / 设备') + col('中游', 'mid', '核心制造') + col('下游', 'down', '应用 / 终端');
    $('#chainNote').innerHTML = '产业链关键词来自题材库（' + esc(t.name) + '）的供应链规则；中游成分来自通达信板块成分，上游/下游公司由同名或包含关系的其他题材成分映射，可能不完整。点公司看个股。';
    $$('#chainFlow .chain-co').forEach((el) => el.addEventListener('click', () => openStockModal(el.dataset.code)));
    $$('#chainFlow .chain-kw span[data-th]').forEach((el) => el.addEventListener('click', () => openThemeModal(el.dataset.th)));
  }

  function mchainHtml(t) {
    const cs = t.chainStocks || {};
    const labels = t.chainLabels || t.chain || {};
    const EXTRA = chainExtra(t);
    const col = (side, key) => {
      let items = (cs[side] || []).slice(0, 6);
      let ext = [];
      if (!items.length) { items = (EXTRA[side] || []).slice(0, 6); }
      else if (side !== '中游') { ext = (EXTRA[side] || []).filter((x) => !items.some((y) => y.code === x.code)).slice(0, 3); }
      const mk = (x, isExt) => '<div class="mco' + (isExt ? ' ext' : '') + '" data-code="' + esc(x.code) + '"><b>' + esc(x.name || x.code) + '</b><em>' + esc(x.code) + '</em><span class="chg ' + cls(x.chg) + '">' + pct(x.chg) + '</span></div>';
      const cos = items.map((x) => mk(x, false)).join('') + ext.map((x) => mk(x, true)).join('') || '<div class="nw-empty">暂无映射到公司</div>';
      return '<div class="mcol"><h5>' + side + '</h5><div class="mk">' + esc((labels[key] || []).slice(0, 3).join(' / ') || '—') + '</div><div class="mcos">' + cos + '</div></div>';
    };
    const note = '产业链关键词来自题材库（' + esc(t.name) + '）的供应链规则；中游成分来自通达信板块成分，上游/下游公司由同名或包含关系的其他题材成分映射，可能不完整。点公司看个股。';
    return '<div class="mchain">' + col('上游', 'up') + col('中游', 'mid') + col('下游', 'down') + '</div>' +
      '<div class="mnote">' + note + '</div>';
  }

  /* ---------------- 题材弹窗 ---------------- */
  const TH_AI_CACHE = {};
  function themeInsightPack(t) {
    const evs = (t.events || []).slice(0, 5).map((e) => ({
      title: e.title, time: e.time, source: e.source, type: typeLabel(e.type),
      tags: e.tags || [], heat: Math.round(e.heat || 0)
    }));
    let cos = [];
    const seen = {};
    (t.events || []).forEach((e) => (e.benefit || []).forEach((b) => {
      if (b && b.code && !seen[b.code]) { seen[b.code] = 1; cos.push(b); }
    }));
    if (!cos.length) cos = (t.stockList || []).slice(0, 8);
    return {
      theme: t.name, prob: Math.round((t.prob || 0) * 100), quad: t.quad || '',
      board: t.board ? { name: t.board.name, chg: t.board.chg } : null,
      chain: t.chainLabels || null, news: evs,
      fresh: t.fresh == null ? null : t.fresh, newsCount: t.news || 0,
      boardChg: t.board ? t.board.chg : null, quadProb: Math.round((t.prob || 0) * 100),
      stocks: cos.slice(0, 8).map((s) => ({ name: s.name, code: s.code, tier: s.tier || '', chg: s.chg, ret5: s.ret5, prob: s.prob }))
    };
  }
  function themeInsightFallback(t) {
    const pk = themeInsightPack(t);
    const ev = pk.news[0] || null;
    const cos = (pk.stocks || []).slice(0, 4);
    const ch = pk.chain || {};
    const upS = (ch.up || []).slice(0, 3).join('/') || '上游原材料/设备';
    const midS = (ch.mid || []).slice(0, 3).join('/') || '中游制造';
    const dnS = (ch.down || []).slice(0, 3).join('/') || '下游应用';
    const tname = esc(pk.theme);
    const L = [];
    // ① 事实层
    L.push('<p><b>① 事实层</b>' + (ev
      ? '：' + esc(ev.title) + '（' + esc(ev.source || '') + ' ' + esc((ev.time || '').slice(5, 16)) +
        '，' + esc(ev.type) + (ev.tags && ev.tags.length ? '，标签 ' + esc(ev.tags.join('/')) : '') + '）。'
      : '：该题材近期相关新闻 ' + (pk.newsCount || 0) + ' 条；以下基于板块、产业链与概率数据推断。') + '</p>');
    // ② 变化层
    const typeTxt = (ev && ev.type) ? {
      '政策': '改变的是规则与成本：补贴、准入、关税、监管口径变化会直接改变行业盈利与竞争格局。',
      '产业': '改变的是供给与竞争格局：扩产、技术迭代、价格战会改变产能周期与利润率分布。',
      '社会': '改变的是需求形成条件：收入、人口、习惯与政策保障变化会带来新增或替代性需求。',
      '公司': '改变的是单公司订单、治理或资本动作：订单、并购、人事与权益变动直接改变盈利预期。'
    }[ev.type] || '' : '';
    L.push('<p><b>② 变化层</b>：' + (typeTxt || '先判断这条新闻改变的是“规则/成本”“需求条件”还是“供给格局”，再决定它是脉冲还是趋势。') + '</p>');
    // ③ 传导层
    L.push('<p><b>③ 传导层</b>：产业链 ' + esc(upS) + ' → ' + esc(midS) + ' → ' + esc(dnS) + '；' +
      '「' + tname + '」位于' + (pk.quad === '主线' ? '主线中段' : '链上关键环节') +
      '，越靠上游弹性越大但周期越早，越靠下游兑现更慢但持续性更强。</p>');
    // ④ 受益层
    L.push('<p><b>④ 受益层</b>：' + (cos.length
      ? cos.map((s) => esc(s.name) + '(' + esc(s.code) + ')' + (s.tier ? '·' + esc(s.tier) : '') +
        (s.chg != null ? ' 当日' + pct(s.chg) : '') + (s.ret5 != null ? ' 5日' + pct(s.ret5) : '')).join('、') +
        '；优先看订单/产能/客户能直接对上的公司，而不是只沾题材名的公司。'
      : '该题材暂无明确受益标的（成分股映射缺失）。') + '</p>');
    // ⑤ 验证层
    L.push('<p><b>⑤ 验证层</b>：后续盯三件事——板块成交额/量能比是否放大、涨停与连板是否出现、龙头是否相对走强；' +
      '只涨一天且量不放大，多是情绪脉冲而非产业变化。' + (pk.fresh != null ? '（该题材新闻时效分 ' + Math.round(pk.fresh) + '/100）' : '') + '</p>');
    return '<div class="th-ai-txt">' + L.join('') + '</div><div class="th-ai-note">规则版解读（未配置 DeepSeek Key）；填 Key 后可生成 AI 深度分析。</div>';
  }
  async function genThemeInsight(t) {
    const box = document.getElementById('thAiBox');
    const st = document.getElementById('thAiSt');
    if (!box) return;
    if (TH_AI_CACHE[t.name]) {
      box.innerHTML = '<div class="th-ai-txt">' + mdRender(TH_AI_CACHE[t.name]) + '</div><div class="th-ai-note">AI 解读（缓存）· 仅基于给定数据，不构成投资建议。</div>';
      if (st) st.textContent = '已加载缓存';
      return;
    }
    const cfg = aiCfg();
    const key = (cfg.key || '').trim();
    const pk = themeInsightPack(t);
    if (!key) {
      box.innerHTML = themeInsightFallback(t);
      if (st) st.textContent = '未配置 DeepSeek Key，已生成规则版';
      return;
    }
    if (st) st.textContent = 'AI 生成中…';
    box.innerHTML = '<div class="ai-loading">正在让 AI 解读：新闻影响 → 催化题材 → 受益公司…</div>';
    const sys = '你是 A 股题材研究分析师。基于用户给出的结构化数据，用中文分三段解释：①这条新闻的影响是什么；②它为什么会催化该题材（传导逻辑、产业链位置、预期差）；③为什么这些受益公司受益（业务、环节、弹性）。每段 2-3 句，只用给定数据，不确定的信息写“数据未给出”，不要编造未提供的公司或数字，不给买卖建议。用 ①②③ 开头分段，纯文本，不要 Markdown 标题。';
    try {
      const ac = new AbortController();
      const timer = setTimeout(() => ac.abort(), 90000);
      const resp = await fetch((cfg.base || 'https://api.deepseek.com').replace(/\/+$/, '') + '/chat/completions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + key },
        body: JSON.stringify({
          model: cfg.model || 'deepseek-chat', temperature: 0.4, max_tokens: 900,
          messages: [{ role: 'system', content: sys }, { role: 'user', content: JSON.stringify(pk) }]
        }),
        signal: ac.signal
      });
      clearTimeout(timer);
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const jr = await resp.json();
      const txt = (((jr.choices || [])[0] || {}).message || {}).content || '';
      if (!txt.trim()) throw new Error('空响应');
      TH_AI_CACHE[t.name] = txt;
      box.innerHTML = '<div class="th-ai-txt">' + mdRender(txt) + '</div><div class="th-ai-note">AI 解读 · 仅基于给定数据，不构成投资建议。</div>';
      if (st) st.textContent = 'AI 解读完成';
    } catch (err) {
      box.innerHTML = themeInsightFallback(t);
      if (st) st.textContent = 'AI 失败（' + (err && err.message ? err.message : 'error') + '），已回退规则版';
    }
  }
  function openThemeModal(name) {
    const t = themeByName(name);
    if (!t) return;
    selectTheme(name);
    $('#thName').textContent = t.name;
    $('#thBadges').innerHTML = '<span class="lg ' + (QUAD[t.quad] || 'cold') + '">' + esc(t.quad || '—') + '</span>' +
      '<em style="font-style:normal;color:var(--cyan)">催生概率 ' + Math.round((t.prob || 0) * 100) + '%（原始 ' + Math.round((t.probRaw || 0) * 100) + '%）</em>' +
      (t.board ? '<em style="font-style:normal;color:var(--dim)">板块 ' + esc(t.board.name) + ' ' + pct(t.board.chg) + '</em>' : '') +
      (t.fresh == null ? '' : '<em style="font-style:normal;color:var(--gold)">时效 ' + Math.round(t.fresh) + '/100</em>');
    const pb = '<div class="nw-chain"><div><b>fastText 热度</b> ' + (t.fast == null ? '—' : (t.fast * 100).toFixed(1)) + ' · <b>新闻变化</b> ' + (t.change == null ? '—' : (t.change * 100).toFixed(0)) + ' · <b>TF-IDF 分位</b> ' + (t.tfidf == null ? '—' : (t.tfidf * 100).toFixed(0)) + ' · <b>资金分</b> ' + Math.round(t.fund || 0) + '</div>' +
      '<div>综合分 ' + (t.score == null ? '—' : t.score.toFixed(1)) + ' · 新闻 ' + (t.news || 0) + ' 条 · 排名 ' + (t.rank || '—') + '（' + ((t.rankDelta || 0) >= 0 ? '+' : '') + (t.rankDelta || 0) + '）</div></div>';
    const evs = (t.events || []).slice(0, 6).map((e, i) => '<div class="ev-item" data-i="' + i + '"><div class="ln1"><em class="ty ' + (TYPE_CLS[e.type] || '') + '">' + typeLabel(e.type) + '</em><span>' + esc((e.time || '').slice(5, 16)) + '</span><span class="heat">热度 ' + Math.round(e.heat || 0) + '</span></div><div class="tt">' + esc(e.title) + '</div></div>').join('') || '<div class="nw-empty">暂无匹配事件</div>';
    const evs0 = t.events || [];
    const nl = (t.newsList || []).slice(0, 8);
    const nlHtml = nl.map((n, i) => '<div class="ev-item" data-news="' + i + '"><div class="ln1"><em class="ty">资讯</em><span>' + esc((n.time || '').slice(5, 16)) + '</span><span class="heat">' + esc(n.source || '') + '</span></div><div class="tt">' + esc(n.title) + '</div></div>').join('');
    let benList = [];
    const seenB = {};
    evs0.forEach((e) => (e.benefit || []).forEach((b) => {
      if (b && b.code && !seenB[b.code]) { seenB[b.code] = 1; benList.push(Object.assign({}, b)); }
    }));
    if (!benList.length && evs0.length) benList = (t.stockList || []).slice(0, 10);
    const ben = benList.map((s) => '<div class="co" data-code="' + esc(s.code) + '">' +
      '<b>' + esc(s.name) + '</b><em>' + esc(s.code) + '</em>' +
      '<span class="chg ' + cls(s.chg) + '">' + pct(s.chg) + '</span>' +
      (s.score == null && s.prob == null ? '' : '<span class="ben-score">' +
        (s.score != null ? (s.score * 100).toFixed(1) : '概率 ' + Number(s.prob).toFixed(0) + '%') + '</span>') + '</div>').join('');
    const cached = TH_AI_CACHE[t.name];
    $('#thBody').innerHTML =
      '<div class="nw-sec"><h4>概率分解</h4>' + pb + '</div>' +
      '<div class="nw-sec"><h4>题材解读 <small>AI：新闻影响 → 催化题材 → 受益公司</small></h4>' +
        '<div class="th-ai" id="thAiBox">' + (cached ? ('<div class="th-ai-txt">' + mdRender(cached) + '</div><div class="th-ai-note">AI 解读（缓存）</div>') : themeInsightFallback(t)) + '</div>' +
        '<div class="th-ai-ft"><button class="mini-btn" id="btnThAi">AI 深度解读</button><span class="dim" id="thAiSt">' + (cached ? '已加载缓存' : '') + '</span></div>' +
      '</div>' +
      '<div class="nw-sec"><h4>产业链（供应链） <small>上游 → 中游 → 下游 · 点公司看个股</small></h4>' + mchainHtml(t) + '</div>' +
      '<div class="nw-sec"><h4>' + (evs0.length ? '催化题材新闻' : (nl.length ? '相关新闻（未构成变化事件）' : '催化题材新闻')) + ' <small>点击看详情</small></h4>' +
        (evs0.length ? evs : (nl.length ? nlHtml : '<div class="nw-empty">暂无催化题材新闻，因此不展示受益公司；可参考下方产业链与板块成分股。</div>')) + '</div>' +
      (evs0.length && ben ? '<div class="nw-sec"><h4>受益股 <small>按催化事件受益 · 前 10</small></h4>' +
        '<div class="nw-ben">' + ben + '</div></div>' : '');
    $('#modalTheme').hidden = false;
    const sc = chart($('#thChart'));
    if (sc && D.history && t.board && D.history[t.board.name]) {
      const h = D.history[t.board.name];
      sc.setOption({
        grid: { left: 40, right: 14, top: 18, bottom: 24 },
        tooltip: { trigger: 'axis' },
        xAxis: { type: 'category', data: h.d, axisLabel: { color: '#7f93ad', fontSize: 9 } },
        yAxis: { type: 'value', scale: true, axisLabel: { color: '#7f93ad', fontSize: 9 } },
        series: [{ type: 'line', data: h.c, smooth: true, showSymbol: false, lineStyle: { color: '#ff5c5c', width: 1.6 }, areaStyle: { opacity: 0.12 } }]
      });
    }
    $$('#thBody .nw-ben .co').forEach((el) => el.addEventListener('click', () => { closeAll(); openStockModal(el.dataset.code); }));
    $$('#thBody .mco').forEach((el) => el.addEventListener('click', () => { closeAll(); openStockModal(el.dataset.code); }));
    $$('#thBody .ev-item').forEach((el) => el.addEventListener('click', () => {
      if (el.dataset.news != null) { const n = nl[+el.dataset.news]; if (n) openNewsModal(newsPseudoEvent(n, t.name)); return; }
      const e = (t.events || [])[+el.dataset.i]; if (e) openNewsModal(e);
    }));
    const bai = document.getElementById('btnThAi');
    if (bai) bai.addEventListener('click', () => genThemeInsight(t));
    const go = $('#thGoChain');
    if (go) go.addEventListener('click', () => { closeAll(); S.chainTheme = t.name; selectTheme(t.name); renderChain(); showChain(true); });
  }

  /* ---------------- 个股弹窗 ---------------- */
  function openStockModal(code) {
    if (!code) return;
    const st0 = (D.stocks || []).find((x) => x.code === code) || {};
    highlightEventsByCode(code, st0.name);
    let s = (D.stocks || []).find((x) => x.code === code);
    if (!s) {
      outer: for (const t of (D.themes || [])) {
        for (const b of (t.boardStocks || [])) if (b.code === code) { s = Object.assign({ theme: t.name }, b); break outer; }
      }
    }
    if (!s) return;
    $('#stName').textContent = (s.name || code) + ' ' + code;
    $('#stBadges').innerHTML = '<em style="font-style:normal;color:var(--dim)">' + esc(s.theme || '') + ' · ' + esc(s.tier || '') + '</em>' +
      (s.prob != null ? '<em style="font-style:normal;color:var(--cyan)">题材概率 ' + (s.prob * 100).toFixed(1) + '%</em>' : '');
    let hist = s._hist || [];
    if (!hist.length && D.stockHist && D.stockHist[code] && D.histDates) {
      const arr = D.stockHist[code] || [];
      hist = D.histDates.map((d, i) => ({ d: d, c: arr[i] })).filter((x) => x.c != null);
    }
    $('#stBody').innerHTML =
      '<div class="nw-meta"><span>最新价 <b>' + (s.close == null ? '—' : s.close) + '</b></span><span>涨跌 <b class="' + cls(s.chg) + '">' + pct(s.chg) + '</b></span>' +
      '<span>成交额 <b>' + money(s.amount) + '</b></span>' + (s.score != null ? '<span>受益分 <b>' + (s.score * 100).toFixed(1) + '</b></span>' : '') + '</div>' +
      '<div class="nw-meta"><span>5 日 <b class="' + cls(s.ret5) + '">' + (s.ret5 == null ? '—' : pct(s.ret5)) + '</b></span>' +
      '<span>20 日 <b class="' + cls(s.ret20) + '">' + (s.ret20 == null ? '—' : pct(s.ret20)) + '</b></span>' +
      '<span>量比 <b>' + (s.volRatio == null ? '—' : s.volRatio) + '</b></span>' +
      '<span>距 20 日均线 <b class="' + cls(s.ma20gap) + '">' + (s.ma20gap == null ? '—' : pct(s.ma20gap)) + '</b></span></div>' +
      '<div class="nw-sec"><h4>近 ' + (hist.length || 30) + ' 日走势 <small>通达信日线</small></h4><div id="stChart" style="height:220px"></div></div>' +
      '<div class="nw-sec"><h4>所属题材</h4><div class="nw-themes">' + (s.theme ? '<span data-th="' + esc(s.theme) + '">' + esc(s.theme) + '</span>' : '<span class="nw-empty">—</span>') + '</div></div>';
    $('#modalStock').hidden = false;
    const c = chart($('#stChart'));
    if (c) {
      if (hist.length) {
        c.setOption({
          grid: { left: 44, right: 14, top: 16, bottom: 24 },
          tooltip: { trigger: 'axis' },
          xAxis: { type: 'category', data: hist.map((x) => x.d), axisLabel: { color: '#7f93ad', fontSize: 9 } },
          yAxis: { type: 'value', scale: true, axisLabel: { color: '#7f93ad', fontSize: 9 } },
          series: [{ type: 'line', data: hist.map((x) => x.c), smooth: true, showSymbol: false, lineStyle: { color: '#ffd166', width: 1.6 }, areaStyle: { opacity: 0.1 } }]
        });
      } else {
        c.setOption({ title: { text: '本地通达信日线中暂无该股记录（可能为新股/停牌）', left: 'center', top: 'middle', textStyle: { color: '#7f93ad', fontSize: 11 } } });
      }
    }
    $$('#stBody .nw-themes span').forEach((el) => el.addEventListener('click', () => { closeAll(); openThemeModal(el.dataset.th); }));
  }

  /* ---------------- 首页：题材资金趋势（与题材榜联动） ---------------- */
  function fundThemes() {
    const hist = D.history || {};
    return (D.themes || []).filter((t) => t.board && t.board.name && hist[t.board.name])
      .sort((a, c) => (c.fund || 0) - (a.fund || 0));
  }
  function renderFundMini() {
    const box = document.getElementById('ftMini');
    if (!box) return;
    const list = fundThemes();
    const top = (D.themes || []).find((x) => list.some((y) => y.name === x.name));
    const t = (S.selTheme && list.find((x) => x.name === S.selTheme)) || top || list[0];
    if (!t) return;
    const h = (D.history || {})[t.board.name] || { d: [], c: [], a: [] };
    const as = h.a || [];
    const amt = as.length ? as[as.length - 1] : 0;
    const tail5 = as.slice(-5);
    const avg5 = tail5.length ? tail5.reduce((s, x) => s + x, 0) / tail5.length : 0;
    const ratio = avg5 ? amt / avg5 : null;
    const pr = Math.round((t.prob || 0) * 100);
    $('#ftMiniName').textContent = (t.name === t.board.name) ? t.name : (t.name + ' · 板块 ' + t.board.name);
    $('#ftMiniMeta').textContent = '最新 ' + ((h.d || []).slice(-1)[0] || '—') + ' · 共 ' + (h.d || []).length + ' 日';
    $('#ftMiniKpis').innerHTML = [
      '<span>今日 <b>' + (amt ? amt.toFixed(0) + ' 亿' : '—') + '</b></span>',
      '<span>5 日均 <b>' + (avg5 ? avg5.toFixed(0) + ' 亿' : '—') + '</b></span>',
      '<span class="' + (ratio == null ? '' : ratio >= 1 ? 'up' : 'down') + '">量能比 <b>' + (ratio == null ? '—' : ratio.toFixed(2) + '×') + '</b></span>',
      '<span>资金分 <b>' + Math.round(t.fund || 0) + '</b></span>',
      '<span>概率 <b>' + pr + '%</b></span>'
    ].join('');
    const a5 = as.map((v, i, arr) => { const s = arr.slice(Math.max(0, i - 4), i + 1); return s.reduce((x, y) => x + y, 0) / s.length; });
    const c = chart($('#ftMiniChart'));
    if (c) {
      c.setOption({
        grid: { left: 44, right: 46, top: 16, bottom: 20 },
        tooltip: { trigger: 'axis' },
        legend: { show: false },
        xAxis: { type: 'category', data: h.d, axisLabel: { color: '#7f93ad', fontSize: 8.5 }, axisTick: { show: false }, boundaryGap: true },
        yAxis: [
          { type: 'value', axisLabel: { color: '#7f93ad', fontSize: 8.5 }, splitLine: { lineStyle: { color: 'rgba(33,48,72,.45)' } } },
          { type: 'value', scale: true, axisLabel: { color: '#7f93ad', fontSize: 8.5 }, splitLine: { show: false } }
        ],
        series: [
          { name: '成交额(亿)', type: 'bar', data: as, itemStyle: { color: 'rgba(255,138,76,.55)' }, barMaxWidth: 7 },
          { name: '5日均额', type: 'line', data: a5, smooth: true, showSymbol: false, lineStyle: { color: '#ffd77a', width: 1.3 } },
          { name: '板块指数', type: 'line', yAxisIndex: 1, data: h.c, smooth: true, showSymbol: false, lineStyle: { color: '#4fd1c5', width: 1.2 } }
        ]
      }, true);
      c.resize();
    }
  }
  function openDrawer(name, code) {
    const h = (D.history || {})[name];
    $('#dwName').textContent = name || code;
    const t = (D.themes || []).find((x) => x.board && (x.board.code === code || x.board.name === name));
    $('#dwMeta').textContent = t ? '关联题材 ' + t.name + ' · 概率 ' + Math.round(t.prob * 100) + '%' : (code || '');
    $('#modal') && 0;
    $('#drawer').hidden = false;
    const c = chart($('#dwChart'));
    if (c && h) {
      c.setOption({
        grid: { left: 44, right: 12, top: 20, bottom: 24 },
        tooltip: { trigger: 'axis' },
        xAxis: { type: 'category', data: h.d, axisLabel: { color: '#7f93ad', fontSize: 9 } },
        yAxis: [{ type: 'value', scale: true, axisLabel: { color: '#7f93ad', fontSize: 9 } },
          { type: 'value', axisLabel: { color: '#7f93ad', fontSize: 9, formatter: '{value}亿' }, splitLine: { show: false } }],
        series: [
          { name: '收盘', type: 'line', data: h.c, smooth: true, showSymbol: false, lineStyle: { color: '#ff5c5c', width: 1.8 } },
          { name: '成交额(亿)', type: 'bar', yAxisIndex: 1, data: h.a, itemStyle: { color: 'rgba(255,180,106,.35)' }, barMaxWidth: 8 }
        ]
      });
    }
    $('#dwNote').innerHTML = h ? ('近 ' + h.d.length + ' 个交易日；成交额单位亿元（通达信本地数据）。') : '暂无历史数据。';
    $('#dwThemes').innerHTML = t ? '<span class="chip" data-th="' + esc(t.name) + '">' + esc(t.name) + ' ' + Math.round(t.prob * 100) + '%</span>' : '<span class="dim">—</span>';
    const evs = allEvents().filter((e) => (e.themes || []).indexOf(name) >= 0 || (e.title || '').indexOf(name) >= 0).slice(0, 5);
    $('#dwEvents').innerHTML = evs.map((e) => '<div class="ev-item"><div class="ln1"><em class="ty ' + (TYPE_CLS[e.type] || '') + '">' + typeLabel(e.type) + '</em><span>' + esc((e.time || '').slice(5, 16)) + '</span></div><div class="tt">' + esc(e.title) + '</div></div>').join('') || '<div class="nw-empty">暂无相关新闻</div>';
    $$('#dwThemes .chip').forEach((el) => el.addEventListener('click', () => { closeAll(); openThemeModal(el.dataset.th); }));
  }

  /* ---------------- 新闻页 ---------------- */
  function renderOfficial() {
    const list = D.officialNews || [];
    $('#offFt').textContent = '共 ' + list.length + ' 条 · 官网一手';
    $('#offList').innerHTML = list.slice(0, 120).map((e, i) =>
      '<li data-i="' + i + '"><span class="d">' + esc((e.time || '').slice(5, 10)) + '</span>' +
      '<span class="src">' + esc((e.source || '').slice(0, 7)) + '</span>' +
      '<span class="tt">' + esc(e.title) + ' <em class="ty ' + (TYPE_CLS[e.type] || '') + '" style="font-style:normal;font-size:9px">' + typeLabel(e.type) + '</em></span>' +
      '<span class="tri">热 ' + Math.round(e.heat || 0) + '</span></li>').join('') || '<li class="nw-empty">暂无</li>';
    $$('#offList li').forEach((el) => el.addEventListener('click', () => openNewsModal(Object.assign({ official: true, type: 'policy' }, list[+el.dataset.i]))));
  }
  function renderNewsPage() {
    let list = allEvents();
    if (S.newsType !== 'all') list = list.filter((e) => (e.type || '') === S.newsType);
    if (S.newsQ) list = list.filter((e) => (e.title || '').indexOf(S.newsQ) >= 0 || (e.themes || []).some((t) => t.indexOf(S.newsQ) >= 0));
    $('#newsList').innerHTML = list.slice(0, 120).map((e, i) =>
      '<li data-i="' + i + '"><div class="row1"><span class="ty ' + (TYPE_CLS[e.type] || '') + '" style="padding:0 6px;border:1px solid var(--line);border-radius:8px">' + typeLabel(e.type) + '</span>' +
      (e.official ? '<span class="off">官方</span>' : '') +
      '<span>' + esc((e.time || '').slice(5, 16)) + '</span><span>' + esc(e.source || '') + '</span>' +
      '<span style="margin-left:auto;color:#ffb46a">热度 ' + Math.round(e.heat || 0) + '</span></div>' +
      '<div class="tt">' + esc(e.title) + '</div>' +
      '<div class="tri-bar"><span>权威 <i style="width:' + Math.round((e.auth || 0) * 20) + 'px"></i></span>' +
      '<span>及时 <i style="width:' + Math.round((e.timeliness || 0) * 20) + 'px"></i></span>' +
      '<span>真实 <i style="width:' + Math.round((e.authent || 0) * 20) + 'px"></i></span>' +
      (e.link ? '<a href="' + esc(e.link) + '" target="_blank" rel="noopener">原文 ↗</a>' : '') + '</div></li>').join('') || '<li class="nw-empty">无匹配</li>';
    $$('#newsList li').forEach((el) => el.addEventListener('click', () => openNewsModal(list[+el.dataset.i])));
  }

  /* ---------------- 回测 ---------------- */
  function btCard(title, main, sub) {
    return '<div class="bt-card"><h4>' + esc(title) + '</h4><div class="v">' + main + '</div><div class="d">' + (sub || '') + '</div></div>';
  }
  function renderBacktest() {
    const bt = D.backtest || {};
    const cur = bt.current || {};
    const mean = cur.mean || {};
    const folds = cur.folds || [];
    const p = cur.params || {};
    const hitPct = mean.top10Hit == null ? null : mean.top10Hit * 100;
    const basePct = mean.baseRate == null ? null : mean.baseRate * 100;
    const lift = hitPct != null && basePct != null ? hitPct - basePct : null;
    const num3 = (x) => (x == null ? '—' : (+x).toFixed(3));
    $('#btCards').innerHTML =
      btCard('当前模型', 'fastText', 'dim ' + (p.dim == null ? '—' : p.dim) + ' · lr ' + (p.lr == null ? '—' : p.lr) + ' · epoch ' + (p.epoch == null ? '—' : p.epoch)) +
      btCard('样本外 AUC', num3(mean.auc), '方向判别力（0.5 = 随机）') +
      btCard('方向准确率', num3(mean.acc), '预测标题是否为「热度延续」类') +
      btCard('Top10 命中率', hitPct == null ? '—' : hitPct.toFixed(1) + '%', '随机基准 ' + (basePct == null ? '—' : basePct.toFixed(1) + '%') + ' · 超额 ' + (lift == null ? '—' : (lift > 0 ? '+' : '') + lift.toFixed(1) + 'pt')) +
      btCard('样本 / 标签日', (cur.samples == null ? '—' : cur.samples) + ' / ' + (cur.labelDays == null ? '—' : cur.labelDays), '折数 ' + (mean.folds || folds.length) + ' · 新闻 ' + (cur.news == null ? '—' : cur.news) + ' 条');
    const rows = folds.map((f) => '<tr><td>' + esc((f.day || '').slice(0, 10)) + '</td><td>' + (f.hit * 100).toFixed(1) + '%</td><td>' + (f.base * 100).toFixed(1) + '%</td><td class="' + (f.hit >= f.base ? 'up' : 'down') + '">' + ((f.hit - f.base) > 0 ? '+' : '') + ((f.hit - f.base) * 100).toFixed(1) + 'pt</td><td>' + num3(f.acc) + '</td><td>' + num3(f.auc) + '</td><td>' + (f.cum * 100).toFixed(1) + '%</td></tr>').join('');
    $('#btFolds').innerHTML = rows ? '<table class="tbl bt-tbl"><thead><tr><th>样本外交易日</th><th>Top10 命中</th><th>随机基准</th><th>超额</th><th>当日 ACC</th><th>当日 AUC</th><th>累计超额</th></tr></thead><tbody>' + rows + '</tbody></table>' : '';
    const c1 = chart($('#btHitChart'));
    if (c1) {
      c1.setOption({
        grid: { left: 40, right: 14, top: 22, bottom: 26 },
        tooltip: { trigger: 'axis' },
        legend: { data: ['Top10 命中', '随机基准'], textStyle: { color: '#9fb4cc', fontSize: 10 }, top: 0 },
        xAxis: { type: 'category', data: folds.map((f) => (f.day || '').slice(5)), axisLabel: { color: '#7f93ad', fontSize: 9 } },
        yAxis: { type: 'value', max: 1, axisLabel: { color: '#7f93ad', fontSize: 9, formatter: (v) => (v * 100).toFixed(0) + '%' } },
        series: [
          { name: 'Top10 命中', type: 'bar', data: folds.map((f) => f.hit), itemStyle: { color: '#ff5c5c' }, barMaxWidth: 14 },
          { name: '随机基准', type: 'line', data: folds.map((f) => f.base), lineStyle: { color: '#ff8a4c' }, symbolSize: 4 }
        ]
      });
    }
    const c2 = chart($('#btCumChart'));
    if (c2) {
      c2.setOption({
        grid: { left: 44, right: 14, top: 22, bottom: 26 },
        tooltip: { trigger: 'axis' },
        xAxis: { type: 'category', data: folds.map((f) => (f.day || '').slice(5)), axisLabel: { color: '#7f93ad', fontSize: 9 } },
        yAxis: { type: 'value', axisLabel: { color: '#7f93ad', fontSize: 9, formatter: (v) => (v * 100).toFixed(0) + '%' } },
        series: [{ type: 'line', data: folds.map((f) => f.cum), smooth: true, lineStyle: { color: '#ffd166' }, areaStyle: { opacity: 0.12 } }]
      });
    }
    $('#btNote').innerHTML = '当前线上模型：' + esc(cur.model || 'fastText') + '；参数经过网格自动调优选点（dim/lr/epoch），walk-forward 逐日滚动：第 t 日只用 t 之前样本训练，预测第 t 日热度延续概率，Top10 命中与随机基准对比。标签定义：' + esc(cur.label || '3 日新闻提及强度（权重和）截面前 1/3') + '。数据时间：' + esc(cur.generatedAt || '—') + '。' + esc(cur.note || '') + ' 随机森林对照实验已归档，不再作为线上依据；样本外天数有限，命中率波动较大，不构成投资建议。';
    renderCompanyBacktest();
    renderCycleBacktest();
    renderPlaybookBacktest();
    }

  function renderCompanyBacktest() {
    const cb = D.companyBacktest || {};
    const box = $('#cbBody');
    if (!box) return;
    if (!cb.horizons) { box.innerHTML = '<div class="dim" style="padding:10px">暂无受益公司回测数据（运行 pipeline/company_backtest.py 生成）</div>'; return; }
    const hs = ['1', '3', '5'];
    const cn = { '1': '未来 1 日', '3': '未来 3 日', '5': '未来 5 日' };
    const pc = (x, pct) => (x == null ? '—' : (x > 0 ? '+' : '') + (+x).toFixed(2) + (pct ? '%' : ''));
    const wr = (x) => (x == null ? '—' : (x * 100).toFixed(1) + '%');
    const cards = hs.map((h) => {
      const o = cb.horizons[h] || {};
      const a = o.all || {}, s2 = o.strong || {};
      return '<div class="cb-card"><div class="cb-h">' + cn[h] + '</div>' +
        '<div class="cb-row"><span>全样本</span><b class="' + (a.excess >= 0 ? 'up' : 'down') + '">胜率 ' + wr(a.winRate) + ' · 均值 ' + pc(a.avgRet, 1) + ' · 超额 ' + pc(a.excess, 1) + '</b></div>' +
        '<div class="cb-row"><span>趋势精选</span><b class="' + (s2.excess >= 0 ? 'up' : 'down') + '">胜率 ' + wr(s2.winRate) + ' · 均值 ' + pc(s2.avgRet, 1) + ' · 超额 ' + pc(s2.excess, 1) + '</b></div>' +
        '<div class="cb-n">样本 ' + (a.n || 0) + ' / ' + (s2.n || 0) + '（全样本/精选）· 基准 ' + pc(a.bench, 1) + '</div></div>';
    }).join('');

    const srows = (cb.stockStats || []).slice(0, 20).map((x) => {
      const tgs = (x.themes || []).map((n) => '<span class="cb-tag">' + esc(n) + '</span>').join('');
      return '<tr><td class="cb-nm">' + esc(x.name) + '<span class="cb-cd">' + esc(x.code) + '</span></td>' +
        '<td>' + (x.n || 0) + '</td>' +
        '<td class="' + (x.avg1 >= 0 ? 'up' : 'down') + '">' + pc(x.avg1, 1) + '</td>' +
        '<td class="' + (x.avg3 >= 0 ? 'up' : 'down') + '">' + pc(x.avg3, 1) + '</td>' +
        '<td class="' + (x.avg5 >= 0 ? 'up' : 'down') + '">' + pc(x.avg5, 1) + '</td>' +
        '<td>' + wr(x.win3) + '</td><td class="cb-tg">' + tgs + '</td></tr>';
    }).join('');

    const trows = (cb.themeStats || []).slice(0, 12).map((x) =>
      '<tr><td class="cb-nm">' + esc(x.name) + '</td><td>' + (x.days || 0) + '</td>' +
      '<td class="' + (x.avg1 >= 0 ? 'up' : 'down') + '">' + pc(x.avg1, 1) + '</td>' +
      '<td class="' + (x.avg3 >= 0 ? 'up' : 'down') + '">' + pc(x.avg3, 1) + '</td>' +
      '<td class="' + (x.avg5 >= 0 ? 'up' : 'down') + '">' + pc(x.avg5, 1) + '</td>' +
      '<td>' + wr(x.win3) + '</td></tr>').join('');

    const rows = (cb.folds || []).slice().reverse().slice(0, 20).map((f) => {
      const ts = (f.themes || []).map((x) => esc(x.name)).join(' / ');
      const avg = (k) => { const v = (f.themes || []).map((x) => x[k]).filter((x) => x != null); if (!v.length) return null; return v.reduce((a, b) => a + b, 0) / v.length; };
      const cell = (x) => '<td class="' + (x > 0 ? 'up' : (x < 0 ? 'down' : '')) + '">' + pc(x, 1) + '</td>';
      return '<tr><td>' + esc((f.day || '').slice(5)) + '</td><td class="cb-th">' + ts + '</td><td>' + (f.stocks || 0) + '</td>' + cell(avg('r1')) + cell(avg('r3')) + cell(avg('r5')) + '</tr>';
    }).join('');

    box.innerHTML = '<div class="cb-cards">' + cards + '</div>' +
      '<div class="cb-meta">' + esc(cb.method || '') + ' · 共 ' + (cb.days || 0) + ' 个交易日 · 每日样本 ' + ((cb.sample && cb.sample.avgPerDay) || 0) + ' 只（' + ((cb.sample && cb.sample.minPerDay) || 0) + '~' + ((cb.sample && cb.sample.maxPerDay) || 0) + '） · 生成 ' + esc(cb.generatedAt || '') + '</div>' +
      '<div class="cb-grid">' +
        '<div class="cb-col"><h4>受益个股 · 按 3 日平均涨幅前 20</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>个股</th><th>次数</th><th>1日均涨</th><th>3日均涨</th><th>5日均涨</th><th>3日胜率</th><th>关联题材</th></tr></thead><tbody>' + (srows || '<tr><td colspan="7" class="dim">样本不足</td></tr>') + '</tbody></table></div></div>' +
        '<div class="cb-col"><h4>题材 · 按 3 日胜率前 12</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>题材</th><th>入选次数</th><th>1日均涨</th><th>3日均涨</th><th>5日均涨</th><th>3日胜率</th></tr></thead><tbody>' + (trows || '<tr><td colspan="6" class="dim">样本不足</td></tr>') + '</tbody></table></div></div>' +
      '</div>' +
      (rows ? '<h4 style="margin:10px 0 6px;font-size:12px">逐日明细（最近 20 个交易日）</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>日期</th><th>选中题材（前三）</th><th>样本股</th><th>次日均涨</th><th>3日均涨</th><th>5日均涨</th></tr></thead><tbody>' + rows + '</tbody></table></div>' : '');
  }

  function renderCycleBacktest() {
    const cb = D.cycleBacktest || {};
    const box = $('#cyBody');
    if (!box) return;
    if (!cb.horizons) { box.innerHTML = '<div class="dim" style="padding:10px">暂无质心移动回测（运行 pipeline/cycle_backtest.py）</div>'; return; }
    const hs = [['1', '1 日'], ['3', '3 日'], ['5', '5 日']];
    const pc = (x) => (x == null ? '—' : (x > 0 ? '+' : '') + (+x).toFixed(2) + '%');
    const wr = (x) => (x == null ? '—' : (x * 100).toFixed(1) + '%');
    const rows = [['toward', '向质心移动', 'moved'], ['away', '对照组（远离质心）', 'away']].map(([k, label, cls]) => {
      const o = cb.horizons[k] || {};
      const cells = hs.map(([h]) => {
        const v = o[h] || {};
        return '<td class="' + (v.excess >= 0 ? 'up' : 'down') + '">' + wr(v.winRate) + '<span class="cy-sub">' + pc(v.avgRet) + ' / ' + (v.excess >= 0 ? '+' : '') + (+(v.excess || 0)).toFixed(2) + 'pt</span></td>';
      }).join('');
      const n = (o['1'] || {}).n || 0;
      return '<tr class="' + cls + '"><td class="cb-nm">' + label + '<span class="cb-cd">n=' + n + '</span></td>' + cells + '</tr>';
    }).join('');
    const srows = (cb.stockStats || []).slice(0, 15).map((x) =>
      '<tr><td class="cb-nm">' + esc(x.name) + '<span class="cb-cd">' + esc(x.code) + '</span></td><td>' + (x.n || 0) + '</td>' +
      '<td class="' + (x.avg1 >= 0 ? 'up' : 'down') + '">' + pc(x.avg1) + '</td>' +
      '<td class="' + (x.avg3 >= 0 ? 'up' : 'down') + '">' + pc(x.avg3) + '</td>' +
      '<td class="' + (x.avg5 >= 0 ? 'up' : 'down') + '">' + pc(x.avg5) + '</td>' +
      '<td>' + wr(x.win3) + '</td></tr>').join('');
    const trows = (cb.themeStats || []).slice(0, 12).map((x) =>
      '<tr><td class="cb-nm">' + esc(x.name) + '</td><td>' + (x.days || 0) + '</td>' +
      '<td class="' + (x.avg1 >= 0 ? 'up' : 'down') + '">' + pc(x.avg1) + '</td>' +
      '<td class="' + (x.avg3 >= 0 ? 'up' : 'down') + '">' + pc(x.avg3) + '</td>' +
      '<td class="' + (x.avg5 >= 0 ? 'up' : 'down') + '">' + pc(x.avg5) + '</td><td>' + wr(x.win3) + '</td></tr>').join('');
    const drows = (cb.folds || []).slice(-12).reverse().map((f) => {
      const names2 = (f.toward || []).map((x) => esc(x.name) + '<span class="cy-d">+' + x.delta + '</span>').join('、');
      return '<tr><td>' + esc((f.day || '').slice(5)) + '</td><td class="dim">(' + (f.centroid || []).join(', ') + ')</td><td>' + names2 + '</td><td>' + (f.n || 0) + '</td></tr>';
    }).join('');
    box.innerHTML =
      '<div class="cy-cmp"><table class="tbl cy-tbl"><thead><tr><th>组别</th><th>未来 1 日 胜率 / 均值 / 超额</th><th>未来 3 日</th><th>未来 5 日</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
      '<div class="cb-meta">' + esc(cb.method || '') + ' · ' + (cb.days || 0) + ' 个交易日 · 主题 ' + (cb.themes || 0) + ' 个 · fallback ' + (cb.fallbackDays || 0) + ' 次 · 生成 ' + esc(cb.generatedAt || '') + '</div>' +
      '<div class="cb-grid">' +
        '<div class="cb-col"><h4>向质心移动组 · 受益个股（按 3 日均涨前 15）</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>个股</th><th>次数</th><th>1日均涨</th><th>3日均涨</th><th>5日均涨</th><th>3日胜率</th></tr></thead><tbody>' + (srows || '<tr><td colspan="6" class="dim">样本不足</td></tr>') + '</tbody></table></div></div>' +
        '<div class="cb-col"><h4>向质心移动组 · 题材（按 3 日胜率前 12）</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>题材</th><th>移动次数</th><th>1日均涨</th><th>3日均涨</th><th>5日均涨</th><th>3日胜率</th></tr></thead><tbody>' + (trows || '<tr><td colspan="6" class="dim">样本不足</td></tr>') + '</tbody></table></div></div>' +
      '</div>' +
      (drows ? '<h4 style="margin:10px 0 6px;font-size:12px">最近 12 个交易日的移动题材（括号内为靠拢幅度，正=靠近质心）</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>日期</th><th>质心 (x,y)</th><th>向质心移动 Top3</th><th>样本股</th></tr></thead><tbody>' + drows + '</tbody></table></div>' : '');
  }

  function renderPlaybookBacktest() {
    const cb = D.playbookBacktest || {};
    const box = $('#pbBody');
    if (!box) return;
    if (!cb.horizons) { box.innerHTML = '<div class="dim" style="padding:10px">暂无手册流程回测（运行 pipeline/playbook_backtest.py）</div>'; return; }
    const hs = [['1', '1 日'], ['3', '3 日'], ['5', '5 日']];
    const pc = (x) => (x == null ? '—' : (x > 0 ? '+' : '') + (+x).toFixed(2) + '%');
    const wr = (x) => (x == null ? '—' : (x * 100).toFixed(1) + '%');
    const rows = [['A', 'A · 潜伏抬头（30~50 / 50~65 / 排名上升）', 'moved'],
                  ['C', 'C · 放宽区间（20~60 / 40~75）', ''],
                  ['B', 'B · 对照：当日综合排名前三', 'away']].map(([k, label, cls]) => {
      const o = cb.horizons[k] || {};
      const cells = hs.map(([h]) => {
        const v = o[h] || {};
        return '<td class="' + (v.excess >= 0 ? 'up' : 'down') + '">' + wr(v.winRate) + '<span class="cy-sub">' + pc(v.avgRet) + ' / ' + (v.excess >= 0 ? '+' : '') + (+(v.excess || 0)).toFixed(2) + 'pt</span></td>';
      }).join('');
      const n = (o['1'] || {}).n || 0;
      return '<tr class="' + cls + '"><td class="cb-nm">' + label + '<span class="cb-cd">n=' + n + '</span></td>' + cells + '</tr>';
    }).join('');
    const srows = (cb.stockStats || []).slice(0, 12).map((x) =>
      '<tr><td class="cb-nm">' + esc(x.name) + '<span class="cb-cd">' + esc(x.code) + '</span></td><td>' + (x.n || 0) + '</td>' +
      '<td class="' + (x.avg1 >= 0 ? 'up' : 'down') + '">' + pc(x.avg1) + '</td>' +
      '<td class="' + (x.avg3 >= 0 ? 'up' : 'down') + '">' + pc(x.avg3) + '</td>' +
      '<td class="' + (x.avg5 >= 0 ? 'up' : 'down') + '">' + pc(x.avg5) + '</td><td>' + wr(x.win3) + '</td></tr>').join('');
    const trows = (cb.themeStats || []).slice(0, 10).map((x) =>
      '<tr><td class="cb-nm">' + esc(x.name) + '</td><td>' + (x.n || 0) + '</td>' +
      '<td class="' + (x.avg1 >= 0 ? 'up' : 'down') + '">' + pc(x.avg1) + '</td>' +
      '<td class="' + (x.avg3 >= 0 ? 'up' : 'down') + '">' + pc(x.avg3) + '</td>' +
      '<td class="' + (x.avg5 >= 0 ? 'up' : 'down') + '">' + pc(x.avg5) + '</td><td>' + wr(x.win3) + '</td></tr>').join('');
    const drows = (cb.folds || []).filter((f) => (f.A || []).length).slice(-10).reverse().map((f) => {
      const a = (f.A || []).map((x) => esc(x.name) + '<span class="cy-d">' + (x.x || '') + '/' + (x.y || '') + ' ▲' + (x.delta || 0) + '</span>').join('、');
      return '<tr><td>' + esc((f.day || '').slice(5)) + '</td><td>' + a + '</td><td>' + (f.nA || 0) + '</td></tr>';
    }).join('');
    box.innerHTML =
      '<div class="cy-cmp"><table class="tbl cy-tbl"><thead><tr><th>组别</th><th>未来 1 日 胜率/均值/超额</th><th>未来 3 日</th><th>未来 5 日</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
      '<div class="cb-meta">' + esc(cb.method || '') + ' · ' + (cb.days || 0) + ' 个交易日 · A 组共选出 ' + ((cb.picks && cb.picks.A) || 0) + ' 个题材 · fallback ' + (cb.fallbackDays || 0) + ' 次 · 生成 ' + esc(cb.generatedAt || '') + '</div>' +
      '<div class="cb-grid">' +
        '<div class="cb-col"><h4>A 组（潜伏抬头）· 受益个股（按 3 日均涨前 12）</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>个股</th><th>次数</th><th>1日均涨</th><th>3日均涨</th><th>5日均涨</th><th>3日胜率</th></tr></thead><tbody>' + (srows || '<tr><td colspan="6" class="dim">样本不足</td></tr>') + '</tbody></table></div></div>' +
        '<div class="cb-col"><h4>A 组 · 题材（按 3 日胜率前 10）</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>题材</th><th>次数</th><th>1日均涨</th><th>3日均涨</th><th>5日均涨</th><th>3日胜率</th></tr></thead><tbody>' + (trows || '<tr><td colspan="6" class="dim">样本不足</td></tr>') + '</tbody></table></div></div>' +
      '</div>' +
      (drows ? '<h4 style="margin:10px 0 6px;font-size:12px">触发日（资金分/概率分位 ▲排名上升）</h4><div class="cb-tblwrap"><table class="tbl cb-tbl"><thead><tr><th>日期</th><th>A 组题材（x/y ▲上升位次）</th><th>样本股</th></tr></thead><tbody>' + drows + '</tbody></table></div>' : '');
  }

  function renderMethod() {
    const m = D.method || {};
    const row = (k, v) => '<div class="nw-sec"><h4>' + k + '</h4><div class="nw-chain">' + esc(typeof v === 'string' ? v : JSON.stringify(v)) + '</div></div>';
    $('#methodDoc').innerHTML = '<h3 style="margin:0 0 8px;font-size:13px">口径说明</h3>' +
      row('题材概率', m.rank) + row('新闻三性', m.quality) + row('变化类型', m.change) +
      row('切词', m.tokenize) + row('资金分', m.fund) + row('偏离', m.deviation) + row('数据源', m.source) +
      '<div class="nw-sec"><div class="nw-empty">' + esc(D.disclaimer || '') + '</div></div>';
  }

  /* ---------------- 日报（AI 解读） ---------------- */
  const AI_STORE = 'pano_ai_v1';
  let lastReportText = '';
  const RH_KEY = 'pano_rep_hist_v1';
  function rhLoad() { try { return JSON.parse(localStorage.getItem(RH_KEY) || '[]') || []; } catch (e) { return []; } }
  function rhStore(list) { try { localStorage.setItem(RH_KEY, JSON.stringify(list.slice(0, 20))); } catch (e) {} }
  function rhSave(kind, text, model) {
    if (!text) return;
    const list = rhLoad();
    if (list[0] && list[0].text === text) return;
    list.unshift({ ts: Date.now(), kind: kind, model: model || '', text: text });
    rhStore(list);
    rhRender();
  }
  function rhRender() {
    const sel = $('#repHist');
    if (!sel) return;
    const list = rhLoad();
    sel.innerHTML = '<option value="">历史日报（' + list.length + '）…</option>' + list.map((r, i) =>
      '<option value="' + i + '">' + new Date(r.ts).toLocaleString() + ' · ' +
      (r.kind === 'ai' ? 'AI ' + (r.model || '') : '模板版') + '</option>').join('');
  }
  function rhLoadIndex(i) {
    const r = rhLoad()[i];
    if (!r) return;
    lastReportText = r.text;
    $('#modalBody').innerHTML = mdRender(r.text);
    setAiStatus('已载入历史日报 · ' + new Date(r.ts).toLocaleString() + ' · ' + (r.kind === 'ai' ? 'AI ' + (r.model || '') : '模板版'));
  }

  function aiCfg() {
    try { return JSON.parse(localStorage.getItem(AI_STORE) || '{}') || {}; } catch (e) { return {}; }
  }
  function aiSave(cfg) { try { localStorage.setItem(AI_STORE, JSON.stringify(cfg)); } catch (e) {} }

  function buildTemplateReport() {
    const L = [];
    const ix = (D.market && D.market.index) || {};
    const dir = (D.market && D.market.direction) || {};
    const cur = (D.backtest || {}).current || {};
    L.push('# 股票全景日报 ' + String(D.generatedAt || '').slice(0, 16).replace('T', ' '));
    L.push('');
    L.push('## 一、市场方向');
    L.push('- 上证 ' + (ix.close || '—') + '（' + pct(ix.chg) + '，' + (ix.date || '') + '）');
    L.push('- 下一交易日 ' + (dir.targetDate || '—') + '：上涨概率 ' + (dir.upProbability != null ? (dir.upProbability * 100).toFixed(1) + '%' : '—') + '，' + (dir.label || '') + (dir.heatLabel ? '，' + dir.heatLabel : ''));
    L.push('');
    L.push('## 二、题材主线（按催生概率）');
    (D.themes || []).slice(0, 10).forEach((t, i) => {
      L.push((i + 1) + '. ' + t.name + ' — 概率 ' + Math.round(t.prob * 100) + '%，资金 ' + Math.round(t.fund) + '，' + (t.quad || '') + (t.board ? '，板块 ' + pct(t.board.chg) : ''));
    });
    L.push('');
    L.push('## 三、四类变化事件');
    ['policy', 'industry', 'social', 'company'].forEach((k) => {
      L.push('### ' + typeLabel(k));
      ((D.events || {})[k] || []).slice(0, 4).forEach((e) => L.push('- [' + (e.official ? '官方' : '媒体') + '] ' + e.title + '（热度 ' + Math.round(e.heat || 0) + '，' + (e.source || '') + '）'));
    });
    L.push('');
    L.push('## 四、官方要闻');
    (D.officialNews || []).slice(0, 5).forEach((e) => L.push('- ' + e.title + '（' + (e.source || '') + ' ' + (e.time || '') + '，' + typeLabel(e.type) + '）'));
    L.push('');
    L.push('## 五、产业链与受益公司');
    (D.themes || []).slice(0, 6).forEach((t) => {
      const cos = (t.stockList || []).slice(0, 4).map((s) => s.name).join('、');
      L.push('- ' + t.name + '：' + ((t.chainLabels && t.chainLabels.up || []).join('/') || '上游') + ' → ' + ((t.chainLabels && t.chainLabels.mid || []).join('/') || '中游') + ' → ' + ((t.chainLabels && t.chainLabels.down || []).join('/') || '下游') + (cos ? '；受益：' + cos : ''));
    });
    L.push('');
    L.push('## 六、模型与风险');
    L.push('- 当前模型：fastText 题材热度概率；样本外 AUC ' + ((cur.mean || {}).auc == null ? '—' : (cur.mean.auc).toFixed(3)) + '，Top10 命中 ' + ((cur.mean || {}).top10Hit == null ? '—' : ((cur.mean.top10Hit) * 100).toFixed(1) + '%') + '。');
    L.push('- 概率为截面相对分位，非绝对胜率；资金分为成交额活跃度代理（无主力净额）；样本外天数有限，不构成投资建议。');
    return L.join('\n');
  }

  function aiPayload() {
    const dir = (D.market && D.market.direction) || {};
    const ix = (D.market && D.market.index) || {};
    const cur = (D.backtest || {}).current || {};
    const pack = (arr, n) => (arr || []).slice(0, n);
    const evs = {};
    ['policy', 'industry', 'social', 'company'].forEach((k) => {
      evs[k] = pack((D.events || {})[k], 5).map((e) => ({ title: e.title, heat: Math.round(e.heat || 0), official: !!e.official, source: e.source, type: e.type, themes: e.themes }));
    });
    return {
      asOf: D.generatedAt, index: { code: ix.code, close: ix.close, chg: ix.chg, date: ix.date },
      direction: dir,
      quadrant: { 主线: 0, 潜伏: 0, 拥挤: 0, 冷门: 0 },
      themes: pack(D.themes, 12).map((t) => ({
        name: t.name, prob: +((t.prob || 0) * 100).toFixed(1), fund: Math.round(t.fund || 0), quad: t.quad,
        board: t.board ? { name: t.board.name, chg: t.board.chg } : null,
        chain: t.chainLabels || t.chain || null,
        stocks: pack(t.stockList, 4).map((s) => ({ name: s.name, code: s.code, chg: s.chg, score: s.score == null ? null : +(s.score * 100).toFixed(1) }))
      })),
      events: evs,
      official: pack(D.officialNews, 6).map((e) => ({ title: e.title, source: e.source, time: e.time, type: e.type })),
      stockPool: pack(D.stocks, 8).map((s) => ({ name: s.name, code: s.code, theme: s.theme, chg: s.chg, score: s.score == null ? null : +(s.score * 100).toFixed(1) })),
      backtest: { model: cur.model, mean: cur.mean, samples: cur.samples, labelDays: cur.labelDays, generatedAt: cur.generatedAt }
    };
  }

  const AI_SYSTEM = [
    '你是一名资深 A 股市场分析师，兼具卖方策略与专业交易员的视角。你熟悉市场运转的底层逻辑：流动性与风险偏好、资金博弈与筹码结构、政策—产业—公司业绩的传导链条、估值与情绪的周期、题材炒作的接力与退潮规律、量化与主观资金的相互强化。',
    '任务：基于用户提供的结构化数据，写一份可读、可执行的每日市场研究报告（Markdown）。',
    '硬性要求：',
    '1) 只能使用给定数据做事实陈述；推断必须标注为推断，并给出依据与失效条件。',
    '2) 结构固定为：① 一句话结论；② 市场环境与方向（指数、风险偏好、结构特征）；③ 主线与梯队（题材概率/资金/象限，解释为什么强，是政策、产业还是资金驱动）；④ 资金与筹码（成交额/涨幅/换手代理，说明拥挤与分歧）；⑤ 产业链传导与受益标的（上游/中游/下游，按确定性分层，点明风险）；⑥ 事件与政策解读（区分官方与媒体，指出影响路径与持续性）；⑦ 明日观察清单（3-5 条可验证信号）；⑧ 风险提示。',
    '3) 每节 2-4 句，避免空话与堆砌形容词；数字与数据点必须来自输入。',
    '4) 明确说明「不构成投资建议」。',
    '5) 用中文，Markdown，不超过 1200 字。'
  ].join('\n');

  function mdRender(md) {
    const esc2 = (x) => String(x).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    const lines = String(md || '').split('\n');
    let html = '';
    let inList = false;
    lines.forEach((ln) => {
      const t = ln.trim();
      if (/^#{1,3}\s/.test(t)) {
        if (inList) { html += '</ul>'; inList = false; }
        const lvl = t.match(/^#+/)[0].length;
        html += '<h' + (lvl + 2) + '>' + esc2(t.replace(/^#+\s*/, '')) + '</h' + (lvl + 2) + '>';
      } else if (/^[-*]\s+/.test(t)) {
        if (!inList) { html += '<ul>'; inList = true; }
        html += '<li>' + esc2(t.replace(/^[-*]\s+/, '')) + '</li>';
      } else if (!t) {
        if (inList) { html += '</ul>'; inList = false; }
      } else {
        if (inList) { html += '</ul>'; inList = false; }
        html += '<p>' + esc2(t) + '</p>';
      }
    });
    if (inList) html += '</ul>';
    return html.replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
  }

  function setAiStatus(txt, cls) {
    const el = $('#aiStatus');
    if (!el) return;
    el.textContent = txt || '';
    el.className = 'ai-status' + (cls ? ' ' + cls : '');
  }

  async function genAiReport() {
    const cfg = aiCfg();
    const key = ($('#aiKey').value || cfg.key || '').trim();
    const model = $('#aiModel').value || cfg.model || 'deepseek-chat';
    if (!key) { setAiStatus('请先填写 DeepSeek API Key（仅保存在本机浏览器）', 'err'); return; }
    aiSave({ key: key, model: model });
    setAiStatus('正在请求 DeepSeek…', 'busy');
    $('#modalBody').innerHTML = '<p class="dim">生成中，通常需要 10~40 秒…</p>';
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 90000);
    try {
      const res = await fetch('https://api.deepseek.com/chat/completions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key },
        body: JSON.stringify({
          model: model,
          temperature: 0.55,
          max_tokens: 2200,
          messages: [
            { role: 'system', content: AI_SYSTEM },
            { role: 'user', content: '以下是今日全景数据（JSON）：\n' + JSON.stringify(aiPayload(), null, 1) + '\n\n请按约定结构输出研究报告。' }
          ]
        }),
        signal: ctrl.signal
      });
      if (!res.ok) {
        const t = await res.text();
        let msg = t;
        try { const j = JSON.parse(t); msg = (j.error && (j.error.message || j.error.code)) || t; } catch (e) {}
        throw new Error('HTTP ' + res.status + '：' + String(msg).slice(0, 200));
      }
      const j = await res.json();
      const md = (((j.choices || [])[0] || {}).message || {}).content || '';
      if (!md.trim()) throw new Error('返回内容为空');
      lastReportText = md;
      $('#modalBody').innerHTML = mdRender(md);
      rhSave('ai', md, model);
      setAiStatus('已生成 · ' + model + ' · ' + new Date().toLocaleTimeString(), 'ok');
    } catch (e) {
      const reason = e && e.name === 'AbortError' ? '请求超时（90s）' : (e && e.message ? e.message : String(e));
      setAiStatus('AI 生成失败：' + reason, 'err');
      lastReportText = buildTemplateReport();
      $('#modalBody').innerHTML = mdRender(lastReportText) + '<p class="dim">（上面为规则模板回退；修复 Key/网络后可点「AI 生成 / 重写」重试）</p>';
    } finally {
      clearTimeout(timer);
    }
  }

  function openReport() {
    const cfg = aiCfg();
    $('#modal').hidden = false;
    $('#aiKey').value = cfg.key || '';
    $('#aiModel').value = cfg.model || 'deepseek-chat';
    rhRender();
    const hist = rhLoad();
    if (hist.length && hist[0].text) {
      lastReportText = hist[0].text;
      $('#modalBody').innerHTML = mdRender(hist[0].text);
      setAiStatus('已加载最近一次日报 · ' + new Date(hist[0].ts).toLocaleString() + ' · ' +
        (hist[0].kind === 'ai' ? 'AI ' + (hist[0].model || '') : '模板版') + '（可下拉历史或重新生成）');
    } else {
      lastReportText = buildTemplateReport();
      $('#modalBody').innerHTML = mdRender(lastReportText);
      setAiStatus('当前为模板日报（旧版）；填写 DeepSeek Key 后可生成 AI 深度版');
    }
  }


  /* ---------------- 视图/事件 ---------------- */
  function switchView(v) {
    $$('#tabs .tab').forEach((b) => b.classList.toggle('active', b.dataset.view === v));
    $$('.view').forEach((s) => s.classList.toggle('active', s.dataset.view === v));
    const ml = document.getElementById('methodLink');
    if (ml) ml.textContent = v === 'method' ? '返回' : '说明';
    const sv = document.querySelector('.view.active');
    if (sv) sv.scrollTop = 0;
    setTimeout(() => {
      Object.values(charts).forEach((c) => c && c.resize());
      if (v === 'overview') drawCycleOverlay();
    }, 60);
    setTimeout(() => { if (v === 'overview') drawCycleOverlay(); }, 320);
    setTimeout(() => { if (v === 'overview') fitColumns(); }, 380);
  }
  function showChain(on) {
    const box = document.getElementById('chainInline');
    if (box) box.hidden = !on;
    if (on) setTimeout(() => { const el = document.getElementById('chainInline'); if (el) el.scrollIntoView({ block: 'nearest' }); }, 30);
  }
  function switchMid() { /* 产业链已并入题材榜单窗口 */ }

  function closeAll() {
    ['#modalTheme', '#modalStock', '#modalNews', '#modal', '#drawer'].forEach((s) => { const el = $(s); if (el) el.hidden = true; });
  }

  function bind() {
    $('#tabs').addEventListener('click', (e) => { const b = e.target.closest('.tab'); if (b) switchView(b.dataset.view); });
    const cc = document.getElementById('chainClose');
    if (cc) cc.addEventListener('click', () => showChain(false));
    const bcl = document.getElementById('blClear');
    if (bcl) bcl.addEventListener('click', () => clearBenefit());
    const qb = document.getElementById('qualBar');
    if (qb) qb.addEventListener('click', (e) => {
      const b = e.target.closest('.q-btn');
      if (!b) return;
      const mode = b.dataset.sort;
      S.sortMode = (S.sortMode === mode) ? 'default' : mode;
      $$('#qualBar .q-btn').forEach((x) => x.classList.toggle('active', x.dataset.sort === S.sortMode));
      renderCause();
      toast(S.sortMode === 'default' ? '已恢复默认排序' : ('排序已切换：' + sortLabel()));
    });
    $('#evChips').addEventListener('click', (e) => {
      const c = e.target.closest('.chip'); if (!c) return;
      $$('#evChips .chip').forEach((x) => x.classList.toggle('active', x === c));
      S.evType = c.dataset.type; renderCause();
    });
    $('#newsChips').addEventListener('click', (e) => {
      const c = e.target.closest('.chip'); if (!c) return;
      $$('#newsChips .chip').forEach((x) => x.classList.toggle('active', x === c));
      S.newsType = c.dataset.type; renderNewsPage();
    });
    $('#btnClear').addEventListener('click', () => { S.evType = 'all'; $$('#evChips .chip').forEach((x) => x.classList.toggle('active', x.dataset.type === 'all')); renderCause(); });
    $('#themeList').addEventListener('click', (e) => {
      const fl = e.target.closest('.fund-link');
      if (!fl) return;
      e.stopPropagation();
      selectTheme(fl.dataset.name);
      const box = document.getElementById('ftMini');
      if (box) {
        box.classList.add('flash');
        setTimeout(() => box.classList.remove('flash'), 1200);
        box.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    });
    $('#evSearch').addEventListener('input', (e) => { S.newsQ = e.target.value.trim(); renderNewsPage(); });

    const bck = document.getElementById('btnClearKey');
    if (bck) bck.addEventListener('click', () => {
      try { localStorage.removeItem('pano_ai_v1'); localStorage.removeItem('nw_ai_v1'); } catch (e) {}
      const k = document.getElementById('aiKey');
      if (k) k.value = '';
      const st = document.getElementById('aiStatus');
      if (st) st.textContent = '已清除本机保存的 DeepSeek Key（Key 只存在浏览器 localStorage，从未写入项目文件）';
    });
    $('#btnReload').addEventListener('click', () => { $('#btnReload').textContent = '加载中…'; load(); });
    const mlk = document.getElementById('methodLink');
    if (mlk) mlk.addEventListener('click', (e) => {
      e.preventDefault();
      const av = document.querySelector('.view.active');
      switchView(av && av.dataset.view === 'method' ? 'overview' : 'method');
    });
    $('#btnReport').addEventListener('click', openReport);
    $('#btnGenReport').addEventListener('click', genAiReport);
  const topBtn = $('#btnTopTheme');
  if (topBtn) topBtn.addEventListener('click', () => {
    S.selTheme = null;
    S.pinTheme = null;
    renderThemes();
    paintSel();
    clearBenefit();
    const cc = charts['quadChart'];
    if (cc) cc.dispatchAction({ type: 'downplay', seriesIndex: 1 });
    renderStocks();
    renderFundMini();
  });
  const oldBtn = $('#btnReportOld');
  if (oldBtn) oldBtn.addEventListener('click', () => {
    lastReportText = buildTemplateReport();
    $('#modalBody').innerHTML = mdRender(lastReportText);
    rhSave('tpl', lastReportText);
    setAiStatus('已生成模板日报（旧版）并存入历史；可再点「AI 生成 / 重写」升级');
  });
  const rhSel = $('#repHist');
  if (rhSel) rhSel.addEventListener('change', () => { if (rhSel.value !== '') rhLoadIndex(+rhSel.value); });
  const rhDel = $('#btnRepHistDel');
  if (rhDel) rhDel.addEventListener('click', () => {
    rhStore([]); rhRender();
    setAiStatus('已清空历史日报');
  });
    $('#btnCopy').addEventListener('click', () => navigator.clipboard && navigator.clipboard.writeText(lastReportText || ''));
    $('#btnDownload').addEventListener('click', () => {
      const blob = new Blob([lastReportText || ''], { type: 'text/markdown;charset=utf-8' });
      const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'panorama-report-' + Date.now() + '.md'; a.click();
    });
    document.addEventListener('click', (e) => {
      if (['#thClose', '#stClose', '#nwClose', '#btnCloseModal', '#dwClose'].some((s) => e.target.matches(s))) closeAll();
      if (e.target.classList && e.target.classList.contains('modal')) closeAll();
    });
    document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeAll(); });
    $('#autoRefresh').addEventListener('change', (e) => { if (e.target.checked) startAuto(); else clearInterval(S.timer); });
  }
  function startAuto() { clearInterval(S.timer); S.timer = setInterval(() => { if (document.visibilityState === 'visible') load(); }, 60000); }

  bind();
  // 临时自检钩子（v6.2 验证后删除）


  // 深链：表单页 / 回测页 / 日报
  if (/^#(bt|backtest)$/.test(location.hash)) setTimeout(() => switchView('backtest'), 300);
  if (location.hash === '#report') setTimeout(openReport, 400);
  load();
  if (location.hash === '#chain') showChain(true);
  startAuto();
})();

