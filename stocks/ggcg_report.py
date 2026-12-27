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
DEFAULT_RP_CACHE = CACHE_DIR / "repurchase_cache.parquet"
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

RP_RENAME = {
    "股票代码": "code",
    "股票简称": "name",
    "最新价": "price",
    "计划回购价格区间": "plan_px",
    "计划回购数量区间-下限": "plan_qty_min",
    "计划回购数量区间-上限": "plan_qty_max",
    "占公告前一日总股本比例-下限": "pct_min",
    "占公告前一日总股本比例-上限": "pct_max",
    "计划回购金额区间-下限": "plan_amt_min",
    "计划回购金额区间-上限": "plan_amt_max",
    "回购起始时间": "start_date",
    "实施进度": "status",
    "已回购股份价格区间-下限": "done_px_min",
    "已回购股份价格区间-上限": "done_px_max",
    "已回购股份数量": "done_qty",
    "已回购金额": "done_amt",
    "最新公告日期": "ann",
}
RP_STATUS_ORDER = ["实施中", "完成实施", "董事会预案", "股东大会通过", "停止实施", "股东大会否决", "未知"]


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
                  members: pd.DataFrame | None = None, offline: bool = False) -> tuple[pd.DataFrame, str]:
    if demo:
        return build_demo_raw(members), "演示合成数据 (offline demo)"
    if offline and cache_path.exists():
        print(f"[缓存] 离线模式读取 {cache_path}")
        raw = read_cache_file(cache_path)
        mt = pd.Timestamp(cache_path.stat().st_mtime, unit="s").strftime("%Y-%m-%d %H:%M")
        return raw, f"{mt} (本地缓存)"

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


def load_raw_repurchase(cache_path: Path, force_refresh: bool = False, demo: bool = False,
                        members: pd.DataFrame | None = None, offline: bool = False) -> tuple[pd.DataFrame, str]:
    if demo:
        return build_demo_repurchase_raw(members), "演示合成数据 (offline demo)"
    if offline and cache_path.exists():
        print(f"[回购缓存] 离线模式读取 {cache_path}")
        raw = read_cache_file(cache_path)
        mt = pd.Timestamp(cache_path.stat().st_mtime, unit="s").strftime("%Y-%m-%d %H:%M")
        return raw, f"{mt} (本地缓存)"

    try:
        import akshare as ak
        label = "下载" if (force_refresh or not cache_path.exists()) else "尝试更新"
        print(f"[回购] {label} ak.stock_repurchase_em() ...")
        raw = ak.stock_repurchase_em()
        if raw is None or len(raw) == 0:
            raise ValueError("stock_repurchase_em 返回为空")
        write_cache_file(raw, cache_path)
        size_mb = cache_path.stat().st_size / (1024 * 1024)
        print(f"[回购缓存] 已写入 {cache_path} ({len(raw):,} 行, {size_mb:.2f} MB)")
        return raw, pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")
    except Exception as e:
        print(f"[警告] 回购数据在线获取失败：{e}")
        if cache_path.exists():
            print(f"[回购缓存] 回退读取本地缓存 {cache_path}")
            raw = read_cache_file(cache_path)
            mt = pd.Timestamp(cache_path.stat().st_mtime, unit="s").strftime("%Y-%m-%d %H:%M")
            return raw, f"{mt} (缓存回退)"
        print("[警告] 无回购本地缓存，跳过股票回购区块。")
        return pd.DataFrame(), "未获取"


def build_demo_repurchase_raw(members: pd.DataFrame | None = None) -> pd.DataFrame:
    rng = np.random.default_rng(2027)
    if members is not None and len(members) > 0:
        sample = members[["股票代码", "股票名称"]].drop_duplicates().head(120)
        codes = sample["股票代码"].tolist()
        names = sample["股票名称"].tolist()
    else:
        codes = [f"{i:06d}" for i in range(600000, 600080)]
        names = [f"示例股{i}" for i in range(80)]
    n = 260
    idx = rng.integers(0, len(codes), size=n)
    end_dt = pd.Timestamp.today().normalize()
    ann_days = rng.integers(0, 360, size=n)
    start_days = ann_days + rng.integers(5, 180, size=n)
    statuses = rng.choice(["实施中", "完成实施", "董事会预案", "停止实施"], size=n, p=[0.28, 0.56, 0.11, 0.05])
    done_amt = np.where(statuses == "董事会预案", np.nan, np.round(rng.uniform(1e7, 8e8, size=n), 2))
    done_qty = np.where(statuses == "董事会预案", np.nan, np.round(rng.uniform(2e5, 8e6, size=n), 0))
    px_min = np.where(statuses == "董事会预案", np.nan, np.round(rng.uniform(8, 80, size=n), 2))
    px_max = np.where(statuses == "董事会预案", np.nan, np.round(px_min * rng.uniform(1.05, 1.35, size=n), 2))
    return pd.DataFrame({
        "股票代码": [codes[i] for i in idx],
        "股票简称": [names[i] for i in idx],
        "最新价": np.round(rng.uniform(10, 120, size=n), 2),
        "计划回购价格区间": np.round(rng.uniform(15, 150, size=n), 2),
        "计划回购数量区间-下限": np.round(rng.uniform(5e5, 5e6, size=n), 0),
        "计划回购数量区间-上限": np.round(rng.uniform(5e6, 1.2e7, size=n), 0),
        "占公告前一日总股本比例-下限": np.round(rng.uniform(0.1, 1.0, size=n), 3),
        "占公告前一日总股本比例-上限": np.round(rng.uniform(0.5, 2.5, size=n), 3),
        "计划回购金额区间-下限": np.round(rng.uniform(2e7, 2e8, size=n), 2),
        "计划回购金额区间-上限": np.round(rng.uniform(5e7, 1e9, size=n), 2),
        "回购起始时间": [(end_dt - pd.Timedelta(days=int(d))).strftime("%Y-%m-%d") for d in start_days],
        "实施进度": statuses,
        "已回购股份价格区间-下限": px_min,
        "已回购股份价格区间-上限": px_max,
        "已回购股份数量": done_qty,
        "已回购金额": done_amt,
        "最新公告日期": [(end_dt - pd.Timedelta(days=int(d))).strftime("%Y-%m-%d") for d in ann_days],
    })


