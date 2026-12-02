# -*- coding: utf-8 -*-
"""
财报排雷 — westock-mcp 数据组装脚本（MCP 路径专用）

作用：将 westock-mcp 连接器 data_finance 返回的原始数据转换为技能标准 JSON
      （元→亿元、EndDate 筛选年报、英文科目→中文科目映射、TotalAssets 推导、扣非双表兜底）。

用法:
    python scripts/westock_mcp2json.py <代码> <公司名> <MCP结果文件> <输出JSON>
         [--start-year 2022] [--end-year 2025]

示例:
    python scripts/westock_mcp2json.py sh600258 首旅酒店 mcp_result.txt ./sh600258_首旅酒店_合并财报数据.json
    python scripts/westock_mcp2json.py sh600258 首旅酒店 mcp_result.txt out.json --start-year 2021 --end-year 2024

v1.7.0 变更：
  1. 年份参数化：删除写死的 `2022 <= year <= 2025`，改为 --start-year/--end-year
     （默认取数据中最近 4 个年报期）。原实现从 2027 年起会静默只输出 2022–2025，
     且不支持 SKILL.md 承诺的起止年参数。
  2. 金融业判定：is_financial 不再写死 False，改为按公司名 + 银行/保险/证券专属科目检测，
     修复走 MCP 路径时银行股不被拦下的问题。
  3. 版本号从 _version.py 统一读取。

注意：本脚本仅做 westock 第一来源数据组装；wind 第二来源补缺由 merge_sources.py 完成。
"""
import argparse
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from _version import VERSION
except ImportError:  # 兜底，避免单独拷走脚本时崩溃
    VERSION = "unknown"

LRB_MAP = {
    "OperatingRevenue": "营业收入", "OperatingCost": "营业成本", "OperatingProfit": "营业利润",
    "TotalProfit": "利润总额", "NPParentCompanyOwners": "归属于母公司所有者的净利润",
    "FinancialExpense": "财务费用", "TotalAdminExpense": "管理费用", "RAndD": "研发费用",
    "OperatingExpense": "销售费用", "BasicEPS": "（一）基本每股收益", "DilutedEPS": "（二）稀释每股收益",
    "TotalOperatingRevenue": "一、营业总收入",
    "NPDeductNonRecurringPL": "扣除非经常性损益后的净利润",  # 部分公司该字段在 income 表
}
ZCFZ_MAP = {
    "CashEquivalents": "货币资金", "BillAccReceivable": "应收票据", "ReceivablesFin": "应收款项融资",
    "Inventories": "存货", "ContractLiability": "合同负债", "ContractAssets": "合同资产",
    "AdvancePayment": "预付款项", "OtherReceivableED": "其他应收款", "LeaseLiabilities": "租赁负债",
    "ShortTermLoan": "短期借款", "LongtermLoan": "长期借款", "BondsPayable": "应付债券",
    # v1.7.0：数据源「有息负债总额」汇总字段（MCP 明细常缺，此项是唯一可靠口径）
    "InterestBearDebt": "InterestBearDebt",
    "TConstruInProcess": "在建工程", "GoodWill": "商誉", "IntangibleAssets": "无形资产",
    "TotalAssets": "资产总计", "TotalCurrentAssets": "流动资产合计", "TotalFixedAsset": "固定资产",
    "TotalNonCurrentAssets": "非流动资产合计", "TotalLiability": "负债总计",
    "TotalCurrentLiability": "流动负债合计", "TotalNonCurrentLiability": "非流动负债合计",
    "TotalShareholderEquity": "所有者权益合计", "SEWithoutMI": "归属于母公司所有者权益合计",
    "PaidInCapital": "实收资本（或股本）", "CapitalReserveFund": "资本公积",
    "SurplusReserveFund": "盈余公积", "RetainedProfit": "未分配利润", "SalariesPayable": "应付职工薪酬",
    "NonCurrentLiabilityIn1Year": "一年内到期的非流动负债", "NotAccountsPayable": "应付账款",
    "OtherPayableED": "其他应付款", "OtherCurrentAssets": "其他流动资产",
    "OtherCurrentLiability": "其他流动负债", "OtherNonCurrentAssets": "其他非流动资产",
    "OtherNonCurrentLiability": "其他非流动负债", "LongtermEquityInvest": "长期股权投资",
    "WorkingCapital": "营运资本",
    "NonCurrentAssetIn1Year": "一年内到期的非流动资产", "InvestmentProperty": "投资性房地产",
    "BoughtSellbackAssets": "买入返售金融资产", "AdvanceReceipts": "预收款项",
    "LTAccountPayableTotal": "长期应付款", "TradingAssets": "交易性金融资产",
    "TradingLiability": "交易性金融负债",
}
XJLL_MAP = {
    "NetOperateCashFlow": "经营活动产生的现金流量净额",
    "NetInvestCashFlow": "投资活动产生的现金流量净额",
    "NetFinanceCashFlow": "筹资活动产生的现金流量净额",
    "GoodsSaleServiceRenderCash": "销售商品、提供劳务收到的现金",
    "FCFF": "FCFF", "FCFE": "FCFE",
}
PER_SHARE = ("（一）基本每股收益", "（二）稀释每股收益")

