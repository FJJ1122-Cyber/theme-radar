# 题材雷达 v2（AI 市场雷达）改造说明

本目录是 `wubangxiong/topic-hotspot-miner` 的二次开发副本。原项目是纯前端单页应用（无后端、无构建、无依赖管理），
本次改造在上游代码**零侵入**的前提下，新增一个 Python 数据/模型流水线与一个 AI 分析页面，用于：

1. **词频-逆文档频率（TF-IDF）** 抓取 A 股当日市场热点题材；
2. **随机森林（Random Forest）** 生成市场方向（下一交易日上证指数涨跌概率）。

---

## 一、REA 逆向结论（原项目结构分析）

用 REA（`mcp__rea__analyze_javascript_application`，`format=directory`）对原目录做了静态分析：

| 项 | 结论 |
|---|---|
| 证据 ID | `ev_075e2bdef08531cb69852e55ab4ed966a81f33b454c5a8d872c73c43ce71e82c` |
| 目录摘要 | sha256 `1cadc50862fbd79399bdc10ab725e8e01225f5c6dd23e12562bd79d9d25324ff`，18 个相关文件 |
| 解析结果 | 16 个 JS 全部解析成功，**0 个 ESM 模块**（全部是 `<script>` 全局挂载） |
| 运行时形态 | 无 Electron / 无 IPC / 无 Node 依赖，纯浏览器端 |
| 数据获取 | 不是 `fetch`，而是**动态 `<script>` 标签 JSONP**（5 条可提取的请求线索），因此 CORS 不构成限制 |
| 分析盲区 | 语义图 partial：`echarts.min.js`、`strategy.js`、`theater.js`、`views.js` 超出父级预算被降级，6034 条语义未知 |

### 应用模型（逆向还原）

- 全局命名空间 `window.TR`，由 `assets/*.js` 各文件挂载子模块：
  `TR.data`（行情/板块数据）、`TR.render`（列表渲染）、`TR.scan`（挖掘）、`TR.ai`（DeepSeek 解读）、
  `TR.setup`（设置面板）、`TR.strategy`（推演/回测）、`TR.views`、`TR.feed`、`TR.theater`、`TR.dig`。
- `assets/app.js` 是控制器：`state = {boards, indices, live, loading, filter, sort, query, panel, chart, loadedAt, timer}`。
- 启动顺序：`TR.data.loadCfg()` → `TR.ai.load()` → `TR.strategy.load()` →
  `init(){ TR.scan.boot(); TR.render.list([], true); bind(); TR.setup.init(); load(); }`，
  之后每 **60 秒**静默刷新；`TR.onConfigChange` 防抖 90ms 重算并重绘。
- 视图（`index.html`）：`viewTheater`(1217) / `viewDig`(1310) / `viewRadar`(1337，隐藏) /
  `viewFeed`(1395) / `viewValidation`(1425) / `viewMethod`(1426)；顶栏按钮 `#btnSearch`/`#btnGear`/`#btnRefresh`。
- 数据源（JSONP，无需 Key）：东方财富 `push2/push2his.eastmoney.com`、同花顺 `d.10jqka.com.cn`。

---

## 二、本次改动清单

```
topic-hotspot-miner-v2/
├── index.html                     # 上游文件 + 顶栏新增「AI 雷达」入口（唯一改动）
├── assets/ …                      # 上游原样
├── serve.js                       # 新增：零依赖静态服务器（默认端口 3211）
├── start.bat                      # 新增：双击启动并打开浏览器
├── MODIFICATIONS.md               # 本文件
├── pipeline/
│   └── market_ai.py               # 新增：数据抓取 + TF-IDF + 随机森林 + 预测输出
├── data/
│   ├── raw/kline_000001.json      # 缓存：上证指数日 K
│   ├── raw/news.json              # 缓存：快讯原文
│   └── ai-radar.json              # 流水线产物（前端读取）
└── ai/
    ├── ai-radar.html              # 新增：AI 市场雷达页面
    └── ai-radar.js                # 新增：页面渲染（ECharts 特征重要性等）
```

上游 `assets/*.js`、`index.html` 的既有逻辑**一律未改**，只是在顶栏加了图标入口，保证与原站可以随时 diff 回滚。

---

## 三、TF-IDF 热点算法（`pipeline/market_ai.py`）

数据：东方财富 7×24 快讯（`np-listapi.eastmoney.com`，`sortEnd` 向历史翻页至近 7 天）+ 同花顺快讯补充，
按标题前 40 字去重；每页 100 条。

### 1. 中文切词（无 jieba 依赖）

原环境没有可用分词库，采用「字符 n-gram + 行业词典」混合策略：

- 标题+摘要送入 `tokenize()`：按标点/空白切段，每段生成 **2~4 元字符 n-gram** 作为候选词；
- 行业/题材词典 `LEXICON`（约 300 词：光伏、储能、半导体、算力、机器人、军工、创新药、涨价、减持…）做**命中检测**；
- 命中词典的词在文档词袋中**重复 3 次**（加权），保证「可解释题材词」能压过随机 n-gram 噪声；
- 停用词 `STOP` + 纯数字串过滤。

### 2. 逆文档频率

以**单条快讯为文档**（第 t 条快讯）：

