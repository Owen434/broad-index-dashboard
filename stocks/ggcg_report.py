# -*- coding: utf-8 -*-
"""
ggcg_report.py —— 股东/高管增减持统计 + 板块联动分析（静态交互看板生成器）

放置位置：stocks/ggcg_report.py
输出：docs/ggcg_dashboard.html（纯静态单文件交互看板，可直接部署于 GitHub Pages）
缓存：stocks/.cache/ggcg/ggcg_cache.parquet（zstd 压缩，由 GitHub Actions cache 托管）
板块：stocks/ztjj_board_stocks.csv（行业/概念板块与成分股关系）

特性：
  1. 全静态化：移除 Flask 服务端依赖，所有日期筛选、图表重算、板块聚合、排序、分页、
     CSV 导出均在浏览器端完成；全量历史明细采用「字典编码 + 列式数组 + gzip Base64」
     内嵌，压缩后体积仅数 MB，满足 GitHub 仓库与 Pages 容量要求。
  2. 条/页完整支持：支持 50/100/200/500/1000/全部；选择「全部」且记录较多时自动采用
     滚动增量加载，避免 DOM 卡顿，同时支持一键导出当前筛选全部记录 CSV。
  3. 板块深度结合：关联 ztjj_board_stocks.csv，提供行业/概念板块净增减持 Top15 图表、
     板块增减持汇总表（含成分股覆盖率、净增减家数、基金平均持股比例），并支持点击板块
     联动筛选个股明细与明细表板块标签跳转。

用法：
    python ggcg_report.py                 # 正常运行（优先更新，失败回退缓存）
    python ggcg_report.py --refresh       # 强制重新下载并更新缓存
    python ggcg_report.py --demo          # 使用合成数据离线验证页面生成
    python ggcg_report.py --out x.html    # 指定输出 HTML 路径
"""
import argparse
import base64
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

try:  # 如有本地代理补丁模块则自动加载
    import net_patch  # noqa: F401
except Exception:
    pass

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE_DIR = HERE / ".cache" / "ggcg"
DEFAULT_CACHE = CACHE_DIR / "ggcg_cache.parquet"
DEFAULT_HTML = (ROOT / "docs" if (ROOT / "docs").exists() else HERE) / "ggcg_dashboard.html"

BOARD_CSV_CANDIDATES = [
    HERE / "ztjj_board_stocks.csv",
    HERE / "1.ztjj_board_stocks.csv",
    ROOT / "stocks" / "ztjj_board_stocks.csv",
]

RENAME = {
    "代码": "code", "名称": "name", "最新价": "price", "涨跌幅": "chg",
    "股东名称": "holder", "持股变动信息-增减": "direction",
    "持股变动信息-变动数量": "qty", "持股变动信息-占总股本比例": "pct_total",
    "持股变动信息-占流通股比例": "pct_float",
    "变动后持股情况-持股总数": "after_qty",
    "变动后持股情况-占总股本比例": "after_pct_total",
    "变动后持股情况-持流通股数": "after_float_qty",
    "变动后持股情况-占流通股比例": "after_pct_float",
    "变动开始日": "start", "变动截止日": "end", "公告日": "ann",
}
TYPE_ORDER = ["自然人(含高管)", "投资机构", "其他企业/机构", "员工持股计划", "其他"]


# ============================================================ 数据层
def holder_type(name: str) -> str:
    n = str(name)
    if "持股计划" in n or "员工持股" in n:
        return "员工持股计划"
    if any(k in n for k in ["基金", "合伙", "资产管理", "投资", "资本", "证券", "信托", "保险", "创投"]):
        return "投资机构"
    if any(k in n for k in ["公司", "集团", "中心", "厂", "协会", "委员会"]):
        return "其他企业/机构"
    if len(n) <= 4:
        return "自然人(含高管)"
    return "其他"


def resolve_board_csv(explicit=None) -> Path | None:
    if explicit:
        p = Path(explicit)
        if p.exists():
            return p
        raise FileNotFoundError(f"指定的板块 CSV 不存在：{p}")
    for p in BOARD_CSV_CANDIDATES:
        if p.exists():
            return p
    return None


def load_board_members(csv_path: Path | None) -> pd.DataFrame | None:
    if csv_path is None or not csv_path.exists():
        return None
    df = pd.read_csv(csv_path, dtype={"板块代码": str, "股票代码": str}, encoding="utf-8-sig")
    df["板块代码"] = df["板块代码"].astype(str).str.strip()
    df["板块名称"] = df["板块名称"].astype(str).str.strip()
    df["板块类别"] = df["板块类别"].astype(str).str.strip()
    df["股票代码"] = df["股票代码"].astype(str).str.strip().str.zfill(6)
    df["股票名称"] = df["股票名称"].astype(str).str.strip()
    df["基金持股家数"] = pd.to_numeric(df.get("基金持股家数"), errors="coerce")
    df["基金持有比例(%)"] = pd.to_numeric(df.get("基金持有比例(%)"), errors="coerce")
    df = df.drop_duplicates(subset=["板块名称", "股票代码"]).reset_index(drop=True)
    return df


def read_cache_file(cache_path: Path) -> pd.DataFrame:
    if cache_path.suffix.lower() == ".pkl":
        return pd.read_pickle(cache_path)
    if cache_path.suffix.lower() == ".parquet":
        return pd.read_parquet(cache_path)
    return pd.read_csv(cache_path, dtype={"代码": str}, encoding="utf-8-sig")


def write_cache_file(raw: pd.DataFrame, cache_path: Path) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    if cache_path.suffix.lower() == ".pkl":
        raw.to_pickle(cache_path)
    elif cache_path.suffix.lower() == ".parquet":
        # 统一转为字符串或数值，避免混合对象列导致 parquet 写入失败
        out = raw.copy()
        for col in out.columns:
            if out[col].dtype == object:
                out[col] = out[col].astype(str)
        out.to_parquet(cache_path, index=False, compression="zstd")
    else:
        raw.to_csv(cache_path, index=False, encoding="utf-8-sig")


def load_raw_ggcg(cache_path: Path, force_refresh: bool = False, demo: bool = False,
                  members: pd.DataFrame | None = None) -> tuple[pd.DataFrame, str]:
    if demo:
        return build_demo_raw(members), "演示合成数据 (offline demo)"

    if force_refresh or not cache_path.exists():
        try:
            import akshare as ak
            print("[数据] 下载 ak.stock_ggcg_em(symbol='全部') ...")
            raw = ak.stock_ggcg_em(symbol="全部")
            if raw is None or len(raw) == 0:
                raise ValueError("stock_ggcg_em 返回为空")
            write_cache_file(raw, cache_path)
            size_mb = cache_path.stat().st_size / (1024 * 1024)
            print(f"[缓存] 已写入 {cache_path} ({len(raw):,} 行, {size_mb:.2f} MB)")
            return raw, pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")
        except Exception as e:
            print(f"[警告] 在线下载失败：{e}")
            if cache_path.exists():
                print(f"[缓存] 回退读取本地缓存 {cache_path}")
                raw = read_cache_file(cache_path)
                mt = pd.Timestamp(cache_path.stat().st_mtime, unit="s").strftime("%Y-%m-%d %H:%M")
                return raw, f"{mt} (缓存回退)"
            raise

    # 默认优先尝试在线更新，失败时静默回退缓存（适配 GitHub Actions 与本地离线）
    try:
        import akshare as ak
        print("[数据] 尝试增量/全量更新 ak.stock_ggcg_em(symbol='全部') ...")
        raw = ak.stock_ggcg_em(symbol="全部")
        if raw is None or len(raw) == 0:
            raise ValueError("stock_ggcg_em 返回为空")
        write_cache_file(raw, cache_path)
        size_mb = cache_path.stat().st_size / (1024 * 1024)
        print(f"[缓存] 已更新 {cache_path} ({len(raw):,} 行, {size_mb:.2f} MB)")
        return raw, pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")
    except Exception as e:
        print(f"[警告] 在线更新失败（{e}），改用本地缓存 {cache_path}")
        raw = read_cache_file(cache_path)
        mt = pd.Timestamp(cache_path.stat().st_mtime, unit="s").strftime("%Y-%m-%d %H:%M")
        return raw, f"{mt} (缓存回退)"


