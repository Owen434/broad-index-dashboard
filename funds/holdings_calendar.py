# -*- coding: utf-8 -*-
"""
持仓/板块基金收益日历（交互式看板）
=========================================================
把每只基金的「日涨跌幅」按公历月份铺成挂历格子，红涨绿跌；下方配套星期/月份
统计表看胜率和平均涨跌幅。CSV 里的「类型」列原样透传成筛选按钮——不管你填的是
"板块""持有"还是别的自定义标签，网页上都会自动长出对应的按钮，不用改代码
（详见 README「关于示例数据」一节）。

开源改造要点（相对旧版 matplotlib 逐基金逐年出图脚本）：
  1. 复用 zigzag_signal_analyzer.py 里的 load_csv_smart / build_adjusted_nav，
     日涨跌幅基于「复权后净值」计算，和仓库里其它基金脚本口径保持一致，
     不会被拆分/大比例分红的净值跳空污染成假的暴涨暴跌。
  2. 输出改成纯前端交互的单文件 HTML，不再给每只基金、每年都单独导出一张
     高清 PNG（原脚本一次跑下来是「基金数 × 2 年」张图，每张动辄 1MB+，
     按交易日提交进 git 仓库体积会线性爆炸）；现在不管多少只基金、多少年，
     永远只有一个几十~上百 KB 的文本文件。
  3. 移动端可看：viewport meta + 响应式网格（桌面4列，平板2列，手机1列）。
"""
import os
import sys
import json
import importlib.util
import warnings
from datetime import datetime

import pandas as pd

warnings.filterwarnings('ignore')

CORE_FILE_CANDIDATES = ['zigzag_signal_analyzer.py']
FUND_LIST_FILE = 'funds_universe_example.csv'
NAV_FILE = 'fund_nav_history.csv'
YEARS_BACK = None  # None 表示不限制年份，展示全部可用历史年份
MIN_ROWS = 5    # 数据太少的基金没必要出日历
OUTPUT_FILE = 'holdings_calendar.html'


def load_indicator_core():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    for fname in CORE_FILE_CANDIDATES:
        path = os.path.join(base_dir, fname)
        if not os.path.exists(path):
            continue
        spec = importlib.util.spec_from_file_location('zigzag_indicator_core', path)
        module = importlib.util.module_from_spec(spec)
        sys.modules['zigzag_indicator_core'] = module
        spec.loader.exec_module(module)
        return module
    raise SystemExit(
        '错误：未找到指标内核脚本。请把下列任一文件与本脚本放在同一目录：\n  '
        + '\n  '.join(CORE_FILE_CANDIDATES)
    )


core = load_indicator_core()
load_csv_smart = core.load_csv_smart
build_adjusted_nav = core.build_adjusted_nav


def build_entity(code, name, ftype, fund_df):
    adj_nav, _events = build_adjusted_nav(fund_df, code, name)
    adj_nav = adj_nav.dropna().sort_index()
    if len(adj_nav) < MIN_ROWS:
        return None
    ret = adj_nav.pct_change().dropna() * 100
    if ret.empty:
        return None

    all_years = sorted(int(y) for y in ret.index.year.unique())
    if YEARS_BACK is not None:
        latest_year = ret.index.max().year
        all_years = [y for y in all_years if y >= latest_year - YEARS_BACK + 1]
    years = {}
    for y in all_years:
        sub = ret[ret.index.year == y]
        if sub.empty:
            continue
        years[str(y)] = {d.strftime('%Y-%m-%d'): round(float(v), 4) for d, v in sub.items()}
    if not years:
        return None
    return {'id': code, 'name': name, 'category': ftype, 'years': years}