```
idf(w) = ln((1 + N) / (1 + df(w))) + 1
tf(w, doc) = count(w, doc) / len(doc)
```

N 为文档总数，df 为包含该词的文档数，平滑 +1 避免除零并压低泛词权重。

### 3. 当日热度与升温倍数

按天累加 `tf × idf` 得到该词当日权重 `W_today(w)`；取最近 5 个交易日均值 `W_base(w)`：

```
trend(w) = W_today(w) / W_base(w)          # 升温倍数：>1 表示今天被更频繁提及
bonus(w) = 1.35（词典词） / 0.8（≥3 字） / 0.55（2 字泛词）
score(w) = W_today(w) × bonus(w) × (1 + min(2, trend(w)/3))
```

排序后做**包含去重**（短词若被已选长词包含则丢弃，例如"机器人"覆盖"器人"），输出 Top 28。

### 4. 情绪指标

`POS_WORDS`（利好/涨停/中标/涨价/获批/预增…）与 `NEG_WORDS`（利空/跌停/减持/立案/亏损/制裁…）
在全量快讯上计数：

```
score = (pos_hits - neg_hits) / news_count
label = 偏多 (>0.3) / 偏空 (<-0.3) / 中性
```

> 注意：该指标是"报道语气"而非资金流，只作为辅助参考。

---

## 四、随机森林方向模型

**环境约束**：本机 Python 3.12.14 只有 numpy/pandas，scikit-learn 不可安装
（`pip install scikit-learn` 在镜像源报 "No matching distribution"），因此用 numpy **自实现** random forest，
代码见 `pipeline/market_ai.py` 的 `DecisionTree` / `RandomForest` 类：

- 基学习器：CART 分类树，Gini 不纯度；分裂点扫描用前缀和向量化（`cumsum(y)`、`cumsum(y²)`）实现 O(n) 求解，
  避免逐点 O(n²)；
- 参数：`n_trees=300`（最终模型）、`max_depth=8`、`min_leaf=6`、`mtry=√p`；
- Bootstrap 采样 + 随机特征子集；预测概率 = 各树叶子类别均值；
- 特征重要性 = 各节点 `(Gini_parent − Gini_split) × n` 归一化。

### 特征（16 个，全部来自上证指数日 K）

`ret1 ret3 ret5 ret10 ma5_gap ma20_gap ma60_gap vol20 range vol_ratio amt_ratio rsi14 macd_hist bb_pos up_days5 gap_open`

（动量、均线偏离、波动率、量能比、RSI、MACD 柱、布林位置、连涨天数、跳空幅度）

### 标签与验证

- 标签：`y = 1 if close[t+1] > close[t]`（次日涨跌）；
- **walk-forward**（时序滚动重训练，杜绝未来函数）：从第 300 个样本起，每 20 个交易日重训一次，
  仅用当日之前的数据预测当日，步进评估样本外表现；
- 指标：准确率、精确率、召回率、AUC（Mann-Whitney）；
- 最终模型在全量样本上重训，输出**下一交易日上涨概率**与置信度。

> 诚实说明：日频指数方向预测的可预测性很弱。本机实测（2021-12 ~ 2026-12，上证指数 1200 根日 K，
> 84 个 walk-forward 样本外点）为 **准确率 0.583 / 精确率 0.674 / 召回率 0.608 / AUC 0.600**，
> 样本量偏小、置信区间很宽；输出是"概率倾向"而非确定性判断，**不构成投资建议**。

---

## 五、运行方式

```bat
cd /d "D:\Deep Seek Harness\插件安装\topic-hotspot-miner-v2"
python pipeline\market_ai.py          :: 抓数据 + 训练 + 生成 data\ai-radar.json
node serve.js                          :: 默认 http://127.0.0.1:3211/
```

或双击 `start.bat`（自动开浏览器，默认端口 3211；`set PORT=3212` 可换）。

页面入口：

- 题材雷达（原功能）：`http://127.0.0.1:3211/`
- AI 市场雷达（本次新增）：`http://127.0.0.1:3211/ai/ai-radar.html`
  （也可点顶栏的「AI 雷达」图标打开）

可选参数：`--no-fetch`（复用缓存）、`--news-pages N`（快讯翻页上限）、`--trees N`（最终模型树数）、
`--wf-step/--wf-trees/--wf-depth`（walk-forward 粒度，用于控制运行时长）。

依赖：Python 3.10+ 与 numpy（本机已具备：`D:\DeepSeekHarness\home\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`），**无需安装任何新包**。

---

## 六、数据契约（`data/ai-radar.json`）

```jsonc
{
  "generatedAt": "2026-12-01 22:40:00",
  "index":     { "code":"000001", "name":"上证指数", "asOf":"2026-12-01", "close":3900.0, "changePct":0.5, "days":1200 },
  "model":     { "name":"...", "features":["ret1", ...], "walkForward":{"all":{...}, "recent120":{...}},
                 "featureImportance":[{"name":"vol20","value":0.09}, ...], "trainSamples":1140 },
  "prediction":{ "targetDate":"2026-12-02", "upProbability":0.53, "downProbability":0.47,
                 "label":"中性", "confidence":0.06 },
  "news":      { "count":1500, "days":6, "firstDay":"...", "lastDay":"...",
                 "sentiment":{"positive":42, "negative":37, "score":0.01, "label":"中性"} },
  "hotspots":  [{"term":"算力","tfidf":0.0123,"count":38,"trend":2.4,"score":0.05,"isLexicon":true}, ...],
  "disclaimer":"..."
}
```