def build_demo_raw(members: pd.DataFrame | None = None) -> pd.DataFrame:
    """生成合成演示数据，便于无网络环境验证脚本与页面交互。"""
    rng = np.random.default_rng(2026)
    if members is not None and len(members) > 0:
        sample = members[["股票代码", "股票名称"]].drop_duplicates().head(180)
        codes = sample["股票代码"].tolist()
        names = sample["股票名称"].tolist()
    else:
        codes = [f"{i:06d}" for i in range(600000, 600120)]
        names = [f"示例股{i}" for i in range(120)]

    n = 1600
    idx = rng.integers(0, len(codes), size=n)
    end_dt = pd.Timestamp.today().normalize()
    days_back = rng.integers(0, 420, size=n)
    ann_dates = [(end_dt - pd.Timedelta(days=int(d))).strftime("%Y-%m-%d") for d in days_back]
    holders_pool = [
        "张伟", "王芳", "李强", "刘敏", "陈杰",
        "某某创业投资合伙企业(有限合伙)", "华泰证券资管计划", "中金基金管理有限公司",
        "XX控股集团有限公司", "第一期员工持股计划",
    ]
    dirs = rng.choice(["增持", "减持"], size=n, p=[0.42, 0.58])
    prices = np.round(rng.uniform(6.0, 95.0, size=n), 2)
    qtys = np.round(rng.uniform(5000, 1200000, size=n), 0)
    pct_tot = np.round(rng.uniform(0.01, 4.5, size=n), 3)
    after_pct = np.round(rng.uniform(0.5, 28.0, size=n), 2)
    after_qty = np.round(after_pct * 1e6, 0)

    return pd.DataFrame({
        "代码": [codes[i] for i in idx],
        "名称": [names[i] for i in idx],
        "最新价": prices,
        "涨跌幅": np.round(rng.normal(0, 2.5, size=n), 2),
        "股东名称": rng.choice(holders_pool, size=n),
        "持股变动信息-增减": dirs,
        "持股变动信息-变动数量": qtys,
        "持股变动信息-占总股本比例": pct_tot,
        "持股变动信息-占流通股比例": np.round(pct_tot * 1.15, 3),
        "变动后持股情况-持股总数": after_qty,
        "变动后持股情况-占总股本比例": after_pct,
        "变动后持股情况-持流通股数": after_qty * 0.85,
        "变动后持股情况-占流通股比例": after_pct * 0.9,
        "变动开始日": ann_dates,
        "变动截止日": ann_dates,
        "公告日": ann_dates,
    })


