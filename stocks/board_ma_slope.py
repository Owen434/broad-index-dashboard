"""Build the MA slope & percentile dashboard from the market workflow's existing outputs."""
import argparse
import bisect
import datetime as dt
import json
import math
import os
import random
import tempfile
from pathlib import Path

MA_PERIODS = (5, 10, 20, 30)
LOOKBACK_DAYS = 120
TREND_DAYS = 20

HERE = Path(__file__).resolve().parent


def exchange_code(code: str) -> str:
    """Fallback exchange prefix helper matching a_share_market_dashboard.exchange_code."""
    code = str(code).strip().zfill(6)
    if code.startswith(("6", "9")):
        return f"sh{code}"
    if code.startswith(("0", "2", "3")):
        return f"sz{code}"
    if code.startswith(("4", "8")):
        return f"bj{code}"
    return code


def read_close(path: Path):
    import numpy as np
    import pandas as pd

    frame = pd.read_csv(path, usecols=["Date", "Close"])
    close = pd.to_numeric(frame["Close"], errors="coerce")
    close.index = pd.to_datetime(frame["Date"], errors="raise").dt.strftime("%Y-%m-%d")
    return close[~close.index.duplicated(keep="last")].where(close.gt(0) & np.isfinite(close)).sort_index()


def percentile_against(sorted_ref: list[float], value: float) -> float | None:
    """Mid-rank percentile (0-100) of value against a sorted 1D reference list."""
    n = len(sorted_ref)
    if n == 0 or not math.isfinite(value):
        return None
    left = bisect.bisect_left(sorted_ref, value)
    right = bisect.bisect_right(sorted_ref, value)
    return round(50.0 * (left + right) / n, 1)


def round_or_none(val: float | None, digits: int = 3) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    return round(float(val), digits)