---

## 七、风险与边界

- 数据源均为公开网页接口（东财/同花顺 JSONP），**可能随时变更或限流**；接口变更时改 `pipeline/market_ai.py` 顶部常量即可；
- 模型结论仅为统计倾向，不构成投资建议；回测/样本外指标已如实展示，不做夸大；
- 上游项目为第三方 MIT 代码，本副本保留原许可与出处；改造部分同样可自由使用；
- 原应用 DeepSeek API Key 仍存 localStorage（浏览器本地），本流水线**不读取也不上传**它。

---

## 八、v3 扩展（新闻催生概率 + 关注度个股）

详见 [THEME_RADAR_V3.md](./THEME_RADAR_V3.md)：数据源与降级策略、新闻三维打分、题材概率模型、关注度个股公式、输出契约与已知限制。入口 i/theme-radar.html（首页顶栏「题材雷达 v3」），后端 pipeline/theme_radar.py → data/theme-radar.json。

---

## 九、v5 扩展：fastText 新闻题材引擎（替代随机森林）

详见 [THEME_FASTTEXT_V5.md](./THEME_FASTTEXT_V5.md)。要点：

- 新增 `pipeline/theme_db.py`（题材库：595 题材 / 221 成分股 / 457 同花顺代码 / 140 产业链规则 / 别名表）→ `data/theme-db.json`；
- 新增 `pipeline/fasttext_np.py`（numpy 自实现 fastText：词 + 子词字符 n-gram + FNV-1a 哈希 + AdaGrad + 网格自动调参）；环境中无法安装原生 fasttext/jieba/sklearn，故自实现，仅依赖 numpy；
- 新增 `pipeline/news_sources.py`（新华网 / 新华财经 / 证券时报 / 新浪 7×24 / 同花顺 五源，权威性·及时性·真实性打分 + 跨源印证）→ `data/raw/news-v5.json`；
- 新增 `pipeline/theme_fasttext.py`（词典优先最长匹配防错切 → (日,题材) 样本 → 3 日热度标签 → walk-forward → 产业穿透受益股）→ `data/theme-fasttext.json`；
- 新增页面 `ai/theme-fasttext.html` + `ai/theme-fasttext.css` + `ai/theme-fasttext.js`；首页顶栏 `#btnFastText`、v3/v4 页面与模型讲解页均已加入口；
- 结论：新闻文本对「未来 3 日炒作热度是否延续」样本外 AUC 0.657（Top10 命中 55% vs 基准 33.8%）；对收益方向基本无预测力（AUC 0.43），页面中的方向概率仅作参考。

## 十、v5.1 事件雷达（政策 / 产业 / 社会变化 → 题材 → 个股）

- 新增 `pipeline/news_events.py`：质量闸门（三性过滤 + 汇总/评论剔除）→ 变化事件识别（政策/产业/社会三类，强词优先）→ 题材聚合（词典优先最长匹配，595 题材/752 词防切错）→ 受益股打分（题材强度 45% + 成交额分位 20% + 涨幅分位 15% + 产业链层级 20%，每题材最多 3 只）
- 新增页面 `ai/event-radar.html` + `event-radar.css` + `event-radar.js`：事件流（可按类型筛选）、题材榜、受益股表、类型/来源 ECharts、方法说明
- 首页 `index.html` 顶栏新增 `#btnEventRadar` 入口
- 输出 `data/event-radar.json`（约 100 KB）：当前 12,255 条新闻 → 命中题材 4,448 → 变化事件 309（政策 189 / 产业 115 / 社会 5）→ 题材 30 / 个股 35；三性均值 权威 0.654 / 及时 0.263 / 真实 0.636
- 说明文档：`EVENT_RADAR_V51.md`


## 十一、全景看板（panorama）

- 新增 `pipeline/panorama.py`：把 radar-v6 + theme-db 合成为 `data/panorama.json`（板块 treemap / 题材 Top30 / 个股 Top20 / 四类事件 / 上下游桑基 / 120 日指数）
- 新增 `ai/panorama.html + panorama.css + panorama.js`：单页全景看板，5 张 ECharts（仪表盘、指数走势、板块 treemap、资金条形、产业桑基）+ 题材榜 / 受益股卡片 / 事件流 / 一键日报
- 首页顶栏新增「股票全景看板」入口（`#btnPanorama`）
- 移除未完成的 `ai/radar-v6.html` 骨架（缺 CSS/JS 的残页），其能力并入 panorama 与 radar-v6.json
- 数据口径：资金动向为代理指标（成交额/涨幅/换手分位），非主力净额；详见 PANORAMA.md

### 十一.1 v4 重构（本地通达信 + 官方新闻 + 四象限弹窗）

