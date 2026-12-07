# 题材雷达 Theme Radar

本地运行的 A 股题材研究工具：**新闻事实 → 题材催生概率 → 产业链传导 → 受益上市公司**。

- 行情与板块：读取本机通达信日线（离线、免接口）
- 新闻：7 家官方源（政府网/发改委/证监会/央行/财政部/统计局/工信部）+ 门户源，带权威性/及时性/真实性三维评分
- 模型：自实现 fastText（TF-IDF + 子词哈希）判断题材炒作热度延续；numpy 随机森林做对照；逐日 walk-forward 回测
- 页面：三栏因果看板（市场新闻 / 题材榜 / 受益公司）+ 资金趋势 + 产业链穿透 + 回测页

> 仅供学习与研究，不构成投资建议。

## 功能

| 模块 | 说明 |
| --- | --- |
| 全景 | 三栏因果链：新闻变化 → 题材催生概率（四象限）→ 产业链/受益公司，单击联动、双击看详情 |
| 题材榜 | 80 个题材按催生概率排序，四象限（主线/潜伏/拥挤/冷门），气泡大小=资金与概率，箭头指向质心 |
| 市场新闻 | 政策/产业/社会/公司四类变化事件 + 官方一手源；支持权威、及时、真实三种排序（不可能三角联动） |
| 资金趋势 | 选中题材的近 30 日成交额、5 日均、量能比与板块指数 |
| 产业链 | 上游—中游—下游三段 + 传导关系，新闻弹窗内可直接看该新闻对应的链条与受益股 |
| 回测 | 题材热度预测的逐日 walk-forward（AUC/命中率）、受益股 1/3/5 日胜率、手册流程 A/B/C 对照 |
| AI 解读 | 可选：填写 DeepSeek API Key 后对新闻/题材做 AI 关联解读与底层逻辑分析；未配置时用规则版 |

## 快速开始

环境：Windows（读取通达信数据）、Python 3.10+、Node.js 18+。Python 依赖仅 `numpy`（其余标准库）。

```bat
:: 1) 启动本地服务（默认 3211 端口）
node serve.js
:: 浏览器打开 http://127.0.0.1:3211/

:: 2) 生成/刷新数据（需要本机已安装通达信并下载盘后数据）
python pipeline\panorama.py

:: 3) 可选：训练/回测题材热度模型
python pipeline\theme_fasttext.py
python pipeline\panorama.py
```

也可以双击 `start.bat` 一键启动。

## 目录结构

```
ai/         前端页面（panorama.html / panorama-v5.css / panorama.js）
assets/     ECharts、板块映射表、图标
pipeline/   数据抓取、清洗、特征、训练、回测脚本
data/       panorama.json（页面数据；首次运行可由 pipeline 重建）
docs/       模型开发流程、使用手册
serve.js    零依赖静态服务器
start.bat   Windows 启动脚本
```

## 数据说明

- `data/panorama.json` 是页面直接读取的聚合结果（约 4.5 MB，含当前快照）；仓库内保留一份可直接查看。
- `pipeline/` 会读取本机通达信安装目录（`vipdoc/*/lday/*.day`、`T0002/hq_cache/tdxzs.cfg`、`infoharbor_block.dat` 等），路径自动探测，可用环境变量 `TDX_HOME` 指定。
- 新闻抓取依赖公开网页/接口，站点策略变化可能导致部分源失败，脚本会降级并记录。

## 在线讲解页

- `ai/model-explainer.html`：模型原理交互讲解（TF-IDF 计算器、基尼阈值拖动、森林投票动画）
- 题材雷达顶部「说明」进入口径说明页

## 阅读顺序

1. [docs/使用手册-胜率提升指南.md](docs/使用手册-胜率提升指南.md)：怎么用、哪些组合有正超额、哪些是反例
2. [docs/题材雷达-模型开发流程.md](docs/题材雷达-模型开发流程.md)：数据获取 → 预处理 → 特征 → 训练 → 评估 → 部署
3. [PANORAMA.md](PANORAMA.md)：页面结构、指标口径、历次改动
4. [MODIFICATIONS.md](MODIFICATIONS.md)：文件级变更记录

## 回测结论（摘要）

- 题材热度模型：样本外 AUC 约 0.66，Top10 命中约 53%（随机基准 33.8%）
- 受益股：追当日热点全样本无正超额；只有「题材榜前三 + 新闻实际点名 + 5 日动量向上 + 量比 1.0~1.5 + 持有 1 日」这一组合在历史样本上胜率 54.1%、超额 +0.30pt
- 向质心移动、放宽区间等做法均无正超额

## 隐私与密钥

- 仓库内**不包含任何 API Key**（可自行 `grep -r "sk-" .` 验证）。
- AI 解读是可选项：Key 只保存在你浏览器的 `localStorage`（`pano_ai_v1`），不会写入项目文件、不会提交到仓库。
- 页面「一键日报 → 清除本机 Key」可随时清掉浏览器里保存的 Key。

## 第三方

- [Apache ECharts](https://echarts.apache.org/)（Apache-2.0），见 `assets/echarts.min.js`
- 同花顺板块名称映射表来自公开页面整理（`assets/thsmap.js`）

## License

MIT，见 [LICENSE](LICENSE)。