def prepare_data(raw: pd.DataFrame, unit_override: int | None = None) -> tuple[pd.DataFrame, int]:
    df = raw.rename(columns=RENAME).copy()
    for c in ["start", "end", "ann"]:
        df[c] = pd.to_datetime(df[c], errors="coerce")
    for c in ["price", "chg", "qty", "pct_total", "pct_float", "after_qty",
              "after_pct_total", "after_float_qty", "after_pct_float"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    df["code"] = df["code"].astype(str).str.strip().str.zfill(6)
    df = df[df["direction"].isin(["增持", "减持"])].copy()
    df["date"] = df["ann"].fillna(df["end"]).dt.normalize()
    df = df.dropna(subset=["date"])
    df = df.drop_duplicates(subset=["code", "holder", "direction", "qty", "end", "ann"])

    # 自动判断"变动数量"单位: 用 持股总数/占总股本比例 反推总股本
    ok = df["after_pct_total"] > 0
    tot = (df.loc[ok, "after_qty"] / (df.loc[ok, "after_pct_total"] / 100)).replace([np.inf, -np.inf], np.nan)
    med = float(tot.median()) if len(tot) else float("nan")
    auto = 1 if (np.isnan(med) or med > 1e7) else 10000
    unit = unit_override or auto
    print(f"[单位] 反推总股本中位数 ≈ {med:,.0f} -> 变动数量单位: {'股' if unit == 1 else '万股'} (乘数 {unit})")

    df["qty_shares"] = df["qty"].abs() * unit
    df["is_inc"] = (df["direction"] == "增持").astype(int)
    df["amt"] = (df["qty_shares"] * df["price"] / 1e4).fillna(0.0)  # 万元(估算)
    df["signed_amt"] = np.where(df["is_inc"] == 1, df["amt"], -df["amt"])
    df["type"] = df["holder"].map(holder_type)
    df = df.sort_values("date", ascending=False).reset_index(drop=True)
    return df, unit


def _round_or_none(val, ndigits=2):
    if val is None or pd.isna(val) or not np.isfinite(val):
        return None
    return round(float(val), ndigits)


def build_compact_payload(df: pd.DataFrame, members: pd.DataFrame | None,
                          unit: int, cache_time: str) -> dict:
    """
    构建高度紧凑的字典编码载荷：
      - dates: 去重日期列表 ["YYYY-MM-DD", ...]
      - stocks: [[code, name, [board_idx, ...]], ...]
      - holders: [holder_name, ...]
      - types: [type_name, ...]
      - boards: [[code, name, cat_idx, total_cnt, avg_fund_pct, [stock_idx, ...]], ...]
      - cats: ["行业", "概念", ...]
      - rows: [[date_idx, stock_idx, holder_idx, type_idx, is_inc, qty_shares, pct_total, amt, after_pct_total], ...]
    """
    dates_arr = sorted(df["date"].dt.strftime("%Y-%m-%d").unique().tolist())
    date_map = {d: i for i, d in enumerate(dates_arr)}

    types_arr = [t for t in TYPE_ORDER if t in set(df["type"])]
    type_map = {t: i for i, t in enumerate(types_arr)}

    holders_arr = df["holder"].astype(str).unique().tolist()
    holder_map = {h: i for i, h in enumerate(holders_arr)}

    # 个股字典（包含增减持中出现的所有股票）
    stock_names = df.groupby("code")["name"].first().to_dict()
    codes_arr = sorted(stock_names.keys())
    code_to_sidx = {c: i for i, c in enumerate(codes_arr)}

    # 板块映射
    cats_arr = []
    boards_payload = []
    stock_boards = [[] for _ in codes_arr]

    if members is not None and len(members) > 0:
        cats_arr = sorted(members["板块类别"].dropna().unique().tolist())
        cat_map = {c: i for i, c in enumerate(cats_arr)}
        for (bcode, bname, bcat), grp in members.groupby(["板块代码", "板块名称", "板块类别"], sort=False):
            bidx = len(boards_payload)
            b_codes = grp["股票代码"].tolist()
            matched_sidx = []
            for sc in b_codes:
                si = code_to_sidx.get(sc)
                if si is not None:
                    matched_sidx.append(si)
                    stock_boards[si].append(bidx)
            fp = pd.to_numeric(grp["基金持有比例(%)"], errors="coerce").dropna()
            avg_fp = round(float(fp.mean()), 2) if len(fp) else None
            boards_payload.append([
                str(bcode),
                str(bname),
                cat_map.get(str(bcat), 0),
                int(len(b_codes)),
                avg_fp,
                matched_sidx,
            ])

    stocks_payload = [
        [c, str(stock_names[c]), stock_boards[i]]
        for i, c in enumerate(codes_arr)
    ]

    date_strs = df["date"].dt.strftime("%Y-%m-%d").tolist()
    code_strs = df["code"].tolist()
    holder_strs = df["holder"].astype(str).tolist()
    type_strs = df["type"].tolist()
    is_inc_list = df["is_inc"].tolist()
    qty_list = df["qty_shares"].tolist()
    pct_list = df["pct_total"].tolist()
    amt_list = df["amt"].tolist()
    after_list = df["after_pct_total"].tolist()

    rows = []
    for i in range(len(df)):
        rows.append([
            date_map[date_strs[i]],
            code_to_sidx[code_strs[i]],
            holder_map[holder_strs[i]],
            type_map[type_strs[i]],
            int(is_inc_list[i]),
            _round_or_none(qty_list[i], 0),
            _round_or_none(pct_list[i], 3),
            _round_or_none(amt_list[i], 2),
            _round_or_none(after_list[i], 2),
        ])

    return {
        "meta": {
            "min": dates_arr[0] if dates_arr else "",
            "max": dates_arr[-1] if dates_arr else "",
            "rows": int(len(df)),
            "cache_time": cache_time,
            "unit": "股" if unit == 1 else "万股",
            "boards_count": len(boards_payload),
        },
        "dates": dates_arr,
        "types": types_arr,
        "holders": holders_arr,
        "stocks": stocks_payload,
        "cats": cats_arr,
        "boards": boards_payload,
        "rows": rows,
    }


def render_html(payload: dict, plotly_src: str) -> str:
    raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz_bytes = gzip.compress(raw_json, compresslevel=9)
    b64_gz = base64.b64encode(gz_bytes).decode("ascii")
    print(
        f"[压缩] 原始 JSON: {len(raw_json)/(1024*1024):.2f} MB -> "
        f"gzip Base64: {len(b64_gz)/(1024*1024):.2f} MB"
    )
    html = HTML_TEMPLATE.replace("__PLOTLY_SRC__", plotly_src).replace("__PAYLOAD_GZ_B64__", b64_gz)
    return html


# ============================================================ HTML 模板
HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>股东/高管增减持与板块联动统计</title>
<script src="__PLOTLY_SRC__" onerror="this.onerror=null;this.src='https://cdn.plot.ly/plotly-2.35.2.min.js'"></script>
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#1f2937;--mut:#6b7280;--bd:#e5e7eb;--pri:#2563eb;--red:#d93a3a;--green:#1f9d55;--tag:#eef2ff;--tagfg:#3730a3}
@media(prefers-color-scheme:dark){:root{--bg:#0b1120;--card:#111827;--fg:#e5e7eb;--mut:#9ca3af;--bd:#1f2937;--tag:#1e293b;--tagfg:#93c5fd}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif}
.wrap{max-width:1380px;margin:0 auto;padding:16px 20px 48px}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:8px}
h1{font-size:22px;margin:0 0 4px}
.sub{color:var(--mut);font-size:12.5px;line-height:1.6}
.bar{position:sticky;top:0;z-index:20;background:var(--bg);padding:10px 0;margin-bottom:8px;border-bottom:1px solid var(--bd)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.row label{font-size:13px;color:var(--mut)}
input,select,button{font:inherit;font-size:13px;padding:6px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--card);color:var(--fg)}
button{cursor:pointer}
button:hover{border-color:var(--pri)}
button.on{background:var(--pri);color:#fff;border-color:var(--pri)}
button:disabled{opacity:.45;cursor:not-allowed}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:12px 0}
.kpi,.card{background:var(--card);border:1px solid var(--bd);border-radius:10px}
.kpi{padding:10px 14px}
.kl{color:var(--mut);font-size:12px}
.kv{font-size:20px;font-weight:600;margin-top:4px}
.card{padding:14px 16px 12px;margin-bottom:14px}
.card h2{font-size:15px;margin:0 0 8px;line-height:1.5;display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:900px){.grid2{grid-template-columns:1fr}}
.grid2 .card{margin-bottom:0}
.grid2>*{min-width:0}
.tw{overflow:auto;max-height:600px;border:1px solid var(--bd);border-radius:6px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 8px;border-bottom:1px solid var(--bd);text-align:left;white-space:nowrap}
th{position:sticky;top:0;background:var(--card);cursor:pointer;user-select:none;z-index:2}
tr.sel{background:rgba(37,99,235,.12)}
tbody tr.clickable:hover{background:rgba(37,99,235,.06);cursor:pointer}
td.n{text-align:right}
.inc{color:var(--red)}
.dec{color:var(--green)}
.tag{display:inline-block;padding:1px 6px;margin:1px 3px 1px 0;border-radius:4px;font-size:11.5px;background:var(--tag);color:var(--tagfg);cursor:pointer}
.tag:hover{outline:1px solid var(--pri)}
.pill{display:inline-flex;align-items:center;gap:6px;padding:3px 9px;border-radius:999px;background:rgba(37,99,235,.12);color:var(--pri);font-size:12px;font-weight:500}
.pill b{cursor:pointer;font-size:14px}
.note{color:var(--mut);font-size:12px;line-height:1.7;margin-top:10px}
#status{color:var(--pri);font-size:12.5px}
.load-bar{text-align:center;padding:8px;font-size:12.5px;color:var(--mut);background:var(--bg);border-top:1px solid var(--bd)}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <h1>股东/高管增减持与板块联动统计</h1>
      <div class="sub" id="metaLine">正在解压全量数据…</div>
    </div>
    <div class="row">
      <a class="sub" href="./index.html" style="text-decoration:none;color:var(--pri)">← 返回看板导航</a>
    </div>
  </div>

  <div class="bar">
    <div class="row">
      <label>开始</label><input type="date" id="s">
      <label>结束</label><input type="date" id="e">
      <span style="width:6px"></span>
      <button data-p="1w">近1周</button>
      <button data-p="1m">近1月</button>
      <button data-p="3m">近3月</button>
      <button data-p="6m">近6月</button>
      <button data-p="1y">近1年</button>
      <button data-p="3y">近3年</button>
      <button data-p="all">全部</button>
      <span id="status"></span>
    </div>
    <div class="sub" id="winLine" style="margin-top:4px"></div>
  </div>

  <div class="kpis" id="kpis"></div>

  <div class="card">
    <h2 id="trendTitle">增减持趋势</h2>
    <div id="trend"></div>
  </div>

  <!-- 板块分析区 -->
  <div class="card" id="boardSection">
    <h2>
      <span>板块增减持分析（关联 ztjj_board_stocks.csv）</span>
      <span class="row" id="bCatBtns">
        <button class="on" data-cat="">全部板块</button>
        <button data-cat="行业">行业</button>
        <button data-cat="概念">概念</button>
      </span>
    </h2>
    <div class="grid2" style="margin-bottom:14px">
      <div><div class="sub" style="margin-bottom:4px;font-weight:600">板块净增持 Top15 (估算, 万元)</div><div id="bInc"></div></div>
      <div><div class="sub" style="margin-bottom:4px;font-weight:600">板块净减持 Top15 (估算, 万元)</div><div id="bDec"></div></div>
    </div>
    <div class="row" style="margin-bottom:8px">
      <input id="bq" placeholder="搜索 板块名称 / 代码" style="width:210px">
      <select id="bsz">
        <option value="20" selected>20</option>
        <option value="50">50</option>
        <option value="100">100</option>
        <option value="all">全部</option>
      </select><span class="sub">条/页</span>
      <button id="bExp">导出板块汇总CSV</button>
      <span class="sub">提示：点击任意板块行，可联动筛选下方个股明细</span>
    </div>
    <div class="tw" style="max-height:420px">
      <table><thead><tr id="bthead"></tr></thead><tbody id="btbody"></tbody></table>
    </div>
    <div class="row" style="margin:8px 0 0">
      <button id="bp0">首页</button><button id="bp1">上一页</button><button id="bp2">下一页</button><button id="bp3">末页</button>
      <span class="sub" id="bpinfo"></span>
    </div>
  </div>

  <div class="grid2" style="margin-bottom:14px">
    <div class="card"><h2>个股净增持 Top15 (估算, 万元)</h2><div id="sInc"></div></div>
    <div class="card"><h2>个股净减持 Top15 (估算, 万元)</h2><div id="sDec"></div></div>
  </div>
  <div class="grid2" style="margin-bottom:14px">
    <div class="card"><h2>增持金额最高的股东 Top15 (万元)</h2><div id="hInc"></div></div>
    <div class="card"><h2>减持金额最高的股东 Top15 (万元)</h2><div id="hDec"></div></div>
  </div>
  <div class="grid2" style="margin-bottom:14px">
    <div class="card"><h2>按股东类型: 估算金额 (万元)</h2><div id="tAmt"></div></div>
    <div class="card"><h2>按股东类型: 记录数</h2><div id="tCnt"></div></div>
  </div>
  <div class="card"><h2>变动占总股本比例分布 (0~10%)</h2><div id="ratio"></div></div>

  <div class="card" id="detailCard">
    <h2>
      <span>明细（区间内全部记录，支持板块联动与全量查询）</span>
      <span id="boardLockBadge"></span>
    </h2>
    <div class="row" style="margin-bottom:8px">
      <input id="q" placeholder="搜索 代码 / 名称 / 股东 / 板块" style="width:240px">
      <select id="d"><option value="">全部方向</option><option value="1">增持</option><option value="0">减持</option></select>
      <select id="t"><option value="">全部类型</option></select>
      <select id="bf"><option value="">全部板块</option></select>
      <select id="sz">
        <option value="50">50</option>
        <option value="100" selected>100</option>
        <option value="200">200</option>
        <option value="500">500</option>
        <option value="1000">1000</option>
        <option value="all">全部</option>
      </select><span class="sub">条/页</span>
      <button id="exp">导出CSV(当前筛选全部记录)</button>
    </div>
    <div class="tw" id="dtw">
      <table><thead><tr id="thead"></tr></thead><tbody id="tbody"></tbody></table>
      <div id="dLoadBar" class="load-bar" style="display:none"></div>
    </div>
    <div class="row" style="margin:8px 0 0">
      <button id="p0">首页</button><button id="p1">上一页</button><button id="p2">下一页</button><button id="p3">末页</button>
      <span class="sub" id="pinfo"></span>
      <span id="jumpBox" class="row" style="gap:4px">
        <span class="sub">跳转</span>
        <input id="pjump" type="number" min="1" style="width:72px;padding:4px 6px">
        <button id="pgo">Go</button>
      </span>
    </div>
  </div>

  <div class="note">
    说明: 区间按「公告日」筛选。估算金额 = 变动数量 × 最新价（非实际成交额）；股东类型按名称关键词粗略划分；
    板块统计基于 <code>ztjj_board_stocks.csv</code>（同一只股票可能同时归属多个行业与概念板块，故各板块汇总金额之间存在跨板块重叠）。
    仅作数据统计，不构成投资建议。
  </div>
</div>

<script>
const RED='#d93a3a',GREEN='#1f9d55',BLUE='#2563eb',GRID='rgba(128,128,128,.2)';
const CFG={responsive:true,displaylogo:false};
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const fmt=(v,d=0)=>v==null||!Number.isFinite(v)?'':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:d});
const ymd=d=>d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
const parseD=s=>{const [y,m,d]=s.split('-').map(Number);return new Date(y,m-1,d);};