# 金融业判定（v1.7.0）
FINANCIAL_NAME_KEYWORDS = ("银行", "证券", "保险", "人寿", "财险", "信托", "期货", "农商行", "信用社", "金融租赁")
# 银行/保险独有原始字段（工商企业不会出现）
FINANCIAL_RAW_EXCLUSIVE = ("CustomerDeposit", "DepositInCentralBank", "EarnedPremium")
# 需按规模判定的科目（工商企业也可能有小额，如贵州茅台 4.06 亿 BoughtSellbackAssets）
FINANCIAL_HEAVY_LOAN_RATIO = 0.30
FINANCIAL_HEAVY_BRS_RATIO = 0.20


def _max_abs(rows, field):
    """取该字段在各期中的最大绝对值；全缺失返回 None"""
    vals = []
    for r in rows:
        v = r.get(field)
        if v in (None, "", 0):
            continue
        try:
            vals.append(abs(float(str(v).replace(",", ""))))
        except (ValueError, TypeError):
            continue
    return max(vals) if vals else None


def detect_financial(stock_code, company, src):
    """金融业判定（v1.7.0）：公司名 → 独有科目 → 规模判定，避免误伤工商企业。

    原实现把 is_financial 写死 False，走 MCP 路径时银行股不会被拦下；
    但若仅按「命中任意 2 个金融科目」判定，又会把有小额理财的工商企业
    （实测贵州茅台 BoughtSellbackAssets ≈ 4.06 亿）误判为金融企业。
    """
    for kw in FINANCIAL_NAME_KEYWORDS:
        if kw in (company or ""):
            return True, f"公司名含「{kw}」"

    bal = src.get("balance") or []
    inc = src.get("income") or []

    for f in FINANCIAL_RAW_EXCLUSIVE:
        if _max_abs(bal, f) is not None or _max_abs(inc, f) is not None:
            return True, f"含银行/保险专属科目「{f}」"

    ta = _max_abs(bal, "TotalAssets")
    if ta:
        loan = _max_abs(bal, "LoanAndAdvance")
        if loan is not None and loan / ta > FINANCIAL_HEAVY_LOAN_RATIO:
            return True, f"客户贷款及垫款占总资产{loan/ta*100:.1f}%"
        brs = _max_abs(bal, "BoughtSellbackAssets")
        inv = _max_abs(bal, "Inventories")
        if brs is not None and inv is None and brs / ta > FINANCIAL_HEAVY_BRS_RATIO:
            return True, f"大额买入返售金融资产占总资产{brs/ta*100:.1f}%且无存货"

    return False, "未命中金融业特征"


def to_billion(v):
    if v is None:
        return None
    try:
        s = str(v).replace(",", "").strip()
        return round(float(s) / 1e8, 6)
    except (ValueError, TypeError):
        return None


def annual_year(row):
    """取年报年份；非 12-31 期末返回 None"""
    p = str(row.get("EndDate") or "")
    if not p.endswith("12-31"):
        return None
    try:
        return int(p[:4])
    except ValueError:
        return None


def resolve_year_range(stmt_rows, start_year, end_year):
    """确定目标年报区间（v1.7.0：完全参数化，不再写死 2022–2025）"""
    years = sorted({y for y in (annual_year(r) for r in stmt_rows) if y is not None})
    if not years:
        return []
    if end_year is None:
        end_year = years[-1]
    if start_year is None:
        start_year = end_year - 3
    return [y for y in years if start_year <= y <= end_year]


