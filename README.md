<div align="center">

# 📊 broad-index-dashboard

**A股宽基指数 / 板块基金 / 黄金 的量化分析工具集**

每个脚本产出一份自带交互的单文件 HTML（Plotly 渲染），双击打开就能用，
不需要装浏览器插件，也不用起本地服务器——每个交易日凌晨还会自动重新生成一份最新的。

[![Daily data update](https://github.com/Owen434/broad-index-dashboard/actions/workflows/daily_update.yml/badge.svg)](https://github.com/Owen434/broad-index-dashboard/actions/workflows/daily_update.yml)
[![A-share market daily update](https://github.com/Owen434/broad-index-dashboard/actions/workflows/a_share_market_daily.yml/badge.svg)](https://github.com/Owen434/broad-index-dashboard/actions/workflows/a_share_market_daily.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](requirements.txt)
[![Powered by AKShare](https://img.shields.io/badge/data-AKShare-orange.svg)](https://akshare.akfamily.xyz/)
[![Powered by Plotly](https://img.shields.io/badge/charts-Plotly-3f4f75.svg)](https://plotly.com/python/)
[![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey.svg)](#license)

![A股](https://img.shields.io/badge/A股-宽基指数-c0392b)
![板块基金](https://img.shields.io/badge/板块-基金-2980b9)
![黄金](https://img.shields.io/badge/COMEX-黄金-f39c12)
![ETF](https://img.shields.io/badge/45只-ETF资金流-16a085)

</div>

<!-- DAILY_SUMMARY:BEGIN -->
## 📅 今日风险速览 · 2026-12-18

- **宽基指数**：16 个，最热 纳斯达克 🟡 偏热（76 分）；高风险及以上 0 个
- **ETF 资金流**：净申赎分位最高 沪深300（净申购 +106.93 亿，分位 87%）🔵 冰点；最低 中证800（净赎回 -0.45 亿，分位 9%）🔴 极端风险
- **板块基金**：自选 平均 52 分 🟢 正常（🟢 正常 20、🟡 偏热 6）
- **COMEX 黄金**：四周期斜率均值分位 37% 🟦 偏冷

> 风险口径：`🔵 冰点<20 · 🟦 偏冷<40 · 🟢 正常<60 · 🟡 偏热<80 · 🟠 高风险<90 · 🔴 极端风险≥90`，分位数(0~1)乘 100 后套同一张表。

### ① 宽基指数风险总览

| 指数 | 分类 | 最新点位 | 涨跌幅 | 过热评分 | 风险等级 |
|---|---|---:|---:|---:|---|
| 纳斯达克 | 美股宽基 | 24,888.18 | +1.92% | 76 | 🟡 偏热 |
| 标普500 | 美股宽基 | 7,301.33 | +1.46% | 63 | 🟡 偏热 |
| 日经225 | 外盘宽基 | 60,482.35 | +1.20% | 63 | 🟡 偏热 |
| 道琼斯 | 美股宽基 | 49,574.63 | +1.23% | 56 | 🟢 正常 |
| 韩国综合指数 | 外盘宽基 | 5,150.48 | -0.06% | 56 | 🟢 正常 |
| 科创50 | A股宽基 | 1,343.90 | +0.28% | 50 | 🟢 正常 |
| 深证成指 | A股宽基 | 10,722.55 | -0.84% | 44 | 🟢 正常 |
| 中证500 | A股宽基 | 6,477.87 | -0.89% | 44 | 🟢 正常 |
| 北证50 | A股宽基 | 813.68 | -1.88% | 44 | 🟢 正常 |
| 恒生科技指数 | 港股宽基 | 3,552.74 | -0.03% | 44 | 🟢 正常 |
| 上证50 | A股宽基 | 2,782.57 | +0.37% | 43 | 🟢 正常 |
| 创业板指 | A股宽基 | 2,338.39 | -1.19% | 38 | 🟦 偏冷 |
| 上证指数 | A股宽基 | 3,619.74 | +0.10% | 38 | 🟦 偏冷 |
| 恒生指数 | 港股宽基 | 22,006.64 | +0.61% | 32 | 🟦 偏冷 |
| 上证收益 | A股宽基 | 9,081.97 | +0.21% | 31 | 🟦 偏冷 |
| 沪深300 | A股宽基 | 3,990.70 | -0.05% | 31 | 🟦 偏冷 |

### ② 宽基 T+1 情景模拟（不同涨跌幅对应的风险）

| 指数 \ 明日涨跌 | +3% | +2% | +1% | +0% | -1% | -2% | -3% |
|---|---|---|---|---|---|---|---|
| 纳斯达克 | 🟠 高风险 86 | 🟠 高风险 85 | 🟠 高风险 83 | 🟡 偏热 70 | 🟡 偏热 63 | 🟡 偏热 63 | 🟢 正常 56 |
| 标普500 | 🟠 高风险 84 | 🟡 偏热 76 | 🟡 偏热 64 | 🟡 偏热 64 | 🟡 偏热 63 | 🟡 偏热 62 | 🟢 正常 44 |
| 日经225 | 🟠 高风险 84 | 🟡 偏热 76 | 🟡 偏热 64 | 🟡 偏热 64 | 🟡 偏热 63 | 🟢 正常 56 | 🟢 正常 44 |
| 道琼斯 | 🟡 偏热 69 | 🟡 偏热 62 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 43 |
| 韩国综合指数 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 44 | 🟦 偏冷 38 |
| 科创50 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 50 | 🟦 偏冷 37 | 🟦 偏冷 37 | 🟦 偏冷 37 |
| 深证成指 | 🟡 偏热 69 | 🟡 偏热 63 | 🟡 偏热 63 | 🟢 正常 44 | 🟢 正常 44 | 🟦 偏冷 37 | 🟦 偏冷 36 |
| 中证500 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟦 偏冷 37 | 🟦 偏冷 37 | 🟦 偏冷 37 | 🟦 偏冷 37 |
| 北证50 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 44 | 🟢 正常 44 | 🟢 正常 44 | 🟦 偏冷 38 | 🟦 偏冷 37 |
| 恒生科技指数 | 🟡 偏热 63 | 🟡 偏热 62 | 🟢 正常 56 | 🟢 正常 44 | 🟦 偏冷 37 | 🟦 偏冷 31 | 🟦 偏冷 31 |
| 上证50 | 🟡 偏热 69 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 50 | 🟦 偏冷 24 | 🔵 冰点 14 | 🔵 冰点 13 |
| 创业板指 | 🟡 偏热 63 | 🟡 偏热 63 | 🟡 偏热 63 | 🟢 正常 44 | 🟢 正常 44 | 🟢 正常 44 | 🟦 偏冷 32 |
| 上证指数 | 🟡 偏热 70 | 🟡 偏热 62 | 🟢 正常 56 | 🟦 偏冷 37 | 🟦 偏冷 37 | 🟦 偏冷 24 | 🔵 冰点 17 |
| 恒生指数 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 56 | 🟢 正常 50 | 🔵 冰点 19 | 🔵 冰点 16 | 🔵 冰点 15 |
| 上证收益 | 🟡 偏热 73 | 🟡 偏热 62 | 🟢 正常 56 | 🟢 正常 50 | 🟦 偏冷 25 | 🔵 冰点 17 | 🔵 冰点 12 |
| 沪深300 | 🟡 偏热 70 | 🟡 偏热 63 | 🟢 正常 56 | 🟦 偏冷 31 | 🟦 偏冷 24 | 🟦 偏冷 23 | 🔵 冰点 14 |

### ③ ETF 分板块资金流信号（仅合并板块，截至 2026-12-18）

> 分位为**带方向**的滚动分位：越接近 100% = 放量净申购（资金进场，偏机会），越接近 0% = 放量净赎回（资金撤退，偏风险）。

| 板块 | 方向 | 当日净申赎(亿元) | 近5日(亿元) | 净申赎分位 | 资金信号 |
|---|---|---:|---:|---:|---|
| 沪深300 | 净申购 | +106.93 | +149.11 | 87% | 🔵 冰点 |
| 光伏 | 净申购 | +0.30 | +0.55 | 86% | 🔵 冰点 |
| 钢铁 | 净申购 | +0.15 | +0.80 | 83% | 🔵 冰点 |
| 中概互联 | 净申购 | +0.51 | +0.71 | 76% | 🟦 偏冷 |
| 上证50 | 净申购 | +6.09 | +2.46 | 73% | 🟦 偏冷 |
| 中证500 | 净申购 | +13.78 | +69.76 | 71% | 🟦 偏冷 |
| 创业板 | 净申购 | +22.85 | +41.88 | 71% | 🟦 偏冷 |
| 有色金属 | 净赎回 | -0.13 | -1.13 | 61% | 🟦 偏冷 |
| 金融地产 | 净赎回 | -0.64 | -6.24 | 53% | 🟢 正常 |
| 畜牧养殖 | 净申购 | +0.01 | -0.63 | 52% | 🟢 正常 |
| 科创50 | 净申购 | +13.08 | +174.45 | 46% | 🟢 正常 |
| 军工 | 净赎回 | -0.11 | -3.12 | 44% | 🟢 正常 |
| 深证100 | 净申购 | +0.04 | +0.33 | 41% | 🟢 正常 |
| 汽车 | 净赎回 | -0.10 | -0.17 | 41% | 🟢 正常 |
| 上证180 | 净赎回 | -0.02 | -0.10 | 39% | 🟡 偏热 |
| 芯片半导体 | 净申购 | +0.18 | +5.03 | 38% | 🟡 偏热 |
| 医药医疗 | 净赎回 | -0.97 | -0.49 | 36% | 🟡 偏热 |
| 食品饮料 | 净赎回 | -0.51 | -6.79 | 36% | 🟡 偏热 |
| 中证1000 | 净赎回 | -16.40 | +56.78 | 19% | 🟠 高风险 |
| MSCI中国A50 | 净赎回 | -0.16 | -0.26 | 17% | 🟠 高风险 |
| 中证A500 | 净赎回 | -11.95 | -40.56 | 16% | 🟠 高风险 |
| 金融科技 | 净赎回 | -0.80 | -2.24 | 10% | 🟠 高风险 |
| 中证800 | 净赎回 | -0.45 | -1.36 | 9% | 🔴 极端风险 |

### ④ 板块基金风险汇总（截至 2026-12-18）

| 类型 / 排行 | 🔵 冰点 | 🟦 偏冷 | 🟢 正常 | 🟡 偏热 | 🟠 高风险 | 🔴 极端风险 |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **自选** | 0 只 | 0 只 | 20 只 | 6 只 | 0 只 | 0 只 |
| **板块** | 0 只 | 18 只 | 36 只 | 7 只 | 1 只 | 0 只 |
| **最热 Top6（名次 →）** | 1. 煤炭ETF 83 | 2. 能源ETF 77 | 3. 建信新兴市场混合(QDII)C 70 | 4. 纳指科技ETF景顺 69 | 5. 纳斯达克ETF华夏 69 | 6. 易方达供给改革混合C 63 |
| **最冷 Top6（名次 →）** | 1. 保险ETF 22 | 2. 证券ETF 30 | 3. 传媒ETF 31 | 4. 酒ETF 36 | 5. 消费ETF 36 | 6. 房地产ETF 37 |

> **自选** 共 26 只，平均 52 分 🟢 正常；**板块** 共 62 只，平均 48 分 🟢 正常。第一行是六档的只数分布；后两行按名次从左到右排，格子落在哪一列只表示名次，与该列的档位无关。

### ⑤ COMEX 黄金 · 多周期均线斜率风险

最新价：3,675.2 美元 · 2026-12-18

| 周期 | 均线斜率 | 方向 | 斜率分位 | 风险等级 |
|---|---:|---|---:|---|
| 5 日 | -15.580 | 下行 | 34% | 🟦 偏冷 |
| 20 日 | +6.835 | 上行 | 73% | 🟡 偏热 |
| 30 日 | -13.480 | 下行 | 22% | 🟦 偏冷 |
| 60 日 | -10.752 | 下行 | 20% | 🔵 冰点 |
| 综合 | -- | 四周期均值 | 37% | 🟦 偏冷 |
<!-- DAILY_SUMMARY:END -->

## 目录

- 🎯 [项目特点](#项目特点)
- 📁 [目录结构](#目录结构)
- 📋 [看板一览](#看板一览)
- 📌 [关于示例数据](#关于示例数据)
- ▶️ [本地运行](#本地运行)
- ⚠️ [已知限制](#已知限制)

## 项目特点

**这套工具不是选股工具，核心目的是帮你判断"现在是不是该逃顶/减仓"**——不是告诉你买什么，
而是在市场明显过热、动能开始衰竭、或者"护盘资金"迹象消失时，提前把警示信号摆在你面前。

<table>
<tr><td width="220">🚨 <b>核心目标：逃顶预警，而不是选股</b></td><td>系统综合八大指标（MACD/RSI/KDJ/BOLL等）的历史分位，将市场状态划分为：🔵冰点、🟦偏冷、🟢正常、🟡偏热、🟠高风险、🔴极端风险。只要有多个指标同时冲向历史极值区间，评分矩阵就会用"🟠 高风险"甚至是"🔴 极端风险"这类醒目色块标出来——重点<b>不是提示买入，而是提醒你当前状态已经明显过热，该考虑减仓、落袋为安了</b>；反之，当处于"🔵 冰点"时，<b>则可考虑逢低加仓</b>。</td></tr>
<tr><td>📉 <b>斜率捕捉动能衰竭与极值，往往比价格更早</b></td><td>分位数极值预警：当 5日均线斜率超过过去95%的分位数时，表示短期增长过快、情绪过热，<b>提示需要减仓</b>；反之，当 斜率低于5%分位数时，表明短期超跌，可<b>考虑逢低加仓</b>。</td></tr>
<tr><td>🕵️ <b>ETF资金流，观察"国家队"进出场的痕迹</b></td><td>45只宽基ETF的每日净申购/净赎回数据，是判断"护盘资金"（也就是俗称的国家队）什么时候进场吸筹、什么时候悄悄减持撤退的重要线索——大跌行情里宽基ETF突然放量净申购，是值得重点关注的信号。</td></tr>
<tr><td>📐 <b>股指期货持仓，同一件事的另一个角度</b></td><td>中金所公开的会员成交持仓排名里，中信期货（市场公认的"国家队"下单席位）在上证50/沪深300/中证500/中证1000四个品种上的净持仓变化，经常和 ETF 资金流互相印证——期货端加空单同时 ETF 端却在净申购，这种背离本身就是值得留意的信号。</td></tr>
<tr><td>🎯 <b>只看宽基，不追热点个股</b></td><td>分析对象限定在沪深300、上证50、纳斯达克这类宽基指数和板块类 ETF/基金，一次性看清市场整体状态，不需要盯着几千只个股。</td></tr>
<tr><td>📐 <b>指标算法统一口径</b></td><td>MACD / RSI / BIAS / KDJ / CCI / SAR / BOLL / BW% 八大指标 + ZigZag 波浪辨识 + 过热评分，所有脚本共用同一套内核（<code>zigzag_signal_analyzer.py</code>），换脚本看数据口径不会变。</td></tr>
<tr><td>📉 <b>回撤与过热信号回测</b></td><td>统一纳入项目维护的16个宽基指数和完整基金清单，按“宽基指数 / 基金 → 类型 → 标的”筛选，统计区间收益、最大回撤、当前回撤、水下天数，以及进入不同风险等级后的5/20/60日收益和最大浮亏；基金净值先处理拆分、份额折算和分红除权。</td></tr>
<tr><td>🖱️ <b>交互式而不是静态图</b></td><td>K线形态、指标矩阵、评分看板都能缩放、切换时间范围、导出截图，不是一张扁平的 PNG。</td></tr>
<tr><td>📅 <b>收益与资金流日历，一眼看连涨连跌</b></td><td>宽基指数和板块/持有基金各有一份交互式收益日历；ETF另有一份净申赎金额日历。日历把数据铺成12宫格挂历，按分类/年份切换标的，下方配套统计表；收益日历还提供“月度排名看板”视图，同类型标的按最新月份收益倒排、逐月对比。原来是逐个标的、逐年导出高清 PNG（一次跑下来几十上百 MB），现在无论多少标的都只是一个几十~上百 KB 的 HTML，仓库体积不会因为每天自动提交而失控。</td></tr>
<tr><td>📦 <b>单文件 HTML，离线可开</b></td><td>Plotly.js 按需内嵌或走本地目录引用，生成的 HTML 拷走就能用，不依赖联网。</td></tr>
<tr><td>🔄 <b>每日自动更新</b></td><td>GitHub Actions 定时跑一遍，最新数据自动发布到本仓库的 GitHub Pages，不用自己维护服务器。</td></tr>
</table>

> ⚠️ 以上信号（暴热色块、斜率背离、ETF资金流异动）都是基于历史数据的技术观察，不是预测，
> 更不构成投资建议——市场是否真的见顶、护盘资金是否真的存在，都需要结合更多信息自行判断。

## 目录结构

```
stocks/   宽基指数看板（K线形态 + 八大指标矩阵 + ZigZag波段看板 + 评分矩阵 + 收益日历，五合一）
          含 a_share_market_dashboard.py（全市场股票日度宽度、收益分布、分位数日历和年度排名）
          stocks/.cache/a_share/ 为 Actions 行情缓存，stocks/a_share_dashboard/ 为本地中间输出，均不提交
          含 ggcg_report.py（全市场股东/高管增减持统计 + 板块联动静态看板，缓存位于 stocks/.cache/ggcg/）
          含 price_movement_patterns.py（取数 + K线形态识别内核，也被 index_return_calendar.py 复用取数逻辑）
funds/    板块基金指标矩阵 / ZigZag信号 / 评分矩阵 / 风险排名百分位 / 收益日历
          含 fetch_fund_nav.py（净值历史抓取，其余脚本运行前先跑这个）
          含 zigzag_signal_analyzer.py（指标 + 评分 + 绘图内核，被 stocks/ 与 holdings_calendar.py 复用）
          含 fund_correlation_report.py（按"类型"分组的聚类 / 相关性网络图，叠加 16 个宽基指数）
          含 fund_anomaly_analysis.py（日收益率异常分析：8 种判定方法 + 下一交易日异常区间；复用上一个脚本的指数抓取）
drawdown/ 回撤与过热信号回测看板
          自动加载 stocks/ 中维护的 16 个宽基指数和 funds/funds_universe_example.csv 中的全部基金
          HTML 按“板块 → 类型 → 标的”筛选，并处理基金净值拆分、份额折算和分红除权
etf/      45只宽基ETF的申赎资金流看板 + 净申赎金额日历
          etf_net_flow_calendar.py 复用 etf_broadbase_dashboard.py 生成的 etf_flow.parquet，不重复抓取
gold/     COMEX黄金多周期均线与斜率分析
futures/  中金所股指期货会员净持仓（中信期货 / 前20会员，四个宽基品种）
          含 cffex_net_position.py（抓取+计算+出图三合一，output_cffex/ 下存缓存和历史文件）
docs/     HTML 输出（GitHub Actions 每个交易日自动重新生成，仅供预览，不建议手动改）
```

## 看板一览
| 分类 | 看板 | 预览 | 在线链接 |
|---|---|---|---|
| **① 宽基指数**（含 ETF 资金流） | 八大指标矩阵 |<img src="docs/宽基八大指标矩阵.png" width="360">  | https://owen434.github.io/broad-index-dashboard/stock_8indicators_matrix.html |
| | ZigZag 波段看板 | <img src="docs/宽基波段信号量化看板.png" width="360"> | https://owen434.github.io/broad-index-dashboard/stock_zigzag_signal_analyzer.html |
| | 评分矩阵 | <img src="docs/宽基风险评分矩阵.png" width="360"> | https://owen434.github.io/broad-index-dashboard/stock_scorematrix.html |
| | 45只宽基ETF资金流看板 | <img src="docs/ETF资金流向.png" width="360"> | https://owen434.github.io/broad-index-dashboard/etf_flow_dashboard.html |
| | ETF净申赎金额日历 | <img src="docs/ETF净申赎金额日历.png" width="360"> | https://owen434.github.io/broad-index-dashboard/etf_net_flow_calendar.html |
| | 宽基收益日历 | <img src="docs/index_return_calendar.png" width="360"> | https://owen434.github.io/broad-index-dashboard/index_return_calendar.html |
| | 全市场股票收益分析 |<img src="docs/全市场股票收益分析.png" width="360"> |  https://owen434.github.io/broad-index-dashboard/a_share_market_dashboard.html |
| | 板块轮动与宽基比较 | <img src="docs/板块轮动与宽基比较.png" width="360"> | https://owen434.github.io/broad-index-dashboard/board_rotation.html |
| | 板块异动与均线宽度 | <img src="docs/板块异动与均线宽度.png" width="360"> | https://owen434.github.io/broad-index-dashboard/board_anomaly.html|
| | 板块与全市场均线斜率分位 | <img src="docs/板块与全市场均线斜率分位.png" width="360"> | https://owen434.github.io/broad-index-dashboard/board_ma_slope.html |
| | 指数—板块—个股三级共振监测 | <img src="docs/板块轮动与宽基比较.png" width="360"> | https://owen434.github.io/broad-index-dashboard/board_resonance.html |
| | 股东/高管增减持与板块联动 | <img src="docs/全市场股票收益分析.png" width="360"> | https://owen434.github.io/broad-index-dashboard/ggcg_dashboard.html |
| **② 板块基金** | 八大指标矩阵 |  <img src="docs/基金八大指标矩阵.png" width="360">  | https://owen434.github.io/broad-index-dashboard/fund_indicators_matrix.html |
| | 评分矩阵 | <img src="docs/基金评分矩阵.png" width="360">| https://owen434.github.io/broad-index-dashboard/fund_score_matrix.html |
| | 风险排名百分位 | <img src="docs/基金风险排名与历史分位.png" width="360"> | https://owen434.github.io/broad-index-dashboard/fund_riskrank_percentile.html |
| | 板块基金收益日历 | <img src="docs/holdings_calendar.png" width="360"> | https://owen434.github.io/broad-index-dashboard/holdings_calendar.html |
| | 基金相关性与聚类 | <img src="docs/基金分组聚类与相关性分析.png" width="360">| https://owen434.github.io/broad-index-dashboard/fund_correlation_report.html |
| | 基金异常分析 | <img src="docs/收益率异常分析.png" width="360"> | https://owen434.github.io/broad-index-dashboard/fund_anomaly_analysis.html |
| **③ 回撤与信号回测** |宽基指数 + 基金回撤/过热信号回测|  <img src="docs/回撤与信号回测.png" width="360"> | https://owen434.github.io/broad-index-dashboard/drawdown_dashboard.html |
| **④ 股指期货持仓** |中信期货 / 前20会员净持仓|<img src="docs/cffex_net_position.png" width="360"> | https://owen434.github.io/broad-index-dashboard/cffex_net_position.html |
| **⑤ 黄金** | 多周期均线与斜率 | <img src="docs/黄金多周期均线及动能斜率分析系统.png" width="360"> | https://owen434.github.io/broad-index-dashboard/gold_ma_slopes_interactive.html |

（链接对应 `docs/` 目录下 GitHub Actions 每个交易日自动重新生成的 HTML，首次运行前打开会 404。收益日历、股指期货持仓页面手机打开也能正常看：布局会自动收窄到单列，表格支持横向滑动。）

## 关于示例数据

`funds/funds_universe_example.csv` 只包含公开的板块 ETF（旅游ETF、酒ETF、消费ETF……），
不含任何人的真实持仓。想跑自己关注/持有的基金：复制这份 CSV，把 `基金代码`/`基金名称`
换成你自己的标的，`类型`列填 `板块` 或 `持有` 都可以——网页上的分类按钮会跟着 CSV
里实际出现的类型自动生成，不用改代码。

`stocks/stock_analysis_suite.py` 默认 `BROAD_INDEX_ONLY = True`：只分析约十来个
宽基指数（上证指数、沪深300…），不含个股。

## 本地运行

```bash
pip install -r requirements.txt
cd gold && python gold_ma_slope_analyzer.py
cd ../etf && python etf_broadbase_dashboard.py
python etf_net_flow_calendar.py       # 复用上一步生成的 etf_flow.parquet
# 首次没有 parquet，或希望重新抓取 ETF 数据时：
python etf_net_flow_calendar.py --refresh
cd ../funds && python fetch_fund_nav.py && python fund_indicators_matrix.py && python fund_score_matrix.py && python fund_riskrank_percentile.py && python holdings_calendar.py
python fund_correlation_report.py && python fund_anomaly_analysis.py   # 读 fetch_fund_nav.py 生成的 fund_nav_history.csv，需要先跑过它
cd ../stocks && python stock_analysis_suite.py && python index_return_calendar.py
# 全市场股票收益分析（近三年，使用本地缓存）
python a_share_market_dashboard.py \
  --start-date 2023-01-01 \
  --end-date 2026-11-15 \
  --cache-dir .cache/a_share \
  --output-dir a_share_dashboard \
  --workers 8 \
  --retry 2 \
  --no-score
# 在 stocks 目录复用上一步的行情缓存和日汇总
python board_rotation.py
python board_anomaly.py
python board_ma_slope.py
python board_resonance.py
python ggcg_report.py                  # 全市场股东/高管增减持与板块联动看板（输出至 ../docs/ggcg_dashboard.html）
cd ../drawdown && python drawdown_backtest.py --funds-csv ../funds/funds_universe_example.csv --nav-csv ../funds/fund_nav_history.csv --out drawdown_dashboard.html --plotly-js cdn
cd ../futures && python cffex_net_position.py --start 20240101   # 首次回填历史，之后不加参数增量更新即可
```

跑完直接双击打开对应目录下生成的 `.html` 文件即可。

板块成分由 `stocks/1.ztjj_board_stocks.csv` 维护。全市场宽度、板块轮动、板块异动与均线斜率分位共用 `.github/workflows/a_share_market_daily.yml`，每日生成的四个看板发布至 `docs/`。

## 已知限制

- `fund_correlation_report.py` / `fund_anomaly_analysis.py` 默认读 `fund_nav_history.csv`（收益率列 `日增长率`，
  也兼容 `增长率`）和 `funds_universe_example.csv`；分组完全由 CSV 的 `类型` 列决定，
  类型不足两个时"跨类型"部分为空。两者还会抓 16 个宽基指数做对照，抓不到的指数会列在页面的"未纳入"里，
  不影响基金本身；指数日线缓存在 `funds/index_cache/`（Actions 里用 actions/cache 持久化）。
- `drawdown/drawdown_backtest.py` 默认读取项目的 16 个宽基指数和基金清单；基金类型完全由 CSV 的 `类型` 列决定。
  它优先使用 `fund_nav_history.csv`，缺少净值历史时才逐只调用 AKShare；如果某只基金数据不足，会跳过该标的而继续生成看板。
- 回撤看板采用后复权净值计算基金收益和回撤，页面会显示检测到的拆分、份额折算和分红除权事件；若缺少复权内核或必要字段，会退回原始单位净值并在运行日志中提示。
- 异常分析只做判定、不修改任何数据；接口返回收盘价为 0 的指数（例如韩国综合指数最近一天）会被记作 -100%，
  并标为"疑似数据错误"，不计入正常异常统计。
- 数据源基于 AKShare 抓取国内财经网站接口，部分环境（尤其是境外网络）偶发限流或超时。
- 指标矩阵类的宽表格（`fund_indicators_matrix.html`、`stock_8indicators_matrix.html` 等）
  仍是桌面端宽屏设计，手机上需要横向滑动查看；收益日历和股指期货持仓这两个页面
  已经做了响应式适配，手机上会自动收窄成单列。
- `funds/fetch_fund_nav.py` 走的是场外/联接基金的净值接口，`funds_universe_example.csv`
  里如果混了场内 ETF 代码，个别可能抓不到净值（脚本会打印失败列表并跳过，不影响其余基金）。
- 收益日历页面的「截图导出」按钮依赖 CDN 上的 html2canvas，断网时点击会提示失败，
  不影响日历本身的浏览和切换。
- 收益日历目前只展示近两个自然年（今年+去年），如果需要更长历史，
  改 `YEARS_BACK` 常量即可，代价是 HTML 文件会等比例变大。
- `etf/etf_net_flow_calendar.py` 默认读取 `etf_flow.parquet`，该文件由
  `etf_broadbase_dashboard.py` 生成；如果文件不存在，脚本会自动回退到重新运行 ETF
  采集。Actions 中已将两个步骤串联，日历不会额外重复抓取。
- `stocks/ggcg_report.py` 抓取 `ak.stock_ggcg_em("全部")`，缓存以 zstd 压缩的 Parquet 保存在
  `stocks/.cache/ggcg/ggcg_cache.parquet`（Actions 中由 `actions/cache@v4` 托管，在线抓取失败时自动回退缓存）；
  生成的 `docs/ggcg_dashboard.html` 采用字典编码 + gzip Base64 内嵌全量历史明细，由浏览器端 `DecompressionStream('gzip')` 解压，
  支持按时间窗口重算、板块联动筛选、以及「条/页」选“全部”时的滚动增量加载与全量 CSV 导出。
- `futures/cffex_net_position.py` 抓的是中金所官网直连数据（非 AKShare 接口），
  首次运行会从 2024-01-01 全量回填、请求量较大（4个合约 × 全部交易日，几百次请求），
  用 `FETCH_WORKERS` 个线程小并发抓，通常几分钟内跑完；接入 `daily_update.yml` 后
  还靠 actions/cache 把中间结果缓存下来，之后每天只增量抓当天，耗时更短；
  如果日志里出现大量抓取失败，把 `FETCH_WORKERS` 调小或 `FETCH_STAGGER` 调大即可；
  图表默认走 CDN 加载 plotly.js（而不是内嵌进 HTML），断网环境打开页面看不到图，
  数据表格和文字快报不受影响，想离线可用就把脚本里的 `EMBED_PLOTLY_JS` 改成 `True`。

## 许可证与致谢

### License
本项目采用 [MIT License](LICENSE) 开源协议。

### 致谢与声明
- **数据支持**：本项目底层数据抓取依赖于优秀的开源项目 [AKShare](https://github.com/akfamily/akshare)，在此对开源社区及维护者们表示诚挚的感谢！
- **免责声明**：本项目所有输出的看板、评分、策略仅供个人量化学习与技术交流之用，不构成任何投资建议。**投资者据此操作，风险自负**。