let D=null, start='', end='', active='3m';
let winIdx=[];          // 当前时间窗口内的行索引
let bCat='', bSortKey='net', bSortAsc=false, bPage=1, bPages=1, bRowsAll=[];
let sortKey='date', sortOrder='desc', page=1, pages=1, dRowsAll=[], dRendered=0;
const ALL_CHUNK=500;

function lay(x){
  return Object.assign({
    font:{family:'Microsoft YaHei,PingFang SC,sans-serif',size:12,color:getComputedStyle(document.body).color},
    paper_bgcolor:'rgba(0,0,0,0)',plot_bgcolor:'rgba(0,0,0,0)',height:380,margin:{l:60,r:30,t:10,b:50},
    legend:{orientation:'h',x:0,y:-0.2,yanchor:'top'}
  },x||{});
}

async function decodePayload(){
  const b64="__PAYLOAD_GZ_B64__";
  const bin=atob(b64);
  const bytes=new Uint8Array(bin.length);
  for(let i=0;i<bin.length;i++) bytes[i]=bin.charCodeAt(i);
  const ds=new DecompressionStream('gzip');
  const stream=new Blob([bytes]).stream().pipeThrough(ds);
  const text=await new Response(stream).text();
  return JSON.parse(text);
}

/* ---------- 日期范围 ---------- */
function sync(){
  $('s').value=start; $('e').value=end;
  document.querySelectorAll('[data-p]').forEach(b=>b.classList.toggle('on',b.dataset.p===active));
}
function preset(k){
  const e=parseD(D.meta.max), s=new Date(e);
  if(k==='all'){ start=D.meta.min; end=D.meta.max; }
  else{
    if(k==='1w') s.setDate(s.getDate()-7);
    if(k==='1m') s.setMonth(s.getMonth()-1);
    if(k==='3m') s.setMonth(s.getMonth()-3);
    if(k==='6m') s.setMonth(s.getMonth()-6);
    if(k==='1y') s.setFullYear(s.getFullYear()-1);
    if(k==='3y') s.setFullYear(s.getFullYear()-3);
    start=ymd(s); end=D.meta.max;
    if(start<D.meta.min) start=D.meta.min;
  }
  active=k; sync(); recomputeAll();
}
document.querySelectorAll('[data-p]').forEach(b=>b.onclick=()=>preset(b.dataset.p));
function manual(){
  start=$('s').value||start; end=$('e').value||end;
  if(start>end){const t=start;start=end;end=t;}
  active=''; sync(); recomputeAll();
}
$('s').onchange=manual; $('e').onchange=manual;