def prepare_repurchase_data(raw: pd.DataFrame) -> pd.DataFrame:
    if raw is None or len(raw) == 0:
        return pd.DataFrame(columns=[
            "code", "name", "date", "start_date", "status", "done_qty", "done_amt_wan",
            "plan_min_wan", "plan_max_wan", "done_px_min", "done_px_max", "pct_max", "plan_px",
        ])
    df = raw.rename(columns=RP_RENAME).copy()
    for c in ["ann", "start_date"]:
        if c not in df.columns:
            df[c] = pd.NaT
        df[c] = pd.to_datetime(df[c], errors="coerce")
    for c in ["price", "plan_px", "pct_min", "pct_max", "plan_amt_min", "plan_amt_max",
              "done_px_min", "done_px_max", "done_qty", "done_amt"]:
        if c not in df.columns:
            df[c] = np.nan
        df[c] = pd.to_numeric(df[c], errors="coerce")

    df["code"] = df["code"].astype(str).str.strip().str.zfill(6)
    df["name"] = df["name"].astype(str).str.strip()
    df["status"] = df["status"].fillna("未知").astype(str).str.strip()
    df.loc[df["status"].isin(["", "nan", "None", "NaN"]), "status"] = "未知"
    df["date"] = df["ann"].fillna(df["start_date"]).dt.normalize()
    df = df.dropna(subset=["date"])
    df["start_date"] = df["start_date"].dt.strftime("%Y-%m-%d").fillna("")
    df["done_amt_wan"] = df["done_amt"] / 1e4
    df["plan_min_wan"] = df["plan_amt_min"] / 1e4
    df["plan_max_wan"] = df["plan_amt_max"] / 1e4
    df = df.drop_duplicates(subset=["code", "start_date", "status", "done_qty", "date"])
    df = df.sort_values(["date", "done_amt_wan"], ascending=[False, False], na_position="last").reset_index(drop=True)
    return df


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
                          unit: int, cache_time: str,
                          rp_df: pd.DataFrame | None = None,
                          rp_cache_time: str = "未获取") -> dict:
    """
    构建高度紧凑的字典编码载荷：
      - dates: 去重日期列表 ["YYYY-MM-DD", ...]
      - stocks: [[code, name, [board_idx, ...]], ...]
      - holders: [holder_name, ...]
      - types: [type_name, ...]
      - boards: [[code, name, cat_idx, total_cnt, avg_fund_pct, [stock_idx, ...]], ...]
      - cats: ["行业", "概念", ...]
      - rows: [[date_idx, stock_idx, holder_idx, type_idx, is_inc, qty_shares, pct_total, amt, after_pct_total], ...]
      - rp: { dates, statuses, rows: [[date_idx, stock_idx, status_idx, start_date, done_qty, done_amt_wan, plan_min_wan, plan_max_wan, done_px_min, done_px_max, pct_max, plan_px], ...] }
    """
    dates_arr = sorted(df["date"].dt.strftime("%Y-%m-%d").unique().tolist())
    date_map = {d: i for i, d in enumerate(dates_arr)}

    types_arr = [t for t in TYPE_ORDER if t in set(df["type"])]
    type_map = {t: i for i, t in enumerate(types_arr)}

    holders_arr = df["holder"].astype(str).unique().tolist()
    holder_map = {h: i for i, h in enumerate(holders_arr)}

    # 个股字典（包含增减持与股份回购中出现的所有股票）
    stock_names = df.groupby("code")["name"].first().to_dict()
    if rp_df is not None and len(rp_df) > 0:
        for sc, sn in rp_df.groupby("code")["name"].first().items():
            stock_names.setdefault(sc, sn)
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

    # 股份回购编码
    rp_dates_arr = []
    rp_statuses_arr = []
    rp_rows = []
    if rp_df is not None and len(rp_df) > 0:
        rp_dates_arr = sorted(rp_df["date"].dt.strftime("%Y-%m-%d").unique().tolist())
        rp_date_map = {d: i for i, d in enumerate(rp_dates_arr)}
        seen_statuses = set(rp_df["status"].astype(str).unique().tolist())
        rp_statuses_arr = [s for s in RP_STATUS_ORDER if s in seen_statuses]
        rp_statuses_arr.extend(sorted(seen_statuses - set(rp_statuses_arr)))
        rp_status_map = {s: i for i, s in enumerate(rp_statuses_arr)}

        r_dates = rp_df["date"].dt.strftime("%Y-%m-%d").tolist()
        r_codes = rp_df["code"].tolist()
        r_stats = rp_df["status"].astype(str).tolist()
        r_starts = rp_df["start_date"].astype(str).tolist()
        r_dqty = rp_df["done_qty"].tolist()
        r_damt = rp_df["done_amt_wan"].tolist()
        r_pmin = rp_df["plan_min_wan"].tolist()
        r_pmax = rp_df["plan_max_wan"].tolist()
        r_pxmin = rp_df["done_px_min"].tolist()
        r_pxmax = rp_df["done_px_max"].tolist()
        r_pct = rp_df["pct_max"].tolist()
        r_planpx = rp_df["plan_px"].tolist()

        for i in range(len(rp_df)):
            rp_rows.append([
                rp_date_map[r_dates[i]],
                code_to_sidx[r_codes[i]],
                rp_status_map[r_stats[i]],
                r_starts[i],
                _round_or_none(r_dqty[i], 0),
                _round_or_none(r_damt[i], 2),
                _round_or_none(r_pmin[i], 2),
                _round_or_none(r_pmax[i], 2),
                _round_or_none(r_pxmin[i], 2),
                _round_or_none(r_pxmax[i], 2),
                _round_or_none(r_pct[i], 3),
                _round_or_none(r_planpx[i], 2),
            ])

    return {
        "meta": {
            "min": dates_arr[0] if dates_arr else "",
            "max": dates_arr[-1] if dates_arr else "",
            "rows": int(len(df)),
            "cache_time": cache_time,
            "unit": "股" if unit == 1 else "万股",
            "boards_count": len(boards_payload),
            "rp_rows": len(rp_rows),
            "rp_min": rp_dates_arr[0] if rp_dates_arr else "",
            "rp_max": rp_dates_arr[-1] if rp_dates_arr else "",
            "rp_cache_time": rp_cache_time,
        },
        "dates": dates_arr,
        "types": types_arr,
        "holders": holders_arr,
        "stocks": stocks_payload,
        "cats": cats_arr,
        "boards": boards_payload,
        "rows": rows,
        "rp": {
            "dates": rp_dates_arr,
            "statuses": rp_statuses_arr,
            "rows": rp_rows,
        },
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
<title>股东增减持 &amp; 股份回购 · 板块联动看板</title>
<script src="__PLOTLY_SRC__" onerror="this.onerror=null;this.src='https://cdn.plot.ly/plotly-2.35.2.min.js'"></script>
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#1f2937;--mut:#6b7280;--bd:#e5e7eb;--pri:#2563eb;--red:#d93a3a;--green:#1f9d55;--amber:#d97706;--tag:#eef2ff;--tagfg:#3730a3}
@media(prefers-color-scheme:dark){:root{--bg:#0b1120;--card:#111827;--fg:#e5e7eb;--mut:#9ca3af;--bd:#1f2937;--tag:#1e293b;--tagfg:#93c5fd}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",sans-serif}
.wrap{max-width:1380px;margin:0 auto;padding:16px 20px 48px}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:8px}
h1{font-size:22px;margin:0 0 4px}
.sub{color:var(--mut);font-size:12.5px;line-height:1.6}
.bar{position:sticky;top:0;z-index:20;background:var(--bg);padding:10px 0 8px;margin-bottom:10px;border-bottom:1px solid var(--bd)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.row label{font-size:13px;color:var(--mut)}
.bar-split{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-top:8px}
input,select,button{font:inherit;font-size:13px;padding:6px 10px;border:1px solid var(--bd);border-radius:6px;background:var(--card);color:var(--fg)}
button{cursor:pointer}
button:hover{border-color:var(--pri)}
button.on{background:var(--pri);color:#fff;border-color:var(--pri)}
button:disabled{opacity:.45;cursor:not-allowed}
.tabs{display:inline-flex;gap:4px;background:var(--card);border:1px solid var(--bd);border-radius:8px;padding:3px}
.tabs button{border:none;background:transparent;padding:6px 14px;border-radius:6px;font-weight:600;color:var(--mut)}
.tabs button:hover{color:var(--fg)}
.tabs button.on{background:var(--pri);color:#fff}
.pane{display:none}
.pane.on{display:block}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:10px;margin:12px 0}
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
.tw{overflow:auto;max-height:560px;border:1px solid var(--bd);border-radius:6px}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 8px;border-bottom:1px solid var(--bd);text-align:left;white-space:nowrap}
th{position:sticky;top:0;background:var(--card);cursor:pointer;user-select:none;z-index:2}
tr.sel{background:rgba(37,99,235,.12)}
tbody tr.clickable:hover{background:rgba(37,99,235,.06);cursor:pointer}
td.n{text-align:right}
.inc{color:var(--red)}
.dec{color:var(--green)}
.rp{color:var(--amber)}
.tag{display:inline-block;padding:1px 6px;margin:1px 3px 1px 0;border-radius:4px;font-size:11.5px;background:var(--tag);color:var(--tagfg);cursor:pointer}
.tag:hover{outline:1px solid var(--pri)}
.pill{display:inline-flex;align-items:center;gap:6px;padding:3px 9px;border-radius:999px;background:rgba(37,99,235,.12);color:var(--pri);font-size:12px;font-weight:500}
.pill b{cursor:pointer;font-size:14px}
.note{color:var(--mut);font-size:12px;line-height:1.7;margin-top:10px}
#status{color:var(--pri);font-size:12.5px}
.load-bar{text-align:center;padding:8px;font-size:12.5px;color:var(--mut);background:var(--bg);border-top:1px solid var(--bd)}
.sep{width:1px;height:20px;background:var(--bd);margin:0 2px}
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <h1>股东增减持 &amp; 股份回购 · 板块联动看板</h1>
      <div class="sub" id="metaLine">正在解压全量数据…</div>
    </div>
    <div class="row">
      <a class="sub" href="./index.html" style="text-decoration:none;color:var(--pri)">← 返回看板导航</a>
    </div>
  </div>

  <!-- 统一全局控制栏：时间范围 + 视图 Tab + 全局板块/概念筛选 -->
  <div class="bar">
    <div class="row">
      <label>开始</label><input type="date" id="s">
      <label>结束</label><input type="date" id="e">
      <span class="sep"></span>
      <button data-p="1w">近1周</button>
      <button data-p="1m">近1月</button>
      <button data-p="3m">近3月</button>
      <button data-p="6m">近6月</button>
      <button data-p="1y">近1年</button>
      <button data-p="3y">近3年</button>
      <button data-p="all">全部</button>
      <span id="status"></span>
    </div>
    <div class="bar-split">
      <div class="tabs" id="tabBar">
        <button class="on" data-tab="ggcg">股东/高管增减持</button>
        <button data-tab="rp">上市公司股份回购</button>
        <button data-tab="all">增减持 + 回购全景</button>
      </div>
      <div class="row">
        <span class="sub">板块维度：</span>
        <span class="row" id="gCatBtns" style="gap:4px">
          <button class="on" data-cat="">全部</button>
          <button data-cat="行业">行业</button>
          <button data-cat="概念">概念</button>
        </span>
        <select id="gBoard" style="max-width:220px"><option value="">全部板块/概念</option></select>
        <span id="gBoardBadge"></span>
      </div>
    </div>
    <div class="sub" id="winLine" style="margin-top:6px"></div>
  </div>

  <!-- ==================== Tab 1: 股东/高管增减持 ==================== -->
  <div class="pane on" id="pane-ggcg">
    <div class="kpis" id="kpis"></div>

    <div class="card">
      <h2 id="trendTitle">增减持趋势</h2>
      <div id="trend"></div>
    </div>

    <div class="card" id="boardSection">
      <h2>
        <span>板块增减持分析（点击任意板块行 → 全局筛选并定位下方明细）</span>
        <span class="sub" id="bCatHint"></span>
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
      </div>
      <div class="tw" style="max-height:400px">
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
        <span>股东增减持明细</span>
        <span class="boardLockSlot"></span>
      </h2>
      <div class="row" style="margin-bottom:8px">
        <input id="q" placeholder="搜索 代码 / 名称 / 股东 / 板块" style="width:240px">
        <select id="d"><option value="">全部方向</option><option value="1">增持</option><option value="0">减持</option></select>
        <select id="t"><option value="">全部类型</option></select>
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
  </div>

  <!-- ==================== Tab 2: 上市公司股份回购 ==================== -->
  <div class="pane" id="pane-rp">
    <div class="kpis" id="rpKpis"></div>

    <div class="card">
      <h2 id="rpTrendTitle">股份回购趋势</h2>
      <div id="rpTrend"></div>
    </div>

    <div class="card" id="rpBoardSection">
      <h2>
        <span>板块回购分析（点击任意板块行 → 全局筛选并定位下方回购明细）</span>
        <span class="sub" id="rpMetaLine"></span>
      </h2>
      <div class="grid2" style="margin-bottom:14px">
        <div><div class="sub" style="margin-bottom:4px;font-weight:600">板块已回购金额 Top15 (万元)</div><div id="rpBoardTop"></div></div>
        <div><div class="sub" style="margin-bottom:4px;font-weight:600">个股已回购金额 Top15 (万元)</div><div id="rpStockTop"></div></div>
      </div>
      <div class="row" style="margin-bottom:8px">
        <input id="rpbq" placeholder="搜索 板块名称 / 代码" style="width:210px">
        <select id="rpbsz">
          <option value="20" selected>20</option>
          <option value="50">50</option>
          <option value="100">100</option>
          <option value="all">全部</option>
        </select><span class="sub">条/页</span>
        <button id="rpbExp">导出板块回购CSV</button>
      </div>
      <div class="tw" style="max-height:380px">
        <table><thead><tr id="rpbthead"></tr></thead><tbody id="rpbtbody"></tbody></table>
      </div>
      <div class="row" style="margin:8px 0 0">
        <button id="rpbp0">首页</button><button id="rpbp1">上一页</button><button id="rpbp2">下一页</button><button id="rpbp3">末页</button>
        <span class="sub" id="rpbpinfo"></span>
      </div>
    </div>

    <div class="grid2" style="margin-bottom:14px">
      <div class="card"><h2>按实施进度: 已回购金额 (万元)</h2><div id="rpStAmt"></div></div>
      <div class="card"><h2>按实施进度: 公告记录数</h2><div id="rpStCnt"></div></div>
    </div>

    <div class="card" id="rpDetailCard">
      <h2>
        <span>股份回购明细</span>
        <span class="boardLockSlot"></span>
      </h2>
      <div class="row" style="margin-bottom:8px">
        <input id="rpq" placeholder="搜索 代码 / 名称 / 板块" style="width:220px">
        <select id="rpStatus"><option value="">全部进度</option></select>
        <select id="rpsz">
          <option value="20" selected>20</option>
          <option value="50">50</option>
          <option value="100">100</option>
          <option value="all">全部</option>
        </select><span class="sub">条/页</span>
        <button id="rpExp">导出回购明细CSV</button>
      </div>
      <div class="tw" style="max-height:500px">
        <table><thead><tr id="rpthead"></tr></thead><tbody id="rptbody"></tbody></table>
      </div>
      <div class="row" style="margin:8px 0 0">
        <button id="rpp0">首页</button><button id="rpp1">上一页</button><button id="rpp2">下一页</button><button id="rpp3">末页</button>
        <span class="sub" id="rppinfo"></span>
      </div>
    </div>
  </div>

  <!-- ==================== Tab 3: 增减持 + 回购全景 ==================== -->
  <div class="pane" id="pane-all">
    <div class="kpis" id="allKpis"></div>

    <div class="grid2" style="margin-bottom:14px">
      <div class="card"><h2>板块综合净流入 Top15（股东净额 + 公司回购, 万元）</h2><div id="allBTop"></div></div>
      <div class="card"><h2>个股综合净流入 Top15（股东净额 + 公司回购, 万元）</h2><div id="allSTop"></div></div>
    </div>

    <div class="card" id="allBoardCard">
      <h2>
        <span>板块/概念综合汇总（点击板块行 → 筛选下方个股综合表）</span>
        <span class="sub">综合净流入 = 股东估算净额 + 公司已回购金额</span>
      </h2>
      <div class="row" style="margin-bottom:8px">
        <input id="abq" placeholder="搜索 板块名称 / 代码" style="width:210px">
        <select id="absz">
          <option value="20" selected>20</option>
          <option value="50">50</option>
          <option value="100">100</option>
          <option value="all">全部</option>
        </select><span class="sub">条/页</span>
        <button id="abExp">导出板块综合CSV</button>
      </div>
      <div class="tw" style="max-height:400px">
        <table><thead><tr id="abthead"></tr></thead><tbody id="abtbody"></tbody></table>
      </div>
      <div class="row" style="margin:8px 0 0">
        <button id="abp0">首页</button><button id="abp1">上一页</button><button id="abp2">下一页</button><button id="abp3">末页</button>
        <span class="sub" id="abpinfo"></span>
      </div>
    </div>

    <div class="card" id="allStockCard">
      <h2>
        <span>个股综合汇总（同时查看股东增减持与公司回购）</span>
        <span class="boardLockSlot"></span>
      </h2>
      <div class="row" style="margin-bottom:8px">
        <input id="asq" placeholder="搜索 代码 / 名称 / 板块（如 300308 或 中际旭创）" style="width:290px">
        <select id="asType">
          <option value="">全部个股</option>
          <option value="rp_only">仅回购（无增减持）</option>
          <option value="both">增减持 + 回购</option>
          <option value="ggcg_only">仅增减持</option>
        </select>
        <select id="assz">
          <option value="20" selected>20</option>
          <option value="50">50</option>
          <option value="100">100</option>
          <option value="all">全部</option>
        </select><span class="sub">条/页</span>
        <button id="asExp">导出个股综合CSV</button>
      </div>
      <div class="tw" style="max-height:500px">
        <table><thead><tr id="asthead"></tr></thead><tbody id="astbody"></tbody></table>
      </div>
      <div class="row" style="margin:8px 0 0">
        <button id="asp0">首页</button><button id="asp1">上一页</button><button id="asp2">下一页</button><button id="asp3">末页</button>
        <span class="sub" id="aspinfo"></span>
      </div>
    </div>
  </div>

  <div class="note">
    说明: 股东/高管增减持按「公告日」筛选（<code>ak.stock_ggcg_em("全部")</code>，估算金额 = 变动数量 × 最新价，非实际成交额）；
    上市公司股份回购按「最新公告日期」筛选（<code>ak.stock_repurchase_em()</code>，已回购金额为公告披露的实际金额）。
    两者在交易所公告中属于两张独立表，通过本看板的顶部 <b>Tab 切换</b> 与 <b>统一板块/概念筛选</b> 进行清晰分层与横向对比。
    板块统计基于 <code>ztjj_board_stocks.csv</code>（同一只股票可能归属多个行业与概念板块，各板块汇总金额之间存在跨板块重叠）。仅作数据统计，不构成投资建议。
  </div>
</div>

<script>
const RED='#d93a3a',GREEN='#1f9d55',BLUE='#2563eb',AMBER='#d97706',GRID='rgba(128,128,128,.2)';
const CFG={responsive:true,displaylogo:false};
const $=id=>document.getElementById(id);
const esc=s=>String(s??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const fmt=(v,d=0)=>v==null||!Number.isFinite(v)?'':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:d});
const ymd=d=>d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
const parseD=s=>{const [y,m,d]=s.split('-').map(Number);return new Date(y,m-1,d);};

/* ---------- 全局统一状态 ---------- */
let D=null, start='', end='', active='3m', curTab='ggcg';
let gCat='', gBoard=-1;   // 全局统一的板块类别与具体板块索引 (-1=全部)

// 窗口缓存数据（按时间范围计算，供 3 个 Tab 共享）
let winIdx=[], rpWinIdx=[];
let stockAggAll=new Map();   // sIdx -> {net, incAmt, decAmt, n, inc} (时间窗口全量)
let rpStockAggAll=new Map(); // sIdx -> {amt, n, doing, done, statuses:Set} (时间窗口全量)

// Tab 1 状态
let bSortKey='net', bSortAsc=false, bPage=1, bPages=1, bRowsAll=[];
let sortKey='date', sortOrder='desc', page=1, pages=1, dRowsAll=[], dRendered=0;
const ALL_CHUNK=500;

// Tab 2 状态
let rpbSortKey='amt', rpbSortAsc=false, rpbPage=1, rpbPages=1, rpbRowsAll=[];
let rpSortKey='date', rpSortAsc=false, rpPage=1, rpPages=1, rpRowsAll=[];

// Tab 3 状态
let abSortKey='comb', abSortAsc=false, abPage=1, abPages=1, abRowsAll=[];
let asSortKey='comb', asSortAsc=false, asPage=1, asPages=1, asRowsAll=[];

const dirty={ggcg:true, rp:true, all:true};

function lay(x){
  return Object.assign({
    font:{family:'Microsoft YaHei,PingFang SC,sans-serif',size:12,color:getComputedStyle(document.body).color},
    paper_bgcolor:'rgba(0,0,0,0)',plot_bgcolor:'rgba(0,0,0,0)',height:380,margin:{l:60,r:30,t:10,b:50},
    legend:{orientation:'h',x:0,y:-0.2,yanchor:'top'}
  },x||{});
}
function hbar(div,items,color){
  const it=items.slice().reverse();
  if(!it.length){ Plotly.react(div,[],lay({height:300,annotations:[{text:'当前筛选无数据',showarrow:false}]}),CFG); return; }
  Plotly.react(div,[{type:'bar',orientation:'h',x:it.map(i=>i.v),y:it.map(i=>i.label),marker:{color},
    customdata:it.map(i=>i.tip),hovertemplate:'%{customdata}<extra></extra>'}],
    lay({showlegend:false,height:430,margin:{l:10,r:20,t:10,b:40},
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
function getGran(){
  const span=Math.max(0, Math.round((parseD(end)-parseD(start))/86400000));
  return span<=62?'日':(span<=400?'周':'月');
}
function kpiHtml(l,v,c){ return `<div class="kpi"><div class="kl">${l}</div><div class="kv" ${c?`style="color:${c}"`:''}>${v}</div></div>`; }
function stockInBoard(si){ return gBoard===-1 || D.stocks[si][2].includes(gBoard); }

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

/* ---------- 全局控制：日期 / Tab / 板块 ---------- */
function syncDateBtns(){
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
  active=k; syncDateBtns(); recomputeWindow();
}
document.querySelectorAll('[data-p]').forEach(b=>b.onclick=()=>preset(b.dataset.p));
function manualDate(){
  start=$('s').value||start; end=$('e').value||end;
  if(start>end){const t=start;start=end;end=t;}
  active=''; syncDateBtns(); recomputeWindow();
}
$('s').onchange=manualDate; $('e').onchange=manualDate;

function switchTab(tab){
  curTab=tab;
  document.querySelectorAll('#tabBar button').forEach(b=>b.classList.toggle('on',b.dataset.tab===tab));
  document.querySelectorAll('.pane').forEach(p=>p.classList.toggle('on',p.id==='pane-'+tab));
  renderActiveTab();
  // 触发 Plotly 尺寸重算
  setTimeout(()=>{
    document.querySelectorAll('#pane-'+tab+' .js-plotly-plot').forEach(el=>Plotly.Plots.resize(el));
  }, 30);
}
$('tabBar').onclick=e=>{
  const btn=e.target.closest('[data-tab]'); if(!btn) return;
  switchTab(btn.dataset.tab);
};

function populateBoardSelect(){
  const opts=['<option value="-1">全部板块/概念</option>'];
  D.boards.forEach((b,i)=>{
    const cat=D.cats[b[2]]||'';
    if(gCat && cat!==gCat) return;
    opts.push(`<option value="${i}">${esc(b[1])} (${esc(cat)})</option>`);
  });
  $('gBoard').innerHTML=opts.join('');
  if(gBoard!==-1){
    const cat=D.cats[D.boards[gBoard][2]]||'';
    if(gCat && cat!==gCat) gBoard=-1;
  }
  $('gBoard').value=String(gBoard);
  syncBoardBadges();
}
function syncBoardBadges(){
  const badge = gBoard===-1 ? '' :
    `<span class="pill">已筛选板块：${esc(D.boards[gBoard][1])} (${esc(D.cats[D.boards[gBoard][2]])}) <b title="清除板块筛选" onclick="setGlobalBoard(-1)">×</b></span>`;
  $('gBoardBadge').innerHTML=badge;
  document.querySelectorAll('.boardLockSlot').forEach(el=>el.innerHTML=badge);
  $('bCatHint').textContent = gCat ? `当前维度：仅「${gCat}」板块` : '当前维度：行业 + 概念';
}
window.setGlobalBoard=(bi, scrollTargetId)=>{
  gBoard = (bi===-1 || gBoard===bi) ? -1 : bi;
  if(gBoard!==-1){
    const cat=D.cats[D.boards[gBoard][2]]||'';
    if(gCat && cat!==gCat){ gCat=''; document.querySelectorAll('#gCatBtns button').forEach(b=>b.classList.toggle('on',b.dataset.cat==='')); populateBoardSelect(); }
  }
  $('gBoard').value=String(gBoard);
  syncBoardBadges();
  dirty.ggcg=dirty.rp=dirty.all=true;
  page=1; rpPage=1; asPage=1;
  renderActiveTab();
  if(gBoard!==-1 && scrollTargetId){
    const el=$(scrollTargetId);
    if(el) el.scrollIntoView({behavior:'smooth',block:'start'});
  }
};
$('gCatBtns').onclick=e=>{
  const btn=e.target.closest('[data-cat]'); if(!btn) return;
  gCat=btn.dataset.cat;
  document.querySelectorAll('#gCatBtns button').forEach(b=>b.classList.toggle('on',b===btn));
  populateBoardSelect();
  dirty.ggcg=dirty.rp=dirty.all=true;
  bPage=1; rpbPage=1; abPage=1;
  renderActiveTab();
};
$('gBoard').onchange=()=>{
  gBoard=Number($('gBoard').value);
  syncBoardBadges();
  dirty.ggcg=dirty.rp=dirty.all=true;
  page=1; rpPage=1; asPage=1;
  renderActiveTab();
};

/* ---------- 时间窗口基础聚合（3 个 Tab 共用） ---------- */
function recomputeWindow(){
  $('status').textContent='计算中…';
  // 增减持窗口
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
  stockAggAll=new Map();
  for(const idx of winIdx){
    const r=D.rows[idx], si=r[1], isInc=r[4], amt=r[7]||0;
    const sgn=isInc?amt:-amt;
    let sa=stockAggAll.get(si);
    if(!sa){ sa={net:0,incAmt:0,decAmt:0,n:0,inc:0}; stockAggAll.set(si,sa); }
    sa.net+=sgn; sa.n++;
    if(isInc){ sa.inc++; sa.incAmt+=amt; } else { sa.decAmt+=amt; }
  }

  // 回购窗口
  rpWinIdx=[];
  rpStockAggAll=new Map();
  const rp=D.rp;
  if(rp && rp.rows && rp.rows.length){
    const rsIdx=rp.dates.findIndex(d=>d>=start);
    let reIdx=-1;
    for(let i=rp.dates.length-1;i>=0;i--){ if(rp.dates[i]<=end){reIdx=i;break;} }
    if(rsIdx!==-1 && reIdx!==-1 && rsIdx<=reIdx){
      for(let i=0;i<rp.rows.length;i++){
        const di=rp.rows[i][0];
        if(di>=rsIdx && di<=reIdx) rpWinIdx.push(i);
      }
    }
    for(const ri of rpWinIdx){
      const r=rp.rows[ri], si=r[1], stName=rp.statuses[r[2]]||'', amt=r[5]||0;
      let ra=rpStockAggAll.get(si);
      if(!ra){ ra={amt:0,n:0,doing:0,done:0,statuses:new Set()}; rpStockAggAll.set(si,ra); }
      ra.amt+=amt; ra.n++;
      if(stName==='实施中') ra.doing++;
      else if(stName==='完成实施') ra.done++;
      if(stName) ra.statuses.add(stName);
    }
  }

  dirty.ggcg=dirty.rp=dirty.all=true;
  page=1; rpPage=1; bPage=1; rpbPage=1; abPage=1; asPage=1;
  renderActiveTab();
  $('status').textContent='';
}

function updateWinLine(){
  const scope = gBoard===-1 ? (gCat?`仅「${gCat}」板块`:'全部板块') : `板块：${D.boards[gBoard][1]}`;
  $('winLine').textContent=`统计窗口：${start} ~ ${end} · 范围：${scope} · 增减持 ${fmt(winIdx.length)} 条 · 回购 ${fmt(rpWinIdx.length)} 条`;
}

function renderActiveTab(){
  updateWinLine();
  if(curTab==='ggcg' && dirty.ggcg){ renderTabGgcg(); dirty.ggcg=false; }
  if(curTab==='rp' && dirty.rp){ renderTabRp(); dirty.rp=false; }
  if(curTab==='all' && dirty.all){ renderTabAll(); dirty.all=false; }
}

/* ==================== Tab 1: 股东/高管增减持 ==================== */
function renderTabGgcg(){
  let incN=0, decN=0, incAmt=0, decAmt=0;
  const stockSet=new Set();
  const sAgg=new Map();
  const hIncAgg=new Map(), hDecAgg=new Map();
  const typeAgg=D.types.map(()=>({ia:0,da:0,in:0,dn:0}));
  const gran=getGran();
  const trendMap=new Map();
  const bBins=new Array(40).fill(0), bDecBins=new Array(40).fill(0);

  for(const idx of winIdx){
    const r=D.rows[idx], si=r[1];
    if(!stockInBoard(si)) continue;
    const dStr=D.dates[r[0]], hi=r[2], ti=r[3], isInc=r[4], pct=r[6], amt=r[7]||0;
    stockSet.add(si);
    const sgn=isInc?amt:-amt;
    if(isInc){ incN++; incAmt+=amt; } else { decN++; decAmt+=amt; }
    const bk=getBucketKey(dStr, gran);
    let tb=trendMap.get(bk);
    if(!tb){ tb={inc:0,dec:0,net:0}; trendMap.set(bk,tb); }
    if(isInc) tb.inc++; else tb.dec++;
    tb.net+=sgn;
    let sa=sAgg.get(si);
    if(!sa){ sa={net:0,incAmt:0,decAmt:0,n:0,inc:0}; sAgg.set(si,sa); }
    sa.net+=sgn; sa.n++; if(isInc){ sa.inc++; sa.incAmt+=amt; } else { sa.decAmt+=amt; }
    const hm=isInc?hIncAgg:hDecAgg;
    let ha=hm.get(hi); if(!ha){ ha={amt:0,n:0}; hm.set(hi,ha); }
    ha.amt+=amt; ha.n++;
    const ta=typeAgg[ti]; if(isInc){ ta.ia+=amt; ta.in++; } else { ta.da+=amt; ta.dn++; }
    if(pct!=null && pct>=0 && pct<=10){
      const bi=Math.min(39, Math.floor(pct/0.25));
      if(isInc) bBins[bi]++; else bDecBins[bi]++;
    }
  }
  const netAmt=incAmt-decAmt;
  $('kpis').innerHTML=
    kpiHtml('增持记录',fmt(incN),RED)+kpiHtml('减持记录',fmt(decN),GREEN)+kpiHtml('涉及股票数',fmt(stockSet.size))+
    kpiHtml('估算增持(亿元)',fmt(incAmt/1e4,2),RED)+kpiHtml('估算减持(亿元)',fmt(decAmt/1e4,2),GREEN)+
    kpiHtml('估算净额(亿元)',(netAmt>=0?'+':'')+fmt(netAmt/1e4,2),netAmt>=0?RED:GREEN);

  const tKeys=Array.from(trendMap.keys()).sort();
  $('trendTitle').textContent=`增减持趋势 (按${gran}汇总)`;
  Plotly.react('trend',[
    {type:'bar',x:tKeys,y:tKeys.map(k=>trendMap.get(k).inc),name:'增持记录数',marker:{color:RED},opacity:.85},
    {type:'bar',x:tKeys,y:tKeys.map(k=>trendMap.get(k).dec),name:'减持记录数',marker:{color:GREEN},opacity:.85},
    {type:'scatter',mode:'lines',x:tKeys,y:tKeys.map(k=>+(trendMap.get(k).net/1e4).toFixed(4)),name:'估算净额(亿元,右轴)',yaxis:'y2',line:{color:BLUE,width:2}}
  ],lay({height:380,barmode:'group',
    xaxis:{type:'date',tickformat:'%Y-%m-%d',hoverformat:'%Y-%m-%d',gridcolor:GRID},
    yaxis:{title:'记录数',gridcolor:GRID},
    yaxis2:{title:'亿元',overlaying:'y',side:'right',showgrid:false,zeroline:false}}),CFG);

  // 板块表（始终展示全板块/行业/概念供用户点选切换）
  recomputeGgcgBoards();

  // 个股 Top15
  const sArr=Array.from(sAgg.entries()).map(([si,v])=>({label:`${D.stocks[si][1]}(${D.stocks[si][0]})`,...v}));
  hbar('sInc', sArr.filter(x=>x.net>0).sort((a,b)=>b.net-a.net).slice(0,15).map(x=>({
    label:x.label,v:x.net,tip:`${x.label}<br>估算净额 ${fmt(x.net,0)} 万元<br>记录 ${x.n} 条 (增${x.inc}/减${x.n-x.inc})`
  })), RED);
  hbar('sDec', sArr.filter(x=>x.net<0).sort((a,b)=>a.net-b.net).slice(0,15).map(x=>({
    label:x.label,v:x.net,tip:`${x.label}<br>估算净额 ${fmt(x.net,0)} 万元<br>记录 ${x.n} 条 (增${x.inc}/减${x.n-x.inc})`
  })), GREEN);

  const hFmt=hm=>Array.from(hm.entries()).sort((a,b)=>b[1].amt-a[1].amt).slice(0,15).map(([hi,v])=>{
    const nm=D.holders[hi];
    return {label:nm.length<=20?nm:nm.slice(0,19)+'…',v:v.amt,tip:`${esc(nm)}<br>估算金额 ${fmt(v.amt,0)} 万元<br>记录 ${v.n} 条`};
  });
  hbar('hInc',hFmt(hIncAgg),RED); hbar('hDec',hFmt(hDecAgg),GREEN);

  const gl=lay({barmode:'group',height:330,xaxis:{gridcolor:GRID},yaxis:{gridcolor:GRID}});
  Plotly.react('tAmt',[
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.ia),name:'增持',marker:{color:RED}},
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.da),name:'减持',marker:{color:GREEN}}
  ],gl,CFG);
  Plotly.react('tCnt',[
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.in),name:'增持',marker:{color:RED}},
    {type:'bar',x:D.types,y:typeAgg.map(x=>x.dn),name:'减持',marker:{color:GREEN}}
  ],gl,CFG);

  const rx=Array.from({length:40},(_,i)=>+(i*0.25+0.125).toFixed(3));
  Plotly.react('ratio',[
    {type:'bar',x:rx,y:bBins,name:'增持',marker:{color:RED},opacity:.7},
    {type:'bar',x:rx,y:bDecBins,name:'减持',marker:{color:GREEN},opacity:.7}
  ],lay({height:300,barmode:'overlay',xaxis:{title:'占总股本比例(%)',gridcolor:GRID},yaxis:{title:'记录数',gridcolor:GRID}}),CFG);

  filterDetail();
}