# ==================== 交互式 HTML 渲染（模板与 stocks/index_return_calendar.py 保持一致） ====================

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__PAGE_TITLE__</title>
<style>
  body { background:#f6f7f9; color:#1f2937; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif; margin:0; padding:16px; }
  h2 { text-align:center; color:#1f2937; margin:4px 0 4px 0; font-size:20px; }
  .subtitle { text-align:center; color:#6b7280; font-size:12px; margin-bottom:14px; }
  .group-label { color:#4b5563; margin-right:8px; font-size:12px; font-weight:bold; }
  .btn-group { margin:8px 0; text-align:center; }
  .btn-group.indicator-row { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:10px; text-align:left; }
  .btn-group button, #year-group button {
    background:#fff; color:#374151; border:1px solid #d1d5db; padding:6px 14px; margin:0 4px 8px 4px;
    border-radius:4px; cursor:pointer; font-size:12px; transition:background-color .2s,color .2s;
  }
  .btn-group button.active, #year-group button.active { background:#3b82f6; color:#fff; border-color:#3b82f6; }
  .btn-group button:hover:not(.active) { background:#f3f4f6; }
  .btn-group button.hidden { display:none; }
  .screenshot-btn { background:#fff; color:#059669; border:1px solid #059669; padding:6px 16px; border-radius:4px; cursor:pointer; font-size:12px; }
  .screenshot-btn:hover { background:#059669; color:#fff; }
  .screenshot-btn:disabled { opacity:.6; cursor:default; }
  #entity-title { text-align:center; color:#4338ca; font-size:15px; margin:14px 0 6px 0; font-weight:bold; }
  .calendar-grid { display:grid; grid-template-columns:repeat(4,1fr); gap:10px; }
  @media (max-width:900px) { .calendar-grid { grid-template-columns:repeat(2,1fr); } }
  @media (max-width:480px) { .calendar-grid { grid-template-columns:1fr; } .btn-group button { padding:5px 10px; font-size:11px; } }
  .month-card { background:#fff; border:1px solid #e5e7eb; border-radius:8px; padding:8px; box-shadow: 0 1px 2px rgba(0,0,0,0.05); }
  .month-header { text-align:center; background:#f3f4f6; color:#1f2937; font-weight:bold; padding:4px; border-radius:4px; margin-bottom:4px; font-size:13px; border:1px solid #e5e7eb; }
  .month-table { width:100%; border-collapse:collapse; table-layout:fixed; }
  .month-table th { font-size:10px; color:#6b7280; padding:2px; font-weight:bold; }
  .month-table th.weekend { color:#ef4444; }
  .month-table td.day { text-align:center; vertical-align:top; border:1px solid #f3f4f6; height:36px; font-size:10px; color:#4b5563; padding:2px; background:#fafafa; }
  .month-table td.day.has-val { color:#111827; }
  .month-table td.empty { border:none; background:transparent; }
  .streak-selected { outline:2px solid #4338ca; outline-offset:-2px; }
  .streak-location-col { display:flex; flex-direction:column; }
  #streak-details { margin-top:18px; flex:1; display:flex; flex-direction:column; }
  .streak-location-chart { position:relative; flex:1; min-height:280px; margin-top:8px; }
  .streak-location-chart svg { position:absolute; width:100%; height:100%; }
  .day-num { font-weight:bold; font-size:11px; }
  .day-val { font-size:9px; font-weight:bold; }
  .month-stat { text-align:center; font-size:11px; margin-top:4px; font-weight:bold; color:#374151; }
  .month-stat.sub { color:#6b7280; font-weight:normal; }
  .stats-row { display:flex; flex-wrap:wrap; gap:16px; margin-top:22px; }
  .stats-col { flex:1; min-width:280px; overflow-x:auto; }
  .stats-col h4 { color:#2563eb; font-size:13px; margin:0 0 6px 0; }
  .stats-col table { width:100%; border-collapse:collapse; font-size:12px; white-space:nowrap; }
  .stats-col th, .stats-col td { border:1px solid #e5e7eb; padding:5px 8px; text-align:center; }
  .stats-col th { background:#f9fafb; color:#1f2937; font-weight:bold; }
  .ret-dist-title { margin-top:18px !important; }
  #ret-dist { width:100%; }
  #ret-dist svg { display:block; width:100%; }
  .ret-dist-cap { color:#6b7280; font-size:11px; margin:0 0 4px 0; }
  .hidden { display:none !important; }
  #ranking-title { text-align:center; color:#4338ca; font-size:15px; margin:14px 0 10px 0; font-weight:bold; }
  .rank-table-wrap { overflow-x:auto; }
  .rank-table { border-collapse:collapse; width:100%; font-size:11px; white-space:nowrap; }
  .rank-table th, .rank-table td { border:1px solid #e5e7eb; padding:5px 7px; text-align:center; }
  .rank-table th { background:#f9fafb; color:#1f2937; font-weight:bold; }
  .rank-table th.rank-sortable { cursor:pointer; user-select:none; transition:background-color .15s, color .15s; }
  .rank-table th.rank-sortable:hover { background:#eff6ff; color:#1d4ed8; }
  .rank-table th.rank-sort-active { background:#dbeafe; color:#1d4ed8; border-bottom:2px solid #2563eb; }
  .rank-sort-ind { font-size:10px; margin-left:3px; color:#9ca3af; }
  .rank-table th.rank-sort-active .rank-sort-ind { color:#1d4ed8; }
  .rank-hint { text-align:center; color:#6b7280; font-size:11px; margin:-4px 0 10px 0; }
  .rank-month-sub { font-size:9px; color:#6b7280; font-weight:normal; margin-top:2px; line-height:1.4; }
  .rank-name { text-align:left; color:#4338ca; font-weight:bold; }
  .rank-rank { font-weight:bold; color:#6b7280; }
  .rank-rank.rank-top { color:#d97706; }
  .rank-na { color:#9ca3af; }
  .rank-empty { text-align:center; color:#6b7280; padding:30px 0; }
  .year-select {
    background:#fff; color:#374151; border:1px solid #d1d5db; padding:5px 10px;
    margin:0 4px 8px 4px; border-radius:4px; font-size:12px; cursor:pointer;
  }
  #weekday-title { text-align:center; color:#4338ca; font-size:15px; margin:14px 0 10px 0; font-weight:bold; }
  .weekday-section { background:#fff; border:1px solid #e5e7eb; border-radius:8px; padding:14px; margin-bottom:18px; box-shadow:0 1px 2px rgba(0,0,0,0.05); }
  .weekday-section-header { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:8px; margin-bottom:8px; }
  .weekday-section-title { color:#2563eb; font-size:14px; font-weight:bold; }
  .weekday-sub { color:#6b7280; font-size:11px; margin-bottom:10px; }
  .wd-cell-main { font-weight:bold; }
  .wd-cell-sub { font-size:10px; color:#4b5563; line-height:1.35; margin-top:2px; }
  .wd-summary-row td { border-top:2px solid #9ca3af; font-weight:bold; background:#f9fafb; }
</style>
</head>
<body>
<h2>__HEADER_TITLE__</h2>
<div class="subtitle">__SUBTITLE__</div>

<div class="btn-group" id="category-bar">
  <span class="group-label">类型：</span>
  __CATEGORY_BUTTONS__
</div>

<div class="btn-group" id="entity-bar">
  <span class="group-label">基金：</span>
  __ENTITY_BUTTONS__
</div>

<div class="btn-group indicator-row">
  <div>
    <span class="group-label">年份：</span>
    <span id="year-group"></span>
    <span class="group-label" style="margin-left:14px;">视图：</span>
    <button class="view-btn active" data-view="calendar">日历视图</button>
    <button class="view-btn" data-view="ranking">月度排名看板</button>
    <button class="view-btn" data-view="weekday">星期对比看板</button>
  </div>
  <button id="btn-screenshot" class="screenshot-btn">📷 保存截图</button>
</div>

<div id="capture-area">
  <div id="calendar-view">
    <div id="entity-title"></div>
    <div class="calendar-grid" id="calendar-grid"></div>
    <div class="stats-row">
      <div class="stats-col">
        <h4>星期统计（当前年份）</h4>
        <table id="weekday-table"></table>
        <h4 class="ret-dist-title">连涨／连跌天数分布（当前年份）</h4>
        <div id="ret-dist"></div>
      </div>
      <div class="stats-col streak-location-col">
        <h4>月份统计（当前年份）</h4>
        <table id="month-table"></table>
        <div id="streak-details"></div>
      </div>
    </div>
  </div>
  <div id="ranking-view" class="hidden">
    <div id="ranking-title"></div>
    <div id="ranking-board"></div>
  </div>
  <div id="weekday-view" class="hidden">
    <div id="weekday-title"></div>
    <div class="weekday-section">
      <div class="weekday-section-header">
        <span class="weekday-section-title" id="wd-cross-entity-title"></span>
        <div class="btn-group" style="margin:0;">
          <span class="group-label">指标：</span>
          <button class="wd-metric-btn active" data-metric="winRate">上涨概率</button>
          <button class="wd-metric-btn" data-metric="cum">累计涨幅</button>
          <button class="wd-metric-btn" data-metric="avg">平均涨跌幅</button>
        </div>
      </div>
      <div class="weekday-sub" id="wd-cross-entity-sub"></div>
      <div id="wd-cross-entity-board"></div>
    </div>
    <div class="weekday-section">
      <div class="weekday-section-header">
        <span class="weekday-section-title" id="wd-cross-year-title"></span>
        <div class="btn-group" style="margin:0;">
          <span class="group-label">指标：</span>
          <button class="wd-year-metric-btn active" data-metric="both">综合(胜率/累计)</button>
          <button class="wd-year-metric-btn" data-metric="winRate">上涨概率</button>
          <button class="wd-year-metric-btn" data-metric="cum">累计涨幅</button>
          <button class="wd-year-metric-btn" data-metric="avg">平均涨跌幅</button>
        </div>
      </div>
      <div class="weekday-sub" id="wd-cross-year-sub"></div>
      <div id="wd-cross-year-board"></div>
    </div>
  </div>
</div>

<script src="https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js"></script>
<script>
const DATA = __DATA_JSON__;
let currentEntity = null;
let currentYear = null;
let currentCategory = '__ALL__';
let currentView = 'calendar';
let currentWeekdayEntityMetric = 'winRate';
let currentWeekdayYearMetric = 'both';
let currentRankSortKey = null; // null 表示默认最新月份；1..12 表示对应月份；'cum' 表示累计涨幅
let currentRankSortDir = 'desc';

function pctColor(v) {
  if (v === null || v === undefined || isNaN(v)) return 'transparent';
  const strength = Math.min(Math.abs(v) / 2.5, 1.0);
  const alpha = (0.15 + strength * 0.65).toFixed(2);
  if (v > 0) return `rgba(239, 68, 68, ${alpha})`;
  if (v < 0) return `rgba(34, 197, 94, ${alpha})`;
  return '#fafafa';
}

const MONTH_NAMES = ['1月','2月','3月','4月','5月','6月','7月','8月','9月','10月','11月','12月'];
const WEEK_HEADERS = ['周日','周一','周二','周三','周四','周五','周六'];

function monthMatrix(year, month) {
  const first = new Date(year, month - 1, 1);
  const startWeekday = first.getDay();
  const daysInMonth = new Date(year, month, 0).getDate();
  const weeks = [];
  let week = new Array(startWeekday).fill(0);
  for (let d = 1; d <= daysInMonth; d++) {
    week.push(d);
    if (week.length === 7) { weeks.push(week); week = []; }
  }
  if (week.length) {
    while (week.length < 7) week.push(0);
    weeks.push(week);
  }
  return weeks;
}

function fmtPct(v) { return (v >= 0 ? '+' : '') + v.toFixed(2) + '%'; }

function buildMonthCard(year, month, daily, streakByDate = new Map()) {
  const weeks = monthMatrix(year, month);
  const rets = [];
  let rows = '';
  weeks.forEach(week => {
    let row = '<tr>';
    week.forEach(day => {
      if (day === 0) { row += '<td class="empty"></td>'; return; }
      const key = `${year}-${String(month).padStart(2,'0')}-${String(day).padStart(2,'0')}`;
      const v = daily[key];
      if (v === undefined) {
        row += `<td class="day"><div class="day-num">${day}</div></td>`;
      } else {
        rets.push(v);
        const streak = streakByDate.get(key);
        const tip = streak ? `${streak.start} 至 ${streak.end}，连${streak.direction > 0 ? '涨' : '跌'}${streak.length}天，累计${fmtPct(streak.cumulative)}` : '';
        row += `<td class="day has-val" data-date="${key}" title="${tip}" style="background:${pctColor(v)};"><div class="day-num">${day}</div><div class="day-val">${fmtPct(v)}</div></td>`;
      }
    });
    row += '</tr>';
    rows += row;
  });

  let statHtml = '<div class="month-stat">当月无交易数据</div>';
  if (rets.length) {
    const up = rets.filter(r => r > 0);
    const down = rets.filter(r => r < 0);
    const cum = (rets.reduce((acc, r) => acc * (1 + r / 100), 1) - 1) * 100;
    const avgUp = up.length ? up.reduce((a, b) => a + b, 0) / up.length : 0;
    const avgDown = down.length ? down.reduce((a, b) => a + b, 0) / down.length : 0;
    const color = cum > 0 ? '#dc2626' : (cum < 0 ? '#16a34a' : '#6b7280');
    statHtml = `<div class="month-stat" style="color:${color}">累计:${fmtPct(cum)} | 上涨${up.length}天 | 下跌${down.length}天</div>
                <div class="month-stat sub">平均涨幅${fmtPct(avgUp)} | 平均跌幅${fmtPct(avgDown)}</div>`;
  }

  return `<div class="month-card">
    <div class="month-header">${year}年${month}月</div>
    <table class="month-table">
      <thead><tr>${WEEK_HEADERS.map((h, i) => `<th class="${i === 0 || i === 6 ? 'weekend' : ''}">${h}</th>`).join('')}</tr></thead>
      <tbody>${rows}</tbody>
    </table>
    ${statHtml}
  </div>`;
}

function buildStatsRows(entries, includeCum = false) {
  return entries.map(({ label, vals }) => {
    const total = vals.length;
    const up = vals.filter(v => v > 0).length;
    const down = vals.filter(v => v < 0).length;
    const upProb = total ? (up / total * 100).toFixed(1) + '%' : '0.0%';
    const avg = total ? vals.reduce((a, b) => a + b, 0) / total : 0;
    const avgColor = avg > 0 ? '#dc2626' : (avg < 0 ? '#16a34a' : '#374151');
    let cumCell = '';
    if (includeCum) {
      const cum = total ? (vals.reduce((acc, r) => acc * (1 + r / 100), 1) - 1) * 100 : 0;
      const cumColor = cum > 0 ? '#dc2626' : (cum < 0 ? '#16a34a' : '#374151');
      cumCell = `<td style="color:${cumColor};font-weight:bold;">${total ? fmtPct(cum) : '0.00%'}</td>`;
    }
    return `<tr><td>${label}</td><td>${total}</td><td>${up}</td><td>${down}</td><td>${upProb}</td>
             <td style="color:${avgColor};font-weight:bold;">${total ? fmtPct(avg) : '0.00%'}</td>${cumCell}</tr>`;
  }).join('');
}

// 按日期排序后，以相邻交易记录构成连续段；平盘中断，休市日不打断。
// 每段只计一次，包含年内首尾截断的段，长度只统计当前年份内的交易日。
function buildStreakDistribution(daily) {
  const counts = new Map(), runs = [];
  let direction = 0, dates = [], product = 1;
  let upRuns = 0, downRuns = 0, maxUp = 0, maxDown = 0;
  let sampleDays = 0, flatDays = 0;
  function flush(ended = true) {
    const length = dates.length;
    if (!length) return;
    counts.set(direction * length, (counts.get(direction * length) || 0) + 1);
    runs.push({ direction, length, dates, start: dates[0], end: dates[length - 1],
      cumulative: (product - 1) * 100, ended });
    if (direction > 0) { upRuns++; maxUp = Math.max(maxUp, length); }
    else { downRuns++; maxDown = Math.max(maxDown, length); }
    direction = 0; dates = []; product = 1;
  }
  Object.entries(daily).sort(([a], [b]) => a.localeCompare(b)).forEach(([date, value]) => {
    // 缺失记录不能证明前一段已结束；平盘或反向交易日才能证明。
    if (!Number.isFinite(value)) { flush(false); return; }
    sampleDays++;
    const sign = Math.sign(value);
    if (!sign) { flatDays++; flush(); return; }
    if (sign !== direction) { flush(); direction = sign; }
    dates.push(date);
    product *= 1 + value / 100;
  });
  flush(false);
  return { counts, runs, upRuns, downRuns, maxUp, maxDown, sampleDays, flatDays };
}

function renderStreakDetails(runs, selectedDays = null) {
  const details = document.getElementById('streak-details');
  const chosen = runs.filter(r => selectedDays === null ? r.length >= 2 : r.direction * r.length === selectedDays);
  const selectedDates = new Set(selectedDays === null ? [] : chosen.flatMap(r => r.dates));
  document.querySelectorAll('#calendar-grid [data-date]').forEach(cell =>
    cell.classList.toggle('streak-selected', selectedDates.has(cell.dataset.date)));
  const title = selectedDays === null ? '连涨／连跌出现位置（至少2天）' :
    `连${selectedDays > 0 ? '涨' : '跌'}${Math.abs(selectedDays)}天的出现位置`;
  const dates = Object.entries(window._lastStreakDaily || {}).filter(([, value]) => Number.isFinite(value)).map(([date]) => date).sort();
  const positions = new Map(dates.map((date, i) => [date, i + 1]));
  const W = 560, H = 320, m = { l:58, r:18, t:24, b:44 };
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  const extent = Math.max(1, ...chosen.map(r => Math.abs(r.cumulative))) * 1.15;
  const xOf = date => m.l + (positions.get(date) - 1) / Math.max(1, dates.length - 1) * pw;
  const yOf = value => m.t + (extent - value) / (2 * extent) * ph;
  let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" font-family="-apple-system,BlinkMacSystemFont,'Segoe UI','Microsoft YaHei',sans-serif">`;
  for (let i = -2; i <= 2; i++) {
    const value = extent * i / 2, y = yOf(value);
    svg += `<line x1="${m.l}" y1="${y}" x2="${W - m.r}" y2="${y}" stroke="${i === 0 ? '#9ca3af' : '#e5e7eb'}" stroke-dasharray="3,3"/>`;
    svg += `<text x="${m.l - 6}" y="${y + 3}" text-anchor="end" font-size="10" fill="#4b5563">${value.toFixed(1)}%</text>`;
  }
  const ticks = Math.min(5, dates.length);
  for (let i = 0; i < ticks; i++) {
    const position = ticks === 1 ? 1 : 1 + Math.round(i * (dates.length - 1) / (ticks - 1));
    const x = xOf(dates[position - 1]);
    svg += `<text x="${x}" y="${H - m.b + 16}" text-anchor="middle" font-size="10" fill="#4b5563">${position}</text>`;
  }
  chosen.forEach(r => {
    const x1 = xOf(r.start), x2 = xOf(r.end), y = yOf(r.cumulative);
    const color = r.direction > 0 ? '#ff6b6b' : '#66b3ff';
    const label = `连${r.direction > 0 ? '涨' : '跌'}${r.length}天，累计${fmtPct(r.cumulative)}`;
    svg += `<g><title>${label}</title><line x1="${x1}" y1="${y}" x2="${x2}" y2="${y}" stroke="${color}" stroke-width="4" stroke-linecap="round"/><circle cx="${(x1 + x2) / 2}" cy="${y}" r="4" fill="${color}"/></g>`;
  });
  svg += `<line x1="${m.l}" y1="${m.t}" x2="${m.l}" y2="${H - m.b}" stroke="#111827"/><line x1="${m.l}" y1="${H - m.b}" x2="${W - m.r}" y2="${H - m.b}" stroke="#111827"/>`;
  svg += `<text x="${m.l + pw / 2}" y="${H - 6}" text-anchor="middle" font-size="11" fill="#1f2937">年内交易日位置</text><text transform="translate(13 ${m.t + ph / 2}) rotate(-90)" text-anchor="middle" font-size="11" fill="#1f2937">每段累计涨跌幅</text></svg>`;
  details.innerHTML = `<h4>${title}</h4><div class="ret-dist-cap">红色为连涨，蓝色为连跌；横线表示每段覆盖的交易日，悬停查看天数和累计幅度。点击左侧分布柱筛选并高亮日历。</div>` +
    '<div><button type="button" id="streak-reset">显示全部连涨／连跌段</button></div>' +
    (chosen.length ? `<div class="streak-location-chart">${svg}</div>` : '<div class="rank-empty">暂无对应记录</div>');
  document.getElementById('streak-reset').onclick = () => renderStreakDetails(runs);
}

function renderStreakExtras(runs) {
  const box = document.getElementById('ret-dist');
  const average = items => items.length ? fmtPct(items.reduce((sum, r) => sum + r.cumulative, 0) / items.length) : '暂无样本';
  const lengths = [...new Set(runs.map(r => r.length))].sort((a, b) => a - b);
  box.insertAdjacentHTML('beforeend', '<h4 class="ret-dist-title">平均连涨／连跌幅度</h4>' +
    '<div class="ret-dist-cap">每段先复利累计，再按段等权平均；与分布图一致，包含单日段和年内首尾截断段。</div>' +
    '<table><thead><tr><th>连续天数</th><th>连涨段数</th><th>平均累计涨幅</th><th>连跌段数</th><th>平均累计跌幅</th></tr></thead><tbody>' +
    [null, ...lengths].map(n => {
      const up = runs.filter(r => r.direction > 0 && (n === null || r.length === n));
      const down = runs.filter(r => r.direction < 0 && (n === null || r.length === n));
      return `<tr><td>${n === null ? '全部段' : n + '天'}</td><td>${up.length}</td><td>${average(up)}</td><td>${down.length}</td><td>${average(down)}</td></tr>`;
    }).join('') + '</tbody></table>');
  box.querySelectorAll('[data-streak-days]').forEach(bar => {
    const select = () => renderStreakDetails(runs, Number(bar.dataset.streakDays));
    bar.addEventListener('click', select);
    bar.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(); } });
  });
  renderStreakDetails(runs);
}

function renderStreakDist(daily) {
  const box = document.getElementById('ret-dist');
  if (!box) return;
  window._lastStreakDaily = daily;
  const { counts, runs, upRuns, downRuns, maxUp, maxDown, sampleDays, flatDays } = buildStreakDistribution(daily);
  if (!sampleDays) { box.innerHTML = '<div class="rank-empty">暂无数据</div>'; renderStreakDetails([]); return; }
  const caption = `<div class="ret-dist-cap">样本 ${sampleDays} 个交易日｜连涨 ${upRuns} 段｜连跌 ${downRuns} 段｜最长连涨 ${maxUp} 天｜最长连跌 ${maxDown} 天｜平盘 ${flatDays} 天</div>` +
    '<div class="ret-dist-cap">每段计一次，含单日段和年内首尾段；仅统计本年交易日，平盘中断，休市不打断。</div>';
  if (!counts.size) { box.innerHTML = caption + '<div class="rank-empty">本年均为平盘，无连涨／连跌段</div>'; renderStreakExtras(runs); return; }

  // 一根柱对应一个整数天数，负数为连跌，正数为连涨，不含 0。
  const bins = [];
  for (let n = -maxDown; n < 0; n++) bins.push(n);
  for (let n = 1; n <= maxUp; n++) bins.push(n);
  const maxC = Math.max(...counts.values());
  const tickStep = maxC <= 5 ? 1 : maxC <= 10 ? 2 : maxC <= 25 ? 5 : maxC <= 50 ? 10 : Math.ceil(maxC / 100) * 20;
  const yMax = Math.ceil(maxC * 1.1 / tickStep) * tickStep;
  const W = Math.max(box.clientWidth || 560, 300), H = 280;
  const m = { l: 40, r: 12, t: 22, b: 44 };
  const pw = W - m.l - m.r, ph = H - m.t - m.b;
  const bw = pw / bins.length;
  const yOf = c => m.t + ph - c / yMax * ph;

  let svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" xmlns="http://www.w3.org/2000/svg" font-family="-apple-system,BlinkMacSystemFont,'Segoe UI','Microsoft YaHei',sans-serif">`;
  for (let t = 0; t <= yMax; t += tickStep) {
    const y = yOf(t);
    svg += `<line x1="${m.l}" y1="${y}" x2="${W - m.r}" y2="${y}" stroke="#e5e7eb" stroke-dasharray="3,3"/>`;
    svg += `<text x="${m.l - 6}" y="${y + 3}" font-size="10" fill="#4b5563" text-anchor="end">${t}</text>`;
  }
  const skip = bw < 22 ? Math.ceil(22 / bw) : 1;
  bins.forEach((days, k) => {
    const c = counts.get(days) || 0;
    const x = m.l + k * bw + bw * 0.1, w = bw * 0.8;
    const cx = x + w / 2;
    const label = `连${days > 0 ? '涨' : '跌'} ${Math.abs(days)} 天：${c} 次`;
    if (c > 0) {
      const y = yOf(c);
      svg += `<rect data-streak-days="${days}" tabindex="0" role="button" aria-label="${label}，查看出现日期" style="cursor:pointer" x="${x}" y="${y}" width="${w}" height="${m.t + ph - y}" fill="${days > 0 ? '#ff6b6b' : '#66b3ff'}"><title>${label}</title></rect>`;
      svg += `<text x="${cx}" y="${y - 4}" font-size="10" fill="#1f2937" text-anchor="middle">${c}</text>`;
    }
    svg += `<line x1="${cx}" y1="${m.t + ph}" x2="${cx}" y2="${m.t + ph + 4}" stroke="#6b7280"/>`;
    if (k % skip === 0 || Math.abs(days) === 1 || k === bins.length - 1) svg += `<text x="${cx}" y="${m.t + ph + 16}" font-size="10" fill="#4b5563" text-anchor="middle">${days}</text>`;
  });
  if (maxDown && maxUp) {
    const x0 = m.l + maxDown * bw;
    svg += `<line x1="${x0}" y1="${m.t}" x2="${x0}" y2="${m.t + ph}" stroke="#9ca3af" stroke-dasharray="4,3"/>`;
  }
  svg += `<line x1="${m.l}" y1="${m.t}" x2="${m.l}" y2="${m.t + ph}" stroke="#111827"/>`;
  svg += `<line x1="${m.l}" y1="${m.t + ph}" x2="${W - m.r}" y2="${m.t + ph}" stroke="#111827"/>`;
  svg += `<text x="${m.l + pw / 2}" y="${H - 6}" font-size="11" fill="#1f2937" text-anchor="middle">连续交易天数（负数为连跌，正数为连涨）</text>`;
  svg += `<text transform="translate(11 ${m.t + ph / 2}) rotate(-90)" font-size="11" fill="#1f2937" text-anchor="middle">出现次数</text>`;
  svg += '</svg>';
  box.innerHTML = caption + svg;
  renderStreakExtras(runs);
}

window.addEventListener('resize', () => { if (window._lastStreakDaily) renderStreakDist(window._lastStreakDaily); });

function getPoolYears(category) {
  const pool = DATA.entities.filter(e => category === '__ALL__' || e.category === category);
  return Array.from(new Set(pool.flatMap(e => Object.keys(e.years)))).sort().reverse();
}

function renderYearControls(years) {
  const yearGroup = document.getElementById('year-group');
  if (!years.length) { yearGroup.innerHTML = ''; return; }
  if (!currentYear || !years.includes(currentYear)) currentYear = years[0];
  const btnYears = years.length <= 8 ? years : years.slice(0, 5);
  const btnsHtml = btnYears.map(y => `<button class="year-btn ${y === currentYear ? 'active' : ''}" data-year="${y}">${y}</button>`).join('');
  const selectHtml = `<select id="year-select" class="year-select" aria-label="选择年份">` +
    years.map(y => `<option value="${y}" ${y === currentYear ? 'selected' : ''}>${y}年</option>`).join('') +
    `</select>`;
  yearGroup.innerHTML = btnsHtml + selectHtml;
  const onYearChange = y => {
    currentYear = y;
    if (currentView === 'calendar') renderAll();
    else if (currentView === 'ranking') renderRanking();
    else if (currentView === 'weekday') renderWeekdayView();
  };
  yearGroup.querySelectorAll('.year-btn').forEach(btn => {
    btn.addEventListener('click', function () { onYearChange(this.dataset.year); });
  });
  const sel = document.getElementById('year-select');
  if (sel) sel.addEventListener('change', function () { onYearChange(this.value); });
}

function renderAll() {
  const entity = DATA.entities.find(e => e.id === currentEntity);
  if (!entity) return;
  const years = Object.keys(entity.years).sort().reverse();
  renderYearControls(years);

  document.getElementById('entity-title').textContent = `${entity.name}（${entity.category}） - ${currentYear}年 收益日历`;

  const daily = entity.years[currentYear];
  const streakByDate = new Map();
  buildStreakDistribution(daily).runs.filter(r => r.length >= 2).forEach(r => r.dates.forEach(d => streakByDate.set(d, r)));
  let calHtml = '';
  for (let m = 1; m <= 12; m++) calHtml += buildMonthCard(parseInt(currentYear, 10), m, daily, streakByDate);
  document.getElementById('calendar-grid').innerHTML = calHtml;

  const wdNames = { 1: '星期一', 2: '星期二', 3: '星期三', 4: '星期四', 5: '星期五' };
  const weekdayEntries = [];
  for (let wd = 1; wd <= 5; wd++) {
    const vals = Object.entries(daily).filter(([d]) => {
      const jsWd = new Date(d + 'T00:00:00').getDay();
      const iso = jsWd === 0 ? 7 : jsWd;
      return iso === wd;
    }).map(([, v]) => v);
    weekdayEntries.push({ label: wdNames[wd], vals });
  }
  document.getElementById('weekday-table').innerHTML =
    '<thead><tr><th>星期</th><th>交易天数</th><th>上涨天数</th><th>下跌天数</th><th>上涨概率</th><th>平均涨跌幅</th><th>累计涨幅</th></tr></thead><tbody>' +
    buildStatsRows(weekdayEntries, true) + '</tbody>';

  const monthEntries = [];
  for (let m = 1; m <= 12; m++) {
    const prefix = `${currentYear}-${String(m).padStart(2, '0')}-`;
    const vals = Object.entries(daily).filter(([d]) => d.startsWith(prefix)).map(([, v]) => v);
    monthEntries.push({ label: `${m}月`, vals });
  }
  document.getElementById('month-table').innerHTML =
    '<thead><tr><th>月份</th><th>交易天数</th><th>上涨天数</th><th>下跌天数</th><th>上涨概率</th><th>平均涨跌幅</th><th>累计涨幅</th></tr></thead><tbody>' +
    buildStatsRows(monthEntries, true) + '</tbody>';

  renderStreakDist(daily);
}

function setCategory(cat) {
  currentCategory = cat;
  document.querySelectorAll('.category-btn').forEach(b => b.classList.toggle('active', b.dataset.category === cat));
  document.querySelectorAll('.entity-btn').forEach(b => b.classList.toggle('hidden', !(cat === '__ALL__' || b.dataset.category === cat)));
  const visible = Array.from(document.querySelectorAll('.entity-btn:not(.hidden)'));
  if (visible.length && !visible.some(b => b.dataset.id === currentEntity)) {
    setEntity(visible[0].dataset.id);
    return;
  }
  if (currentView === 'ranking') renderRanking();
  else if (currentView === 'weekday') renderWeekdayView();
}

function monthColor(v) {
  if (v === null || v === undefined || isNaN(v)) return 'transparent';
  const strength = Math.min(Math.abs(v) / 8.0, 1.0); 
  const alpha = (0.15 + strength * 0.65).toFixed(2);
  if (v > 0) return `rgba(239, 68, 68, ${alpha})`;
  if (v < 0) return `rgba(34, 197, 94, ${alpha})`;
  return '#fafafa';
}

function buildRankingBoard(category, year) {
  const pool = DATA.entities.filter(e => (category === '__ALL__' || e.category === category) && e.years[year]);
  if (!pool.length) return '<div class="rank-empty">当前类型/年份下没有数据</div>';

  const monthsSet = new Set();
  pool.forEach(e => Object.keys(e.years[year]).forEach(d => monthsSet.add(parseInt(d.slice(5, 7), 10))));
  const months = Array.from(monthsSet).sort((a, b) => a - b);
  if (!months.length) return '<div class="rank-empty">当前类型/年份下没有数据</div>';
  const latestMonth = months[months.length - 1];
  const sortKey = (currentRankSortKey === 'cum' || (typeof currentRankSortKey === 'number' && months.includes(currentRankSortKey)))
    ? currentRankSortKey
    : latestMonth;
  const sortDir = currentRankSortDir === 'asc' ? 'asc' : 'desc';

  const rows = pool.map(e => {
    const daily = e.years[year];
    const perMonth = {};
    months.forEach(m => {
      const prefix = `${year}-${String(m).padStart(2, '0')}-`;
      const vals = Object.entries(daily).filter(([d]) => d.startsWith(prefix)).map(([, v]) => v);
      perMonth[m] = vals.length ? (vals.reduce((acc, r) => acc * (1 + r / 100), 1) - 1) * 100 : null;
    });
    const allVals = Object.values(daily).filter(v => Number.isFinite(v));
    const cum = allVals.length ? (allVals.reduce((acc, r) => acc * (1 + r / 100), 1) - 1) * 100 : null;
    return { id: e.id, name: e.name, category: e.category, perMonth, cum };
  });

  const getSortVal = r => sortKey === 'cum' ? r.cum : r.perMonth[sortKey];
  rows.sort((a, b) => {
    const av = getSortVal(a), bv = getSortVal(b);
    const aMiss = av === null || av === undefined || !Number.isFinite(av);
    const bMiss = bv === null || bv === undefined || !Number.isFinite(bv);
    if (aMiss && bMiss) return 0;
    if (aMiss) return 1;
    if (bMiss) return -1;
    return sortDir === 'desc' ? bv - av : av - bv;
  });

  const monthStats = {};
  months.forEach(m => {
    const vals = rows.map(r => r.perMonth[m]).filter(v => v !== null && v !== undefined);
    const up = vals.filter(v => v > 0).length;
    const down = vals.filter(v => v < 0).length;
    const avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : 0;
    const range = vals.length ? Math.max(...vals) - Math.min(...vals) : 0;
    monthStats[m] = { up, down, avg, range };
  });

  const cumVals = rows.map(r => r.cum).filter(v => v !== null && v !== undefined);
  const cumStats = {
    up: cumVals.filter(v => v > 0).length,
    down: cumVals.filter(v => v < 0).length,
    avg: cumVals.length ? cumVals.reduce((a, b) => a + b, 0) / cumVals.length : 0,
    range: cumVals.length ? Math.max(...cumVals) - Math.min(...cumVals) : 0,
  };

  const sortArrow = key => sortKey === key ? (sortDir === 'desc' ? '▼' : '▲') : '↕';
  const sortCls = key => `rank-sortable${sortKey === key ? ' rank-sort-active' : ''}`;
  const ariaSort = key => sortKey === key ? (sortDir === 'desc' ? 'descending' : 'ascending') : 'none';
  const sortLabel = sortKey === 'cum' ? '累计涨幅' : `${sortKey}月`;

  const thead = '<tr><th>排名</th><th>基金代码</th><th>基金名称</th><th>类型</th>' +
    months.map(m => {
      const st = monthStats[m];
      return `<th class="${sortCls(m)}" data-sort-key="${m}" aria-sort="${ariaSort(m)}" role="button" tabindex="0" title="点击按${m}月涨跌幅排序">${m}月<span class="rank-sort-ind">${sortArrow(m)}</span><div class="rank-month-sub">↑${st.up} ↓${st.down}<br>均${fmtPct(st.avg)}<br>差${st.range.toFixed(2)}%</div></th>`;
    }).join('') +
    `<th class="${sortCls('cum')}" data-sort-key="cum" aria-sort="${ariaSort('cum')}" role="button" tabindex="0" title="点击按累计涨幅排序">累计涨幅<span class="rank-sort-ind">${sortArrow('cum')}</span><div class="rank-month-sub">↑${cumStats.up} ↓${cumStats.down}<br>均${fmtPct(cumStats.avg)}<br>差${cumStats.range.toFixed(2)}%</div></th></tr>`;

  const tbody = rows.map((r, idx) => {
    const cells = months.map(m => {
      const v = r.perMonth[m];
      if (v === null || v === undefined) return '<td class="rank-na">-</td>';
      return `<td style="background:${monthColor(v)};">${fmtPct(v)}</td>`;
    }).join('');
    const cumCell = (r.cum === null || r.cum === undefined)
      ? '<td class="rank-na">-</td>'
      : `<td style="background:${monthColor(r.cum)};font-weight:bold;">${fmtPct(r.cum)}</td>`;
    return `<tr><td class="rank-rank ${idx < 3 ? 'rank-top' : ''}">${idx + 1}</td><td>${r.id}</td>` +
           `<td class="rank-name">${r.name}</td><td>${r.category}</td>${cells}${cumCell}</tr>`;
  }).join('');

  return `<div class="rank-hint">点击月份或「累计涨幅」表头可排序（再次点击切换降序/升序）｜当前：${sortLabel} ${sortDir === 'desc' ? '从高到低 ▼' : '从低到高 ▲'}</div>` +
         `<div class="rank-table-wrap"><table class="rank-table" data-active-sort="${sortKey}"><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
}

function renderRanking() {
  const years = getPoolYears(currentCategory);
  renderYearControls(years);
  const label = currentCategory === '__ALL__' ? '全部类型' : currentCategory;
  document.getElementById('ranking-title').textContent = `${label} - ${currentYear}年 月度收益排名看板`;
  const board = document.getElementById('ranking-board');
  board.innerHTML = buildRankingBoard(currentCategory, currentYear);
  const tbl = board.querySelector('.rank-table');
  const activeRaw = tbl ? tbl.dataset.activeSort : '';
  board.querySelectorAll('th.rank-sortable').forEach(th => {
    const onSort = () => {
      const raw = th.dataset.sortKey;
      const key = raw === 'cum' ? 'cum' : parseInt(raw, 10);
      const activeKey = activeRaw === 'cum' ? 'cum' : parseInt(activeRaw, 10);
      if (key === activeKey) {
        currentRankSortDir = currentRankSortDir === 'desc' ? 'asc' : 'desc';
      } else {
        currentRankSortKey = key;
        currentRankSortDir = 'desc';
      }
      renderRanking();
    };
    th.addEventListener('click', onSort);
    th.addEventListener('keydown', e => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        onSort();
      }
    });
  });
}

// ==================== 星期对比看板 ====================
const WD_ROWS = [
  { key: 1, label: '星期一' },
  { key: 2, label: '星期二' },
  { key: 3, label: '星期三' },
  { key: 4, label: '星期四' },
  { key: 5, label: '星期五' },
  { key: 'all', label: '全年汇总' },
];

function winRateColor(p) {
  if (p === null || p === undefined || isNaN(p)) return 'transparent';
  const strength = Math.min(Math.abs(p - 50) / 25.0, 1.0);
  const alpha = (0.12 + strength * 0.60).toFixed(2);
  if (p > 50) return `rgba(239, 68, 68, ${alpha})`;
  if (p < 50) return `rgba(34, 197, 94, ${alpha})`;
  return '#fafafa';
}

function calcWeekdayStats(daily) {
  const buckets = { 1: [], 2: [], 3: [], 4: [], 5: [], all: [] };
  const dates = [];
  Object.entries(daily || {}).forEach(([d, v]) => {
    if (!Number.isFinite(v)) return;
    dates.push(d);
    buckets.all.push(v);
    const jsWd = new Date(d + 'T00:00:00').getDay();
    const iso = jsWd === 0 ? 7 : jsWd;
    if (buckets[iso]) buckets[iso].push(v);
  });
  dates.sort();
  const summarize = vals => {
    const total = vals.length;
    if (!total) return { total: 0, up: 0, down: 0, winRate: null, avg: null, cum: null };
    const up = vals.filter(v => v > 0).length;
    const down = vals.filter(v => v < 0).length;
    const winRate = up / total * 100;
    const avg = vals.reduce((a, b) => a + b, 0) / total;
    const cum = (vals.reduce((acc, r) => acc * (1 + r / 100), 1) - 1) * 100;
    return { total, up, down, winRate, avg, cum };
  };
  const stats = {};
  Object.keys(buckets).forEach(k => { stats[k] = summarize(buckets[k]); });
  const span = dates.length ? `${dates[0].slice(5)}~${dates[dates.length - 1].slice(5)}` : '-';
  return { stats, span };
}

function formatWdCell(st, metric, tipPrefix) {
  if (!st || !st.total) return '<td class="rank-na">-</td>';
  const tip = `${tipPrefix}｜交易${st.total}天（涨${st.up} 跌${st.down}）｜胜率${st.winRate.toFixed(1)}%｜累计${fmtPct(st.cum)}｜平均${fmtPct(st.avg)}`;
  if (metric === 'winRate') {
    return `<td title="${tip}" style="background:${winRateColor(st.winRate)};font-weight:bold;">${st.winRate.toFixed(1)}%</td>`;
  }
  if (metric === 'cum') {
    return `<td title="${tip}" style="background:${monthColor(st.cum)};font-weight:bold;">${fmtPct(st.cum)}</td>`;
  }
  if (metric === 'avg') {
    return `<td title="${tip}" style="background:${pctColor(st.avg * 3)};font-weight:bold;">${fmtPct(st.avg)}</td>`;
  }
  return `<td title="${tip}" style="background:${monthColor(st.cum)};"><div class="wd-cell-main">胜率 ${st.winRate.toFixed(1)}%</div><div class="wd-cell-sub">累计 ${fmtPct(st.cum)}<br>均 ${fmtPct(st.avg)} (${st.up}/${st.total})</div></td>`;
}

function renderWeekdayCrossEntity(category, year) {
  const label = category === '__ALL__' ? '全部类型' : category;
  document.getElementById('wd-cross-entity-title').textContent = `一、同年份不同标的星期对比（${label} - ${year}年）`;
  document.getElementById('wd-cross-entity-sub').textContent =
    '第一列为星期（周一至周五及全年汇总），第二列起为同期有数据的标的；支持切换上涨概率 / 累计涨幅 / 平均涨跌幅，悬停查看样本日期与完整统计。';

  const pool = DATA.entities.filter(e => (category === '__ALL__' || e.category === category) && e.years[year]);
  const board = document.getElementById('wd-cross-entity-board');
  if (!pool.length) {
    board.innerHTML = '<div class="rank-empty">当前类型/年份下没有数据</div>';
    return;
  }

  const parsed = pool.map(e => ({ entity: e, ...calcWeekdayStats(e.years[year]) }));
  const thead = '<tr><th>星期</th>' + parsed.map(({ entity, stats, span }) =>
    `<th>${entity.name}<div class="rank-month-sub">${entity.id}<br>${span} (${stats.all.total}天)</div></th>`
  ).join('') + '</tr>';

  const tbody = WD_ROWS.map(r => {
    const cells = parsed.map(({ entity, stats }) =>
      formatWdCell(stats[r.key], currentWeekdayEntityMetric, `${entity.name}(${year}年 ${r.label})`)
    ).join('');
    return `<tr class="${r.key === 'all' ? 'wd-summary-row' : ''}"><td><strong>${r.label}</strong></td>${cells}</tr>`;
  }).join('');

  board.innerHTML = `<div class="rank-table-wrap"><table class="rank-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
}

function renderWeekdayCrossYear(entity) {
  const board = document.getElementById('wd-cross-year-board');
  if (!entity) {
    document.getElementById('wd-cross-year-title').textContent = '二、单标的历年星期对比';
    board.innerHTML = '<div class="rank-empty">暂无标的数据</div>';
    return;
  }
  const years = Object.keys(entity.years).sort().reverse();
  document.getElementById('wd-cross-year-title').textContent = `二、${entity.name}（${entity.id}）- 历年星期表现对比（共 ${years.length} 年）`;
  document.getElementById('wd-cross-year-sub').textContent =
    '对比该标的在不同年份下各星期的上涨概率、累计涨幅与平均涨跌幅；点击上方基金按钮可切换目标。';

  if (!years.length) {
    board.innerHTML = '<div class="rank-empty">该标的暂无年份数据</div>';
    return;
  }

  const parsed = years.map(y => ({ year: y, ...calcWeekdayStats(entity.years[y]) }));
  const thead = '<tr><th>星期</th>' + parsed.map(({ year, stats, span }) =>
    `<th>${year}年<div class="rank-month-sub">${span}<br>(${stats.all.total}天)</div></th>`
  ).join('') + '</tr>';

  const tbody = WD_ROWS.map(r => {
    const cells = parsed.map(({ year, stats }) =>
      formatWdCell(stats[r.key], currentWeekdayYearMetric, `${entity.name}(${year}年 ${r.label})`)
    ).join('');
    return `<tr class="${r.key === 'all' ? 'wd-summary-row' : ''}"><td><strong>${r.label}</strong></td>${cells}</tr>`;
  }).join('');

  board.innerHTML = `<div class="rank-table-wrap"><table class="rank-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table></div>`;
}

function renderWeekdayView() {
  const years = getPoolYears(currentCategory);
  renderYearControls(years);
  const label = currentCategory === '__ALL__' ? '全部类型' : currentCategory;
  document.getElementById('weekday-title').textContent = `${label} - 星期多维对比看板`;
  renderWeekdayCrossEntity(currentCategory, currentYear);
  const entity = DATA.entities.find(e => e.id === currentEntity);
  renderWeekdayCrossYear(entity);
}

function setView(view) {
  currentView = view;
  document.querySelectorAll('.view-btn').forEach(b => b.classList.toggle('active', b.dataset.view === view));
  document.getElementById('calendar-view').classList.toggle('hidden', view !== 'calendar');
  document.getElementById('ranking-view').classList.toggle('hidden', view !== 'ranking');
  document.getElementById('weekday-view').classList.toggle('hidden', view !== 'weekday');
  document.getElementById('entity-bar').classList.toggle('hidden', view === 'ranking');
  if (view === 'calendar') renderAll();
  else if (view === 'ranking') renderRanking();
  else if (view === 'weekday') renderWeekdayView();
}

function setEntity(id) {
  currentEntity = id;
  document.querySelectorAll('.entity-btn').forEach(b => b.classList.toggle('active', b.dataset.id === id));
  if (currentView === 'weekday') renderWeekdayView();
  else if (currentView === 'ranking') renderRanking();
  else renderAll();
}

document.addEventListener('DOMContentLoaded', function () {
  document.querySelectorAll('.category-btn').forEach(btn => btn.addEventListener('click', function () { setCategory(this.dataset.category); }));
  document.querySelectorAll('.entity-btn').forEach(btn => btn.addEventListener('click', function () { setEntity(this.dataset.id); }));
  document.querySelectorAll('.view-btn').forEach(btn => btn.addEventListener('click', function () { setView(this.dataset.view); }));
  document.querySelectorAll('.wd-metric-btn').forEach(btn => btn.addEventListener('click', function () {
    currentWeekdayEntityMetric = this.dataset.metric;
    document.querySelectorAll('.wd-metric-btn').forEach(b => b.classList.toggle('active', b.dataset.metric === currentWeekdayEntityMetric));
    renderWeekdayCrossEntity(currentCategory, currentYear);
  }));
  document.querySelectorAll('.wd-year-metric-btn').forEach(btn => btn.addEventListener('click', function () {
    currentWeekdayYearMetric = this.dataset.metric;
    document.querySelectorAll('.wd-year-metric-btn').forEach(b => b.classList.toggle('active', b.dataset.metric === currentWeekdayYearMetric));
    const entity = DATA.entities.find(e => e.id === currentEntity);
    renderWeekdayCrossYear(entity);
  }));
  if (DATA.entities.length) setEntity(DATA.entities[0].id);

  const btnScreenshot = document.getElementById('btn-screenshot');
  btnScreenshot.addEventListener('click', function () {
    const target = document.getElementById('capture-area');
    if (typeof html2canvas === 'undefined') { alert('截图组件加载失败，请检查网络连接后重试'); return; }
    btnScreenshot.disabled = true;
    btnScreenshot.textContent = '⏳ 正在生成截图...';
    html2canvas(target, { backgroundColor: '#f6f7f9', scale: window.devicePixelRatio > 1 ? 2 : 1, useCORS: true }).then(canvas => {
      const link = document.createElement('a');
      const ts = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-');
      link.download = 'return_calendar_' + ts + '.png';
      link.href = canvas.toDataURL('image/png');
      link.click();
      btnScreenshot.disabled = false;
      btnScreenshot.textContent = '📷 保存截图';
    }).catch(err => {
      console.error(err); alert('截图失败，请稍后重试');
      btnScreenshot.disabled = false; btnScreenshot.textContent = '📷 保存截图';
    });
  });
});
</script>
</body>
</html>
"""


def _esc_attr(s):
    return str(s).replace('"', '&quot;')


def render_calendar_dashboard(entities, page_title, header_title, subtitle, output_path):
    """把 entities（每个含 id/name/category/years）渲染成一个自带交互的单文件 HTML"""
    categories = []
    for e in entities:
        if e['category'] not in categories:
            categories.append(e['category'])

    category_buttons = '<button class="category-btn active" data-category="__ALL__">全部</button>'
    for c in categories:
        category_buttons += f'<button class="category-btn" data-category="{_esc_attr(c)}">{c}</button>'

    entity_buttons = ''
    for e in entities:
        label = f"{e['name']}({e['id']})"
        entity_buttons += (f'<button class="entity-btn" data-id="{_esc_attr(e["id"])}" '
                           f'data-category="{_esc_attr(e["category"])}">{label}</button>')

    html = HTML_TEMPLATE
    html = html.replace('__PAGE_TITLE__', page_title)
    html = html.replace('__HEADER_TITLE__', header_title)
    html = html.replace('__SUBTITLE__', subtitle)
    html = html.replace('__CATEGORY_BUTTONS__', category_buttons)
    html = html.replace('__ENTITY_BUTTONS__', entity_buttons)
    html = html.replace('__DATA_JSON__', json.dumps({'entities': entities}, ensure_ascii=False))

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f"✅ 已生成交互式收益日历: {os.path.abspath(output_path)}")


def main():
    if not os.path.exists(FUND_LIST_FILE) or not os.path.exists(NAV_FILE):
        print(f'错误：缺失 {FUND_LIST_FILE} 或 {NAV_FILE}，请先运行 fetch_fund_nav.py')
        return

    target_df = load_csv_smart(FUND_LIST_FILE)
    target_df.columns = target_df.columns.str.strip()
    target_df['基金代码'] = target_df['基金代码'].astype(str).str.split('.').str[0].str.strip().str.zfill(6)
    if '类型' not in target_df.columns:
        target_df['类型'] = '未分类'

    fund_dict = {}  # code -> (name, type)
    for _, row in target_df.iterrows():
        code = str(row['基金代码']).strip()
        name = str(row['基金名称']).strip() if '基金名称' in target_df.columns else code
        typ = str(row['类型']).strip() or '未分类'
        fund_dict[code] = (name, typ)

    nav_df = load_csv_smart(NAV_FILE)
    nav_df.columns = nav_df.columns.str.strip()
    nav_df['基金代码'] = nav_df['基金代码'].astype(str).str.split('.').str[0].str.strip().str.zfill(6)
    nav_df['单位净值'] = pd.to_numeric(nav_df['单位净值'].astype(str).str.replace(',', ''), errors='coerce')
    nav_df['日期'] = pd.to_datetime(nav_df['日期'], errors='coerce')
    nav_df = nav_df.dropna(subset=['单位净值', '日期']).sort_values(['基金代码', '日期'])

    print('>>> 正在计算各基金复权后日涨跌幅...')
    entities = []
    for code, (name, ftype) in fund_dict.items():
        fund_df = nav_df[nav_df['基金代码'] == code].copy()
        if fund_df.empty:
            print(f' ⚠️ 未找到基金 {code} - {name} 的历史净值，已跳过')
            continue
        fund_df = fund_df.drop_duplicates(subset=['日期'], keep='last').sort_values('日期')
        ent = build_entity(code, name, ftype, fund_df)
        if ent is None:
            print(f' ⚠️ 基金 {code} - {name} 有效数据不足，已跳过')
            continue
        entities.append(ent)

    if not entities:
        print('未生成任何基金日历数据，退出。')
        return

    all_dates = [d for e in entities for y in e['years'].values() for d in y.keys()]
    data_end_str = max(all_dates) if all_dates else '未知'

    subtitle = (f"数据截止：{data_end_str}    |    生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}")

    render_calendar_dashboard(
        entities,
        page_title='持仓基金收益日历',
        header_title='持仓/板块基金收益日历（红涨绿跌）',
        subtitle=subtitle,
        output_path=OUTPUT_FILE,
    )


if __name__ == '__main__':
    main()