/* ---------- 窗口聚合 ---------- */
function hbar(div,items,color){
  const it=items.slice().reverse();
  if(!it.length){ Plotly.react(div,[],lay({height:300,annotations:[{text:'当前区间无数据',showarrow:false}]}),CFG); return; }
  Plotly.react(div,[{type:'bar',orientation:'h',x:it.map(i=>i.v),y:it.map(i=>i.label),marker:{color},
    customdata:it.map(i=>i.tip),hovertemplate:'%{customdata}<extra></extra>'}],
    lay({showlegend:false,height:460,margin:{l:10,r:20,t:10,b:40},
      xaxis:{gridcolor:GRID,zeroline:true,zerolinecolor:'rgba(128,128,128,.6)'},yaxis:{automargin:true}}),CFG);
}

function getBucketKey(dateStr, gran){
  if(gran==='日') return dateStr;
  if(gran==='月') return dateStr.slice(0,7)+'-01';
  const dt=parseD(dateStr);
  const day=dt.getDay();
  const diff=(day===0?-6:1-day);
  dt.setDate(dt.getDate()+diff);
  return ymd(dt);
}

function recomputeAll(){
  $('status').textContent='计算中…';
  const sIdx=D.dates.findIndex(d=>d>=start);
  let eIdx=-1;
  for(let i=D.dates.length-1;i>=0;i--){ if(D.dates[i]<=end){eIdx=i;break;} }

  winIdx=[];
  if(sIdx!==-1 && eIdx!==-1 && sIdx<=eIdx){
    for(let i=0;i<D.rows.length;i++){
      const di=D.rows[i][0];
      if(di>=sIdx && di<=eIdx) winIdx.push(i);
    }
  }

  // KPI & 聚合
  let incN=0, decN=0, incAmt=0, decAmt=0;
  const stockSet=new Set();
  const stockAgg=new Map();   // sIdx -> {net, n, inc}
  const hIncAgg=new Map(), hDecAgg=new Map();
  const typeAgg=D.types.map(()=>({ia:0,da:0,in:0,dn:0}));
  const span=Math.max(0, Math.round((parseD(end)-parseD(start))/86400000));
  const gran=span<=62?'日':(span<=400?'周':'月');
  const trendMap=new Map();

  // 板块聚合 (stockIdx -> {net, incAmt, decAmt, incN, decN})
  const bBins=new Array(40).fill(0), bDecBins=new Array(40).fill(0);

  for(const idx of winIdx){
    const r=D.rows[idx];
    const dStr=D.dates[r[0]], si=r[1], hi=r[2], ti=r[3], isInc=r[4], pct=r[6], amt=r[7]||0;
    stockSet.add(si);
    const sgn=isInc?amt:-amt;
    if(isInc){ incN++; incAmt+=amt; } else { decN++; decAmt+=amt; }

    // 趋势
    const bk=getBucketKey(dStr, gran);
    let tb=trendMap.get(bk);
    if(!tb){ tb={inc:0,dec:0,net:0}; trendMap.set(bk,tb); }
    if(isInc) tb.inc++; else tb.dec++;
    tb.net+=sgn;

    // 个股
    let sa=stockAgg.get(si);
    if(!sa){ sa={net:0,incAmt:0,decAmt:0,n:0,inc:0}; stockAgg.set(si,sa); }
    sa.net+=sgn; sa.n++; if(isInc){ sa.inc++; sa.incAmt+=amt; } else { sa.decAmt+=amt; }

    // 股东
    const hm=isInc?hIncAgg:hDecAgg;
    let ha=hm.get(hi);
    if(!ha){ ha={amt:0,n:0}; hm.set(hi,ha); }
    ha.amt+=amt; ha.n++;

    // 类型
    const ta=typeAgg[ti];
    if(isInc){ ta.ia+=amt; ta.in++; } else { ta.da+=amt; ta.dn++; }

    // 比例分布 0~10% (40 bins, step 0.25)
    if(pct!=null && pct>=0 && pct<=10){
      const bi=Math.min(39, Math.floor(pct/0.25));
      if(isInc) bBins[bi]++; else bDecBins[bi]++;
    }
  }

  const netAmt=incAmt-decAmt;
  $('winLine').textContent=`统计窗口(公告日): ${start} ~ ${end}  ·  共 ${fmt(winIdx.length)} 条记录`;
  const kpi=(l,v,c)=>`<div class="kpi"><div class="kl">${l}</div><div class="kv" ${c?`style="color:${c}"`:''}>${v}</div></div>`;
  $('kpis').innerHTML=
    kpi('增持记录',fmt(incN),RED)+kpi('减持记录',fmt(decN),GREEN)+kpi('涉及股票数',fmt(stockSet.size))+
    kpi('估算增持(亿元)',fmt(incAmt/1e4,2),RED)+kpi('估算减持(亿元)',fmt(decAmt/1e4,2),GREEN)+
    kpi('估算净额(亿元)',(netAmt>=0?'+':'')+fmt(netAmt/1e4,2),netAmt>=0?RED:GREEN);

  // 趋势图
  const tKeys=Array.from(trendMap.keys()).sort();
  $('trendTitle').textContent=`增减持趋势 (按${gran}汇总)`;
  Plotly.react('trend',[
    {type:'bar',x:tKeys,y:tKeys.map(k=>trendMap.get(k).inc),name:'增持记录数',marker:{color:RED},opacity:.85},
    {type:'bar',x:tKeys,y:tKeys.map(k=>trendMap.get(k).dec),name:'减持记录数',marker:{color:GREEN},opacity:.85},
    {type:'scatter',mode:'lines',x:tKeys,y:tKeys.map(k=>+(trendMap.get(k).net/1e4).toFixed(4)),name:'估算净额(亿元,右轴)',yaxis:'y2',line:{color:BLUE,width:2}}
  ],lay({height:390,barmode:'group',
    xaxis:{type:'date',tickformat:'%Y-%m-%d',hoverformat:'%Y-%m-%d',gridcolor:GRID},
    yaxis:{title:'记录数',gridcolor:GRID},
    yaxis2:{title:'亿元',overlaying:'y',side:'right',showgrid:false,zeroline:false}}),CFG);

  // 个股 Top15
  const sArr=Array.from(stockAgg.entries()).map(([si,v])=>({si,label:`${D.stocks[si][1]}(${D.stocks[si][0]})`,...v}));
  const sInc=sArr.filter(x=>x.net>0).sort((a,b)=>b.net-a.net).slice(0,15).map(x=>({
    label:x.label,v:x.net,tip:`${x.label}<br>估算净额 ${fmt(x.net,0)} 万元<br>记录 ${x.n} 条 (增${x.inc}/减${x.n-x.inc})`
  }));
  const sDec=sArr.filter(x=>x.net<0).sort((a,b)=>a.net-b.net).slice(0,15).map(x=>({
    label:x.label,v:x.net,tip:`${x.label}<br>估算净额 ${fmt(x.net,0)} 万元<br>记录 ${x.n} 条 (增${x.inc}/减${x.n-x.inc})`
  }));
  hbar('sInc',sInc,RED); hbar('sDec',sDec,GREEN);

  // 股东 Top15
  const hFmt=hm=>Array.from(hm.entries()).sort((a,b)=>b[1].amt-a[1].amt).slice(0,15).map(([hi,v])=>{
    const nm=D.holders[hi];
    return {label:nm.length<=20?nm:nm.slice(0,19)+'…',v:v.amt,tip:`${esc(nm)}<br>估算金额 ${fmt(v.amt,0)} 万元<br>记录 ${v.n} 条`};
  });
  hbar('hInc',hFmt(hIncAgg),RED); hbar('hDec',hFmt(hDecAgg),GREEN);

  // 股东类型
  const gl=lay({barmode:'group',height:340,xaxis:{gridcolor:GRID},yaxis:{gridcolor:GRID}});
  Plotly.react('tAmt',[
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.ia),name:'增持',marker:{color:RED}},
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.da),name:'减持',marker:{color:GREEN}}
  ],gl,CFG);
  Plotly.react('tCnt',[
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.in),name:'增持',marker:{color:RED}},
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.dn),name:'减持',marker:{color:GREEN}}
  ],gl,CFG);

  // 比例分布
  const rx=Array.from({length:40},(_,i)=>+(i*0.25+0.125).toFixed(3));
  Plotly.react('ratio',[
    {type:'bar',x:rx,y:bBins,name:'增持',marker:{color:RED},opacity:.7},
    {type:'bar',x:rx,y:bDecBins,name:'减持',marker:{color:GREEN},opacity:.7}
  ],lay({height:320,barmode:'overlay',xaxis:{title:'占总股本比例(%)',gridcolor:GRID},yaxis:{title:'记录数',gridcolor:GRID}}),CFG);

  // 板块聚合
  recomputeBoards(stockAgg);

  $('status').textContent='';
  page=1; filterDetail();
}

