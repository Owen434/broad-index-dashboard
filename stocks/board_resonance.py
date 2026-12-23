# -*- coding: utf-8 -*-
"""Build the index-sector-stock resonance dashboard from existing workflow outputs."""
from __future__ import annotations

import argparse
import json
import math
import os
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from a_share_market_dashboard import exchange_code
from board_rotation import calendar, read_close

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

DEFAULT_BOARDS = HERE / "ztjj_board_stocks.csv"
DEFAULT_CALENDAR = REPO / "docs" / "index_return_calendar.html"
DEFAULT_SUMMARY = HERE / "a_share_dashboard" / "a_share_daily_summary.csv"
DEFAULT_CACHE = HERE / ".cache" / "a_share"
DEFAULT_OUT = HERE / "a_share_dashboard" / "board_resonance.html"

WINDOWS = (5, 10, 20)
CORR_LOOKBACK = 60
RS_SERIES_DAYS = 60
BREADTH_DAYS = 20
STREAK_LOOKBACK = 15
EXCLUDED_ANCHORS = {"sh000010"}  # 上证收益与上证指数高度重合，不参与自动锚点匹配


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _safe_float(val: float | int | None, digits: int = 2) -> float | None:
    if val is None:
        return None
    f = float(val)
    if not math.isfinite(f):
        return None
    return round(f, digits)


def _scale(val: float, lo: float, hi: float, max_pts: float) -> float:
    if not math.isfinite(val) or hi <= lo:
        return 0.0
    return _clamp((val - lo) / (hi - lo), 0.0, 1.0) * max_pts


def _pct_return(series: pd.Series, window: int) -> pd.Series:
    return (series / series.shift(window) - 1.0) * 100.0


def _ma_slope(series: pd.Series, period: int, lag: int = 5) -> pd.Series:
    ma = series.rolling(period, min_periods=period).mean()
    return (ma / ma.shift(lag) - 1.0) * 100.0