- 新增 `pipeline/tdx_local.py`：直接解析本地通达信 `vipdoc/*/lday/*.day`（32 字节结构），提供板块定义（tdxzs.cfg，类型 2 行业 145 / 3 地区 32 / 4 概念 269 / 5 风格 158）、板块近 30 日序列、指数、个股快照与历史；不再依赖东财/同花顺接口
- 新增 `pipeline/official_news.py`：抓中国政府网 / 发改委 / 证监会 / 央行 / 财政部 / 统计局 / 工信部列表页，`authority=1.0`、`official=true`，缓存 `data/raw/official-news.json`（TTL 30 分钟）
- `pipeline/panorama.py` 重写为 v4：行情全部换成本地 TDX；题材概率 = 0.55 fastText + 0.30 新闻变化 + 0.15 TF-IDF，再做当日截面校准（0.05+0.90×分位），新增资金分（成交额分位 60% + 成交额/5 日均 40%）与四象限（主线/潜伏/拥挤/冷门）；事件流合并官方源（加权、每类最多 6 条、日期过滤 ≥2026-09-01）并计算权威/及时/真实三性；输出 `officialNews`（40 条）与紧凑历史 `history{d,c,v,a}`
- 前端重写：`ai/panorama.html/css/js` 改为 5 视图（全景 / 板块 / 新闻 / 回测 / 说明）+ 三栏因果链；新增四象限散点图、题材/个股弹窗、板块历史抽屉、三性条、官方徽标、日报（含官方要闻）；列表与散点、新闻与题材、题材与个股/产业链全部双向联动
- 文档：`PANORAMA.md` 重写为 v4（布局、数据来源、指标口径、交互速查、局限）；本条目为变更记录
- 验证：`node --check` 通过；HTTP 200（html 8,992 B / css 17,690 B / js 43,764 B / json 850,927 B）；无头 Edge 渲染得到 1 张象限画布、25 个题材行、12 条事件、8 张受益股卡，方向 60.2%、上证 3664.02 正常

### 十一.2 v5 改版（2026-12-06）
- 版面：三栏 0.58fr/2.25fr/0.62fr，中间象限图 300px，右栏收窄为纯受益公司
- 官方新闻从「变化类型」拆出，作为来源与权威加成；官方条目用 classify() 解读 type/change/tags/heat
- 新闻详情弹窗：类型、热度、三性、对应题材、产业链、受益公司、原文
- 产业链隐藏页：题材下拉 + 上中下游三列 + 产业链公司（TDX 板块成分为主体），新增 ai/panorama-v5.css
- 数据：boardStocks/stockList/chainStocks、事件 benefit/heat/type、官方 type/change/tags；模糊匹配使覆盖达 65/80
- 深链 #chain / #theme=名称 / #news=类型-序号

### 十一.3 v5.1（2026-12-06）
- 产业链从子页签改为题材榜窗口内联展开（点题材自动展开，可收起）
- 新增 pipeline/cycle_knn.py：KNN(k=7) 四象限分类 + 四类中心 + 顺时针旋转圆标注 + 市场质心/阶段/轮动方向（近 30 日热点簇质心角度）
- 新闻↔受益公司联动：点新闻高亮受益个股并显示新闻受益条；点个股反向高亮相关新闻；支持 #ev=类型-序号 深链
- panorama.py 注入 cycle 字段（centers/knnMap/market/trail/knnAgree）

### 十一.4 v5.2（产业链内嵌弹窗 / 去轨迹线 / 质心箭头 / 个股指标）
- 前端 i/panorama.js：新增 mchainHtml()（弹窗三列产业链 + 公司点击）、drawCycleOverlay() 增加 .mv 箭头（按象限着色，22px 阈值）、删除 trail 虚线 series（seriesIndex 由 0→1 同步修正）、个股卡与个股弹窗增加 5/20 日、量比、20 日均线偏离、#stock= 深链。
- i/panorama-v5.css：追加 .mv/.mchain/.mcol/.mco/.st-dim 等样式。
- pipeline/tdx_local.py：新增 stock_metrics()；pipeline/panorama.py：met 预计算（修复 out_stocks 使用未定义变量的 NameError），boardStocks/stockList/stocks 输出新指标。
- 数据：data/panorama.json 1,315.8 KB（80 题材 / 37 股 / 604 板块历史 / 87 条官方新闻）。

### 十一.5 v5.3（产业链入弹窗 / 成分股去重 / 全量个股走势）
- pipeline/panorama.py：输出 histDates 与 stockHist（覆盖 themes.boardStocks/stockList/chainStocks 全部代码，418 只）。
- i/panorama.js：选中题材不再内联展开产业链；弹窗删除重复「板块成分股」段、合并为按受益分前 10；个股弹窗回退使用 stockHist，标题随实际天数变化。
- i/panorama-v5.css：隐藏 .chain-inline；新增 .ben-score。
- 数据：data/panorama.json 1,600 KB。

### 十一.6 v5.4（受益股单列 / 备注恢复 / 四象限箭头）
- i/panorama.js：弹窗删除「板块成分股」段、保留「受益股」并加样本缺失说明；mchainHtml() 末尾追加 .mnote 说明条；drawCycleOverlay() 改为每象限取 6 个题材画箭头，近质心时指向下一阶段中心。
- i/panorama-v5.css：新增 .mnote。