/* ---------- 板块分析 ---------- */
function recomputeBoards(stockAgg){
  if(!D.boards.length){
    $('boardSection').style.display='none';
    return;
  }
  $('boardSection').style.display='';
  bRowsAll=[];
  for(let bi=0;bi<D.boards.length;bi++){
    const b=D.boards[bi]; // [code, name, catIdx, totalCnt, avgFp, matchedSidx]
    const cat=D.cats[b[2]]||'';
    if(bCat && cat!==bCat) continue;
    let incAmt=0, decAmt=0, incN=0, decN=0, hitCnt=0, incStocks=0, decStocks=0;
    for(const si of b[5]){
      const sa=stockAgg.get(si);
      if(!sa) continue;
      hitCnt++;
      incAmt+=sa.incAmt; decAmt+=sa.decAmt;
      incN+=sa.inc; decN+=(sa.n-sa.inc);
      if(sa.net>0) incStocks++; else if(sa.net<0) decStocks++;
    }
    const net=incAmt-decAmt;
    const totalCnt=b[3]||0;
    bRowsAll.push({
      bi, code:b[0], name:b[1], cat, totalCnt, hitCnt,
      hitPct: totalCnt? (hitCnt/totalCnt*100) : 0,
      incN, decN, recN:incN+decN,
      incAmt, decAmt, net, incStocks, decStocks, avgFp:b[4]
    });
  }

  // 板块 Top15 图表
  const activeBoards=bRowsAll.filter(x=>x.recN>0);
  const topInc=activeBoards.filter(x=>x.net>0).sort((a,b)=>b.net-a.net).slice(0,15).map(x=>({
    label:`${x.name}(${x.cat})`,v:x.net,
    tip:`${x.name} [${x.cat}]<br>估算净额 ${fmt(x.net,0)} 万元<br>涉及 ${x.hitCnt}/${x.totalCnt} 股 · 记录 ${x.recN} 条 (增${x.incN}/减${x.decN})`
  }));
  const topDec=activeBoards.filter(x=>x.net<0).sort((a,b)=>a.net-b.net).slice(0,15).map(x=>({
    label:`${x.name}(${x.cat})`,v:x.net,
    tip:`${x.name} [${x.cat}]<br>估算净额 ${fmt(x.net,0)} 万元<br>涉及 ${x.hitCnt}/${x.totalCnt} 股 · 记录 ${x.recN} 条 (增${x.incN}/减${x.decN})`
  }));
  hbar('bInc',topInc,RED); hbar('bDec',topDec,GREEN);
  renderBoardTable();
}