function recomputeGgcgBoards(){
  if(!D.boards.length){ $('boardSection').style.display='none'; return; }
  $('boardSection').style.display='';
  bRowsAll=[];
  for(let bi=0;bi<D.boards.length;bi++){
    const b=D.boards[bi], cat=D.cats[b[2]]||'';
    if(gCat && cat!==gCat) continue;
    let incAmt=0, decAmt=0, incN=0, decN=0, hitCnt=0, incStocks=0, decStocks=0;
    for(const si of b[5]){
      const sa=stockAggAll.get(si); if(!sa) continue;
      hitCnt++; incAmt+=sa.incAmt; decAmt+=sa.decAmt; incN+=sa.inc; decN+=(sa.n-sa.inc);
      if(sa.net>0) incStocks++; else if(sa.net<0) decStocks++;
    }
    const net=incAmt-decAmt, totalCnt=b[3]||0;
    bRowsAll.push({bi,code:b[0],name:b[1],cat,totalCnt,hitCnt,hitPct:totalCnt?(hitCnt/totalCnt*100):0,
      incN,decN,recN:incN+decN,incAmt,decAmt,net,incStocks,decStocks,avgFp:b[4]});
  }
  const activeB=bRowsAll.filter(x=>x.recN>0);
  hbar('bInc', activeB.filter(x=>x.net>0).sort((a,b)=>b.net-a.net).slice(0,15).map(x=>({
    label:`${x.name}(${x.cat})`,v:x.net,
    tip:`${x.name} [${x.cat}]<br>估算净额 ${fmt(x.net,0)} 万元<br>涉及 ${x.hitCnt}/${x.totalCnt} 股 · 记录 ${x.recN} 条`
  })), RED);
  hbar('bDec', activeB.filter(x=>x.net<0).sort((a,b)=>a.net-b.net).slice(0,15).map(x=>({
    label:`${x.name}(${x.cat})`,v:x.net,
    tip:`${x.name} [${x.cat}]<br>估算净额 ${fmt(x.net,0)} 万元<br>涉及 ${x.hitCnt}/${x.totalCnt} 股 · 记录 ${x.recN} 条`
  })), GREEN);
  renderBoardTable();
}
const BHEAD=[
  ['板块名称','name'],['类别','cat'],['成分股','totalCnt'],['涉及股数','hitCnt'],['涉及占比%','hitPct'],
  ['总记录','recN'],['增持/减持','incN'],['估算净额(万)','net'],['增持额(万)','incAmt'],['减持额(万)','decAmt'],
  ['净增/净减股','incStocks'],['基金持股%','avgFp']
];
function drawBHead(){
  $('bthead').innerHTML=BHEAD.map(([t,k])=>`<th data-bk="${k}">${t}${bSortKey===k?(bSortAsc?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#bthead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.bk; bSortAsc=(bSortKey===k)?!bSortAsc:false; bSortKey=k; bPage=1; drawBHead(); renderBoardTable();
  });
}
function getFilteredBoards(){
  const q=$('bq').value.trim().toLowerCase();
  const rows=bRowsAll.filter(r=>!q || r.name.toLowerCase().includes(q) || r.code.toLowerCase().includes(q));
  rows.sort((a,b)=>{
    const va=a[bSortKey], vb=b[bSortKey];
    if(va==null && vb==null) return 0; if(va==null) return 1; if(vb==null) return -1;
    return typeof va==='string' ? (bSortAsc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh')) : (bSortAsc?va-vb:vb-va);
  });
  return rows;
}
function renderBoardTable(){
  const rows=getFilteredBoards(), szVal=$('bsz').value;
  const ps=szVal==='all'?Math.max(1,rows.length):Number(szVal);
  bPages=Math.max(1,Math.ceil(rows.length/ps)); bPage=Math.min(Math.max(1,bPage),bPages);
  $('btbody').innerHTML=rows.slice((bPage-1)*ps,bPage*ps).map(r=>`<tr class="clickable${gBoard===r.bi?' sel':''}" data-bi="${r.bi}">
    <td><b>${esc(r.name)}</b> <span class="sub">${esc(r.code)}</span></td><td>${esc(r.cat)}</td>
    <td class="n">${r.totalCnt}</td><td class="n">${r.hitCnt}</td><td class="n">${fmt(r.hitPct,1)}%</td>
    <td class="n">${r.recN}</td><td class="n"><span class="inc">${r.incN}</span> / <span class="dec">${r.decN}</span></td>
    <td class="n ${r.net>0?'inc':(r.net<0?'dec':'')}">${r.net>0?'+':''}${fmt(r.net,1)}</td>
    <td class="n">${fmt(r.incAmt,1)}</td><td class="n">${fmt(r.decAmt,1)}</td>
    <td class="n"><span class="inc">${r.incStocks}</span> / <span class="dec">${r.decStocks}</span></td>
    <td class="n">${r.avgFp!=null?fmt(r.avgFp,2)+'%':'—'}</td></tr>`).join('');
  $('bpinfo').textContent=`第 ${bPage} / ${bPages} 页 · 共 ${fmt(rows.length)} 个板块`;
  $('bp0').disabled=$('bp1').disabled=(bPage<=1); $('bp2').disabled=$('bp3').disabled=(bPage>=bPages);
}
$('bq').oninput=()=>{bPage=1;renderBoardTable();};
$('bsz').onchange=()=>{bPage=1;renderBoardTable();};
$('bp0').onclick=()=>{bPage=1;renderBoardTable();}; $('bp1').onclick=()=>{bPage=Math.max(1,bPage-1);renderBoardTable();};
$('bp2').onclick=()=>{bPage=Math.min(bPages,bPage+1);renderBoardTable();}; $('bp3').onclick=()=>{bPage=bPages;renderBoardTable();};
$('btbody').onclick=e=>{ const tr=e.target.closest('tr[data-bi]'); if(tr) setGlobalBoard(Number(tr.dataset.bi),'detailCard'); };

// Tab 1 明细表
const HEAD=[
  ['公告日','date'],['代码','code'],['名称','name'],['所属板块','boards'],['股东','holder'],
  ['类型','type'],['方向','direction'],['变动数量(股)','qty'],['占总股本%','pct_total'],
  ['估算金额(万)','amt'],['变动后占总股本%','after_pct_total']
];
function drawHead(){
  $('thead').innerHTML=HEAD.map(([t,k])=>`<th data-k="${k}">${t}${sortKey===k?(sortOrder==='asc'?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#thead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.k; if(k==='boards') return;
    sortOrder=(sortKey===k&&sortOrder==='desc')?'asc':'desc'; sortKey=k; page=1; drawHead(); filterDetail();
  });
}
function rowField(ri, key){
  const r=D.rows[ri];
  if(key==='date') return r[0]; if(key==='code') return D.stocks[r[1]][0]; if(key==='name') return D.stocks[r[1]][1];
  if(key==='holder') return D.holders[r[2]]; if(key==='type') return D.types[r[3]]; if(key==='direction') return r[4];
  if(key==='qty') return r[5]; if(key==='pct_total') return r[6]; if(key==='amt') return r[7]; if(key==='after_pct_total') return r[8];
  return 0;
}
function filterDetail(){
  const q=$('q').value.trim().toLowerCase(), dir=$('d').value, tp=$('t').value;
  const tpIdx=tp===''?-1:D.types.indexOf(tp);
  dRowsAll=[];
  for(const ri of winIdx){
    const r=D.rows[ri];
    if(dir!=='' && r[4]!==Number(dir)) continue;
    if(tpIdx!==-1 && r[3]!==tpIdx) continue;
    const st=D.stocks[r[1]];
    if(gBoard!==-1 && !st[2].includes(gBoard)) continue;
    if(q){
      const match=st[0].toLowerCase().includes(q) || st[1].toLowerCase().includes(q) ||
        D.holders[r[2]].toLowerCase().includes(q) || st[2].some(bi=>D.boards[bi][1].toLowerCase().includes(q));
      if(!match) continue;
    }
    dRowsAll.push(ri);
  }
  const asc=sortOrder==='asc';
  dRowsAll.sort((ia,ib)=>{
    const va=rowField(ia,sortKey), vb=rowField(ib,sortKey);
    if(va==null && vb==null) return 0; if(va==null) return 1; if(vb==null) return -1;
    return typeof va==='string' ? (asc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh')) : (asc?va-vb:vb-va);
  });
  renderDetail();
}
function rowHtml(ri){
  const r=D.rows[ri], st=D.stocks[r[1]];
  const bTags=st[2].slice(0,3).map(bi=>`<span class="tag" data-jump="${bi}">${esc(D.boards[bi][1])}</span>`).join('')+
    (st[2].length>3?`<span class="sub">+${st[2].length-3}</span>`:'');
  return `<tr><td>${D.dates[r[0]]}</td><td>${st[0]}</td><td>${esc(st[1])}</td><td>${bTags||'<span class="sub">—</span>'}</td>
    <td>${esc(D.holders[r[2]])}</td><td>${esc(D.types[r[3]])}</td>
    <td class="${r[4]===1?'inc':'dec'}">${r[4]===1?'增持':'减持'}</td>
    <td class="n">${fmt(r[5],0)}</td><td class="n">${fmt(r[6],3)}</td>
    <td class="n">${fmt(r[7],1)}</td><td class="n">${fmt(r[8],2)}</td></tr>`;
}
function renderDetail(){
  const szVal=$('sz').value, total=dRowsAll.length;
  if(szVal==='all'){
    pages=1; page=1;
    const initEnd=Math.min(total, ALL_CHUNK);
    $('tbody').innerHTML=dRowsAll.slice(0,initEnd).map(rowHtml).join('');
    dRendered=initEnd; updateAllLoadBar(total);
    $('pinfo').textContent=`全部模式 · 已加载 ${fmt(dRendered)} / ${fmt(total)} 条`;
    $('p0').disabled=$('p1').disabled=$('p2').disabled=$('p3').disabled=true;
    $('jumpBox').style.display='none'; $('dtw').scrollTop=0;
  } else {
    const ps=Number(szVal);
    pages=Math.max(1,Math.ceil(total/ps)); page=Math.min(Math.max(1,page),pages);
    const sub=dRowsAll.slice((page-1)*ps,page*ps);
    $('tbody').innerHTML=sub.map(rowHtml).join(''); dRendered=sub.length;
    $('dLoadBar').style.display='none';
    $('pinfo').textContent=`第 ${page} / ${pages} 页 · 共 ${fmt(total)} 条`;
    $('p0').disabled=$('p1').disabled=(page<=1); $('p2').disabled=$('p3').disabled=(page>=pages);
    $('jumpBox').style.display=''; $('pjump').max=pages;
  }
}
function updateAllLoadBar(total){
  const bar=$('dLoadBar');
  if($('sz').value!=='all' || dRendered>=total){
    if(total>0 && $('sz').value==='all'){ bar.style.display=''; bar.innerHTML=`已显示全部 ${fmt(total)} 条匹配记录`; }
    else bar.style.display='none';
    return;
  }
  bar.style.display='';
  bar.innerHTML=`已渲染 ${fmt(dRendered)} / ${fmt(total)} 条 · 向下滚动自动加载 · <button id="loadAllNow" style="padding:2px 8px;font-size:12px">立即渲染全部</button>`;
  $('loadAllNow').onclick=()=>{
    $('tbody').insertAdjacentHTML('beforeend', dRowsAll.slice(dRendered).map(rowHtml).join(''));
    dRendered=total; $('pinfo').textContent=`全部模式 · 已加载 ${fmt(dRendered)} / ${fmt(total)} 条`; updateAllLoadBar(total);
  };
}
$('dtw').onscroll=()=>{
  if($('sz').value!=='all' || dRendered>=dRowsAll.length) return;
  const el=$('dtw');
  if(el.scrollTop+el.clientHeight>=el.scrollHeight-80){
    const nextEnd=Math.min(dRowsAll.length, dRendered+ALL_CHUNK);
    $('tbody').insertAdjacentHTML('beforeend', dRowsAll.slice(dRendered,nextEnd).map(rowHtml).join(''));
    dRendered=nextEnd; $('pinfo').textContent=`全部模式 · 已加载 ${fmt(dRendered)} / ${fmt(dRowsAll.length)} 条`; updateAllLoadBar(dRowsAll.length);
  }
};
$('tbody').onclick=e=>{ const t=e.target.closest('[data-jump]'); if(t) setGlobalBoard(Number(t.dataset.jump)); };
$('p0').onclick=()=>{page=1;renderDetail();}; $('p1').onclick=()=>{page=Math.max(1,page-1);renderDetail();};
$('p2').onclick=()=>{page=Math.min(pages,page+1);renderDetail();}; $('p3').onclick=()=>{page=pages;renderDetail();};
$('pgo').onclick=()=>{const v=Number($('pjump').value); if(v>=1){page=Math.min(pages,Math.floor(v));renderDetail();}};
let tm; $('q').oninput=()=>{clearTimeout(tm);tm=setTimeout(()=>{page=1;filterDetail();},220);};
['d','t'].forEach(i=>$(i).onchange=()=>{page=1;filterDetail();});
$('sz').onchange=()=>{page=1;renderDetail();};

/* ==================== Tab 2: 上市公司股份回购 ==================== */
function renderTabRp(){
  const rp=D.rp;
  if(!rp || !rp.rows || !rp.rows.length){
    $('rpKpis').innerHTML='<div class="kpi"><div class="kl">提示</div><div class="kv">暂无回购数据</div></div>';
    return;
  }
  let doneAmt=0, doingN=0, doneN=0, recN=0;
  const stockSet=new Set(), sAgg=new Map(), trendMap=new Map();
  const gran=getGran();
  const stAgg=rp.statuses.map(()=>({amt:0,n:0}));

  for(const ri of rpWinIdx){
    const r=rp.rows[ri], si=r[1];
    if(!stockInBoard(si)) continue;
    const dStr=rp.dates[r[0]], stIdx=r[2], stName=rp.statuses[stIdx]||'', amt=r[5]||0;
    recN++; stockSet.add(si); doneAmt+=amt;
    if(stName==='实施中') doingN++; else if(stName==='完成实施') doneN++;
    const bk=getBucketKey(dStr, gran);
    let tb=trendMap.get(bk); if(!tb){ tb={n:0,amt:0}; trendMap.set(bk,tb); }
    tb.n++; tb.amt+=amt;
    stAgg[stIdx].amt+=amt; stAgg[stIdx].n++;
    if(amt>0){ let sa=sAgg.get(si); if(!sa){sa={amt:0,n:0};sAgg.set(si,sa);} sa.amt+=amt; sa.n++; }
  }
  $('rpKpis').innerHTML=
    kpiHtml('回购公告记录',fmt(recN))+
    kpiHtml('涉及公司数',fmt(stockSet.size))+
    kpiHtml('已回购金额(亿元)',fmt(doneAmt/1e4,2),AMBER)+
    kpiHtml('实施中 / 已完成',`${fmt(doingN)} / ${fmt(doneN)}`,BLUE);

  const tKeys=Array.from(trendMap.keys()).sort();
  $('rpTrendTitle').textContent=`股份回购趋势 (按${gran}汇总)`;
  Plotly.react('rpTrend',[
    {type:'bar',x:tKeys,y:tKeys.map(k=>trendMap.get(k).n),name:'回购公告数',marker:{color:BLUE},opacity:.8},
    {type:'scatter',mode:'lines+markers',x:tKeys,y:tKeys.map(k=>+(trendMap.get(k).amt/1e4).toFixed(4)),name:'已回购金额(亿元,右轴)',yaxis:'y2',line:{color:AMBER,width:2}}
  ],lay({height:340,
    xaxis:{type:'date',tickformat:'%Y-%m-%d',hoverformat:'%Y-%m-%d',gridcolor:GRID},
    yaxis:{title:'公告数',gridcolor:GRID},
    yaxis2:{title:'亿元',overlaying:'y',side:'right',showgrid:false,zeroline:false}}),CFG);

  // 板块回购汇总
  recomputeRpBoards();

  hbar('rpStockTop', Array.from(sAgg.entries()).sort((a,b)=>b[1].amt-a[1].amt).slice(0,15).map(([si,v])=>({
    label:`${D.stocks[si][1]}(${D.stocks[si][0]})`,v:v.amt,
    tip:`${D.stocks[si][1]}(${D.stocks[si][0]})<br>已回购 ${fmt(v.amt,1)} 万元<br>记录 ${v.n} 条`
  })), AMBER);

  const sl=lay({height:300,xaxis:{gridcolor:GRID},yaxis:{gridcolor:GRID},showlegend:false});
  Plotly.react('rpStAmt',[{type:'bar',x:rp.statuses,y:stAgg.map(x=>x.amt),marker:{color:AMBER}}],sl,CFG);
  Plotly.react('rpStCnt',[{type:'bar',x:rp.statuses,y:stAgg.map(x=>x.n),marker:{color:BLUE}}],sl,CFG);

  filterRepurchase();
}

function recomputeRpBoards(){
  if(!D.boards.length){ $('rpBoardSection').style.display='none'; return; }
  $('rpBoardSection').style.display='';
  rpbRowsAll=[];
  for(let bi=0;bi<D.boards.length;bi++){
    const b=D.boards[bi], cat=D.cats[b[2]]||'';
    if(gCat && cat!==gCat) continue;
    let amt=0, hit=0, recN=0, doing=0, done=0;
    for(const si of b[5]){
      const ra=rpStockAggAll.get(si); if(!ra) continue;
      hit++; amt+=ra.amt; recN+=ra.n; doing+=ra.doing; done+=ra.done;
    }
    const totalCnt=b[3]||0;
    rpbRowsAll.push({bi,code:b[0],name:b[1],cat,totalCnt,hit,hitPct:totalCnt?(hit/totalCnt*100):0,recN,doing,done,amt});
  }
  hbar('rpBoardTop', rpbRowsAll.filter(x=>x.amt>0).sort((a,b)=>b.amt-a.amt).slice(0,15).map(x=>({
    label:`${x.name}(${x.cat})`,v:x.amt,
    tip:`${x.name} [${x.cat}]<br>已回购 ${fmt(x.amt,1)} 万元<br>涉及 ${x.hit}/${x.totalCnt} 股 · 记录 ${x.recN} 条`
  })), BLUE);
  renderRpBoardTable();
}
const RPB_HEAD=[
  ['板块名称','name'],['类别','cat'],['成分股','totalCnt'],['回购股数','hit'],['覆盖占比%','hitPct'],
  ['公告记录','recN'],['实施中','doing'],['已完成','done'],['已回购金额(万)','amt']
];
function drawRpbHead(){
  $('rpbthead').innerHTML=RPB_HEAD.map(([t,k])=>`<th data-rbk="${k}">${t}${rpbSortKey===k?(rpbSortAsc?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#rpbthead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.rbk; rpbSortAsc=(rpbSortKey===k)?!rpbSortAsc:false; rpbSortKey=k; rpbPage=1; drawRpbHead(); renderRpBoardTable();
  });
}
function getFilteredRpBoards(){
  const q=$('rpbq').value.trim().toLowerCase();
  const rows=rpbRowsAll.filter(r=>!q || r.name.toLowerCase().includes(q) || r.code.toLowerCase().includes(q));
  rows.sort((a,b)=>{
    const va=a[rpbSortKey], vb=b[rpbSortKey];
    if(va==null && vb==null) return 0; if(va==null) return 1; if(vb==null) return -1;
    return typeof va==='string' ? (rpbSortAsc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh')) : (rpbSortAsc?va-vb:vb-va);
  });
  return rows;
}
function renderRpBoardTable(){
  const rows=getFilteredRpBoards(), szVal=$('rpbsz').value;
  const ps=szVal==='all'?Math.max(1,rows.length):Number(szVal);
  rpbPages=Math.max(1,Math.ceil(rows.length/ps)); rpbPage=Math.min(Math.max(1,rpbPage),rpbPages);
  $('rpbtbody').innerHTML=rows.slice((rpbPage-1)*ps,rpbPage*ps).map(r=>`<tr class="clickable${gBoard===r.bi?' sel':''}" data-bi="${r.bi}">
    <td><b>${esc(r.name)}</b> <span class="sub">${esc(r.code)}</span></td><td>${esc(r.cat)}</td>
    <td class="n">${r.totalCnt}</td><td class="n">${r.hit}</td><td class="n">${fmt(r.hitPct,1)}%</td>
    <td class="n">${r.recN}</td><td class="n inc">${r.doing}</td><td class="n dec">${r.done}</td>
    <td class="n rp"><b>${fmt(r.amt,1)}</b></td></tr>`).join('');
  $('rpbpinfo').textContent=`第 ${rpbPage} / ${rpbPages} 页 · 共 ${fmt(rows.length)} 个板块`;
  $('rpbp0').disabled=$('rpbp1').disabled=(rpbPage<=1); $('rpbp2').disabled=$('rpbp3').disabled=(rpbPage>=rpbPages);
}
$('rpbq').oninput=()=>{rpbPage=1;renderRpBoardTable();};
$('rpbsz').onchange=()=>{rpbPage=1;renderRpBoardTable();};
$('rpbp0').onclick=()=>{rpbPage=1;renderRpBoardTable();}; $('rpbp1').onclick=()=>{rpbPage=Math.max(1,rpbPage-1);renderRpBoardTable();};
$('rpbp2').onclick=()=>{rpbPage=Math.min(rpbPages,rpbPage+1);renderRpBoardTable();}; $('rpbp3').onclick=()=>{rpbPage=rpbPages;renderRpBoardTable();};
$('rpbtbody').onclick=e=>{ const tr=e.target.closest('tr[data-bi]'); if(tr) setGlobalBoard(Number(tr.dataset.bi),'rpDetailCard'); };

// Tab 2 回购明细表
const RP_HEAD=[
  ['最新公告日','date'],['回购起始日','start_date'],['代码','code'],['名称','name'],
  ['所属板块','boards'],['实施进度','status'],['已回购金额(万)','done_amt'],
  ['已回购股数','done_qty'],['回购价区间(元)','done_px'],['计划金额上限(万)','plan_max'],
  ['计划价格上限(元)','plan_px'],['占总股本上限%','pct_max']
];
function drawRpHead(){
  $('rpthead').innerHTML=RP_HEAD.map(([t,k])=>`<th data-rk="${k}">${t}${rpSortKey===k?(rpSortAsc?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#rpthead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.rk; if(k==='boards'||k==='done_px') return;
    rpSortAsc=(rpSortKey===k)?!rpSortAsc:false; rpSortKey=k; rpPage=1; drawRpHead(); filterRepurchase();
  });
}
function rpField(ri,key){
  const r=D.rp.rows[ri];
  if(key==='date') return r[0]; if(key==='start_date') return r[3]; if(key==='code') return D.stocks[r[1]][0];
  if(key==='name') return D.stocks[r[1]][1]; if(key==='status') return D.rp.statuses[r[2]]||'';
  if(key==='done_amt') return r[5]; if(key==='done_qty') return r[4]; if(key==='plan_max') return r[7];
  if(key==='plan_px') return r[11]; if(key==='pct_max') return r[10]; return 0;
}
function filterRepurchase(){
  const rp=D.rp; if(!rp||!rp.rows) return;
  const q=$('rpq').value.trim().toLowerCase(), stf=$('rpStatus').value;
  const stIdx=stf===''?-1:Number(stf);
  rpRowsAll=[];
  for(const ri of rpWinIdx){
    const r=rp.rows[ri];
    if(stIdx!==-1 && r[2]!==stIdx) continue;
    const st=D.stocks[r[1]];
    if(gBoard!==-1 && !st[2].includes(gBoard)) continue;
    if(q){
      const hit=st[0].toLowerCase().includes(q) || st[1].toLowerCase().includes(q) ||
        st[2].some(bi=>D.boards[bi][1].toLowerCase().includes(q));
      if(!hit) continue;
    }
    rpRowsAll.push(ri);
  }
  rpRowsAll.sort((ia,ib)=>{
    const va=rpField(ia,rpSortKey), vb=rpField(ib,rpSortKey);
    if(va==null && vb==null) return 0; if(va==null) return 1; if(vb==null) return -1;
    return typeof va==='string' ? (rpSortAsc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh')) : (rpSortAsc?va-vb:vb-va);
  });
  renderRepurchaseTable();
}
function renderRepurchaseTable(){
  const rp=D.rp, szVal=$('rpsz').value;
  const ps=szVal==='all'?Math.max(1,rpRowsAll.length):Number(szVal);
  rpPages=Math.max(1,Math.ceil(rpRowsAll.length/ps)); rpPage=Math.min(Math.max(1,rpPage),rpPages);
  $('rptbody').innerHTML=rpRowsAll.slice((rpPage-1)*ps,rpPage*ps).map(ri=>{
    const r=rp.rows[ri], st=D.stocks[r[1]], stName=rp.statuses[r[2]]||'';
    const bTags=st[2].slice(0,2).map(bi=>`<span class="tag" data-rpjump="${bi}">${esc(D.boards[bi][1])}</span>`).join('')+
      (st[2].length>2?`<span class="sub">+${st[2].length-2}</span>`:'');
    const pxStr=(r[8]!=null&&r[9]!=null)?`${fmt(r[8],2)} ~ ${fmt(r[9],2)}`:(r[8]!=null?fmt(r[8],2):'—');
    const cls=stName==='实施中'?'inc':(stName==='完成实施'?'dec':'');
    return `<tr><td>${rp.dates[r[0]]}</td><td>${esc(r[3]||'—')}</td><td>${st[0]}</td><td>${esc(st[1])}</td>
      <td>${bTags||'<span class="sub">—</span>'}</td><td class="${cls}">${esc(stName)}</td>
      <td class="n">${r[5]!=null?fmt(r[5],1):'—'}</td><td class="n">${r[4]!=null?fmt(r[4],0):'—'}</td>
      <td class="n">${pxStr}</td><td class="n">${r[7]!=null?fmt(r[7],1):'—'}</td>
      <td class="n">${r[11]!=null?fmt(r[11],2):'—'}</td><td class="n">${r[10]!=null?fmt(r[10],3):'—'}</td></tr>`;
  }).join('');
  $('rppinfo').textContent=`第 ${rpPage} / ${rpPages} 页 · 共 ${fmt(rpRowsAll.length)} 条`;
  $('rpp0').disabled=$('rpp1').disabled=(rpPage<=1); $('rpp2').disabled=$('rpp3').disabled=(rpPage>=rpPages);
}
let rptm; $('rpq').oninput=()=>{clearTimeout(rptm);rptm=setTimeout(()=>{rpPage=1;filterRepurchase();},220);};
$('rpStatus').onchange=()=>{rpPage=1;filterRepurchase();};
$('rpsz').onchange=()=>{rpPage=1;renderRepurchaseTable();};
$('rpp0').onclick=()=>{rpPage=1;renderRepurchaseTable();}; $('rpp1').onclick=()=>{rpPage=Math.max(1,rpPage-1);renderRepurchaseTable();};
$('rpp2').onclick=()=>{rpPage=Math.min(rpPages,rpPage+1);renderRepurchaseTable();}; $('rpp3').onclick=()=>{rpPage=rpPages;renderRepurchaseTable();};
$('rptbody').onclick=e=>{ const t=e.target.closest('[data-rpjump]'); if(t) setGlobalBoard(Number(t.dataset.rpjump)); };

/* ==================== Tab 3: 增减持 + 回购全景 ==================== */
function renderTabAll(){
  const allS=new Set([...stockAggAll.keys(), ...rpStockAggAll.keys()]);
  let gNet=0, rpAmt=0, cntAll=0, rpOnly=0;
  const sList=[];
  for(const si of allS){
    if(!stockInBoard(si)) continue;
    const ga=stockAggAll.get(si), ra=rpStockAggAll.get(si);
    const incAmt=ga?ga.incAmt:0, decAmt=ga?ga.decAmt:0, net=ga?ga.net:0, rep=ra?ra.amt:0;
    const comb=net+rep;
    gNet+=net; rpAmt+=rep; cntAll++;
    if(!ga && ra) rpOnly++;
    const tag = (ga && ra)?'both':(ra?'rp_only':'ggcg_only');
    sList.push({
      si, code:D.stocks[si][0], name:D.stocks[si][1], tag,
      incAmt, decAmt, net, rep, comb,
      rpSt: ra ? Array.from(ra.statuses).join('/') : ''
    });
  }
  const combTotal=gNet+rpAmt;
  $('allKpis').innerHTML=
    kpiHtml('股东估算净额(亿元)',(gNet>=0?'+':'')+fmt(gNet/1e4,2),gNet>=0?RED:GREEN)+
    kpiHtml('公司已回购(亿元)',fmt(rpAmt/1e4,2),AMBER)+
    kpiHtml('综合净流入(亿元)',(combTotal>=0?'+':'')+fmt(combTotal/1e4,2),combTotal>=0?RED:GREEN)+
    kpiHtml('涉及股票数(合并)',fmt(cntAll))+
    kpiHtml('仅回购无增减持家数',fmt(rpOnly),BLUE);

  // 板块综合
  abRowsAll=[];
  for(let bi=0;bi<D.boards.length;bi++){
    const b=D.boards[bi], cat=D.cats[b[2]]||'';
    if(gCat && cat!==gCat) continue;
    let incAmt=0, decAmt=0, net=0, rep=0, hit=0;
    for(const si of b[5]){
      const ga=stockAggAll.get(si), ra=rpStockAggAll.get(si);
      if(!ga && !ra) continue;
      hit++;
      if(ga){ incAmt+=ga.incAmt; decAmt+=ga.decAmt; net+=ga.net; }
      if(ra){ rep+=ra.amt; }
    }
    abRowsAll.push({bi,code:b[0],name:b[1],cat,totalCnt:b[3]||0,hit,incAmt,decAmt,net,rep,comb:net+rep});
  }
  const topB=abRowsAll.filter(x=>x.comb>0).sort((a,b)=>b.comb-a.comb).slice(0,15).reverse();
  Plotly.react('allBTop',[
    {type:'bar',orientation:'h',y:topB.map(x=>`${x.name}(${x.cat})`),x:topB.map(x=>x.net),name:'股东净额(万)',marker:{color:BLUE}},
    {type:'bar',orientation:'h',y:topB.map(x=>`${x.name}(${x.cat})`),x:topB.map(x=>x.rep),name:'公司回购(万)',marker:{color:AMBER}}
  ],lay({barmode:'relative',height:430,margin:{l:10,r:20,t:10,b:40},xaxis:{gridcolor:GRID},yaxis:{automargin:true}}),CFG);

  const topS=sList.filter(x=>x.comb>0).sort((a,b)=>b.comb-a.comb).slice(0,15).reverse();
  Plotly.react('allSTop',[
    {type:'bar',orientation:'h',y:topS.map(x=>`${x.name}(${x.code})`),x:topS.map(x=>x.net),name:'股东净额(万)',marker:{color:BLUE}},
    {type:'bar',orientation:'h',y:topS.map(x=>`${x.name}(${x.code})`),x:topS.map(x=>x.rep),name:'公司回购(万)',marker:{color:AMBER}}
  ],lay({barmode:'relative',height:430,margin:{l:10,r:20,t:10,b:40},xaxis:{gridcolor:GRID},yaxis:{automargin:true}}),CFG);

  renderAllBoardTable();
  asRowsAll=sList;
  renderAllStockTable();
}
const AB_HEAD=[
  ['板块名称','name'],['类别','cat'],['成分股','totalCnt'],['涉及股数','hit'],
  ['股东增持(万)','incAmt'],['股东减持(万)','decAmt'],['股东净额(万)','net'],
  ['公司回购(万)','rep'],['综合净流入(万)','comb']
];
function drawAbHead(){
  $('abthead').innerHTML=AB_HEAD.map(([t,k])=>`<th data-abk="${k}">${t}${abSortKey===k?(abSortAsc?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#abthead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.abk; abSortAsc=(abSortKey===k)?!abSortAsc:false; abSortKey=k; abPage=1; drawAbHead(); renderAllBoardTable();
  });
}
function getFilteredAb(){
  const q=$('abq').value.trim().toLowerCase();
  const rows=abRowsAll.filter(r=>!q || r.name.toLowerCase().includes(q) || r.code.toLowerCase().includes(q));
  rows.sort((a,b)=>{
    const va=a[abSortKey], vb=b[abSortKey];
    return typeof va==='string' ? (abSortAsc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh')) : (abSortAsc?va-vb:vb-va);
  });
  return rows;
}
function renderAllBoardTable(){
  const rows=getFilteredAb(), szVal=$('absz').value;
  const ps=szVal==='all'?Math.max(1,rows.length):Number(szVal);
  abPages=Math.max(1,Math.ceil(rows.length/ps)); abPage=Math.min(Math.max(1,abPage),abPages);
  $('abtbody').innerHTML=rows.slice((abPage-1)*ps,abPage*ps).map(r=>`<tr class="clickable${gBoard===r.bi?' sel':''}" data-bi="${r.bi}">
    <td><b>${esc(r.name)}</b> <span class="sub">${esc(r.code)}</span></td><td>${esc(r.cat)}</td>
    <td class="n">${r.totalCnt}</td><td class="n">${r.hit}</td>
    <td class="n">${fmt(r.incAmt,1)}</td><td class="n">${fmt(r.decAmt,1)}</td>
    <td class="n ${r.net>0?'inc':(r.net<0?'dec':'')}">${r.net>0?'+':''}${fmt(r.net,1)}</td>
    <td class="n rp">${fmt(r.rep,1)}</td>
    <td class="n ${r.comb>0?'inc':(r.comb<0?'dec':'')}"><b>${r.comb>0?'+':''}${fmt(r.comb,1)}</b></td></tr>`).join('');
  $('abpinfo').textContent=`第 ${abPage} / ${abPages} 页 · 共 ${fmt(rows.length)} 个板块`;
  $('abp0').disabled=$('abp1').disabled=(abPage<=1); $('abp2').disabled=$('abp3').disabled=(abPage>=abPages);
}
$('abq').oninput=()=>{abPage=1;renderAllBoardTable();};
$('absz').onchange=()=>{abPage=1;renderAllBoardTable();};
$('abp0').onclick=()=>{abPage=1;renderAllBoardTable();}; $('abp1').onclick=()=>{abPage=Math.max(1,abPage-1);renderAllBoardTable();};
$('abp2').onclick=()=>{abPage=Math.min(abPages,abPage+1);renderAllBoardTable();}; $('abp3').onclick=()=>{abPage=abPages;renderAllBoardTable();};
$('abtbody').onclick=e=>{ const tr=e.target.closest('tr[data-bi]'); if(tr) setGlobalBoard(Number(tr.dataset.bi),'allStockCard'); };

const AS_HEAD=[
  ['代码','code'],['名称','name'],['所属板块','boards'],['股东增持(万)','incAmt'],['股东减持(万)','decAmt'],
  ['股东净额(万)','net'],['公司回购(万)','rep'],['综合净流入(万)','comb'],['回购进度','rpSt']
];
function drawAsHead(){
  $('asthead').innerHTML=AS_HEAD.map(([t,k])=>`<th data-ask="${k}">${t}${asSortKey===k?(asSortAsc?' ▲':' ▼'):''}</th>`).join('');
  document.querySelectorAll('#asthead th').forEach(th=>th.onclick=()=>{
    const k=th.dataset.ask; if(k==='boards') return;
    asSortAsc=(asSortKey===k)?!asSortAsc:false; asSortKey=k; asPage=1; drawAsHead(); renderAllStockTable();
  });
}
function getFilteredAs(){
  const q=$('asq').value.trim().toLowerCase(), tp=$('asType').value;
  const rows=asRowsAll.filter(r=>{
    if(tp && r.tag!==tp) return false;
    if(q){
      const hit=r.code.toLowerCase().includes(q) || r.name.toLowerCase().includes(q) ||
        D.stocks[r.si][2].some(bi=>D.boards[bi][1].toLowerCase().includes(q));
      if(!hit) return false;
    }
    return true;
  });
  rows.sort((a,b)=>{
    const va=a[asSortKey], vb=b[asSortKey];
    return typeof va==='string' ? (asSortAsc?va.localeCompare(vb,'zh'):vb.localeCompare(va,'zh')) : (asSortAsc?va-vb:vb-va);
  });
  return rows;
}
function renderAllStockTable(){
  const rows=getFilteredAs(), szVal=$('assz').value;
  const ps=szVal==='all'?Math.max(1,rows.length):Number(szVal);
  asPages=Math.max(1,Math.ceil(rows.length/ps)); asPage=Math.min(Math.max(1,asPage),asPages);
  $('astbody').innerHTML=rows.slice((asPage-1)*ps,asPage*ps).map(r=>{
    const bs=D.stocks[r.si][2];
    const bTags=bs.slice(0,2).map(bi=>`<span class="tag" data-asjump="${bi}">${esc(D.boards[bi][1])}</span>`).join('')+(bs.length>2?`<span class="sub">+${bs.length-2}</span>`:'');
    return `<tr><td>${r.code}</td><td><b>${esc(r.name)}</b></td><td>${bTags||'<span class="sub">—</span>'}</td>
      <td class="n">${r.incAmt?fmt(r.incAmt,1):'—'}</td><td class="n">${r.decAmt?fmt(r.decAmt,1):'—'}</td>
      <td class="n ${r.net>0?'inc':(r.net<0?'dec':'')}">${r.net?(r.net>0?'+':'')+fmt(r.net,1):'—'}</td>
      <td class="n rp">${r.rep?fmt(r.rep,1):'—'}</td>
      <td class="n ${r.comb>0?'inc':(r.comb<0?'dec':'')}"><b>${r.comb>0?'+':''}${fmt(r.comb,1)}</b></td>
      <td>${esc(r.rpSt||'—')}</td></tr>`;
  }).join('');
  $('aspinfo').textContent=`第 ${asPage} / ${asPages} 页 · 共 ${fmt(rows.length)} 只个股`;
  $('asp0').disabled=$('asp1').disabled=(asPage<=1); $('asp2').disabled=$('asp3').disabled=(asPage>=asPages);
}
let astm; $('asq').oninput=()=>{clearTimeout(astm);astm=setTimeout(()=>{asPage=1;renderAllStockTable();},200);};
$('asType').onchange=()=>{asPage=1;renderAllStockTable();};
$('assz').onchange=()=>{asPage=1;renderAllStockTable();};
$('asp0').onclick=()=>{asPage=1;renderAllStockTable();}; $('asp1').onclick=()=>{asPage=Math.max(1,asPage-1);renderAllStockTable();};
$('asp2').onclick=()=>{asPage=Math.min(asPages,asPage+1);renderAllStockTable();}; $('asp3').onclick=()=>{asPage=asPages;renderAllStockTable();};
$('astbody').onclick=e=>{ const t=e.target.closest('[data-asjump]'); if(t) setGlobalBoard(Number(t.dataset.asjump)); };

/* ---------- CSV 导出 ---------- */
function csvCell(v){ const s=String(v??''); return /[",\r\n]/.test(s)?`"${s.replaceAll('"','""')}"`:s; }
function downloadCsv(filename, header, rows){
  const lines=[header.map(csvCell).join(',')].concat(rows.map(r=>r.map(csvCell).join(',')));
  const blob=new Blob(['\ufeff'+lines.join('\r\n')],{type:'text/csv;charset=utf-8;'});
  const a=document.createElement('a'); a.href=URL.createObjectURL(blob); a.download=filename; a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
$('exp').onclick=()=>{
  const header=['公告日','代码','名称','所属板块','股东名称','股东类型','方向','变动数量(股)','占总股本比例(%)','估算金额(万元)','变动后占总股本比例(%)'];
  downloadCsv(`ggcg_detail_${start}_${end}.csv`, header, dRowsAll.map(ri=>{
    const r=D.rows[ri], st=D.stocks[r[1]];
    return [D.dates[r[0]],st[0],st[1],st[2].map(bi=>D.boards[bi][1]).join('|'),D.holders[r[2]],D.types[r[3]],r[4]===1?'增持':'减持',r[5]??'',r[6]??'',r[7]??'',r[8]??''];
  }));
};
$('bExp').onclick=()=>{
  const header=['板块代码','板块名称','板块类别','成分股数','涉及股数','涉及占比(%)','总记录数','增持记录','减持记录','估算净额(万元)','估算增持(万元)','估算减持(万元)','净增持家数','净减持家数','基金平均持股(%)'];
  downloadCsv(`ggcg_boards_${start}_${end}.csv`, header, getFilteredBoards().map(r=>[
    r.code,r.name,r.cat,r.totalCnt,r.hitCnt,r.hitPct.toFixed(2),r.recN,r.incN,r.decN,r.net.toFixed(2),r.incAmt.toFixed(2),r.decAmt.toFixed(2),r.incStocks,r.decStocks,r.avgFp??''
  ]));
};
$('rpbExp').onclick=()=>{
  const header=['板块代码','板块名称','板块类别','成分股数','回购股数','覆盖占比(%)','公告记录','实施中','已完成','已回购金额(万元)'];
  downloadCsv(`repurchase_boards_${start}_${end}.csv`, header, getFilteredRpBoards().map(r=>[
    r.code,r.name,r.cat,r.totalCnt,r.hit,r.hitPct.toFixed(2),r.recN,r.doing,r.done,r.amt.toFixed(2)
  ]));
};
$('rpExp').onclick=()=>{
  const rp=D.rp;
  const header=['最新公告日','回购起始日','代码','名称','所属板块','实施进度','已回购金额(万元)','已回购股数','已回购最低价(元)','已回购最高价(元)','计划金额下限(万元)','计划金额上限(万元)','计划价格上限(元)','占总股本上限(%)'];
  downloadCsv(`repurchase_detail_${start}_${end}.csv`, header, rpRowsAll.map(ri=>{
    const r=rp.rows[ri], st=D.stocks[r[1]];
    return [rp.dates[r[0]],r[3]||'',st[0],st[1],st[2].map(bi=>D.boards[bi][1]).join('|'),rp.statuses[r[2]]||'',r[5]??'',r[4]??'',r[8]??'',r[9]??'',r[6]??'',r[7]??'',r[11]??'',r[10]??''];
  }));
};
$('abExp').onclick=()=>{
  const header=['板块代码','板块名称','板块类别','成分股数','涉及股数','股东增持(万元)','股东减持(万元)','股东净额(万元)','公司回购(万元)','综合净流入(万元)'];
  downloadCsv(`combined_boards_${start}_${end}.csv`, header, getFilteredAb().map(r=>[
    r.code,r.name,r.cat,r.totalCnt,r.hit,r.incAmt.toFixed(2),r.decAmt.toFixed(2),r.net.toFixed(2),r.rep.toFixed(2),r.comb.toFixed(2)
  ]));
};
$('asExp').onclick=()=>{
  const header=['代码','名称','所属板块','股东增持(万元)','股东减持(万元)','股东净额(万元)','公司回购(万元)','综合净流入(万元)','回购进度'];
  downloadCsv(`combined_stocks_${start}_${end}.csv`, header, getFilteredAs().map(r=>[
    r.code,r.name,D.stocks[r.si][2].map(bi=>D.boards[bi][1]).join('|'),r.incAmt.toFixed(2),r.decAmt.toFixed(2),r.net.toFixed(2),r.rep.toFixed(2),r.comb.toFixed(2),r.rpSt
  ]));
};

/* ---------- 初始化 ---------- */
(async()=>{
  D=await decodePayload();
  const m=D.meta;
  $('metaLine').textContent=`增减持 ${fmt(m.rows)} 条（${m.min}~${m.max}，更新 ${m.cache_time}） · 股份回购 ${fmt(m.rp_rows||0)} 条（更新 ${m.rp_cache_time||'无'}） · 关联板块 ${m.boards_count} 个 · 变动数量单位「${m.unit}」`;
  $('s').min=$('e').min=m.min; $('s').max=$('e').max=m.max;
  $('t').innerHTML='<option value="">全部类型</option>'+D.types.map(t=>`<option value="${esc(t)}">${esc(t)}</option>`).join('');
  if(D.rp && D.rp.statuses){
    $('rpStatus').innerHTML='<option value="">全部进度</option>'+D.rp.statuses.map((s,i)=>`<option value="${i}">${esc(s)}</option>`).join('');
    $('rpMetaLine').textContent=m.rp_rows?`更新 ${m.rp_cache_time} · 全库 ${fmt(m.rp_rows)} 条 · 最新公告 ${m.rp_min} ~ ${m.rp_max}`:'';
  }
  populateBoardSelect();
  drawBHead(); drawHead(); drawRpbHead(); drawRpHead(); drawAbHead(); drawAsHead();
  preset('3m');
})();
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="股东/高管增减持与板块联动静态看板生成器")
    ap.add_argument("--cache", default=str(DEFAULT_CACHE), help="缓存文件路径（支持 .parquet / .pkl / .csv）")
    ap.add_argument("--rp-cache", default=str(DEFAULT_RP_CACHE), help="股票回购缓存文件路径")
    ap.add_argument("--boards", default=None, help="ztjj_board_stocks.csv 路径")
    ap.add_argument("--out", default=str(DEFAULT_HTML), help="输出 HTML 路径")
    ap.add_argument("--refresh", action="store_true", help="强制重新下载")
    ap.add_argument("--qty-unit", type=int, default=None, help="变动数量单位: 1=股, 10000=万股")
    ap.add_argument("--plotly-js", default="./plotly.min.js", help="Plotly JS 路径或 CDN URL")
    ap.add_argument("--offline", action="store_true", help="仅读取本地缓存离线重建 HTML")
    ap.add_argument("--demo", action="store_true", help="使用合成数据离线验证页面生成")
    args = ap.parse_args()

    cache_path = Path(args.cache).resolve()
    rp_cache_path = Path(args.rp_cache).resolve()
    out_path = Path(args.out).resolve()
    board_csv = resolve_board_csv(args.boards)
    members = load_board_members(board_csv)
    if members is not None:
        print(f"[板块] 加载 {board_csv} ({members['板块名称'].nunique()} 板块 / {members['股票代码'].nunique()} 只个股)")
    else:
        print("[提示] 未找到 ztjj_board_stocks.csv，跳过板块联动分析。")

    raw, cache_time = load_raw_ggcg(cache_path, force_refresh=args.refresh, demo=args.demo, members=members, offline=args.offline)
    df, unit = prepare_data(raw, unit_override=args.qty_unit)
    rp_raw, rp_cache_time = load_raw_repurchase(rp_cache_path, force_refresh=args.refresh, demo=args.demo, members=members, offline=args.offline)
    rp_df = prepare_repurchase_data(rp_raw)
    print(f"[回购] 整理完成：{len(rp_df):,} 条记录")
    payload = build_compact_payload(df, members, unit, cache_time, rp_df=rp_df, rp_cache_time=rp_cache_time)
    html = render_html(payload, args.plotly_js)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    print(f"[完成] 已生成看板: {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)")


if __name__ == "__main__":
    main()