### 十一.7 v5.5（气泡大小 / AI 日报 / 回测重构）
- i/panorama.js：symbolSize 改 5 + x*0.09 + y*0.11；
enderBacktest() 重写（5 卡 + #btFolds 表 + 双图 + 口径，仅当前模型）；新增 iCfg/aiSave/buildTemplateReport/aiPayload/AI_SYSTEM/mdRender/genAiReport/openReport；#bt、#report 深链。
- i/panorama.html：#btFolds；日报弹窗改为 AI 工具栏（#aiKey/#aiModel/#btnGenReport/#aiStatus）。
- pipeline/panorama.py：backtest 改为 {current:{...}}，含 folds[day/hit/base/acc/auc/cum]、mean、avgHit/avgBase/cumExcess、label 说明、generatedAt；移除 rfTheme/rfStock 输出。
- 数据：data/panorama.json 1,640,450 B（80 题材 / 37 股 / 604 板块 / 87 官方新闻 / 6 折回测）。

### 十一.8 v5.6（更名 / 旧版清理 / 气泡口径 / 回测日历）
- i/panorama.html：title/brand 改「题材雷达」；回测视图把 #btFolds 移到底部 t-cal-panel 内。
- i/panorama.js：symbolSize 改为 3 + raw*3/sqrt(news)（raw=5+fund*.09+prob*.11，clamp 5~26）。
- i/panorama-v5.css：.bt-folds 300px 滚动 + sticky 表头、.bt-cal-panel 间距。
- index.html：顶栏仅保留 #btnPanorama（题材雷达）与 #btnModelExplainer（模型原理）。
- 删除：i/theme-radar.*、i/theme-fasttext.*、i/event-radar.*、i/ai-radar.*；model-explainer 内外链改指 panorama.html。
- 验证：node --check 通过；HTTP 200（panorama.html 10,994 / js 65,942 / css 13,485 / model-explainer 27,296 / index 96,621 B），旧页面均 404。