const BHEAD=[
  ['板块名称','name',0],['类别','cat',0],['成分股','totalCnt',1],['涉及股数','hitCnt',1],['涉及占比%','hitPct',1],
  ['总记录','recN',1],['增持/减持','incN',1],['估算净额(万)','net',1],['增持额(万)','incAmt',1],['减持额(万)','decAmt',1],
  ['净增/净减股','incStocks',1],['基金持股%','avgFp',1]
];
function drawBHead(){
  $('bthead').innerHTML=BHEAD.map(([t,k])=>`<th data-bk="${k}">${t}${bSortKey===k?(bSortAsc?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#bthead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.bk;
    bSortAsc=(bSortKey===k)?!bSortAsc:false;
    bSortKey=k; bPage=1; drawBHead(); renderBoardTable();
  });
}
function getFilteredBoards(){
  const q=$('bq').value.trim().toLowerCase();
  let rows=bRowsAll.filter(r=>!q || r.name.toLowerCase().includes(q) || r.code.toLowerCase().includes(q));
  rows.sort((a,b)=>{
    const va=a[bSortKey], vb=b[bSortKey];
    if(va==null && vb==null) return 0;
    if(va==null) return 1; if(vb==null) return -1;
    if(typeof va==='string') return bSortAsc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh');
    return bSortAsc?va-vb:vb-va;
  });
  return rows;
}
function renderBoardTable(){
  const rows=getFilteredBoards();
  const szVal=$('bsz').value;
  const ps=szVal==='all'?Math.max(1,rows.length):Number(szVal);
  bPages=Math.max(1,Math.ceil(rows.length/ps));
  bPage=Math.min(Math.max(1,bPage),bPages);
  const sub=rows.slice((bPage-1)*ps, bPage*ps);
  const curBf=$('bf').value;

  $('btbody').innerHTML=sub.map(r=>{
    const sel=(curBf!=='' && Number(curBf)===r.bi)?' sel':'';
    return `<tr class="clickable${sel}" data-bi="${r.bi}">
      <td><b>${esc(r.name)}</b> <span class="sub">${esc(r.code)}</span></td>
      <td>${esc(r.cat)}</td>
      <td class="n">${r.totalCnt}</td>
      <td class="n">${r.hitCnt}</td>
      <td class="n">${fmt(r.hitPct,1)}%</td>
      <td class="n">${r.recN}</td>
      <td class="n"><span class="inc">${r.incN}</span> / <span class="dec">${r.decN}</span></td>
      <td class="n ${r.net>0?'inc':(r.net<0?'dec':'')}">${r.net>0?'+':''}${fmt(r.net,1)}</td>
      <td class="n">${fmt(r.incAmt,1)}</td>
      <td class="n">${fmt(r.decAmt,1)}</td>
      <td class="n"><span class="inc">${r.incStocks}</span> / <span class="dec">${r.decStocks}</span></td>
      <td class="n">${r.avgFp!=null?fmt(r.avgFp,2)+'%':'—'}</td>
    </tr>`;
  }).join('');
  $('bpinfo').textContent=`第 ${bPage} / ${bPages} 页 · 共 ${fmt(rows.length)} 个板块`;
  $('bp0').disabled=$('bp1').disabled=(bPage<=1);
  $('bp2').disabled=$('bp3').disabled=(bPage>=bPages);
}

$('bCatBtns').onclick=e=>{
  const btn=e.target.closest('[data-cat]'); if(!btn) return;
  bCat=btn.dataset.cat; bPage=1;
  document.querySelectorAll('#bCatBtns button').forEach(b=>b.classList.toggle('on',b===btn));
  recomputeAll();
};
$('bq').oninput=()=>{bPage=1;renderBoardTable();};
$('bsz').onchange=()=>{bPage=1;renderBoardTable();};
$('bp0').onclick=()=>{bPage=1;renderBoardTable();};
$('bp1').onclick=()=>{bPage=Math.max(1,bPage-1);renderBoardTable();};
$('bp2').onclick=()=>{bPage=Math.min(bPages,bPage+1);renderBoardTable();};
$('bp3').onclick=()=>{bPage=bPages;renderBoardTable();};
$('btbody').onclick=e=>{
  const tr=e.target.closest('tr[data-bi]'); if(!tr) return;
  const bi=tr.dataset.bi;
  $('bf').value=($('bf').value===bi)?'':bi;
  syncBoardLock(); renderBoardTable(); page=1; filterDetail();
  if($('bf').value!=='') $('detailCard').scrollIntoView({behavior:'smooth',block:'start'});
};

/* ---------- 明细表(全量客户端分页 + 滚动增量全量) ---------- */
const HEAD=[
  ['公告日','date'],['代码','code'],['名称','name'],['所属板块','boards'],['股东','holder'],
  ['类型','type'],['方向','direction'],['变动数量(股)','qty'],['占总股本%','pct_total'],
  ['估算金额(万)','amt'],['变动后占总股本%','after_pct_total']
];
function drawHead(){
  $('thead').innerHTML=HEAD.map(([t,k])=>`<th data-k="${k}">${t}${sortKey===k?(sortOrder==='asc'?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#thead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.k; if(k==='boards') return;
    sortOrder=(sortKey===k&&sortOrder==='desc')?'asc':'desc';
    sortKey=k; page=1; drawHead(); filterDetail();
  });
}

function syncBoardLock(){
  const v=$('bf').value;
  if(v===''){ $('boardLockBadge').innerHTML=''; return; }
  const b=D.boards[Number(v)];
  $('boardLockBadge').innerHTML=`<span class="pill">已筛选板块：${esc(b[1])} (${esc(D.cats[b[2]])}) <b title="清除板块筛选" onclick="clearBoardFilter()">×</b></span>`;
}
window.clearBoardFilter=()=>{ $('bf').value=''; syncBoardLock(); renderBoardTable(); page=1; filterDetail(); };

function rowField(ri, key){
  const r=D.rows[ri];
  if(key==='date') return r[0];
  if(key==='code') return D.stocks[r[1]][0];
  if(key==='name') return D.stocks[r[1]][1];
  if(key==='holder') return D.holders[r[2]];
  if(key==='type') return D.types[r[3]];
  if(key==='direction') return r[4];
  if(key==='qty') return r[5];
  if(key==='pct_total') return r[6];
  if(key==='amt') return r[7];
  if(key==='after_pct_total') return r[8];
  return 0;
}

function filterDetail(){
  const q=$('q').value.trim().toLowerCase();
  const dir=$('d').value;
  const tp=$('t').value;
  const bf=$('bf').value;
  const bfNum=bf===''?-1:Number(bf);
  const tpIdx=tp===''?-1:D.types.indexOf(tp);

  dRowsAll=[];
  for(const ri of winIdx){
    const r=D.rows[ri];
    if(dir!=='' && r[4]!==Number(dir)) continue;
    if(tpIdx!==-1 && r[3]!==tpIdx) continue;
    const st=D.stocks[r[1]];
    if(bfNum!==-1 && !st[2].includes(bfNum)) continue;
    if(q){
      const match=st[0].toLowerCase().includes(q) || st[1].toLowerCase().includes(q) ||
        D.holders[r[2]].toLowerCase().includes(q) ||
        st[2].some(bi=>D.boards[bi][1].toLowerCase().includes(q));
      if(!match) continue;
    }
    dRowsAll.push(ri);
  }

  const asc=sortOrder==='asc';
  dRowsAll.sort((ia,ib)=>{
    const va=rowField(ia,sortKey), vb=rowField(ib,sortKey);
    if(va==null && vb==null) return 0;
    if(va==null) return 1; if(vb==null) return -1;
    if(typeof va==='string') return asc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh');
    return asc?va-vb:vb-va;
  });
  renderDetail();
}

function rowHtml(ri){
  const r=D.rows[ri], st=D.stocks[r[1]];
  const bTags=st[2].slice(0,3).map(bi=>`<span class="tag" data-jump="${bi}">${esc(D.boards[bi][1])}</span>`).join('')+
    (st[2].length>3?`<span class="sub">+${st[2].length-3}</span>`:'');
  return `<tr>
    <td>${D.dates[r[0]]}</td>
    <td>${st[0]}</td>
    <td>${esc(st[1])}</td>
    <td>${bTags||'<span class="sub">—</span>'}</td>
    <td>${esc(D.holders[r[2]])}</td>
    <td>${esc(D.types[r[3]])}</td>
    <td class="${r[4]===1?'inc':'dec'}">${r[4]===1?'增持':'减持'}</td>
    <td class="n">${fmt(r[5],0)}</td>
    <td class="n">${fmt(r[6],3)}</td>
    <td class="n">${fmt(r[7],1)}</td>
    <td class="n">${fmt(r[8],2)}</td>
  </tr>`;
}

function renderDetail(){
  const szVal=$('sz').value;
  const total=dRowsAll.length;
  if(szVal==='all'){
    pages=1; page=1;
    const initEnd=Math.min(total, ALL_CHUNK);
    $('tbody').innerHTML=dRowsAll.slice(0,initEnd).map(rowHtml).join('');
    dRendered=initEnd;
    updateAllLoadBar(total);
    $('pinfo').textContent=`全部模式 · 已加载 ${fmt(dRendered)} / ${fmt(total)} 条`;
    $('p0').disabled=$('p1').disabled=$('p2').disabled=$('p3').disabled=true;
    $('jumpBox').style.display='none';
    $('dtw').scrollTop=0;
  } else {
    const ps=Number(szVal);
    pages=Math.max(1,Math.ceil(total/ps));
    page=Math.min(Math.max(1,page),pages);
    const sub=dRowsAll.slice((page-1)*ps, page*ps);
    $('tbody').innerHTML=sub.map(rowHtml).join('');
    dRendered=sub.length;
    $('dLoadBar').style.display='none';
    $('pinfo').textContent=`第 ${page} / ${pages} 页 · 共 ${fmt(total)} 条`;
    $('p0').disabled=$('p1').disabled=(page<=1);
    $('p2').disabled=$('p3').disabled=(page>=pages);
    $('jumpBox').style.display='';
    $('pjump').max=pages;
  }
}

function updateAllLoadBar(total){
  const bar=$('dLoadBar');
  if($('sz').value!=='all' || dRendered>=total){
    if(total>0 && $('sz').value==='all'){
      bar.style.display='';
      bar.innerHTML=`已显示全部 ${fmt(total)} 条匹配记录`;
    }else{
      bar.style.display='none';
    }
    return;
  }
  bar.style.display='';
  bar.innerHTML=`已渲染 ${fmt(dRendered)} / ${fmt(total)} 条 · 向下滚动自动加载更多 · <button id="loadAllNow" style="padding:2px 8px;font-size:12px">立即渲染剩余全部</button>`;
  $('loadAllNow').onclick=()=>{
    const html=dRowsAll.slice(dRendered).map(rowHtml).join('');
    $('tbody').insertAdjacentHTML('beforeend',html);
    dRendered=total;
    $('pinfo').textContent=`全部模式 · 已加载 ${fmt(dRendered)} / ${fmt(total)} 条`;
    updateAllLoadBar(total);
  };
}

$('dtw').onscroll=()=>{
  if($('sz').value!=='all' || dRendered>=dRowsAll.length) return;
  const el=$('dtw');
  if(el.scrollTop+el.clientHeight>=el.scrollHeight-80){
    const nextEnd=Math.min(dRowsAll.length, dRendered+ALL_CHUNK);
    $('tbody').insertAdjacentHTML('beforeend', dRowsAll.slice(dRendered,nextEnd).map(rowHtml).join(''));
    dRendered=nextEnd;
    $('pinfo').textContent=`全部模式 · 已加载 ${fmt(dRendered)} / ${fmt(dRowsAll.length)} 条`;
    updateAllLoadBar(dRowsAll.length);
  }
};

$('tbody').onclick=e=>{
  const tag=e.target.closest('[data-jump]'); if(!tag) return;
  $('bf').value=tag.dataset.jump;
  syncBoardLock(); renderBoardTable(); page=1; filterDetail();
};

$('p0').onclick=()=>{page=1;renderDetail();};
$('p1').onclick=()=>{page=Math.max(1,page-1);renderDetail();};
$('p2').onclick=()=>{page=Math.min(pages,page+1);renderDetail();};
$('p3').onclick=()=>{page=pages;renderDetail();};
$('pgo').onclick=()=>{const v=Number($('pjump').value); if(v>=1){page=Math.min(pages,Math.floor(v));renderDetail();}};

let tm; $('q').oninput=()=>{clearTimeout(tm);tm=setTimeout(()=>{page=1;filterDetail();},220);};
['d','t'].forEach(i=>$(i).onchange=()=>{page=1;filterDetail();});
$('bf').onchange=()=>{syncBoardLock();renderBoardTable();page=1;filterDetail();};
$('sz').onchange=()=>{page=1;renderDetail();};

/* ---------- CSV 导出 ---------- */
function csvCell(v){
  const s=String(v??'');
  return /[",\r\n]/.test(s)?`"${s.replaceAll('"','""')}"`:s;
}
function downloadCsv(filename, header, rows){
  const lines=[header.map(csvCell).join(',')].concat(rows.map(r=>r.map(csvCell).join(',')));
  const blob=new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8;'});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(blob); a.download=filename; a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
$('exp').onclick=()=>{
  const header=['公告日','代码','名称','所属板块','股东名称','股东类型','方向','变动数量(股)','占总股本比例(%)','估算金额(万元)','变动后占总股本比例(%)'];
  const rows=dRowsAll.map(ri=>{
    const r=D.rows[ri], st=D.stocks[r[1]];
    return [D.dates[r[0]], st[0], st[1], st[2].map(bi=>D.boards[bi][1]).join('|'),
      D.holders[r[2]], D.types[r[3]], r[4]===1?'增持':'减持', r[5]??'', r[6]??'', r[7]??'', r[8]??''];
  });
  downloadCsv(`ggcg_detail_${start}_${end}.csv`, header, rows);
};
$('bExp').onclick=()=>{
  const header=['板块代码','板块名称','板块类别','成分股数','涉及增减持股数','涉及占比(%)','总记录数','增持记录','减持记录','估算净额(万元)','估算增持(万元)','估算减持(万元)','净增持家数','净减持家数','基金平均持股(%)'];
  const rows=getFilteredBoards().map(r=>[
    r.code,r.name,r.cat,r.totalCnt,r.hitCnt,r.hitPct.toFixed(2),r.recN,r.incN,r.decN,
    r.net.toFixed(2),r.incAmt.toFixed(2),r.decAmt.toFixed(2),r.incStocks,r.decStocks,r.avgFp??''
  ]);
  downloadCsv(`ggcg_boards_${start}_${end}.csv`, header, rows);
};

/* ---------- 初始化 ---------- */
(async()=>{
  D=await decodePayload();
  const m=D.meta;
  $('metaLine').textContent=`数据源 akshare.stock_ggcg_em("全部") · 更新 ${m.cache_time} · 全库 ${fmt(m.rows)} 条 · 公告日 ${m.min} ~ ${m.max} · 变动数量单位按「${m.unit}」 · 关联板块 ${m.boards_count} 个`;
  $('s').min=$('e').min=m.min; $('s').max=$('e').max=m.max;
  $('t').innerHTML='<option value="">全部类型</option>'+D.types.map(t=>`<option value="${esc(t)}">${esc(t)}</option>`).join('');
  $('bf').innerHTML='<option value="">全部板块</option>'+D.boards.map((b,i)=>`<option value="${i}">${esc(b[1])} (${esc(D.cats[b[2]])})</option>`).join('');
  drawBHead(); drawHead(); preset('3m');
})();
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="股东/高管增减持与板块联动静态看板生成器")
    ap.add_argument("--cache", default=str(DEFAULT_CACHE), help="缓存文件路径（支持 .parquet / .pkl / .csv）")
    ap.add_argument("--boards", default=None, help="ztjj_board_stocks.csv 路径")
    ap.add_argument("--out", default=str(DEFAULT_HTML), help="输出 HTML 路径")
    ap.add_argument("--refresh", action="store_true", help="强制重新下载")
    ap.add_argument("--qty-unit", type=int, default=None, help="变动数量单位: 1=股, 10000=万股")
    ap.add_argument("--plotly-js", default="./plotly.min.js", help="Plotly JS 路径或 CDN URL")
    ap.add_argument("--demo", action="store_true", help="使用合成数据离线验证页面生成")
    args = ap.parse_args()

    cache_path = Path(args.cache).resolve()
    out_path = Path(args.out).resolve()
    board_csv = resolve_board_csv(args.boards)
    members = load_board_members(board_csv)
    if members is not None:
        print(f"[板块] 加载 {board_csv} ({members['板块名称'].nunique()} 板块 / {members['股票代码'].nunique()} 只个股)")
    else:
        print("[提示] 未找到 ztjj_board_stocks.csv，跳过板块联动分析。")

    raw, cache_time = load_raw_ggcg(cache_path, force_refresh=args.refresh, demo=args.demo, members=members)
    df, unit = prepare_data(raw, unit_override=args.qty_unit)
    payload = build_compact_payload(df, members, unit, cache_time)
    html = render_html(payload, args.plotly_js)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    print(f"[完成] 已生成看板: {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)")


if __name__ == "__main__":
    main()