def _weekly_trend_ok(daily_nav: pd.Series) -> pd.Series:
    """Resample daily NAV to W-FRI and broadcast weekly MA20/direction back to daily index."""
    valid = daily_nav.dropna()
    if len(valid) < 25:
        return pd.Series(False, index=daily_nav.index)
    dt_index = pd.to_datetime(valid.index)
    w = pd.Series(valid.values, index=dt_index).resample("W-FRI").last().dropna()
    if len(w) < 5:
        return pd.Series(False, index=daily_nav.index)
    win = min(10, max(4, len(w) // 3))
    w_ma = w.rolling(win, min_periods=win).mean()
    ok_w = (w >= w_ma) | (w_ma > w_ma.shift(1))
    ok_daily = ok_w.reindex(dt_index, method="ffill").fillna(False)
    ok_daily.index = valid.index
    return ok_daily.reindex(daily_nav.index).fillna(False)


def _compute_score_at(
    b_nav: pd.Series,
    idx_nav: pd.Series,
    b_ret5: pd.Series,
    b_ret10: pd.Series,
    b_ret20: pd.Series,
    idx_ret5: pd.Series,
    idx_ret10: pd.Series,
    idx_ret20: pd.Series,
    b_daily: pd.Series,
    idx_daily: pd.Series,
    b_weekly_ok: pd.Series,
    idx_weekly_ok: pd.Series,
    breadth: pd.Series,
    up_ratio: pd.Series,
    sync_ratio: pd.Series,
) -> tuple[pd.Series, pd.DataFrame]:
    """Compute orthogonal 4-dimension resonance score (0-100) time series."""
    b_ma20 = b_nav.rolling(20, min_periods=20).mean()
    idx_ma20 = idx_nav.rolling(20, min_periods=20).mean()
    b_ma20_up = b_ma20 > b_ma20.shift(1)
    idx_ma20_up = idx_ma20 > idx_ma20.shift(1)

    # 1. 趋势一致 (25 分): 周线同向(8) + 日线MA20方向一致(8) + 板块站上MA20(9)
    t_weekly = np.where(b_weekly_ok & idx_weekly_ok, 8.0, np.where(b_weekly_ok, 5.0, 1.0))
    t_daily = np.where(b_ma20_up & idx_ma20_up, 8.0, np.where(b_ma20_up, 5.0, 1.0))
    b_above_ma20 = b_nav > b_ma20
    t_pos = np.where(b_above_ma20, 9.0, 2.0)
    dim_trend = pd.Series(t_weekly + t_daily + t_pos, index=b_nav.index).clip(0, 25)

    # 2. 相对强度 RS (30 分): RS_5(12) + RS_20(10) + RS_5 五日斜率(8)
    rs5 = b_ret5 - idx_ret5
    rs20 = b_ret20 - idx_ret20
    rs5_slope = rs5 - rs5.shift(5)
    dim_rs = (
        rs5.apply(lambda v: _scale(v, -4.0, 6.0, 12.0))
        + rs20.apply(lambda v: _scale(v, -8.0, 12.0, 10.0))
        + rs5_slope.apply(lambda v: _scale(v, -3.0, 4.0, 8.0))
    ).clip(0, 30)

    # 3. 广度参与 (25 分): MA20 站上率(12) + MA20 占比 5 日变化(7) + 当日上涨占比(6)
    breadth_chg5 = breadth - breadth.shift(5)
    dim_breadth = (
        breadth.apply(lambda v: _scale(v, 25.0, 80.0, 12.0))
        + breadth_chg5.apply(lambda v: _scale(v, -12.0, 15.0, 7.0))
        + up_ratio.apply(lambda v: _scale(v, 25.0, 75.0, 6.0))
    ).clip(0, 25)

    # 4. 持续与同步 (20 分): 近 10 日同向且 RS_1d > 0 天数(12) + 个股与指数同向占比(8)
    same_strong = ((b_daily > 0) & (idx_daily > 0) & (b_daily >= idx_daily)).astype(float)
    same_strong_10 = same_strong.rolling(10, min_periods=3).mean()
    sync_5 = sync_ratio.rolling(5, min_periods=2).mean()
    dim_sync = (
        same_strong_10.apply(lambda v: _scale(v, 0.0, 0.6, 12.0))
        + sync_5.apply(lambda v: _scale(v, 30.0, 75.0, 8.0))
    ).clip(0, 20)

    total = (dim_trend + dim_rs + dim_breadth + dim_sync).round(1).clip(0, 100)
    dims = pd.DataFrame(
        {
            "trend": dim_trend.round(1),
            "rs": dim_rs.round(1),
            "breadth": dim_breadth.round(1),
            "sync": dim_sync.round(1),
            "rs5": rs5,
            "rs10": b_ret10 - idx_ret10,
            "rs20": rs20,
            "breadth_chg5": breadth_chg5,
        },
        index=b_nav.index,
    )
    return total, dims


def _classify_stock_ma20(close: pd.Series) -> str:
    ma5 = close.rolling(5, min_periods=5).mean()
    ma10 = close.rolling(10, min_periods=10).mean()
    ma20 = close.rolling(20, min_periods=20).mean()
    c, m5, m10, m20 = close.iloc[-1], ma5.iloc[-1], ma10.iloc[-1], ma20.iloc[-1]
    if not all(pd.notna([c, m5, m10, m20])):
        return "—"
    if c > m5 > m10 > m20:
        return "多头"
    if c > m20 * 1.01:
        return "站上"
    if abs(c / m20 - 1.0) <= 0.01:
        return "粘合"
    return "跌破"


def _stock_role(r5: float | None, r20: float | None, b_r5: float, b_r20: float, ma20_lbl: str) -> str:
    if r5 is None:
        return "滞涨"
    if r5 > b_r5 and (r20 is None or r20 >= b_r20) and ma20_lbl in ("多头", "站上"):
        return "领涨"
    if r5 >= 0 and ma20_lbl in ("多头", "站上", "粘合"):
        return "跟涨"
    if r5 < 0 and r5 < b_r5 - 2.0 and ma20_lbl == "跌破":
        return "背离"
    return "滞涨"


def build(args: argparse.Namespace) -> None:
    members = pd.read_csv(args.boards, dtype=str, encoding="utf-8-sig")
    required_cols = ["板块类别", "板块名称", "股票代码", "股票名称"]
    missing = [c for c in required_cols if c not in members.columns]
    if missing:
        raise ValueError(f"板块映射缺少列: {missing}")
    members = members[required_cols].apply(lambda col: col.str.strip()).drop_duplicates()
    members = members.dropna(subset=["板块类别", "板块名称", "股票代码"])
    members = members[members["股票代码"].str.fullmatch(r"[0-9]{6}")]
    if members.empty:
        raise ValueError("板块映射无有效记录")

    stock_names = dict(zip(members["股票代码"], members["股票名称"].fillna(members["股票代码"])))

    idx_names, idx_ret_df = calendar(args.calendar)
    idx_ret_df = idx_ret_df.sort_index()
    # calendar() 返回的是日收益率（小数形式或百分比形式需兼容判断）
    max_abs = float(np.nanmax(np.abs(idx_ret_df.to_numpy(dtype=float))))
    if max_abs > 1.0:
        idx_daily_df = idx_ret_df / 100.0
    else:
        idx_daily_df = idx_ret_df.copy()

    summary = pd.read_csv(args.summary, usecols=["date", "is_complete"]).sort_values("date")
    good = summary.loc[summary["is_complete"].astype(str).str.lower().eq("true"), "date"]
    if good.empty:
        raise ValueError("全市场尚无覆盖率达标的交易日")
    sessions = pd.Index(sorted(set(summary.loc[summary["date"] <= good.max(), "date"])))
    if len(sessions) < 35:
        raise ValueError(f"有效交易日过少 ({len(sessions)})，无法计算共振指标")

    # 保留最近 ~150 个交易日用于 MA20 + 60 日相关性/相对净值 + 周线重采样
    calc_dates = sessions[-160:]
    idx_daily_df = idx_daily_df.reindex(calc_dates)
    idx_nav_df = (1.0 + idx_daily_df.fillna(0.0)).cumprod()
    # 剔除完全没有数据的指数列
    valid_idx_cols = [c for c in idx_daily_df.columns if idx_daily_df[c].notna().sum() >= 25]
    if not valid_idx_cols:
        raise ValueError("宽基收益日历与全市场交易日无足够重叠")
    idx_daily_df = idx_daily_df[valid_idx_cols]
    idx_nav_df = idx_nav_df[valid_idx_cols]

    idx_weekly_ok = {c: _weekly_trend_ok(idx_nav_df[c]) for c in valid_idx_cols}
    idx_rets = {
        c: {w: _pct_return(idx_nav_df[c], w) for w in WINDOWS}
        for c in valid_idx_cols
    }
    anchor_candidates = [c for c in valid_idx_cols if c not in EXCLUDED_ANCHORS] or valid_idx_cols

    codes = sorted(set(members["股票代码"]))
    stock_prices: dict[str, pd.Series] = {}
    for code in codes:
        path = args.cache / "prices" / (exchange_code(code) + ".csv.gz")
        if path.is_file():
            try:
                stock_prices[code] = read_close(path).reindex(calc_dates)
            except Exception:
                continue
    if not stock_prices:
        raise ValueError(f"{args.cache}/prices 中没有匹配的股票行情")

    prices_df = pd.DataFrame(stock_prices).reindex(index=calc_dates, columns=codes)
    daily_ret_df = prices_df.pct_change(fill_method=None)
    ma20_df = prices_df.rolling(20, min_periods=20).mean()
    above_ma20_df = prices_df > ma20_df
    valid_ma20_df = ma20_df.notna() & prices_df.notna()
    stock_ret_map = {w: _pct_return(prices_df, w) for w in WINDOWS}
    ma20_labels = {
        c: _classify_stock_ma20(prices_df[c])
        for c in codes
        if prices_df[c].notna().sum() >= 20
    }

    boards_payload = []
    for (cat, name), grp in members.groupby(["板块类别", "板块名称"], sort=False):
        b_codes = [c for c in grp["股票代码"].unique() if c in stock_prices]
        if len(b_codes) < 3:
            continue

        b_daily_mat = daily_ret_df[b_codes]
        b_daily = b_daily_mat.mean(axis=1, skipna=True)
        if b_daily.notna().sum() < 25:
            continue
        b_nav = (1.0 + b_daily.fillna(0.0)).cumprod()
        b_weekly_ok = _weekly_trend_ok(b_nav)

        # 广度：MA20 站上率与当日上涨占比
        valid_cnt = valid_ma20_df[b_codes].sum(axis=1)
        above_cnt = (above_ma20_df[b_codes] & valid_ma20_df[b_codes]).sum(axis=1)
        breadth = (above_cnt / valid_cnt.replace(0, np.nan) * 100.0)

        ret_valid_cnt = b_daily_mat.notna().sum(axis=1)
        up_cnt = (b_daily_mat > 0).sum(axis=1)
        up_ratio = (up_cnt / ret_valid_cnt.replace(0, np.nan) * 100.0)

        # 自动匹配近 60 日相关性最高的基准指数
        best_anchor = anchor_candidates[0]
        best_corr = -2.0
        b_tail = b_daily.tail(CORR_LOOKBACK)
        for ic in anchor_candidates:
            corr = b_tail.corr(idx_daily_df[ic].tail(CORR_LOOKBACK))
            if pd.notna(corr) and corr > best_corr:
                best_corr = float(corr)
                best_anchor = ic
        if best_corr < -1.0:
            best_corr = 0.0

        # 成分股与锚点指数同向占比
        anc_daily = idx_daily_df[best_anchor]
        anc_sign = np.sign(anc_daily)
        same_dir = b_daily_mat.apply(lambda col: (np.sign(col) == anc_sign) & col.notna(), axis=0)
        sync_ratio = (same_dir.sum(axis=1) / ret_valid_cnt.replace(0, np.nan) * 100.0)

        b_r5 = _pct_return(b_nav, 5)
        b_r10 = _pct_return(b_nav, 10)
        b_r20 = _pct_return(b_nav, 20)

        scores, dims = _compute_score_at(
            b_nav,
            idx_nav_df[best_anchor],
            b_r5,
            b_r10,
            b_r20,
            idx_rets[best_anchor][5],
            idx_rets[best_anchor][10],
            idx_rets[best_anchor][20],
            b_daily,
            anc_daily,
            b_weekly_ok,
            idx_weekly_ok[best_anchor],
            breadth,
            up_ratio,
            sync_ratio,
        )

        last_score = _safe_float(scores.iloc[-1], 0)
        prev_score = _safe_float(scores.iloc[-2], 0) if len(scores) >= 2 else last_score
        if last_score is None:
            continue
        last_score_i = int(round(last_score))
        prev_score_i = int(round(prev_score)) if prev_score is not None else last_score_i

        # 连续共振天数 (score >= 65)
        streak = 0
        for v in reversed(scores.tail(STREAK_LOOKBACK).tolist()):
            if pd.notna(v) and v >= 65.0:
                streak += 1
            else:
                break

        last_r5 = _safe_float(b_r5.iloc[-1], 2) or 0.0
        last_r10 = _safe_float(b_r10.iloc[-1], 2) or 0.0
        last_r20 = _safe_float(b_r20.iloc[-1], 2) or 0.0
        last_breadth = _safe_float(breadth.iloc[-1], 1) or 0.0
        last_breadth_chg = _safe_float(dims["breadth_chg5"].iloc[-1], 1) or 0.0
        last_up_ratio = _safe_float(up_ratio.iloc[-1], 1) or 0.0
        last_rs5 = _safe_float(dims["rs5"].iloc[-1], 2) or 0.0
        anc_r5 = _safe_float(idx_rets[best_anchor][5].iloc[-1], 2) or 0.0
        anc_name = idx_names.get(best_anchor, best_anchor)

        # 预警标签判定
        b_ma5_slope = _ma_slope(b_nav, 5, lag=1)
        slope_hist = b_ma5_slope.iloc[:-1].dropna().tail(120)
        slope_pct = None
        if len(slope_hist) >= 20 and pd.notna(b_ma5_slope.iloc[-1]):
            slope_pct = float((slope_hist <= b_ma5_slope.iloc[-1]).mean() * 100.0)

        alert = "none"
        alert_text = "常规观察：暂无显著背离或过热极端信号。"
        if (anc_r5 > 0.5) and (last_rs5 < -0.5 or last_breadth_chg <= -10.0):
            alert = "div"
            alert_text = (
                f"顶背离/衰减：{anc_name}近5日 {anc_r5:+.2f}%，"
                f"但该板块 5日RS={last_rs5:+.2f}%，MA20站上率5日变化 {last_breadth_chg:+.1f}pp。"
            )
        elif last_score_i >= 80 and (streak >= 5 or (slope_pct is not None and slope_pct >= 90.0)):
            alert = "hot"
            pct_note = f"，MA5斜率分位 {slope_pct:.0f}%" if slope_pct is not None else ""
            alert_text = f"过热共振：连续 {streak} 日处于共振区{pct_note}，留意短期分歧兑现风险。"
        elif prev_score_i < 65 <= last_score_i and last_rs5 > 0 and last_breadth_chg > 0:
            alert = "turn"
            alert_text = (
                f"弱转强：总分由昨日 {prev_score_i} 升至 {last_score_i}，"
                f"5日RS={last_rs5:+.2f}% 且广度扩散 {last_breadth_chg:+.1f}pp。"
            )
        elif last_score_i >= 65:
            alert_text = f"共振维持：与{anc_name}保持同向强化（连续 {streak} 日），关注广度与 RS 持续性。"
        elif best_corr < 0:
            alert_text = f"负相关特征：与{anc_name}近60日相关系数 {best_corr:.2f}，偏向跷跷板防御/反向轮动。"

        # 相对强弱净值曲线 (近 60 日，起点归一化为 1.0)
        rel_ratio = (b_nav / idx_nav_df[best_anchor].replace(0, np.nan)).tail(RS_SERIES_DAYS).dropna()
        if len(rel_ratio) >= 2:
            rel_norm = rel_ratio / rel_ratio.iloc[0]
            rs_series = [round(float(x), 4) for x in rel_norm.tolist() if math.isfinite(x)]
        else:
            rs_series = [1.0, 1.0]

        b_series_raw = breadth.tail(BREADTH_DAYS).fillna(0.0).tolist()
        b_series = [round(float(x), 1) for x in b_series_raw if math.isfinite(x)]

        # 三级共振个股筛选（每个板块精选最多 12 只领涨/跟涨 + 最多 4 只滞涨/背离）
        stock_rows = []
        for c in b_codes:
            r5_v = _safe_float(stock_ret_map[5][c].iloc[-1], 2)
            r10_v = _safe_float(stock_ret_map[10][c].iloc[-1], 2)
            r20_v = _safe_float(stock_ret_map[20][c].iloc[-1], 2)
            if r5_v is None:
                continue
            m_lbl = ma20_labels.get(c, "—")
            role = _stock_role(r5_v, r20_v, last_r5, last_r20, m_lbl)
            stock_rows.append(
                {
                    "code": c,
                    "name": stock_names.get(c, c),
                    "ret": [r5_v, r10_v if r10_v is not None else r5_v, r20_v if r20_v is not None else r5_v],
                    "ma20": m_lbl,
                    "role": role,
                }
            )
        stock_rows.sort(key=lambda x: x["ret"][0], reverse=True)
        picked_stocks = stock_rows[:12] + [s for s in stock_rows[-4:] if s not in stock_rows[:12]]

        boards_payload.append(
            {
                "id": f"{cat}:{name}",
                "name": name,
                "cat": cat,
                "anchor": best_anchor,
                "corr": round(best_corr, 2),
                "score": last_score_i,
                "prevScore": prev_score_i,
                "dims": [
                    round(float(dims["trend"].iloc[-1]), 1),
                    round(float(dims["rs"].iloc[-1]), 1),
                    round(float(dims["breadth"].iloc[-1]), 1),
                    round(float(dims["sync"].iloc[-1]), 1),
                ],
                "days": streak,
                "ret": [last_r5, last_r10, last_r20],
                "breadth": last_breadth,
                "breadthChg": last_breadth_chg,
                "upRatio": last_up_ratio,
                "validCount": int(ret_valid_cnt.iloc[-1]),
                "alert": alert,
                "alertText": alert_text,
                "rsSeries": rs_series,
                "bSeries": b_series,
                "stocks": picked_stocks,
            }
        )

    if not boards_payload:
        raise ValueError("未能生成任何有效板块共振数据")

    boards_payload.sort(key=lambda x: x["score"], reverse=True)

    indices_payload = {"auto": {"name": "自动匹配", "ret": [0.0, 0.0, 0.0], "regime": "按板块高相关锚点"}}
    for ic in valid_idx_cols:
        i_nav = idx_nav_df[ic]
        i_ma20 = i_nav.rolling(20, min_periods=20).mean()
        r5 = _safe_float(idx_rets[ic][5].iloc[-1], 2) or 0.0
        r10 = _safe_float(idx_rets[ic][10].iloc[-1], 2) or 0.0
        r20 = _safe_float(idx_rets[ic][20].iloc[-1], 2) or 0.0
        above = pd.notna(i_ma20.iloc[-1]) and i_nav.iloc[-1] > i_ma20.iloc[-1]
        ma_up = pd.notna(i_ma20.iloc[-2]) and i_ma20.iloc[-1] > i_ma20.iloc[-2]
        if above and ma_up:
            regime = "多头偏强"
        elif above:
            regime = "震荡修复"
        elif not ma_up and r5 < -1.0:
            regime = "空头承压"
        else:
            regime = "震荡分化"
        indices_payload[ic] = {
            "name": idx_names.get(ic, ic),
            "ret": [r5, r10, r20],
            "regime": regime,
        }

    payload = {
        "asof": str(calc_dates[-1]),
        "indices": indices_payload,
        "boards": boards_payload,
    }
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=args.out.parent, encoding="utf-8", delete=False) as tmp:
        tmp.write(HTML.replace("__DATA__", encoded))
    os.replace(tmp.name, args.out)
    print(f"{calc_dates[-1]}: 生成 {args.out}，共 {len(boards_payload)} 个板块，{len(valid_idx_cols)} 个基准指数")


HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>指数—板块—个股三级共振监测</title>
<style>
  :root {
    --bg: #f4f6f9; --card: #fff; --border: #dce2e8; --border-soft: #e8edf2;
    --text: #1e293b; --muted: #64748b; --primary: #2563eb; --primary-soft: #eff6ff;
    --up: #c83232; --down: #12805c; --warn: #b45309; --warn-bg: #fffbeb;
    --purple: #6d28d9; --purple-bg: #f5f3ff; --radius: 12px;
  }
  * { box-sizing: border-box; }
  body { margin: 0 auto; max-width: 1540px; background: var(--bg); color: var(--text); padding: 18px 20px 36px; font: 13.5px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
  header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 14px; }
  h1 { margin: 0; font-size: 22px; font-weight: 700; }
  h2 { margin: 0; font-size: 16px; font-weight: 650; }
  h3 { margin: 0 0 8px; font-size: 14px; font-weight: 600; color: #334155; }
  .meta { color: var(--muted); font-size: 12px; }
  .card, details { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 14px 16px; margin-bottom: 12px; min-width: 0; }
  .kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin-bottom: 12px; }
  .kpi { background: var(--card); border: 1px solid var(--border); border-radius: var(--radius); padding: 12px 14px; cursor: pointer; }
  .kpi:hover { border-color: #93c5fd; }
  .kpi .label { color: var(--muted); font-size: 12px; margin-bottom: 4px; display: flex; justify-content: space-between; }
  .kpi .val { font-size: 21px; font-weight: 700; line-height: 1.2; }
  .kpi .sub { font-size: 11.5px; color: var(--muted); margin-top: 4px; }
  .controls { display: flex; flex-wrap: wrap; gap: 10px 16px; align-items: flex-end; }
  .ctrl-group label { display: block; font-size: 11.5px; color: var(--muted); margin-bottom: 4px; }
  .btn-row { display: flex; flex-wrap: wrap; gap: 4px; }
  button, input[type="text"], select { background: #fff; border: 1px solid #cbd5e1; border-radius: 7px; padding: 5px 9px; font-size: 12.5px; color: var(--text); font-family: inherit; }
  button { cursor: pointer; }
  button.on { background: var(--primary); border-color: var(--primary); color: #fff; }
  button:disabled { opacity: .45; cursor: not-allowed; }
  input[type="text"] { min-width: 170px; }
  .main-grid { display: grid; grid-template-columns: 1.18fr 1fr; gap: 12px; align-items: start; }
  .table-wrap { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; white-space: nowrap; }
  th, td { padding: 7px 6px; border-bottom: 1px solid var(--border-soft); text-align: right; }
  th:first-child, td:first-child, th.left, td.left { text-align: left; }
  th { color: var(--muted); font-weight: 600; font-size: 11.5px; background: #f8fafc; }
  tbody tr { cursor: pointer; }
  tbody tr:hover { background: #f8fafc; }
  tbody tr.sel { background: var(--primary-soft); }
  tbody tr.sel td:first-child { box-shadow: inset 3px 0 0 var(--primary); }
  .name-cell { display: flex; flex-direction: column; }
  .name-cell small { font-size: 11px; color: var(--muted); }
  .up { color: var(--up); font-weight: 600; }
  .down { color: var(--down); font-weight: 600; }
  .muted { color: var(--muted); }
  .score-box { display: inline-flex; align-items: center; gap: 6px; justify-content: flex-end; }
  .bar-bg { width: 44px; height: 6px; border-radius: 99px; background: #e2e8f0; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 99px; }
  .tag { display: inline-block; font-size: 11px; font-weight: 600; padding: 1.5px 6px; border-radius: 5px; }
  .tag-strong { color: #b91c1c; background: #fee2e2; border: 1px solid #fecaca; }
  .tag-init { color: #c2410c; background: #ffedd5; border: 1px solid #fed7aa; }
  .tag-weak { color: #475569; background: #f1f5f9; border: 1px solid #e2e8f0; }
  .tag-none { color: #047857; background: #d1fae5; border: 1px solid #a7f3d0; }
  .tag-div { color: var(--purple); background: var(--purple-bg); border: 1px solid #ddd6fe; }
  .tag-hot { color: var(--warn); background: var(--warn-bg); border: 1px solid #fde68a; }
  .tag-turn { color: #1d4ed8; background: #dbeafe; border: 1px solid #bfdbfe; }
  .pager { display: flex; justify-content: space-between; align-items: center; margin-top: 8px; font-size: 12px; color: var(--muted); }
  .detail-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; border-bottom: 1px solid var(--border-soft); padding-bottom: 10px; margin-bottom: 10px; }
  .detail-title { font-size: 18px; font-weight: 700; display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .alert-box { padding: 8px 10px; border-radius: 8px; font-size: 12px; margin-bottom: 10px; border: 1px solid transparent; }
  .alert-div { background: var(--purple-bg); border-color: #ddd6fe; color: #5b21b6; }
  .alert-hot { background: var(--warn-bg); border-color: #fde68a; color: #92400e; }
  .alert-turn { background: #eff6ff; border-color: #bfdbfe; color: #1e40af; }
  .alert-ok { background: #f8fafc; border-color: #e2e8f0; color: #475569; }
  .dims { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; margin-bottom: 10px; }
  .dim-card { background: #f8fafc; border: 1px solid var(--border-soft); border-radius: 8px; padding: 8px; }
  .dim-card .d-lbl { font-size: 11px; color: var(--muted); }
  .dim-card .d-val { font-size: 15px; font-weight: 700; margin: 2px 0 4px; }
  .dim-card .d-max { font-size: 11px; font-weight: 400; color: var(--muted); }
  .dim-bar { height: 5px; background: #e2e8f0; border-radius: 99px; overflow: hidden; }
  .dim-bar > div { height: 100%; background: var(--primary); border-radius: 99px; }
  .chart-box { border: 1px solid var(--border-soft); border-radius: 8px; padding: 9px 11px 6px; margin-bottom: 10px; background: #fcfdff; }
  .chart-head { display: flex; justify-content: space-between; font-size: 12px; font-weight: 600; color: #334155; margin-bottom: 4px; }
  .chart-head span { font-weight: 400; color: var(--muted); font-size: 11px; }
  svg.chart { width: 100%; height: auto; display: block; }
  .tabs { display: flex; gap: 4px; margin-bottom: 8px; flex-wrap: wrap; }
  .tabs button { padding: 3.5px 9px; font-size: 12px; }
  details summary { cursor: pointer; font-weight: 600; color: #334155; }
  details p, details li { font-size: 12.5px; color: #475569; margin: 6px 0; }
  .empty { text-align: center; color: var(--muted); padding: 20px 0; }
  @media (max-width: 1100px) { .main-grid { grid-template-columns: 1fr; } .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  @media (max-width: 600px) { body { padding: 10px; } .dims { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
</style>
</head>
<body>
<header>
  <div>
    <h1>指数—板块—个股三级共振监测</h1>
    <div class="meta" id="asof"></div>
  </div>
  <div class="meta">正交 4 维模型 · 复用全市场日线缓存与宽基日历</div>
</header>
<div class="kpi-grid" id="kpis"></div>
<section class="card">
  <div class="controls">
    <div class="ctrl-group"><label>基准指数（锚点）</label><div class="btn-row" id="ctrl-index"></div></div>
    <div class="ctrl-group"><label>板块类别</label><div class="btn-row" id="ctrl-cat"></div></div>
    <div class="ctrl-group"><label>RS 观察窗口</label><div class="btn-row" id="ctrl-win"></div></div>
    <div class="ctrl-group"><label>排序</label><select id="ctrl-sort">
      <option value="score">共振总分</option><option value="rs">相对强度 RS</option>
      <option value="days">持续天数</option><option value="breadth">MA20 站上率</option>
      <option value="alert">预警优先</option>
    </select></div>
    <div class="ctrl-group"><label>状态筛选</label><div class="btn-row" id="ctrl-filter"></div></div>
    <div class="ctrl-group"><label>搜索</label><input id="ctrl-search" type="text" placeholder="板块名 / 股票代码或名称"></div>
  </div>
</section>
<div class="main-grid">
  <section class="card">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:6px;">
      <h2>板块共振排行 <small class="muted" id="rank-count" style="font-weight:400;"></small></h2>
      <span class="meta" id="idx-info"></span>
    </div>
    <div class="table-wrap">
      <table>
        <thead><tr>
          <th class="left">板块 / 锚点</th><th>共振分</th><th>等级</th><th>持续</th>
          <th id="th-rs">RS(5日)</th><th>MA20占比(5日变化)</th><th class="left">预警标签</th>
        </tr></thead>
        <tbody id="rank-body"></tbody>
      </table>
    </div>
    <div class="pager" id="pager"></div>
  </section>
  <section class="card" id="detail-panel"></section>
</div>
<details>
  <summary>计算口径说明</summary>
  <p>板块净值按有效成分股每日等权收益复合。自动锚点取近 60 个交易日与板块相关性最高的 A 股宽基（排除上证收益）。</p>
  <ul>
    <li><strong>趋势一致（25 分）：</strong>周线（<code>W-FRI</code> 重采样）同向 8 分 + 日线 MA20 方向一致 8 分 + 板块站上 MA20 9 分。</li>
    <li><strong>相对强度 RS（30 分）：</strong>5 日 RS 12 分 + 20 日 RS 10 分 + 5 日 RS 斜率 8 分。</li>
    <li><strong>广度参与（25 分）：</strong>MA20 站上率 12 分 + 5 日变化率 7 分 + 当日上涨家数占比 6 分。</li>
    <li><strong>持续与同步（20 分）：</strong>近 10 日同向且跑赢指数天数 12 分 + 近 5 日成分股与指数同向占比 8 分。</li>
  </ul>
  <p>预警标签：<strong>顶背离/衰减</strong>（指数近 5 日上涨 &gt;0.5%，但板块 RS5 &lt; -0.5% 或 MA20 广度下滑 ≥10pp）；<strong>过热共振</strong>（总分 ≥80 且持续 ≥5 日或 MA5 斜率分位 ≥90%）；<strong>弱转强</strong>（昨日 &lt;65 今日 ≥65 且 RS5/广度双正）。</p>
</details>
<script>
const DATA = __DATA__;
const INDICES = DATA.indices, BOARDS = DATA.boards;
const PAGE_SIZE = 20;
const WIN_IDX = { 5: 0, 10: 1, 20: 2 };
const state = { index: "auto", cat: "全部", win: 5, sort: "score", filter: "all", search: "", page: 0, selected: BOARDS[0]?.id || "", stockTab: "all" };
const $ = id => document.getElementById(id);
const esc = s => String(s).replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;");
const fmtPct = v => (v > 0 ? "+" : "") + Number(v).toFixed(2) + "%";
const clsVal = v => v > 0 ? "up" : v < 0 ? "down" : "muted";
const getLevel = s => s >= 80 ? {label:"强共振",cls:"tag-strong",color:"#dc2626"} : s >= 65 ? {label:"初步共振",cls:"tag-init",color:"#ea580c"} : s >= 50 ? {label:"弱共振",cls:"tag-weak",color:"#64748b"} : {label:"分化",cls:"tag-none",color:"#059669"};
const getAlertTag = b => b.alert === "div" ? '<span class="tag tag-div">顶背离/衰减</span>' : b.alert === "hot" ? '<span class="tag tag-hot">过热共振</span>' : b.alert === "turn" ? '<span class="tag tag-turn">弱转强</span>' : '<span class="muted">—</span>';
const getRS = b => { const wi = WIN_IDX[state.win]; const ref = state.index === "auto" ? INDICES[b.anchor] : INDICES[state.index]; return b.ret[wi] - ref.ret[wi]; };

$("asof").textContent = `最新完整交易日：${DATA.asof} · 共 ${BOARDS.length} 个有效板块`;

function renderControls() {
  $("ctrl-index").innerHTML = Object.entries(INDICES).map(([k, v]) => `<button data-k="index" data-v="${esc(k)}" class="${state.index===k?"on":""}">${esc(v.name)}</button>`).join("");
  $("ctrl-cat").innerHTML = ["全部","行业","概念"].map(v => `<button data-k="cat" data-v="${v}" class="${state.cat===v?"on":""}">${v}</button>`).join("");
  $("ctrl-win").innerHTML = [5,10,20].map(v => `<button data-k="win" data-v="${v}" class="${state.win===v?"on":""}">${v}日</button>`).join("");
  const filters = [["all","全部"],["strong","强共振"],["init","初步"],["weak","弱共振"],["none","分化"],["alert","仅看预警"]];
  $("ctrl-filter").innerHTML = filters.map(([k, l]) => `<button data-k="filter" data-v="${k}" class="${state.filter===k?"on":""}">${l}</button>`).join("");
  $("th-rs").textContent = `RS(${state.win}日)`;
}

function renderKPIs() {
  const idx = INDICES[state.index], wi = WIN_IDX[state.win];
  const strongN = BOARDS.filter(b => b.score >= 80).length;
  const turnN = BOARDS.filter(b => b.alert === "turn").length;
  const warnN = BOARDS.filter(b => b.alert === "div" || b.alert === "hot").length;
  $("kpis").innerHTML = `
    <div class="kpi" data-kpi="all"><div class="label"><span>当前基准环境</span><span>${esc(idx.name)}</span></div><div class="val" style="font-size:18px;">${esc(idx.regime)}</div><div class="sub">${state.index==="auto"?"按各板块最相关宽基":`${state.win}日 <span class="${clsVal(idx.ret[wi])}">${fmtPct(idx.ret[wi])}</span>`}</div></div>
    <div class="kpi" data-kpi="strong"><div class="label"><span>强共振板块 (≥80)</span><span>点击筛选</span></div><div class="val up">${strongN} <small class="muted" style="font-size:13px;font-weight:500;">/ ${BOARDS.length}</small></div><div class="sub">趋势 · RS · 广度同步强化</div></div>
    <div class="kpi" data-kpi="alert"><div class="label"><span>弱转强 / 初步启动</span><span>点击筛选</span></div><div class="val" style="color:var(--primary);">${turnN}</div><div class="sub">广度与 RS 同步向上拐头</div></div>
    <div class="kpi" data-kpi="alert"><div class="label"><span>顶背离 / 过热预警</span><span>点击筛选</span></div><div class="val" style="color:var(--purple);">${warnN}</div><div class="sub">衰减风险与高斜率拥挤提示</div></div>`;
}

function filterBoards() {
  const q = state.search.trim().toLowerCase();
  const list = BOARDS.filter(b => {
    if (state.cat !== "全部" && b.cat !== state.cat) return false;
    if (state.filter === "strong" && b.score < 80) return false;
    if (state.filter === "init" && (b.score < 65 || b.score >= 80)) return false;
    if (state.filter === "weak" && (b.score < 50 || b.score >= 65)) return false;
    if (state.filter === "none" && b.score >= 50) return false;
    if (state.filter === "alert" && b.alert === "none") return false;
    if (q && !b.name.toLowerCase().includes(q) && !b.stocks.some(s => s.code.includes(q) || s.name.toLowerCase().includes(q))) return false;
    return true;
  });
  const aRank = {div:3, hot:2, turn:1, none:0};
  list.sort((a, b) => {
    if (state.sort === "rs") return getRS(b) - getRS(a);
    if (state.sort === "days") return b.days - a.days || b.score - a.score;
    if (state.sort === "breadth") return b.breadth - a.breadth;
    if (state.sort === "alert") return (aRank[b.alert] - aRank[a.alert]) || (b.score - a.score);
    return b.score - a.score;
  });
  return list;
}

function renderRank(list) {
  $("rank-count").textContent = `（${list.length} 个）`;
  const wi = WIN_IDX[state.win];
  $("idx-info").textContent = state.index === "auto" ? "RS 按各板块近60日最相关宽基计算" : `统一对比：${INDICES[state.index].name} (${state.win}日 ${fmtPct(INDICES[state.index].ret[wi])})`;
  if (!list.length) { $("rank-body").innerHTML = '<tr><td colspan="7" class="empty">无匹配板块</td></tr>'; $("pager").innerHTML = ""; return; }
  const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
  state.page = Math.min(state.page, pages - 1);
  if (!list.some(b => b.id === state.selected)) state.selected = list[state.page * PAGE_SIZE].id;
  const slice = list.slice(state.page * PAGE_SIZE, (state.page + 1) * PAGE_SIZE);
  $("rank-body").innerHTML = slice.map(b => {
    const lv = getLevel(b.score), rs = getRS(b), cCls = b.breadthChg >= 0 ? "up" : "down";
    return `<tr data-id="${esc(b.id)}" class="${b.id===state.selected?"sel":""}">
      <td class="left"><div class="name-cell"><strong>${esc(b.name)}</strong><small>${esc(b.cat)} · ${esc(INDICES[b.anchor]?.name||b.anchor)} (r=${b.corr.toFixed(2)})</small></div></td>
      <td><div class="score-box"><div class="bar-bg"><div class="bar-fill" style="width:${b.score}%;background:${lv.color};"></div></div><strong>${b.score}</strong></div></td>
      <td><span class="tag ${lv.cls}">${lv.label}</span></td>
      <td>${b.days>0?b.days+"天":'<span class="muted">—</span>'}</td>
      <td class="${clsVal(rs)}">${fmtPct(rs)}</td>
      <td>${b.breadth.toFixed(1)}% <small class="${cCls}">(${b.breadthChg>=0?"+":""}${b.breadthChg.toFixed(1)}pp)</small></td>
      <td class="left">${getAlertTag(b)}</td>
    </tr>`;
  }).join("");
  $("pager").innerHTML = `<span>第 ${state.page+1} / ${pages} 页</span><div><button data-pg="-1" ${state.page===0?"disabled":""}>上一页</button> <button data-pg="1" ${state.page+1>=pages?"disabled":""}>下一页</button></div>`;
}

function lineSVG(series) {
  const W=460,H=124,pL=38,pR=10,pT=10,pB=18;
  const mn=Math.min(...series,0.98)-0.01, mx=Math.max(...series,1.02)+0.01;
  const x=i=>pL+(i/Math.max(1,series.length-1))*(W-pL-pR), y=v=>pT+(1-(v-mn)/(mx-mn))*(H-pT-pB);
  const pts=series.map((v,i)=>`${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const y1=y(1), last=series[series.length-1], c=last>=1?"#c83232":"#12805c";
  return `<svg class="chart" viewBox="0 0 ${W} ${H}"><line x1="${pL}" y1="${y1.toFixed(1)}" x2="${W-pR}" y2="${y1.toFixed(1)}" stroke="#94a3b8" stroke-dasharray="3,3"/><text x="${pL-4}" y="${(y1+3).toFixed(1)}" text-anchor="end" font-size="9.5" fill="#64748b">1.00</text><text x="${pL-4}" y="${pT+6}" text-anchor="end" font-size="9.5" fill="#64748b">${mx.toFixed(2)}</text><text x="${pL-4}" y="${H-pB}" text-anchor="end" font-size="9.5" fill="#64748b">${mn.toFixed(2)}</text><polygon points="${pL},${H-pB} ${pts} ${W-pR},${H-pB}" fill="${c}" fill-opacity="0.09"/><polyline points="${pts}" fill="none" stroke="${c}" stroke-width="2"/><circle cx="${x(series.length-1).toFixed(1)}" cy="${y(last).toFixed(1)}" r="3.2" fill="${c}"/><text x="${pL}" y="${H-3}" font-size="9.5" fill="#94a3b8">T-${series.length-1}</text><text x="${W-pR}" y="${H-3}" text-anchor="end" font-size="9.5" fill="#94a3b8">今日 (${last.toFixed(3)})</text></svg>`;
}

function barSVG(series) {
  const W=460,H=94,pL=38,pR=10,pT=8,pB=17,cw=W-pL-pR,ch=H-pT-pB,bw=Math.max(2,cw/series.length-3);
  const bars=series.map((v,i)=>{const bh=(v/100)*ch,bx=pL+i*(cw/series.length)+1.5,by=pT+ch-bh,f=v>=60?"#c83232":v>=45?"#60a5fa":"#12805c";return `<rect x="${bx.toFixed(1)}" y="${by.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="2" fill="${f}" opacity="0.85"><title>T-${series.length-1-i}: ${v.toFixed(1)}%</title></rect>`;}).join("");
  return `<svg class="chart" viewBox="0 0 ${W} ${H}"><line x1="${pL}" y1="${(pT+ch*0.5).toFixed(1)}" x2="${W-pR}" y2="${(pT+ch*0.5).toFixed(1)}" stroke="#94a3b8" stroke-dasharray="3,3"/><text x="${pL-4}" y="${(pT+ch*0.5+3).toFixed(1)}" text-anchor="end" font-size="9.5" fill="#64748b">50%</text><text x="${pL-4}" y="${pT+6}" text-anchor="end" font-size="9.5" fill="#64748b">100%</text>${bars}<text x="${pL}" y="${H-3}" font-size="9.5" fill="#94a3b8">T-${series.length-1}</text><text x="${W-pR}" y="${H-3}" text-anchor="end" font-size="9.5" fill="#94a3b8">今日 (${(series[series.length-1]||0).toFixed(1)}%)</text></svg>`;
}

function renderDetail() {
  const b = BOARDS.find(x => x.id === state.selected) || BOARDS[0];
  if (!b) return;
  const lv = getLevel(b.score), wi = WIN_IDX[state.win];
  const ref = INDICES[state.index === "auto" ? b.anchor : state.index];
  const ancName = INDICES[b.anchor]?.name || b.anchor;
  const aCls = b.alert==="div"?"alert-div":b.alert==="hot"?"alert-hot":b.alert==="turn"?"alert-turn":"alert-ok";
  const dimMeta = [["趋势一致",25],["相对强度 RS",30],["广度参与",25],["持续与同步",20]];
  const tabs = [["all","全部代表股"],["领涨","领涨共振"],["跟涨","跟涨"],["lag","滞涨/背离"]];
  const stocks = b.stocks.filter(s => state.stockTab==="all" ? true : state.stockTab==="lag" ? (s.role==="滞涨"||s.role==="背离") : s.role===state.stockTab);
  const rTag = r => r==="领涨"?'<span class="tag tag-strong">领涨共振</span>':r==="跟涨"?'<span class="tag tag-init">跟涨</span>':r==="滞涨"?'<span class="tag tag-weak">滞涨</span>':'<span class="tag tag-div">背离</span>';
  $("detail-panel").innerHTML = `
    <div class="detail-head">
      <div>
        <div class="detail-title">${esc(b.name)} <span class="tag ${lv.cls}">${lv.label} ${b.score}分</span></div>
        <div class="meta">${esc(b.cat)} · 有效成分股 ${b.validCount} 只 · 对比 ${esc(ref.name)}（${state.win}日 板块 ${fmtPct(b.ret[wi])} / 指数 ${fmtPct(ref.ret[wi])} / RS ${fmtPct(b.ret[wi]-ref.ret[wi])}）</div>
      </div><div>${getAlertTag(b)}</div>
    </div>
    <div class="alert-box ${aCls}">${esc(b.alertText)}</div>
    <h3>正交 4 维评分拆解（基于锚点 ${esc(ancName)}）</h3>
    <div class="dims">${dimMeta.map(([n,m],i)=>`<div class="dim-card"><div class="d-lbl">${n}</div><div class="d-val">${b.dims[i]}<span class="d-max"> / ${m}</span></div><div class="dim-bar"><div style="width:${(b.dims[i]/m*100).toFixed(0)}%;"></div></div></div>`).join("")}</div>
    <div class="chart-box"><div class="chart-head">板块 / ${esc(ancName)} 相对强弱净值<span>起点 = 1.00 · 向上跑赢指数</span></div>${lineSVG(b.rsSeries)}</div>
    <div class="chart-box"><div class="chart-head">板块 MA20 站上率广度（近${b.bSeries.length}日）<span>红 ≥60% · 绿 &lt;45%</span></div>${barSVG(b.bSeries)}</div>
    <h3 style="margin-top:10px;">三级共振代表股（要求 R<sub>个股</sub> &gt; R<sub>板块</sub> &gt; R<sub>指数</sub>）</h3>
    <div class="tabs">${tabs.map(([k,l])=>`<button data-stab="${k}" class="${state.stockTab===k?"on":""}">${l}</button>`).join("")}</div>
    <div class="table-wrap"><table><thead><tr><th class="left">代码 / 名称</th><th>${state.win}日涨幅</th><th>相对板块超额</th><th>MA20</th><th class="left">状态</th></tr></thead><tbody>
      ${stocks.length ? stocks.map(s => { const ex = s.ret[wi] - b.ret[wi]; return `<tr><td class="left"><strong>${esc(s.name)}</strong> <small class="muted">${esc(s.code)}</small></td><td class="${clsVal(s.ret[wi])}">${fmtPct(s.ret[wi])}</td><td class="${clsVal(ex)}">${fmtPct(ex)}</td><td>${esc(s.ma20)}</td><td class="left">${rTag(s.role)}</td></tr>`; }).join("") : '<tr><td colspan="5" class="empty">该分类下无代表股</td></tr>'}
    </tbody></table></div>`;
}

function renderAll() { renderControls(); renderKPIs(); const list = filterBoards(); renderRank(list); renderDetail(); }
document.addEventListener("click", e => {
  const b = e.target.closest("button[data-k]");
  if (b) { state[b.dataset.k] = b.dataset.k==="win" ? Number(b.dataset.v) : b.dataset.v; state.page = 0; renderAll(); return; }
  const p = e.target.closest("button[data-pg]");
  if (p) { state.page += Number(p.dataset.pg); renderRank(filterBoards()); renderDetail(); return; }
  const st = e.target.closest("button[data-stab]");
  if (st) { state.stockTab = st.dataset.stab; renderDetail(); return; }
  const k = e.target.closest(".kpi[data-kpi]");
  if (k) { state.filter = k.dataset.kpi; state.page = 0; renderAll(); return; }
  const r = e.target.closest("tbody tr[data-id]");
  if (r) { state.selected = r.dataset.id; renderRank(filterBoards()); renderDetail(); }
});
$("ctrl-sort").addEventListener("change", e => { state.sort = e.target.value; state.page = 0; renderAll(); });
$("ctrl-search").addEventListener("input", e => { state.search = e.target.value; state.page = 0; renderAll(); });
renderAll();
</script>
</body>
</html>
"""


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="生成指数—板块—个股三级共振监测 HTML 看板")
    p.add_argument("--boards", type=Path, default=DEFAULT_BOARDS, help="板块成分映射 CSV")
    p.add_argument("--calendar", type=Path, default=DEFAULT_CALENDAR, help="宽基收益日历 HTML")
    p.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY, help="全市场日汇总 CSV")
    p.add_argument("--cache", type=Path, default=DEFAULT_CACHE, help="全市场个股日线缓存目录")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="输出 HTML 路径")
    return p.parse_args()


if __name__ == "__main__":
    build(parse_args())