def build_from_cache(args: argparse.Namespace) -> dict:
    import numpy as np
    import pandas as pd

    try:
        from a_share_market_dashboard import exchange_code as repo_exchange_code
    except ImportError:
        repo_exchange_code = exchange_code

    summary = pd.read_csv(args.summary)
    completed = summary.loc[summary.is_complete.astype(str).str.lower().eq("true"), "date"]
    if completed.empty:
        raise ValueError("全市场汇总没有完整交易日")
    dates = pd.Index(sorted(set(summary.loc[summary.date <= completed.max(), "date"])))
    if len(dates) < max(MA_PERIODS) + 2:
        raise ValueError("有效交易日数量不足以计算 30 日均线斜率")

    # Keep enough history for MA30 + 120-day slope percentile + 1 day diff
    max_window = max(MA_PERIODS) + LOOKBACK_DAYS + 5
    calc_dates = dates[-max_window:]
    hist_dates = calc_dates[-(LOOKBACK_DAYS + 1):]
    trend_dates = calc_dates[-TREND_DAYS:]

    members = pd.read_csv(args.boards, dtype=str, encoding="utf-8-sig")
    cols = ["板块类别", "板块名称", "股票代码", "股票名称"]
    members = members[cols].apply(lambda col: col.str.strip()).drop_duplicates(subset=["板块类别", "板块名称", "股票代码"])
    seed = pd.read_csv(args.seed, dtype=str, encoding="utf-8-sig")
    names = dict(zip(members["股票代码"], members["股票名称"]))
    names.update(zip(seed["code"].str.strip(), seed["name"].str.strip()))
    codes = sorted(names)
    ids = {code: i for i, code in enumerate(codes)}
    market_ids = [ids[c] for c in seed["code"].str.strip().unique() if c in ids]

    n_stocks = len(codes)
    n_periods = len(MA_PERIODS)
    n_hist = len(hist_dates)

    # Store slope history (n_stocks, n_periods, n_hist) for board-level aggregation
    slope_hist = np.full((n_stocks, n_periods, n_hist), np.nan, dtype=np.float32)
    today_slopes = np.full((n_stocks, n_periods), np.nan, dtype=np.float64)
    prev_slopes = np.full((n_stocks, n_periods), np.nan, dtype=np.float64)
    self_pcts = np.full((n_stocks, n_periods), np.nan, dtype=np.float64)

    for i, code in enumerate(codes):
        path = args.cache / "prices" / f"{repo_exchange_code(code)}.csv.gz"
        if not path.is_file():
            continue
        price = read_close(path).reindex(calc_dates)
        for p_idx, period in enumerate(MA_PERIODS):
            ma = price.rolling(period, min_periods=period).mean()
            slope = ma.pct_change(fill_method=None) * 100.0
            aligned = slope.reindex(hist_dates).to_numpy(dtype=np.float64)
            slope_hist[i, p_idx] = aligned
            today_val = aligned[-1]
            prev_val = aligned[-2]
            today_slopes[i, p_idx] = today_val
            prev_slopes[i, p_idx] = prev_val
            if np.isfinite(today_val):
                past = aligned[:-1]
                valid_past = sorted(float(v) for v in past[np.isfinite(past)])
                if len(valid_past) >= 20:
                    self_pcts[i, p_idx] = percentile_against(valid_past, float(today_val))

    # Cross-market percentile against all valid market stocks
    mkt_pcts = np.full((n_stocks, n_periods), np.nan, dtype=np.float64)
    market_summary = []
    for p_idx in range(n_periods):
        mkt_vals = today_slopes[market_ids, p_idx]
        valid_mkt = sorted(float(v) for v in mkt_vals[np.isfinite(mkt_vals)])
        if not valid_mkt:
            raise ValueError(f"最新完整交易日 MA{MA_PERIODS[p_idx]} 无有效全市场斜率")
        for i in range(n_stocks):
            val = today_slopes[i, p_idx]
            if np.isfinite(val):
                mkt_pcts[i, p_idx] = percentile_against(valid_mkt, float(val))
        market_summary.append({
            "valid": len(valid_mkt),
            "mean": round(float(np.mean(valid_mkt)), 3),
            "median": round(float(np.median(valid_mkt)), 3),
            "p20": round(float(np.percentile(valid_mkt, 20)), 3),
            "p80": round(float(np.percentile(valid_mkt, 80)), 3),
        })

    stocks_payload = []
    for i, code in enumerate(codes):
        stocks_payload.append([
            code,
            names[code],
            [round_or_none(today_slopes[i, p], 3) for p in range(n_periods)],
            [round_or_none(self_pcts[i, p], 1) for p in range(n_periods)],
            [round_or_none(mkt_pcts[i, p], 1) for p in range(n_periods)],
            [round_or_none(prev_slopes[i, p], 3) for p in range(n_periods)],
        ])

    boards_payload = []
    for (kind, name), group in members.groupby(["板块类别", "板块名称"], sort=False):
        indices = [ids[c] for c in group["股票代码"].unique() if c in ids]
        if not indices:
            continue
        metrics_by_period = []
        for p_idx in range(n_periods):
            sub_hist = slope_hist[indices, p_idx, :]  # (n_members, n_hist)
            valid_counts = np.isfinite(sub_hist).sum(axis=0)
            board_series = np.where(valid_counts > 0, np.nanmean(sub_hist, axis=0), np.nan)
            b_today = board_series[-1]
            b_prev = board_series[-2]
            b_past = board_series[:-1]
            b_valid_past = sorted(float(v) for v in b_past[np.isfinite(b_past)])
            b_self_pct = percentile_against(b_valid_past, float(b_today)) if (np.isfinite(b_today) and len(b_valid_past) >= 20) else None

            m_self = self_pcts[indices, p_idx]
            m_mkt = mkt_pcts[indices, p_idx]
            valid_self = m_self[np.isfinite(m_self)]
            valid_mkt = m_mkt[np.isfinite(m_mkt)]

            top20_ratio = round(float((valid_mkt >= 80.0).mean() * 100), 1) if valid_mkt.size > 0 else None
            bins = [0, 0, 0, 0, 0]
            for v in valid_mkt:
                idx = min(4, max(0, int(v // 20)))
                bins[idx] += 1

            metrics_by_period.append({
                "valid": int(np.isfinite(today_slopes[indices, p_idx]).sum()),
                "slope": round_or_none(b_today, 3),
                "prev": round_or_none(b_prev, 3),
                "selfPct": b_self_pct,
                "memSelfPct": round(float(np.mean(valid_self)), 1) if valid_self.size > 0 else None,
                "memMktPct": round(float(np.mean(valid_mkt)), 1) if valid_mkt.size > 0 else None,
                "top20": top20_ratio,
                "trend": [round_or_none(v, 3) for v in board_series[-TREND_DAYS:]],
                "bins": bins,
            })
        boards_payload.append([kind, name, indices, metrics_by_period])

    return {
        "asof": str(dates[-1]),
        "periods": list(MA_PERIODS),
        "trendDates": [str(d) for d in trend_dates],
        "marketIds": market_ids,
        "marketSummary": market_summary,
        "stocks": stocks_payload,
        "boards": boards_payload,
    }


def build_demo_data(seed_num: int = 42) -> dict:
    """Generate a realistic 5,120-stock A-share demo dataset using Python stdlib only."""
    rng = random.Random(seed_num)
    n_stocks = 5120
    n_periods = len(MA_PERIODS)

    # Generate last 20 weekdays ending 2026-12-11
    trend_dates = []
    cur_date = dt.date(2026, 12, 11)
    while len(trend_dates) < TREND_DAYS:
        if cur_date.weekday() < 5:
            trend_dates.append(cur_date.strftime("%Y-%m-%d"))
        cur_date -= dt.timedelta(days=1)
    trend_dates.reverse()

    industries = [
        "半导体", "算力芯片", "消费电子", "新能源车", "光伏设备", "储能", "医药生物", "创新药",
        "医疗器械", "银行", "券商", "保险", "白酒", "食品饮料", "家用电器", "军工装备",
        "航空航天", "有色金属", "黄金概念", "煤炭开采", "石油石化", "化工新材料", "机械设备",
        "机器人", "电力设备", "特高压", "软件开发", "人工智能", "通信设备", "传媒游戏",
        "交通运输", "建筑装饰", "房地产", "农林牧渔", "纺织服饰", "美容护理"
    ]
    concepts = [
        "人形机器人", "低空经济", "AI算力", "液冷服务器", "固态电池", "商业航天", "车路云",
        "出海概念", "高股息红利", "中特估", "并购重组", "华为产业链", "信创国产化", "量子科技",
        "脑机接口", "银发经济", "跨境电商", "核电核能", "存储芯片", "光模块CPO"
    ]

    prefixes = ["华", "中", "国", "新", "东", "南", "北", "天", "海", "金", "银", "瑞", "科", "智", "恒", "创", "盛", "通", "达", "信"]
    mids = ["光", "电", "芯", "能", "药", "工", "航", "云", "数", "联", "微", "泰", "安", "康", "源", "茂", "龙", "丰", "博", "诚"]
    suffixes = ["科技", "股份", "智能", "电子", "生物", "新材", "装备", "信息", "能源", "医药", "控股", "集团"]

    codes, names = [], []
    for i in range(n_stocks):
        if i < 2200:
            code = f"{600000 + i:06d}"
        elif i < 3600:
            code = f"{i - 2200:06d}"
        elif i < 4900:
            code = f"{300001 + (i - 3600):06d}"
        else:
            code = f"{688001 + (i - 4900):06d}"
        codes.append(code)
        names.append(f"{prefixes[i % len(prefixes)]}{mids[(i // 7) % len(mids)]}{suffixes[(i // 19) % len(suffixes)]}")

    ind_members = {b: [] for b in industries}
    con_members = {b: [] for b in concepts}
    board_bias = [[rng.gauss(0.05, 0.30) for _ in range(n_periods)] for _ in range(len(industries))]
    board_bias[0] = [0.85, 0.72, 0.58, 0.44]    # 半导体
    board_bias[23] = [0.95, 0.80, 0.61, 0.40]   # 机器人
    board_bias[27] = [0.78, 0.65, 0.52, 0.39]   # 人工智能
    board_bias[18] = [0.55, 0.48, 0.42, 0.35]   # 黄金概念
    board_bias[32] = [-0.62, -0.55, -0.45, -0.34]  # 房地产
    board_bias[12] = [-0.38, -0.32, -0.25, -0.18]  # 白酒

    today_slopes = [[0.0] * n_periods for _ in range(n_stocks)]
    prev_slopes = [[0.0] * n_periods for _ in range(n_stocks)]
    self_pcts = [[0.0] * n_periods for _ in range(n_stocks)]

    for i in range(n_stocks):
        b_idx = i % len(industries)
        ind_members[industries[b_idx]].append(i)
        if rng.random() < 0.45:
            con_members[concepts[rng.randrange(len(concepts))]].append(i)
        stock_alpha = rng.gauss(0.0, 0.35)
        for p_idx, period in enumerate(MA_PERIODS):
            scale = 1.0 / math.sqrt(period / 5.0)
            s_today = board_bias[b_idx][p_idx] + stock_alpha * scale + rng.gauss(0.0, 0.22 * scale)
            s_prev = s_today - rng.gauss(0.02, 0.14 * scale)
            today_slopes[i][p_idx] = s_today
            prev_slopes[i][p_idx] = s_prev
            hist_mean = board_bias[b_idx][p_idx] * 0.25
            z = (s_today - hist_mean) / (0.38 * scale)
            self_pcts[i][p_idx] = round(100.0 / (1.0 + math.exp(-max(-20.0, min(20.0, 1.55 * z)))), 1)

    mkt_pcts = [[0.0] * n_periods for _ in range(n_stocks)]
    market_summary = []
    for p_idx in range(n_periods):
        sorted_vals = sorted(today_slopes[i][p_idx] for i in range(n_stocks))
        for i in range(n_stocks):
            mkt_pcts[i][p_idx] = percentile_against(sorted_vals, today_slopes[i][p_idx])
        market_summary.append({
            "valid": n_stocks,
            "mean": round(sum(sorted_vals) / n_stocks, 3),
            "median": round(sorted_vals[n_stocks // 2], 3),
            "p20": round(sorted_vals[int(n_stocks * 0.20)], 3),
            "p80": round(sorted_vals[int(n_stocks * 0.80)], 3),
        })

    stocks_payload = [
        [
            codes[i],
            names[i],
            [round(today_slopes[i][p], 3) for p in range(n_periods)],
            [round(self_pcts[i][p], 1) for p in range(n_periods)],
            [round(mkt_pcts[i][p], 1) for p in range(n_periods)],
            [round(prev_slopes[i][p], 3) for p in range(n_periods)],
        ]
        for i in range(n_stocks)
    ]

    boards_payload = []
    for kind, mapping in [("行业", ind_members), ("概念", con_members)]:
        for name, indices in mapping.items():
            if not indices:
                continue
            m_count = len(indices)
            metrics_by_period = []
            for p_idx in range(n_periods):
                b_today = sum(today_slopes[i][p_idx] for i in indices) / m_count
                b_prev = sum(prev_slopes[i][p_idx] for i in indices) / m_count
                trend = [
                    round(b_today * (0.45 + 0.55 * k / (TREND_DAYS - 1)) + rng.gauss(0.0, 0.08), 3)
                    for k in range(TREND_DAYS - 1)
                ]
                trend.append(round(b_today, 3))
                b_self = round(max(1.0, min(99.0, 50.0 + b_today * 55.0 + rng.gauss(0.0, 5.0))), 1)
                m_self_mean = sum(self_pcts[i][p_idx] for i in indices) / m_count
                m_mkt_vals = [mkt_pcts[i][p_idx] for i in indices]
                m_mkt_mean = sum(m_mkt_vals) / m_count
                top20_cnt = sum(1 for v in m_mkt_vals if v >= 80.0)
                bins = [0, 0, 0, 0, 0]
                for v in m_mkt_vals:
                    bins[min(4, max(0, int(v // 20)))] += 1
                metrics_by_period.append({
                    "valid": m_count,
                    "slope": round(b_today, 3),
                    "prev": round(b_prev, 3),
                    "selfPct": b_self,
                    "memSelfPct": round(m_self_mean, 1),
                    "memMktPct": round(m_mkt_mean, 1),
                    "top20": round(100.0 * top20_cnt / m_count, 1),
                    "trend": trend,
                    "bins": bins,
                })
            boards_payload.append([kind, name, indices, metrics_by_period])

    return {
        "asof": trend_dates[-1] + " (示例数据)",
        "periods": list(MA_PERIODS),
        "trendDates": trend_dates,
        "marketIds": list(range(n_stocks)),
        "marketSummary": market_summary,
        "stocks": stocks_payload,
        "boards": boards_payload,
    }


def write_html(payload: dict, output: Path) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    html = HTML_TEMPLATE.replace("__DATA__", encoded).replace("__ASOF__", payload["asof"])
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=output.parent, encoding="utf-8", delete=False) as tmp:
        tmp.write(html)
    os.replace(tmp.name, output)


HTML_TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>板块与全市场均线斜率分位看板</title>
<style>
:root{--bg:#f6f7f9;--panel:#ffffff;--line:#e5e7eb;--text:#1f2937;--muted:#6b7280;--red:#ef4444;--green:#16a34a;--blue:#3b82f6;--soft:#edf5ff}
*{box-sizing:border-box}
body{margin:0;padding:20px;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",Arial,sans-serif}
main{max-width:1540px;margin:auto}
.top{display:flex;justify-content:space-between;align-items:end;gap:12px;flex-wrap:wrap;margin-bottom:14px}
h1{font-size:23px;margin:0 0 3px}
h2{font-size:16px;margin:0 0 8px}
h3{font-size:13px;margin:14px 0 6px;color:var(--muted);font-weight:600}
.muted,.hint{color:var(--muted);font-size:12px}
.tag{border:1px solid var(--line);background:var(--panel);padding:5px 11px;border-radius:20px;color:var(--muted);font-size:12px}
.toolbar,.panel,.kpi{background:var(--panel);border:1px solid var(--line);border-radius:12px}
.toolbar{padding:12px 14px;display:flex;gap:14px;align-items:end;flex-wrap:wrap;margin-bottom:12px}
.field{display:grid;gap:5px;color:var(--muted);font-size:11px}
.quick{display:flex;gap:6px;flex-wrap:wrap;align-items:center}
input,button{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:7px;padding:6px 10px;font:inherit;font-size:12px}
button{cursor:pointer}
button.active{background:var(--blue);border-color:var(--blue);color:#fff}
button:disabled{opacity:.42;cursor:default}
.kpis{display:grid;grid-template-columns:repeat(6,minmax(130px,1fr));gap:10px;margin-bottom:12px}
.kpi{padding:11px 13px;min-width:0}
.kpi label{display:block;color:var(--muted);font-size:11px}
.kpi strong{display:block;font-size:19px;margin-top:4px;font-variant-numeric:tabular-nums}
.grid{display:grid;grid-template-columns:1.25fr 1fr;gap:12px;align-items:start}
.panel{padding:14px;margin-bottom:12px;min-width:0}
.market-bar{background:var(--soft);border:1px solid #d5e5fb;border-radius:8px;padding:9px 12px;font-size:12px;margin:8px 0 10px}
.tablewrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12px;font-variant-numeric:tabular-nums}
th,td{padding:7px 6px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-weight:500}
tr.sel{background:var(--soft)}
td button.link{border:0;background:transparent;padding:2px 4px;font-weight:600;color:var(--text);text-align:left}
td button.link:hover{color:var(--blue);text-decoration:underline}
.up{color:var(--red)}.down{color:var(--green)}
.pill{display:inline-block;padding:1px 6px;border-radius:10px;font-size:11px;font-weight:600}
.pill.high{background:rgba(239,68,68,.12);color:var(--red)}
.pill.mid{background:rgba(59,130,246,.12);color:var(--blue)}
.pill.low{background:rgba(22,163,74,.12);color:var(--green)}
.ma-strip{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:10px 0}
.ma-card{border:1px solid var(--line);border-radius:8px;padding:8px 10px;background:var(--bg)}
.ma-card.on{border-color:var(--blue);background:var(--soft)}
.ma-card .title{font-size:11px;color:var(--muted);display:flex;justify-content:space-between}
.ma-card .val{font-size:16px;font-weight:700;margin:2px 0}
.bars{display:flex;height:104px;align-items:center;gap:3px;padding:4px 0;border-bottom:1px solid var(--line);position:relative}
.bar-col{flex:1;height:100%;display:flex;flex-direction:column;justify-content:center;align-items:center;position:relative}
.bar-fill{width:100%;border-radius:2px;min-height:2px}
.axis{display:flex;justify-content:space-between;color:var(--muted);font-size:11px;margin-top:4px}
.dist{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-top:6px}
.dist-box{border:1px solid var(--line);border-radius:7px;padding:6px 8px;text-align:center;font-size:11px}
.dist-box strong{display:block;font-size:14px;margin-top:2px}
.pager{display:flex;gap:8px;align-items:center;margin-top:10px;font-size:12px;color:var(--muted)}
.mini-ma{display:flex;gap:4px;justify-content:flex-end}
.mini-ma span{padding:1px 4px;border-radius:4px;font-size:10px;background:var(--bg)}
.hidden{display:none!important}
@media(max-width:1100px){.grid{grid-template-columns:1fr}.kpis{grid-template-columns:repeat(3,1fr)}}
@media(max-width:640px){body{padding:10px}.kpis{grid-template-columns:repeat(2,1fr)}.ma-strip{grid-template-columns:repeat(2,1fr)}}
</style>
</head>
<body>
<main>
  <div class="top">
    <div>
      <h1>板块与全市场均线斜率分位看板</h1>
      <div class="muted">MA5 / MA10 / MA20 / MA30 日斜率 · 自身120日历史分位 · 全市场5000+股横截面分位 · 板块斜率聚合</div>
    </div>
    <span class="tag">行情截至 __ASOF__</span>
  </div>

  <section class="toolbar" id="controls" aria-label="分析设置"></section>
  <div class="kpis" id="kpis"></div>

  <div id="boardView" class="grid">
    <section class="panel">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <h2 style="margin:0">板块斜率排行</h2>
        <input id="boardSearch" placeholder="搜索板块名称">
      </div>
      <div class="market-bar" id="marketBar"></div>
      <div class="tablewrap" id="boardTable"></div>
      <div class="pager" id="boardPager"></div>
    </section>

    <section class="panel" id="boardDetail"></section>
  </div>

  <section id="stockView" class="panel hidden">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:8px">
      <div>
        <h2 style="margin:0">全市场个股均线斜率与分位（5,000+ 只股票）</h2>
        <div class="hint">可按代码/名称搜索，并按当前斜率、自身历史分位、全市场分位或斜率加速度排序</div>
      </div>
      <input id="stockSearch" placeholder="输入股票代码或名称">
    </div>
    <div class="market-bar" id="marketBarFull"></div>
    <div class="tablewrap" id="allStockTable"></div>
    <div class="pager" id="allStockPager"></div>
  </section>

  <details class="panel">
    <summary><strong>数据与计算口径说明</strong></summary>
    <p class="hint">1. <strong>均线斜率（%/日）</strong>：对 MA5、MA10、MA20、MA30 使用连续 N 个有效交易日的前复权收盘价均值，日斜率定义为 <code>(MA_N[t] / MA_N[t-1] - 1) × 100</code>，消除股价高低量纲差异，便于跨 5,000+ 只股票横向比较。</p>
    <p class="hint">2. <strong>自身历史斜率分位（%）</strong>：将个股当日 MA_N 斜率与其自身过去 120 个有效交易日的 MA_N 斜率进行比较（Mid-rank 分位），衡量当前均线加速程度在自身近期历史中的位置（接近 100% 表示处于自身近半年最陡峭的上行斜率区间）。</p>
    <p class="hint">3. <strong>全市场斜率分位（%）</strong>：将个股当日 MA_N 斜率与全市场 5,000+ 只有效股票（<code>a_share_universe_seed.csv</code> 去重池）的当日斜率进行横截面排名，0%–100% 反映该股在全市场中的趋势斜率排位。</p>
    <p class="hint">4. <strong>板块斜率</strong>：取板块全部有效成分股当日斜率的等权均值；<strong>板块自身分位</strong>为该板块均值斜率在自身过去 120 日历史中的分位数；<strong>全市场 Top20% 占比</strong>为板块内全市场分位 ≥ 80% 的成分股比例。</p>
  </details>
</main>

<script>
const DATA = __DATA__;
const { periods, trendDates, marketIds, marketSummary, stocks, boards } = DATA;
const $ = id => document.getElementById(id);
const esc = s => String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const fmtSlope = x => Number.isFinite(x) ? (x > 0 ? '+' : '') + x.toFixed(3) + '%' : '—';
const fmtPct = x => Number.isFinite(x) ? x.toFixed(1) + '%' : '—';
const fmtDelta = x => Number.isFinite(x) ? (x > 0 ? '+' : '') + x.toFixed(3) : '—';
const clsVal = x => !Number.isFinite(x) ? '' : (x > 0 ? 'up' : x < 0 ? 'down' : '');
const pillCls = p => !Number.isFinite(p) ? '' : (p >= 75 ? 'high' : p <= 25 ? 'low' : 'mid');

const state = {
  view: '板块斜率',
  cat: '行业',
  pIdx: 2, // default MA20
  boardSort: '全市场分位均值',
  stockSort: '全市场分位',
  detailSort: '全市场分位',
  boardSearch: '',
  stockSearch: '',
  boardPage: 0,
  detailPage: 0,
  allStockPage: 0,
  selectedBoard: null
};

const BOARD_SORTS = ['全市场分位均值', '板块斜率', '板块历史分位', '自身分位均值', '全市场Top20%占比', '斜率日变化'];
const STOCK_SORTS = ['全市场分位', '自身历史分位', '当前斜率', '斜率日变化'];

function renderControls() {
  const groups = [
    ['view', '看板视角', ['板块斜率', '全市场个股']],
    ['pIdx', '均线周期', periods.map((p, i) => [i, 'MA' + p])],
  ];
  if (state.view === '板块斜率') {
    groups.push(['cat', '板块类别', ['行业', '概念']]);
    groups.push(['boardSort', '板块排序', BOARD_SORTS]);
  } else {
    groups.push(['stockSort', '个股排序', STOCK_SORTS]);
  }
  $('controls').innerHTML = groups.map(([key, label, items]) =>
    '<div class="field"><span>' + label + '</span><div class="quick">' +
    items.map(v => {
      const [k, n] = Array.isArray(v) ? v : [v, v];
      return '<button data-key="' + key + '" data-val="' + esc(k) + '" class="' + (state[key] === k ? 'active' : '') + '">' + esc(n) + '</button>';
    }).join('') + '</div></div>'
  ).join('');
}

function pagerHtml(key, page, total, pageSize) {
  const pages = Math.max(1, Math.ceil(total / pageSize));
  return '<button data-page="' + key + '" data-dir="-1" ' + (page <= 0 ? 'disabled' : '') + '>上一页</button>' +
    '<span>' + (page + 1) + ' / ' + pages + ' 页（共 ' + total + ' 条）</span>' +
    '<button data-page="' + key + '" data-dir="1" ' + (page + 1 >= pages ? 'disabled' : '') + '>下一页</button>';
}

function renderKPIs(boardRows) {
  const m = marketSummary[state.pIdx];
  const pName = 'MA' + periods[state.pIdx];
  if (state.view === '板块斜率') {
    const validBoards = boardRows.filter(r => Number.isFinite(r.m.slope));
    const upBoards = validBoards.filter(r => r.m.slope > 0).length;
    const topBoard = boardRows[0];
    $('kpis').innerHTML = [
      ['当前均线', pName],
      ['全市场有效股票', m.valid + ' 只'],
      ['全市场斜率均值', '<span class="' + clsVal(m.mean) + '">' + fmtSlope(m.mean) + '</span>'],
      ['全市场 P80 阈值', '<span class="' + clsVal(m.p80) + '">' + fmtSlope(m.p80) + '</span>'],
      [state.cat + '正斜率板块', upBoards + ' / ' + validBoards.length],
      ['当前榜首板块', topBoard ? esc(topBoard.name) : '—']
    ].map(([k, v]) => '<div class="kpi"><label>' + k + '</label><strong>' + v + '</strong></div>').join('');
  } else {
    const p = state.pIdx;
    let up = 0, top20 = 0;
    for (const id of marketIds) {
      const s = stocks[id][2][p];
      const mp = stocks[id][4][p];
      if (Number.isFinite(s) && s > 0) up++;
      if (Number.isFinite(mp) && mp >= 80) top20++;
    }
    $('kpis').innerHTML = [
      ['当前均线', pName],
      ['全市场有效股票', m.valid + ' 只'],
      ['正斜率股票数', up + ' 只 (' + (m.valid ? (100 * up / m.valid).toFixed(1) : '0') + '%)'],
      ['全市场斜率中位数', '<span class="' + clsVal(m.median) + '">' + fmtSlope(m.median) + '</span>'],
      ['全市场 P20 / P80', fmtSlope(m.p20) + ' / ' + fmtSlope(m.p80)],
      ['Top 20% 门槛家数', top20 + ' 只']
    ].map(([k, v]) => '<div class="kpi"><label>' + k + '</label><strong>' + v + '</strong></div>').join('');
  }
}

function stockMetricValue(s, pIdx, sortKey) {
  const slope = s[2][pIdx], selfP = s[3][pIdx], mktP = s[4][pIdx], prev = s[5][pIdx];
  const delta = (Number.isFinite(slope) && Number.isFinite(prev)) ? slope - prev : null;
  return ({
    '全市场分位': mktP,
    '自身历史分位': selfP,
    '当前斜率': slope,
    '斜率日变化': delta
  })[sortKey] ?? -Infinity;
}

function renderBoardView() {
  $('boardView').classList.remove('hidden');
  $('stockView').classList.add('hidden');
  const p = state.pIdx;
  const m = marketSummary[p];
  $('marketBar').innerHTML = '全市场 <strong>MA' + periods[p] + '</strong> 参考：有效 <strong>' + m.valid + '</strong> 只 · 均值 <strong class="' + clsVal(m.mean) + '">' + fmtSlope(m.mean) + '</strong> · 中位数 <strong class="' + clsVal(m.median) + '">' + fmtSlope(m.median) + '</strong> · P20/P80：' + fmtSlope(m.p20) + ' / ' + fmtSlope(m.p80);

  const q = state.boardSearch.trim();
  const rows = boards.filter(b => b[0] === state.cat && (!q || b[1].includes(q))).map(b => {
    const met = b[3][p];
    const delta = (Number.isFinite(met.slope) && Number.isFinite(met.prev)) ? met.slope - met.prev : null;
    return { kind: b[0], name: b[1], indices: b[2], allMet: b[3], m: met, delta };
  });

  const metric = r => ({
    '全市场分位均值': r.m.memMktPct,
    '板块斜率': r.m.slope,
    '板块历史分位': r.m.selfPct,
    '自身分位均值': r.m.memSelfPct,
    '全市场Top20%占比': r.m.top20,
    '斜率日变化': r.delta
  })[state.boardSort] ?? -Infinity;

  rows.sort((a, b) => metric(b) - metric(a) || a.name.localeCompare(b.name, 'zh'));
  renderKPIs(rows);

  const pageSize = 14;
  const maxPage = Math.max(0, Math.ceil(rows.length / pageSize) - 1);
  state.boardPage = Math.min(state.boardPage, maxPage);
  const pageRows = rows.slice(state.boardPage * pageSize, (state.boardPage + 1) * pageSize);
  const cur = rows.find(r => r.name === state.selectedBoard) || pageRows[0] || null;
  if (cur) state.selectedBoard = cur.name;

  $('boardTable').innerHTML = '<table><thead><tr><th>板块 (有效/总)</th><th>板块斜率</th><th>日变化</th><th>板块120日分位</th><th>自身分位均值</th><th>全市场分位均值</th><th>Top20%占比</th></tr></thead><tbody>' +
    pageRows.map(r => {
      const m = r.m;
      return '<tr class="' + (cur && cur.name === r.name ? 'sel' : '') + '">' +
        '<td><button class="link" data-board="' + esc(r.name) + '">' + esc(r.name) + '</button> <span class="muted">(' + m.valid + '/' + r.indices.length + ')</span></td>' +
        '<td class="' + clsVal(m.slope) + '">' + fmtSlope(m.slope) + '</td>' +
        '<td class="' + clsVal(r.delta) + '">' + fmtDelta(r.delta) + '</td>' +
        '<td><span class="pill ' + pillCls(m.selfPct) + '">' + fmtPct(m.selfPct) + '</span></td>' +
        '<td><span class="pill ' + pillCls(m.memSelfPct) + '">' + fmtPct(m.memSelfPct) + '</span></td>' +
        '<td><span class="pill ' + pillCls(m.memMktPct) + '">' + fmtPct(m.memMktPct) + '</span></td>' +
        '<td>' + fmtPct(m.top20) + '</td></tr>';
    }).join('') + '</tbody></table>';
  $('boardPager').innerHTML = pagerHtml('boardPage', state.boardPage, rows.length, pageSize);

  if (!cur) {
    $('boardDetail').innerHTML = '<p class="muted">没有匹配的板块。</p>';
    return;
  }

  // Multi-MA strip for selected board
  const maStrip = cur.allMet.map((met, idx) =>
    '<div class="ma-card ' + (idx === p ? 'on' : '') + '">' +
    '<div class="title"><span>MA' + periods[idx] + '</span><span>120日分位 ' + fmtPct(met.selfPct) + '</span></div>' +
    '<div class="val ' + clsVal(met.slope) + '">' + fmtSlope(met.slope) + '</div>' +
    '<div class="hint">全市场分位 ' + fmtPct(met.memMktPct) + ' · Top20% ' + fmtPct(met.top20) + '</div></div>'
  ).join('');

  // 20-day slope bar chart
  const trend = cur.m.trend;
  const maxAbs = Math.max(0.05, ...trend.filter(Number.isFinite).map(Math.abs));
  const barsHtml = trend.map((v, i) => {
    if (!Number.isFinite(v)) return '<div class="bar-col"></div>';
    const h = Math.max(4, Math.round((Math.abs(v) / maxAbs) * 46));
    const color = v >= 0 ? 'var(--red)' : 'var(--green)';
    const marginStyle = v >= 0 ? 'margin-bottom:' + h + 'px' : 'margin-top:' + h + 'px';
    return '<div class="bar-col" title="' + trendDates[i] + ' · MA' + periods[p] + ' 板块斜率 ' + fmtSlope(v) + '">' +
      '<div class="bar-fill" style="height:' + h + 'px;background:' + color + ';' + marginStyle + '"></div></div>';
  }).join('');

  // Percentile distribution across market quintiles
  const binLabels = ['0–20% 极弱', '20–40% 偏弱', '40–60% 中性', '60–80% 偏强', '80–100% 领涨'];
  const binsHtml = cur.m.bins.map((cnt, idx) =>
    '<div class="dist-box"><span>' + binLabels[idx] + '</span><strong>' + cnt + ' 只</strong></div>'
  ).join('');

  // Member stocks sorted
  const sortedMembers = cur.indices.slice().sort((a, b) =>
    stockMetricValue(stocks[b], p, state.detailSort) - stockMetricValue(stocks[a], p, state.detailSort)
  );
  const dSize = 10;
  const dMax = Math.max(0, Math.ceil(sortedMembers.length / dSize) - 1);
  state.detailPage = Math.min(state.detailPage, dMax);
  const dSlice = sortedMembers.slice(state.detailPage * dSize, (state.detailPage + 1) * dSize);

  $('boardDetail').innerHTML =
    '<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">' +
      '<h2 style="margin:0">' + esc(cur.name) + ' <span class="muted" style="font-weight:400;font-size:12px">(' + cur.kind + ' · ' + cur.indices.length + ' 只)</span></h2>' +
      '<div class="quick">' + STOCK_SORTS.map(s => '<button data-key="detailSort" data-val="' + s + '" class="' + (state.detailSort === s ? 'active' : '') + '">' + s + '</button>').join('') + '</div>' +
    '</div>' +
    '<h3>MA5 / MA10 / MA20 / MA30 板块斜率全景</h3>' +
    '<div class="ma-strip">' + maStrip + '</div>' +
    '<h3>近 20 日 MA' + periods[p] + ' 板块斜率走势（红正绿负）</h3>' +
    '<div class="bars">' + barsHtml + '</div>' +
    '<div class="axis"><span>' + trendDates[0] + '</span><span>最新 ' + trendDates.at(-1) + '：' + fmtSlope(cur.m.slope) + '</span></div>' +
    '<h3>成分股全市场斜率分位分布</h3>' +
    '<div class="dist">' + binsHtml + '</div>' +
    '<h3>成分股斜率明细</h3>' +
    '<div class="tablewrap"><table><thead><tr><th>股票 / 代码</th><th>MA' + periods[p] + ' 斜率</th><th>自身120日分位</th><th>全市场分位</th><th>MA5 / 10 / 20 / 30</th></tr></thead><tbody>' +
    dSlice.map(id => {
      const s = stocks[id];
      const mini = periods.map((_, idx) => '<span class="' + clsVal(s[2][idx]) + '">' + (Number.isFinite(s[2][idx]) ? s[2][idx].toFixed(2) : '—') + '</span>').join('');
      return '<tr><td>' + esc(s[1]) + ' <span class="muted">' + esc(s[0]) + '</span></td>' +
        '<td class="' + clsVal(s[2][p]) + '">' + fmtSlope(s[2][p]) + '</td>' +
        '<td><span class="pill ' + pillCls(s[3][p]) + '">' + fmtPct(s[3][p]) + '</span></td>' +
        '<td><span class="pill ' + pillCls(s[4][p]) + '">' + fmtPct(s[4][p]) + '</span></td>' +
        '<td><div class="mini-ma">' + mini + '</div></td></tr>';
    }).join('') + '</tbody></table></div>' +
    '<div class="pager">' + pagerHtml('detailPage', state.detailPage, sortedMembers.length, dSize) + '</div>';
}

function renderAllStocksView() {
  $('boardView').classList.add('hidden');
  $('stockView').classList.remove('hidden');
  const p = state.pIdx;
  const m = marketSummary[p];
  $('marketBarFull').innerHTML = '全市场 <strong>MA' + periods[p] + '</strong> 斜率分布：有效 <strong>' + m.valid + '</strong> 只 · 均值 <strong class="' + clsVal(m.mean) + '">' + fmtSlope(m.mean) + '</strong> · 中位数 <strong class="' + clsVal(m.median) + '">' + fmtSlope(m.median) + '</strong> · P20：' + fmtSlope(m.p20) + ' · P80：' + fmtSlope(m.p80);
  renderKPIs([]);

  const q = state.stockSearch.trim();
  const filtered = marketIds.filter(id => {
    if (!q) return true;
    const s = stocks[id];
    return s[0].includes(q) || s[1].includes(q);
  });
  filtered.sort((a, b) => stockMetricValue(stocks[b], p, state.stockSort) - stockMetricValue(stocks[a], p, state.stockSort));

  const pageSize = 20;
  const maxPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1);
  state.allStockPage = Math.min(state.allStockPage, maxPage);
  const pageIds = filtered.slice(state.allStockPage * pageSize, (state.allStockPage + 1) * pageSize);

  $('allStockTable').innerHTML = '<table><thead><tr><th>排名</th><th>股票 / 代码</th><th>MA' + periods[p] + ' 斜率</th><th>斜率日变化</th><th>自身120日分位</th><th>全市场分位</th><th>MA5 / 10 / 20 / 30 斜率 (%)</th></tr></thead><tbody>' +
    pageIds.map((id, idx) => {
      const s = stocks[id];
      const delta = (Number.isFinite(s[2][p]) && Number.isFinite(s[5][p])) ? s[2][p] - s[5][p] : null;
      const mini = periods.map((_, k) => '<span class="' + clsVal(s[2][k]) + '">' + (Number.isFinite(s[2][k]) ? s[2][k].toFixed(2) : '—') + '</span>').join('');
      return '<tr><td class="muted">' + (state.allStockPage * pageSize + idx + 1) + '</td>' +
        '<td>' + esc(s[1]) + ' <span class="muted">' + esc(s[0]) + '</span></td>' +
        '<td class="' + clsVal(s[2][p]) + '">' + fmtSlope(s[2][p]) + '</td>' +
        '<td class="' + clsVal(delta) + '">' + fmtDelta(delta) + '</td>' +
        '<td><span class="pill ' + pillCls(s[3][p]) + '">' + fmtPct(s[3][p]) + '</span></td>' +
        '<td><span class="pill ' + pillCls(s[4][p]) + '">' + fmtPct(s[4][p]) + '</span></td>' +
        '<td><div class="mini-ma">' + mini + '</div></td></tr>';
    }).join('') + '</tbody></table>';
  $('allStockPager').innerHTML = pagerHtml('allStockPage', state.allStockPage, filtered.length, pageSize);
}

function render() {
  renderControls();
  if (state.view === '板块斜率') {
    renderBoardView();
  } else {
    renderAllStocksView();
  }
}

document.addEventListener('click', e => {
  const btn = e.target.closest('button');
  if (!btn || btn.disabled) return;
  const d = btn.dataset;
  if (d.key) {
    state[d.key] = d.key === 'pIdx' ? Number(d.val) : d.val;
    if (d.key === 'cat') { state.boardPage = 0; state.selectedBoard = null; }
    if (d.key === 'detailSort') { state.detailPage = 0; }
    if (d.key === 'stockSort') { state.allStockPage = 0; }
    render();
  } else if (d.page) {
    state[d.page] += Number(d.dir);
    if (d.page === 'boardPage') state.detailPage = 0;
    render();
  } else if (d.board) {
    state.selectedBoard = d.board;
    state.detailPage = 0;
    render();
  }
});

$('boardSearch').addEventListener('input', e => {
  state.boardSearch = e.target.value;
  state.boardPage = 0;
  state.detailPage = 0;
  renderBoardView();
});

$('stockSearch').addEventListener('input', e => {
  state.stockSearch = e.target.value;
  state.allStockPage = 0;
  renderAllStocksView();
});

render();
</script>
</body>
</html>
'''


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--boards", type=Path, default=HERE / "ztjj_board_stocks.csv")
    parser.add_argument("--seed", type=Path, default=HERE / "a_share_universe_seed.csv")
    parser.add_argument("--cache", type=Path, default=HERE / ".cache/a_share")
    parser.add_argument("--summary", type=Path, default=HERE / "a_share_dashboard/a_share_daily_summary.csv")
    parser.add_argument("--output", type=Path, default=HERE / "a_share_dashboard/board_ma_slope.html")
    parser.add_argument("--demo", action="store_true", help="生成 5,120 只模拟股票的示例 HTML 以便预览")
    args = parser.parse_args()

    payload = build_demo_data() if args.demo else build_from_cache(args)
    write_html(payload, args.output)
    print(
        f"{args.output}: {len(payload['boards'])} 个板块，"
        f"{len(payload['marketIds'])} 只全市场股票，截至 {payload['asof']}"
    )


if __name__ == "__main__":
    main()