def build(stmt_rows, mapping, years):
    """按目标年份组装科目序列（元→亿元）"""
    year_set = set(years)
    picked = [(annual_year(r), r) for r in stmt_rows]
    picked = [(y, r) for y, r in picked if y in year_set]
    picked.sort(key=lambda t: t[0])
    result = {}
    for wf, tf in mapping.items():
        result[tf] = {}
        for y, r in picked:
            v = r.get(wf)
            result[tf][f"{y}-12-31"] = v if tf in PER_SHARE else to_billion(v)
    return result


def main():
    ap = argparse.ArgumentParser(description="把 westock-mcp data_finance 结果转成技能标准 JSON")
    ap.add_argument("stock_code")
    ap.add_argument("company")
    ap.add_argument("src_file")
    ap.add_argument("out_file")
    ap.add_argument("--start-year", type=int, default=None, help="起始年报年份（含），默认=结束年-3")
    ap.add_argument("--end-year", type=int, default=None, help="结束年报年份（含），默认=数据中最新年报年")
    args = ap.parse_args()

    raw = io.open(args.src_file, encoding="utf-8", errors="replace").read()
    data = json.loads(raw[raw.find("{"):])
    src = data["data"]["data"][args.stock_code]

    years = resolve_year_range(src["income"], args.start_year, args.end_year)
    if not years:
        print("[错误] 在 MCP 返回数据中未找到符合区间的年报期，请检查 --start-year/--end-year 或原始数据")
        sys.exit(1)
    periods = [f"{y}-12-31" for y in years]
    print("目标期间:", periods)

    pl = build(src["income"], LRB_MAP, years)
    bs = build(src["balance"], ZCFZ_MAP, years)
    cf = build(src["cashflow"], XJLL_MAP, years)

    # 扣非净利润兜底：MCP 可能在 balance 表返回 NPDeductNonRecurringPL（income 表无）
    if not any(pl.get("扣除非经常性损益后的净利润", {}).values()):
        npd = build(src["balance"], {"NPDeductNonRecurringPL": "扣除非经常性损益后的净利润"}, years)
        pl.setdefault("扣除非经常性损益后的净利润", {}).update(
            {p: v for p, v in npd["扣除非经常性损益后的净利润"].items() if v is not None})
    # 扣非别名
    if "扣除非经常性损益后的净利润" in pl:
        pl.setdefault("扣非净利润", dict(pl["扣除非经常性损益后的净利润"]))

    # 资产总计：数据源未返回 TotalAssets → 流动资产+非流动资产推导
    for p in periods:
        cur = bs.get("流动资产合计", {}).get(p)
        noncur = bs.get("非流动资产合计", {}).get(p)
        if cur is not None and noncur is not None:
            bs.setdefault("资产总计", {})[p] = round(cur + noncur, 6)

    # 净利润口径：先用归母近似（wind 将覆盖）
    if "归属于母公司所有者的净利润" in pl:
        pl.setdefault("净利润", dict(pl["归属于母公司所有者的净利润"]))
        pl.setdefault("四、净利润", dict(pl["归属于母公司所有者的净利润"]))

    is_financial, fin_reason = detect_financial(args.stock_code, args.company, src)

    out = {
        "stock_code": args.stock_code, "company_name": args.company, "mode": "annual",
        "is_financial": is_financial, "is_financial_reason": fin_reason,
        "is_consolidated": True, "has_restated": False,
        "restated_periods": [], "periods": periods,
        "period_names": [f"第{i+1}期" for i in range(len(periods))],
        "abstract": {}, "dividend": [], "pledge_ratio": None,
        "balance_sheet": bs, "profit_statement": pl, "cash_flow_statement": cf,
        "generator": f"westock_mcp2json.py v{VERSION}",
    }
    io.open(args.out_file, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, indent=2))
    print("[完成] 已生成:", args.out_file)
    print("利润表科目:", len(pl), "| 资产负债表:", len(bs), "| 现金流:", len(cf))
    if is_financial:
        print(f"警告：金融业判定：是（{fin_reason}）— 排雷框架不适用，请中止分析")
    print("期间末值抽查：")
    for label, series in (("货币资金", bs.get("货币资金", {})),
                          ("资产总计", bs.get("资产总计", {})),
                          ("归母净利", pl.get("归属于母公司所有者的净利润", {})),
                          ("扣非净利", pl.get("扣除非经常性损益后的净利润", {}))):
        pairs = " ".join(f"{p[:4]}={series.get(p)}" for p in periods)
        print(f"  {label}: {pairs}")


if __name__ == "__main__":
    main()