### 十一.9 v5.7（图层错位 / 气泡回滚 / 配色统一）
- i/panorama.js：drawCycleOverlay() 增加容器宽度守卫与清空；switchView() 在 resize 后重绘（两段定时）；新增 resize 防抖重绘；symbolSize 回滚为 5 + fund*0.09 + prob*0.11；颜色替换为 红#ff5c5c / 紫#8f7dff / 橙#ff8a4c / 灰蓝#7c92ad；qnote 增加象限 class。
- i/panorama-v5.css：:root{--main:#ff5c5c}、.lg/.badge 四象限配色覆盖、.orbit.* 圆环与标签配色、.qnote.* 配色。
- 验证：node --check 通过；#test-cycle 自检（切全景→回测→板块→全景）后叠加层位置正确，验证后已移除临时钩子。

### 十一.10 v5.8（去序号 / 市场新闻 / 受益公司排名说明 / 旧版日报）
- i/panorama.html：三栏标题去掉 ①②③；「新闻变化」→「市场新闻 · 因 · 事实与变化」；右栏新增 #btnTopTheme；日报弹窗新增 #btnReportOld（模板日报（旧版））。
- i/panorama.js：右栏标题显示「题材 · 概率 · 排名 N」与非榜首提示（	itle 属性带完整信息）；#btnTopTheme 恢复 Top1 并清除高亮；图表点击改为 c.off('click') 后重绑、忽略星标、按 dataIndex 取题材；#btnReportOld 重新渲染模板日报并提示可升级为 AI 版。
- i/panorama-v5.css：.col-hd 横向布局、#stockHd 省略号、#btnTopTheme 紧凑按钮样式。
- 验证：node --check 通过；HTTP 200（html 11,232 B / js 66,9xx B / css 15,046 B）；截图 panorama-v58-shot.png、panorama-v58-low.png、panorama-v58-report.png。

### 十一.11 v5.9（受益公司行情字段 / 新闻联动卡片 / 日报历史）
- pipeline/panorama.py：事件 enefit[] 增加 close/ret5/ret20/amount/prob 字段（源自 oardStocks 与雷达个股），重跑输出 1,667,481 B。
- i/panorama.js：右侧卡片 st-dim 增加「概率 N%」，footer 去掉重复概率（仅保留受益分）；previewEvent() 的新闻受益条改为 .bl-card（含 价/5日/20日/额/概率，点击开个股）；新增 RH_KEY='pano_rep_hist_v1' 与 
hLoad/rhStore/rhSave/rhRender/rhLoadIndex；AI 成功与模板生成自动入库；openReport() 优先加载最近一次历史；新增 #repHist 下拉与 #btnRepHistDel 清空。
- i/panorama.html：日报弹窗 header 增加 #repHist 与 #btnRepHistDel。
- i/panorama-v5.css：新增 .bl-card/.bl-h/.bl-m/.mini-select 样式。
- 验证：node --check 通过；#rep-test 自检确认「历史日报（1）」可加载（钩子验证后已移除）；HTTP 200（html 11,363 B / js 69,7xx B / css 16,202 B / json 1,667,481 B）；截图 panorama-v59-shot.png、panorama-v59-ev.png、panorama-v59-report.png。

### 十一.12 v6.0/v6.1（缓存与卡片显示）
- serve.js：Cache-Control 统一 
o-store（原 html 才 no-store，js/css max-age=300）。
- i/panorama.html：panorama.js?v=60、panorama-v5.css?v=60。
- i/panorama.js：新增 metricsMap()（由 stocks/themes[].boardStocks/stockList/chainStocks 汇总 code→行情），
enderStocks() 合并兜底并显示占位「—」；概率移到题材行右侧 .st-prob；行情改为 2×2 网格。
- i/panorama-v5.css：.st-dim grid、.st-prob、字号微调。
- 验证：node --check（js/serve）通过；服务重启后 html/js/css 均 Cache-Control: no-store；截图 panorama-v60-shot.png。

### 十一.13 v6.2（资金趋势页）
- i/panorama.html：tab「板块」→「资金趋势」；section[data-view=boards] 重写为题材资金趋势（#ftSelect、#ftCards、#ftChart、#ftRows）；原板块表格/筛选标记移除。
- i/panorama.js：oardList/renderBoards 替换为 undThemes()/renderFundTrend()；题材榜行「资金」改为 .fund-link 并加 #themeList 委托点击（拦截冒泡，避免误开题材弹窗）；switchView('boards') 时重绘；初始化改调 
enderFundTrend()。
- i/panorama-v5.css：资金页整页可滚动、.ft-cards/.ft-card/.ft-chart/.ft-note/.mini-select/.fund-link/.tbl tr.sel 样式。
- 验证：node --check 通过；无头 Edge 截图 pipeline/panorama-v62-fund.png（资金页）与 panorama-v62-click.png（从榜单点资金进入）。

### 十一.14 v6.3（资金趋势并入首页）
- i/panorama.html：移除「资金趋势」tab 与 section[data-view="boards"]；中栏 #themeFt 后新增 #ftMini（#ftMiniName/#ftMiniMeta/#ftMiniKpis/#ftMiniChart）。
- i/panorama.js：删除 
enderFundTrend()/tSelect 绑定与 switchView('boards') 分支；新增 undThemes() + 
enderFundMini()（沿用 D.history 的成交额/指数序列）；selectTheme() 末尾调用 
enderFundMini()；load() 末尾再渲染一次；题材榜 .fund-link 点击改为 selectTheme + 面板闪烁 + 平滑滚动。
- i/panorama-v5.css：新增 .ft-mini/.ft-mini-hd/.ft-mini-kpis/.ft-mini-chart/.ft-mini-note/.flash。
- 验证：node --check 通过；HTTP 200（panorama.html 11,438 B / js 72,3xx B / css 18,1xx B）；截图 pipeline/panorama-v63-shot.png（首页底部资金趋势面板随英伟达概念联动）。

### 十一.15 v6.4（滑动窗口 / 居中 tab / 说明右下角）
- i/panorama.html：删除 data-view="method" tab；</main> 前新增 <a class="method-link" id="methodLink">说明</a>。
- i/panorama.js：switchView() 同步 #methodLink 文案（说明/返回）并重置滚动位置；绑定 methodLink 点击在 overview 与 method 间切换；#method 深链。
- i/panorama-v5.css：.tabs{justify-content:center}；overview 自身滚动；.causal{height:auto}；.col.cause/.col.right{position:sticky;max-height:calc(100vh-128px);overflow-y:auto}；.theme-list{flex:none}；.method-link 右下角小字样式与滚动条样式。
- 验证：node --check 通过；无头 Edge 截图 pipeline/panorama-v64-shot.png（1680×1400：榜单完整、tab 居中、右下角说明）与 panorama-v64-method.png（#method 打开说明页，右下角显示「返回」）。

### 十一.16 v6.5（删除旧版 + 方向动画）
- serve.js：/ 映射由 /index.html 改为 /ai/panorama.html，启动日志改为「题材雷达」。
- i/panorama.js：drawCycleOverlay() 中箭头模板增加 <b> 运动粒子与 --len。
- i/panorama-v5.css：.mv 改静态渐变线 + 发光箭头；新增 .mv b 与 @keyframes mvgo（1.5s 循环）。
- 旧页面：index.html、题材热点挖掘器-单文件.html 移入 _archive/topic-hotspot-old-pages-2026-12-06/。

### 十一.17 v6.6 / v6.7（根路径 / 文案 / 三栏对齐）
- serve.js：/ 改为 302 → /ai/panorama.html；无扩展名未知路径同样重定向；移除对已删除 index.html 的回退。
- i/panorama.html：按钮「回榜首」→「回受益公司」，hint 文案同步。
- i/panorama.js：新增 itColumns()/scheduleFit()，在 load 末尾、resize、切回全景时调用；i/panorama-v5.css：.causal{align-items:start}、左右栏 overflow-y:auto。
- 验证：node --check；CDP 实测三栏等高（1677px，底边 1781px）；截图 panorama-v67-full.png、panorama-v67-shot.png。

### 十一.18 v6.8（中栏并列 + 三栏滑动窗口）
- i/panorama.html：#themeHd/#themeList/#themeFt 包进 .theme-pane，与 #ftMini 同放 .mid-row；#chainInline 移到 mid-row 之后。
- i/panorama-v5.css：新增 .mid-body/.mid-row/.theme-pane/.theme-scroll/.theme-list{flex:1;overflow-y:auto}、.ft-mini{flex:1}、.ft-mini-chart{flex:1;min-height:120px}、overview 视图锁定高度、左右栏 overflow-y:auto；追加 v6.8d 卡片自动行高规则。
- i/panorama.js：itColumns() 简化为只 
esize 资金图表；
enderStocks() dims 结构化修复。
- 验证：两张截图 + CDP 测量；pipeline/_measure*.js、_seg.txt 已清理。

### 十一.19 v6.9（题材榜交互 / 新闻受益默认视图）
- i/panorama.js：新增 prob100()/newsBenefit()/eventsWithBenefit()/stockCards()/bindStockCards()；
enderStocks() 支持默认（新闻受益）与题材两种模式；列表 click=selectTheme、dblclick=openThemeModal；图表 click 改为 selectTheme；load() 不再自动选中榜首；
enderFundMini() 未选题材时回落到题材榜第一名；#btnTopTheme 改为清除选择。
- i/panorama.html：按钮 title 与右栏提示文案更新。
- 验证：node --check；CDP 交互自检全部通过；截图 pipeline/panorama-v69-shot.png、panorama-v69-small.png。

### 十二、v7.0（独立目录 / 图标 / 开发文档）
- 项目位置：D:\题材雷达（原 D:\Deep Seek Harness\插件安装\topic-hotspot-miner-v2 已删除）。
- 图标：ssets/radar.ico（16~256 多尺寸，深色圆角底 + 三环 + 扫描扇区 + 光点），源图 ssets/radar-512.png。
- 快捷方式：桌面与开始菜单「题材雷达.lnk」→ start.bat，工作目录 D:\题材雷达。
- 文档：docs/题材雷达-模型开发流程.md/.docx、根 README.md。

### 十三、v7.1（统一滚动条样式）
- i/panorama-v5.css：新增统一滚动条规则，覆盖 .ev-list/.off-list/.news-list/.theme-list/.stock-list/.chain-cos/.bt-folds/.col.cause/.col.right/.mid-row/.ft-mini。
- 移除旧的多套宽度（5px/7px/8px）与不同滑块颜色；scrollbar-gutter:stable + 列表 padding-right:3px。

### 十四、v7.2（排序 / 联动 / 空态）
- i/panorama.html：三栏标题去掉「因/果」；三性条改为「权威/及时」可点按钮 + 「真实」静态条；受益公司提示文案。
- i/panorama.js：新增 S.sortMode、sortEvents/sortLabel、	oast/pulse；
enderCause 按排序渲染并绑定单击联动/双击详情；图表 dblclick 通过 convertFromPixel 命中最近题材；
enderStocks 无新闻空态；indStockCards 单击联动、双击详情；弹窗文案「催化题材新闻」。
- i/panorama-v5.css：.q-btn/.q-static、.toast、.pulse、.ben-empty。
- 验证：CDP 自动化 9 项断言全部通过；截图 4 张存 docs/。

### 十五、v7.3（事件分类：人事 / 贸易制裁；题材点击联动新闻）
- pipeline/news_events.py：新增 ROLE_WORDS/PEOPLE_CHANGE/TRADE_STRONG/TRADE_TAG；classify 增加 company 优先级、人事/贸易标签与加分；主流程对「人事」与「硬贸易」事件放行无题材事件。
- pipeline/radar_v6.py：COMPANY_VERBS 扩充人事词；	ypeKey=company 事件汇入 company 桶。
- pipeline/panorama.py：ev_key 标签加权；按桶强制提升人事/贸易事件。
- i/panorama.js：新增 highlightNewsByTheme() 并在 selectTheme() 调用（高亮 + 滚动 + 吐司 + 两侧脉冲）；受益公司优先取题材事件 enefit；hasNews 改为仅看事件；window.__DATA__ 便于调试。
- 数据重跑：news 12,260 → radar-v6 470 事件 → panorama 1,6xx KB；截图 docs/v73-link.png、docs/v73-noevent.png。

### 十六、v7.4（说明去重 / 条件受益股 / 置顶放大 / 题材 AI 解读）
- i/panorama.js：selectTheme() 清除 pin 并重绘；previewEvent() 设置 S.pinTheme 并重绘 + 脉冲 + 列表滚顶；
enderThemes() 支持 pin 排序、列表 .lg.pin 徽标与图表 symbolSize:34 + 白边光晕 + 顶部标签；
enderStocks() 空态提示改写；openThemeModal() 条件渲染受益股（事件 benefit 优先）、新增「题材解读」段与 #btnThAi；新增 	hemeInsightPack/themeInsightFallback/genThemeInsight 与 TH_AI_CACHE。
- i/panorama-v5.css：.th-ai/.th-ai-note/.th-ai-ft/.mini-btn/.lg.pin/#themeList .th.pin。
- 验证：CDP 三项断言 + 三张截图。

### 十七、v7.5（社会/公司扩充 + 三性三角 + 新闻 AI 关联）
- pipeline/news_events.py：SOCIAL_STRONG 扩充、新增 COMPANY_ACTION 与 company_hit 判定、social/company 评分调整。
- i/panorama.html：「真实」改为可点按钮（data-sort="authent"）。
- i/panorama.js：
enderQual() 三角动态；sortEvents 增 authent 分支；openNewsModal 插入 #nwAiBox 段与 #btnNwAi；新增 	hemeAnyStocks/newsAiCandidates/newsAiFallback/genNewsAi、NW_AI_KEY='nw_ai_v1' 缓存；
elatedThemes 增加「成分股名称反查题材」。
- i/panorama-v5.css：.nw-ai/.ai-grp/.ai-chips/.ai-chip/.mini-btn、.qual .q-btn.active。
- 验证：CDP 三性/排序/弹窗断言；截图 3 张。

### 十八、v7.6（题材 newsList / 底层逻辑 / AI 回填）
- pipeline/panorama.py：theme 增加 
ewsList（evidence 前 8 条）。
- i/panorama.js：新增 	hemeChipsHtml/chainHtmlFor/newsBenefitHtml/newsLogicHtml/newsPseudoEvent/stockQuote/applyNewsAi/bindNewsClicks；openNewsModal 三个区块加 id（nwThemes/nwChain/nwBen/nwLogic）；genNewsAi 成功与缓存路径调用 pplyNewsAi；openThemeModal 无事件时渲染 
ewsList（相关新闻）。
- i/panorama-v5.css：.nw-logic/.nw-ai-logic。
- 验证：CDP 断言 + 2 张截图。

### 十九、v7.7（时效 / 联动一致性 / DeepSeek）
- pipeline/news_events.py：COMPANY_ORGS、动作词扩充；company_hit 支持 org。
- pipeline/panorama.py：事件上限 15→30；ev_themes 大小写不敏感；out_themes 增加 resh、派生轻事件、概率时效修正；派生事件中带 org 的归为 company。
- i/panorama.js：
enderCause 注入选中题材 
ewsList（.rel + 「相关」徽标、不受类型筛选影响），渲染后重放高亮；selectTheme 调用 
enderCause；
enderStocks 支持 newsList 兜底；	hemeInsightFallback 与 AI system prompt 改五层；	hemeInsightPack 补 fresh/newsCount/boardChg；题材弹窗增加「时效 N/100」。
- i/panorama-v5.css：.ev-item.rel、.ty.rel。
- 验证：CDP 三组断言 + 三张截图。

### 二十、v7.8（取消上限 / 回测刷新）
- pipeline/panorama.py：events[k]、	heme.events 去掉条数截断（保留 promo 排序）。
- pipeline/news_events.py：--max-events 默认 60→5000（重建用 --max-events 5000）。
- i/panorama.js：eventsFiltered() 与相关新闻注入去掉 slice(0,60)，全部渲染。
- 回测：	heme_fasttext.py --no-tune --no-fetch --eval-folds 8 重训，data/theme-fasttext.json 18 KB；panorama.py 重建 data/panorama.json 4.6 MB。
- 截图 docs/v78-main.png（1915 条事件）、docs/v78-bt.png（8 折回测）。

### 二十一、v7.9（回测刷新）
- 重跑 	heme_fasttext.py --eval-folds 20（有效 17 折）与 panorama.py；data/theme-fasttext.json 23 KB、data/panorama.json 4,628 KB。
- 回测页数据自动反映 17 折与最新指标；截图 docs/v79-bt.png。

### 二十二、v7.10（受益公司未来涨跌回测）
- 新增 pipeline/company_backtest.py，输出 data/company-backtest.json（27 天 / 809+200 样本）。
- pipeline/panorama.py：读入并输出 companyBacktest。
- i/panorama.html：回测页新增 #cbPanel；i/panorama.js：
enderCompanyBacktest()（三卡 + 逐日表），在 
enderBacktest() 末尾调用；i/panorama-v5.css：.cb-*。
- 修复：函数误插进 
enderBacktest 内部导致不可见 → 移到 
enderMethod 之前并补调用。

### 二十三、v7.11（题材榜前三 · 个股胜率回测）
- pipeline/company_backtest.py 重写：引入 news-hist 日度新闻热度、按 45/35/20 权重排题材，输出 stockStats/themeStats。
- i/panorama.js：
enderCompanyBacktest() 增加个股与题材两张表；i/panorama-v5.css：.cb-grid/.cb-tag 等。
- 数据：data/company-backtest.json 37 KB、data/panorama.json 4,646 KB。

### 二十四、v7.12（新闻受益个股 · 样本随新闻变化）
- pipeline/company_backtest.py：从 news-hist 识别被提及个股、优先板块成分、fallback 标记；新增 sample 统计（avgPerDay/min/max/extended/fallbackDays）。
- i/panorama.html：区块标题改为「题材榜前三 · 新闻受益个股」；i/panorama.js：meta 显示每日样本均值与区间。
- 数据：data/company-backtest.json、data/panorama.json 4,642.6 KB。

### 二十五、v7.13（质心移动对比回测）
- 新增 pipeline/cycle_backtest.py（输出 data/cycle-backtest.json）；panorama.py 嵌入 cycleBacktest。
- i/panorama.html 新增 #cyPanel；i/panorama.js 新增 
enderCycleBacktest() 并在 
enderBacktest() 末尾调用；CSS 追加 .cy-*。

### 二十六、v7.14（手册流程回测）
- 新增 pipeline/playbook_backtest.py（A/C/B 三组对照）；panorama.py 嵌入 playbookBacktest。
- i/panorama.html 新增 #pbPanel；i/panorama.js 新增 
enderPlaybookBacktest()；CSS 复用 .cb-*/.cy-*。
