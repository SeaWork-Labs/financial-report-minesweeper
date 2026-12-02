#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
财报排雷 v1.8.0 — 冒烟测试（smoke test）

不联网、不依赖 MCP：用构造数据跑通「compute_indicators → generate_report」全链路，
并对 v1.7.0/v1.8.0 修复的每个缺陷做断言。改动引擎逻辑后先跑这个，再跑真实标的。

用法：
    python scripts/smoke_test.py            # 全部用例
    python scripts/smoke_test.py -v         # 打印每个断言明细

退出码：0 全部通过 / 1 有用例失败
"""

import json
import os
import subprocess
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from compute_indicators import compute_all    # noqa: E402
import generate_report as gr                  # noqa: E402
from _version import VERSION                  # noqa: E402

PERIODS = ["2022-12-31", "2023-12-31", "2024-12-31", "2025-12-31"]


def series(*vals):
    return {p: v for p, v in zip(PERIODS, vals)}


def base_data(**overrides):
    """一份结构完整、指标正常的制造业公司数据"""
    bs = {
        "货币资金": series(50, 55, 60, 65),
        "应收票据": series(2, 2, 2, 2),
        "应收账款": series(10, 11, 12, 13),
        "应收款项融资": series(1, 1, 1, 1),
        "存货": series(20, 21, 22, 23),
        "预付款项": series(2, 2, 2, 2),
        "合同负债": series(8, 9, 10, 11),
        "合同资产": series(1, 1, 1, 1),
        "短期借款": series(10, 10, 10, 10),
        "长期借款": series(20, 20, 20, 20),
        "应付债券": series(0, 0, 0, 0),
        "租赁负债": series(0, 0, 0, 0),
        "一年内到期的非流动负债": series(2, 2, 2, 2),
        "应付票据": series(3, 3, 3, 3),
        "应付账款": series(15, 15, 15, 15),
        "在建工程": series(5, 5, 5, 5),
        "商誉": series(1, 1, 1, 1),
        "资产总计": series(300, 310, 320, 330),
        "负债总计": series(120, 122, 124, 126),
        "流动资产合计": series(150, 155, 160, 165),
        "流动负债合计": series(80, 82, 84, 86),
        "归属于母公司所有者权益合计": series(180, 188, 196, 204),
        "实收资本（或股本）": series(10, 10, 10, 10),
        "少数股东权益": series(0, 0, 0, 0),
    }
    pl = {
        "营业收入": series(200, 220, 240, 260),
        "营业成本": series(120, 130, 140, 150),
        "净利润": series(20, 22, 24, 26),
        "归属于母公司所有者的净利润": series(20, 22, 24, 26),
        "扣除非经常性损益后的净利润": series(19, 21, 23, 25),
        "利润总额": series(25, 27, 29, 31),
        "营业利润": series(24, 26, 28, 30),
        "财务费用": series(1, 1, 1, 1),
        "其中：利息费用": series(1.5, 1.5, 1.5, 1.5),
        "其中：利息收入": series(0.5, 0.55, 0.6, 0.65),
        "销售费用": series(10, 11, 12, 13),
        "管理费用": series(8, 9, 10, 11),
        "研发费用": series(6, 7, 8, 9),
        "少数股东损益": series(0, 0, 0, 0),
        "所得税费用": series(5, 5, 5, 5),
    }
    cf = {
        "经营活动产生的现金流量净额": series(25, 27, 29, 31),
        "投资活动产生的现金流量净额": series(-10, -10, -10, -10),
        "筹资活动产生的现金流量净额": series(-5, -5, -5, -5),
        "销售商品、提供劳务收到的现金": series(210, 232, 254, 276),
        "购建固定资产、无形资产和其他长期资产支付的现金": series(8, 8, 8, 8),
        "支付的各项税费": series(5, 5, 5, 5),
        "分配股利、利润或偿付利息支付的现金": series(6, 6, 6, 6),
        "取得借款收到的现金": series(10, 10, 10, 10),
        "筹资活动现金流入小计": series(20, 20, 20, 20),
    }
    data = {
        "stock_code": "sh600000", "company_name": "测试制造", "mode": "annual",
        "is_financial": False, "is_consolidated": True, "has_restated": False,
        "restated_periods": [], "periods": list(PERIODS),
        "abstract": {}, "dividend": [], "pledge_ratio": None,
        "balance_sheet": bs, "profit_statement": pl, "cash_flow_statement": cf,
    }
    data.update(overrides)
    return data


def run(data):
    return compute_all(data)


# ============================================================
# 用例
# ============================================================
CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


@case("B1 崩溃修复：有息负债明细缺失 + null 科目不得抛异常")
def t_missing_debt():
    d = base_data()
    for f in ("短期借款", "长期借款", "应付债券", "租赁负债", "一年内到期的非流动负债"):
        d["balance_sheet"].pop(f, None)
    # 模拟 JSON 里写成 null 的科目（不是 {}）
    d["balance_sheet"]["应收票据"] = None
    d["profit_statement"]["其中：利息收入"] = None
    r = compute_all(d)
    assert r["summary"]["风险等级"], "风险等级缺失"
    assert r["raw"][0]["有息负债总额"] is None, "有息负债总额应标 None 而非 0"
    # v1.8.0：存贷双高三态化 —— 有息负债总额缺失时不可判定，必须为 None，
    #          既不能崩（v1.7.0 已修），也不能返回 False 冒充「确认未触发」
    assert all(x["存贷双高"] is None for x in r["raw"]), "存贷双高应标 None（不可判定）而非 False"


@case("B2 MCP 形态：全部明细缺失仍能出报告")
def t_mcp_shape():
    d = base_data()
    bs = d["balance_sheet"]
    for f in ("短期借款", "长期借款", "应付债券", "租赁负债", "一年内到期的非流动负债",
              "应收票据", "应收账款", "应收款项融资", "商誉", "少数股东权益"):
        bs.pop(f, None)
    d["profit_statement"].pop("少数股东损益", None)
    d["profit_statement"].pop("其中：利息费用", None)
    d["profit_statement"].pop("其中：利息收入", None)
    r = compute_all(d)
    assert r["summary"]["风险等级"].startswith("【"), "风险等级格式异常"


@case("B3 年份参数化：westock_mcp2json 支持 --start-year/--end-year")
def t_year_param():
    src = {
        "data": {"data": {"sh600000": {
            "income": [{"EndDate": f"{y}-12-31", "OperatingRevenue": 1e10} for y in range(2019, 2027)],
            "balance": [{"EndDate": f"{y}-12-31", "TotalAssets": 2e10} for y in range(2019, 2027)],
            "cashflow": [{"EndDate": f"{y}-12-31", "NetOperateCashFlow": 1e9} for y in range(2019, 2027)],
        }}}
    }
    with tempfile.TemporaryDirectory() as td:
        srcp = os.path.join(td, "mcp.txt")
        outp = os.path.join(td, "out.json")
        with open(srcp, "w", encoding="utf-8") as f:
            json.dump(src, f, ensure_ascii=False)
        # 默认：取最新 4 个年报年
        cp = subprocess.run([sys.executable, os.path.join(HERE, "westock_mcp2json.py"),
                             "sh600000", "测试", srcp, outp],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert cp.returncode == 0, f"默认运行失败：{cp.stderr[-400:]}"
        got = json.load(open(outp, encoding="utf-8"))["periods"]
        assert got == ["2023-12-31", "2024-12-31", "2025-12-31", "2026-12-31"], f"默认区间异常：{got}"
        # 指定 2020-2022
        cp = subprocess.run([sys.executable, os.path.join(HERE, "westock_mcp2json.py"),
                             "sh600000", "测试", srcp, outp,
                             "--start-year", "2020", "--end-year", "2022"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert cp.returncode == 0, f"指定区间运行失败：{cp.stderr[-400:]}"
        got = json.load(open(outp, encoding="utf-8"))["periods"]
        assert got == ["2020-12-31", "2021-12-31", "2022-12-31"], f"指定区间异常：{got}"


@case("B4 门户输出目录：不得写入技能安装目录")
def t_portal_outdir():
    with tempfile.TemporaryDirectory() as td:
        # 造一个能过 extract_meta 的最小报告 + 指标 JSON
        name = "sh600000_测试制造_财报排雷报告.html"
        open(os.path.join(td, name), "w", encoding="utf-8").write("<html>demo</html>")
        json.dump({"summary": {"风险等级": "【正常】— 未触发"}, "periods": PERIODS,
                   "fraud_lines": [], "company_name": "测试制造", "stock_code": "sh600000"},
                  open(os.path.join(td, "sh600000_测试制造_排雷指标.json"), "w", encoding="utf-8"),
                  ensure_ascii=False)
        cp = subprocess.run([sys.executable, os.path.join(HERE, "build_portal.py"), td],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert cp.returncode == 0, f"门户生成失败：{cp.stderr[-400:]}"
        assert os.path.exists(os.path.join(td, "reports", "index.html")), "门户未写到报告目录"
        assert not os.path.exists(os.path.join(SKILL_DIR, "reports")), "门户污染了技能安装目录"
        # v1.7.0：正则 `[shszbj]\d{6}` 会把 sh600000 截断成 h600000
        idx = open(os.path.join(td, "reports", "index.html"), encoding="utf-8").read()
        assert "sh600000_report.html" in idx, "门户副本文件名应为 sh600000_report.html（代码被截断）"
        assert os.path.exists(os.path.join(td, "reports", "sh600000_report.html")), "副本文件未生成"


@case("L1 跨期连续2期：P1→P2 必须被判到（原 i>=2 漏判）")
def t_cross_period_p1_p2():
    d = base_data()
    # 应收在 P2、P3 连续两期增速远超营收：应收 10→20→40（营收仅 +10%）
    d["balance_sheet"]["应收账款"] = series(5, 20, 40, 42)
    r = compute_all(d)
    p2 = [a["name"] for a in r["anomalies"][PERIODS[1]]]
    assert any("收入质量异常" in n for n in p2), f"P2 未检出收入质量异常：{p2}"


@case("L2 分红：命中期数≥2 但不相邻时不得判「连续2期0分红」")
def t_dividend_not_consecutive():
    d = base_data()
    # 分红：P1 无、P2 有、P3 无、P4 无 → 连续两年只有 P3-P4
    d["dividend"] = [
        {"期间": "2023-12-31", "分红总额": 5.0},
    ]
    r = compute_all(d)
    # P1 与 P3 不应被同一条「连续N期」串起来
    for p in PERIODS:
        for a in r["anomalies"][p]:
            if a["name"] == "货币资金真实性存疑":
                assert "连续4期" not in a["detail"], f"误判为连续4期：{a['detail']}"


@case("L3 短期流动性危机跨期：现金充裕公司不得被升级")
def t_short_debt_cash_rich():
    d = base_data()
    # 短债占资产 > 20%（短借 80 / 资产 300），但货币资金 100 足以覆盖
    d["balance_sheet"]["短期借款"] = series(80, 80, 80, 80)
    d["balance_sheet"]["货币资金"] = series(100, 100, 100, 100)
    d["balance_sheet"]["一年内到期的非流动负债"] = series(0, 0, 0, 0)
    r = compute_all(d)
    all_names = [a["name"] for v in r["anomalies"].values() for a in v]
    assert "短期流动性危机(跨期)" not in all_names, "现金充裕仍被升级为短期流动性危机"


@case("L4 周转率：当期缺失不得用「上期的一半」当分母")
def t_turnover_missing():
    d = base_data()
    # P4 应收缺失（None），前三期正常 → P4 应收周转率应为 None
    d["balance_sheet"]["应收票据"] = series(2, 2, 2, None)
    d["balance_sheet"]["应收账款"] = series(10, 11, 12, None)
    d["balance_sheet"]["应收款项融资"] = series(1, 1, 1, None)
    r = compute_all(d)
    assert r["raw"][3]["应收周转率"] is None, f"P4 应收周转率应为 None，实得 {r['raw'][3]['应收周转率']}"


@case("L5 增速差：分量缺失不得变成负差")
def t_growth_diff_missing():
    d = base_data()
    d["balance_sheet"]["存货"] = series(20, 21, None, 23)
    r = compute_all(d)
    assert r["raw"][2]["存货营收增速差"] is None, "缺失期增速差应为 None"
    assert r["raw"][2]["存货增速"] is None, "缺失期存货增速应为 None"


@case("R1 舞弊红线：连续2期≥2存货信号不得判为红线")
def t_fraud_line_scope():
    d = base_data()
    # 造存货持续大幅增长（信号1），加上毛利率逆势上涨（信号2）→ 2信号，但不到 3 信号
    d["balance_sheet"]["存货"] = series(20, 40, 80, 90)
    d["profit_statement"]["营业成本"] = series(120, 110, 100, 95)
    d["profit_statement"]["营业收入"] = series(200, 205, 210, 215)
    r = compute_all(d)
    stock_red = [f for f in r["fraud_lines"] if "存货" in f]
    # 允许「单期3信号」触发，但不允许「连续2期≥2信号」被塞进红线
    assert not any("≥2/3信号" in f for f in stock_red), f"红线被扩大适用：{stock_red}"


@case("R2 金融业：名称命中即判 True 并给出不可采信警告")
def t_financial_detect():
    d = base_data(company_name="招商银行", is_financial=None)
    r = compute_all(d)
    assert r["is_financial"] is True, "银行未识别"
    assert any("金融类企业" in w for w in r["data_quality"]["warnings"]), "缺少金融业警告"


@case("R3 金融业：专属科目命中亦判 True")
def t_financial_by_fields():
    d = base_data(company_name="某非银金融机构", is_financial=None)
    d["balance_sheet"]["吸收存款"] = series(100, 110, 120, 130)
    d["balance_sheet"]["客户贷款及垫款"] = series(200, 210, 220, 230)
    r = compute_all(d)
    assert r["is_financial"] is True, "专属科目未识别"


@case("R4 金融业：工商企业有小额买入返售理财不得误判（茅台型）")
def t_financial_no_false_positive():
    d = base_data(company_name="测试制造", is_financial=None)
    # 300 亿总资产中 4 亿买入返售、4 亿贷款及垫款，且仍有存货 → 工商企业
    d["balance_sheet"]["买入返售金融资产"] = series(4, 4, 4, 4)
    d["balance_sheet"]["客户贷款及垫款"] = series(4, 4, 4, 4)
    r = compute_all(d)
    assert r["is_financial"] is False, f"工商企业被误判为金融企业：{r['is_financial_reason']}"


@case("P1 报告：模块七 23 项、nodata 口径不含内部字段、版本号一致")
def t_report():
    d = base_data()
    r = compute_all(d)
    with tempfile.TemporaryDirectory() as td:
        jp = os.path.join(td, "sh600000_排雷指标.json")
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, default=str)
        cp = subprocess.run([sys.executable, os.path.join(HERE, "generate_report.py"), jp],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert cp.returncode == 0, f"报告生成失败：{cp.stderr[-600:]}"
        md_path = os.path.join(td, "sh600000_测试制造_财报排雷报告.md")
        assert os.path.exists(md_path), f"未生成 MD：{os.listdir(td)}"
        md = open(md_path, encoding="utf-8").read()
        sec7 = md.split("## 模块七")[1].split("## 模块八")[0]
        rows = [l for l in sec7.splitlines() if l.startswith("| ") and not l.startswith("| 序号")]
        assert len(rows) == 23, f"模块七应为 23 项，实得 {len(rows)}"
        assert f"v{VERSION}" in md, "报告未使用统一版本号"
        # nodata 口径：应为「指标-期间」组合数，且远小于「所有字段×期数」
        import re
        m = re.search(r"共标注【无公开数据】(\d+) 项", md)
        assert m, "未找到 nodata 统计"
        n = int(m.group(1))
        assert n <= len(gr.NODATA_TRACKED_FIELDS) * len(PERIODS), "nodata 超出追踪字段上限"
        assert n < 316, f"nodata 疑仍按全字段统计：{n}"


# ============================================================
# v1.8.0 新增用例：正确性修复回归
# ============================================================

@case("V1 毛利率：营业成本缺失不得按 0 处理成 100%")
def t_margin_missing():
    d = base_data()
    d["profit_statement"]["营业成本"] = series(None, None, None, None)
    r = run(d)
    assert all(x["毛利率"] is None for x in r["raw"]), "营业成本缺失时毛利率应为 None"
    names = {a["name"] for v in r["anomalies"].values() for a in v}
    assert "毛利率异常下跌" not in names, "成本缺失不得判「毛利率异常下跌」"
    # 报表质量不得因缺成本而给出「优秀」
    assert gr.assess_report_quality(r["raw"]) != "优秀", "缺成本仍被评为优秀"


@case("V2 分红：数据源未返回分红时不得判「连续零分红」")
def t_dividend_missing():
    d = base_data()                     # dividend 默认为 []
    r = run(d)
    assert all(x["分红数据可得"] is False for x in r["raw"]), "应标记分红数据不可得"
    assert all(x["现金分红率"] is None for x in r["raw"]), "分红率应为 None"
    names = {a["name"] for v in r["anomalies"].values() for a in v}
    assert not any("零分红" in n for n in names), f"分红缺失被误判为零分红：{names}"


@case("V3 分红：确认 0 分红时才触发「长期零分红」")
def t_dividend_zero():
    d = base_data()
    d["dividend"] = [{"期间": p, "分红总额": 0.0} for p in PERIODS]
    r = run(d)
    assert all(x["分红数据可得"] is True for x in r["raw"]), "应标记分红数据可得"
    names = {a["name"] for v in r["anomalies"].values() for a in v}
    assert any("零分红" in n for n in names), "确认 0 分红应触发零分红判定"


@case("V4 存货信号2：营收正增长时毛利率小升不得算「逆势」")
def t_stock_signal2():
    d = base_data()
    d["balance_sheet"]["存货"] = series(20, 40, 80, 120)
    d["profit_statement"]["营业收入"] = series(200, 205, 210, 215)
    d["profit_statement"]["营业成本"] = series(120, 119, 119, 119)
    r = run(d)
    sig = [x["_stock_signals"] for x in r["raw"]]
    assert max(sig) < 3, f"营收仍在增长却触发全部3信号：{sig}"
    assert not r["fraud_lines"], f"不应写入舞弊红线：{r['fraud_lines']}"
    # 注：存货 20→120（6倍）而营收仅增 7.5%，异常项本身极多，风险等级仍可能到【坚决回避】——
    #     只要不是由「舞弊红线」导致的即可（红线才是原 bug 的错误来源）。
    assert "触发舞弊红线" not in r["summary"]["风险等级"], "风险等级不应由舞弊红线推动"


@case("V5 六期数据：MD 与 HTML 均能生成（原 HTML 侧 p5 KeyError）")
def t_six_periods():
    d = base_data()
    P6 = [f"{y}-12-31" for y in range(2020, 2026)]
    for stmt in ("balance_sheet", "profit_statement", "cash_flow_statement"):
        for k, v in list(d[stmt].items()):
            if isinstance(v, dict):
                vals = [v.get(p) for p in PERIODS]
                d[stmt][k] = {p: (vals[i] if i < 4 else vals[-1]) for i, p in enumerate(P6)}
    d["periods"] = P6
    r = run(d)
    assert len(r["raw"]) == 6, "应为 6 期"
    assert len(gr.build_core_indicators(r["raw"])) == 50, "模块八应恒为 50 项"
    with tempfile.TemporaryDirectory() as td:
        jp = os.path.join(td, "sh600000_排雷指标.json")
        json.dump(r, open(jp, "w", encoding="utf-8"), ensure_ascii=False, default=str)
        cp = subprocess.run([sys.executable, os.path.join(HERE, "generate_report.py"), jp],
                            capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert cp.returncode == 0, f"六期报告生成失败：{cp.stderr[-600:]}"
        out = os.listdir(td)
        assert any(f.endswith(".html") for f in out), f"未生成 HTML：{out}"
        assert any(f.endswith(".md") for f in out), f"未生成 MD：{out}"


@case("V6 CFO 缺失：现金流类型标「数据不足」、自由现金流为 None")
def t_cfo_missing():
    d = base_data()
    d["cash_flow_statement"]["经营活动产生的现金流量净额"] = series(None, None, None, None)
    d["cash_flow_statement"].pop("FCFF", None)
    r = run(d)
    assert all(x["现金流类型"] == "数据不足" for x in r["raw"]), "CFO 缺失不得套用类型表"
    assert all(x["自由现金流"] is None for x in r["raw"]), "CFO 缺失时自由现金流应为 None"
    assert all(x["纸面富贵"] is None for x in r["raw"]), "CFO 缺失时纸面富贵应为不可判定"


@case("V7 亏损期：三个比值不得符号反转")
def t_negative_denominator():
    d = base_data()
    d["profit_statement"]["净利润"] = series(-8, -8, -8, -8)
    d["profit_statement"]["归属于母公司所有者的净利润"] = series(-10, -10, -10, -10)
    d["profit_statement"]["少数股东损益"] = series(2, 2, 2, 2)
    d["profit_statement"]["扣除非经常性损益后的净利润"] = series(2, 2, 2, 2)
    r = run(d)
    for x in r["raw"]:
        assert x["少数损益占净利比"] is None, "净利≤0 时少数损益占比应为 None"
        assert x["扣非占比"] is None, "净利≤0 时扣非占比应为 None"
        assert x["扣非归母比"] is None, "归母≤0 时扣非归母比应为 None"
    names = {a["name"] for v in r["anomalies"].values() for a in v}
    assert "少数股东损益占比异常" not in names, "亏损期不得判体外藏亏"


@case("V8 利息费用：用「财务费用+利息收入」还原，不得直接用财务费用")
def t_interest_restore():
    d = base_data()
    d["profit_statement"].pop("其中：利息费用", None)
    d["profit_statement"]["其中：利息收入"] = series(1.0, 1.0, 1.0, 1.0)
    d["profit_statement"]["财务费用"] = series(2.5, 2.5, 2.5, 2.5)   # 真实利息支出 3.5
    r = run(d)
    assert abs(r["raw"][0]["利息费用"] - 3.5) < 1e-6, \
        f"利息费用应还原为 3.5，实得 {r['raw'][0]['利息费用']}"
    assert "近似" in r["raw"][0]["利息费用口径"], "应标注近似口径"


@case("V9 增速：负基数不得用 abs() 制造假增长")
def t_growth_negative_base():
    import compute_indicators as ci
    assert ci.growth(-5, -10) is None, "基期为负应返回 None"
    assert ci.growth(10, -5) is None, "基期为负应返回 None"
    assert abs(ci.growth(120, 100) - 20.0) < 1e-9, "正基数增速应正常"


@case("V10 异常去重：同期不得出现同名同详情重复条目")
def t_dedup():
    d = base_data()
    # 制造应收大幅增长 + 收现比偏低，同时触发单期与跨期两条不同来源的异常
    d["balance_sheet"]["应收账款"] = series(10, 60, 120, 240)
    d["cash_flow_statement"]["销售商品、提供劳务收到的现金"] = series(100, 100, 100, 100)
    r = run(d)
    for p, lst in r["anomalies"].items():
        keys = [(a["name"], a["detail"]) for a in lst]
        assert len(keys) == len(set(keys)), f"{p} 存在重复异常条目"
    # 2.2 与 5.1.3 的跨期异常不得共用同一名称：按 detail 内容溯源，一个名字只能对应一个指标
    for lst in r["anomalies"].values():
        for a in lst:
            if a["name"] == "收入质量异常(跨期)":
                assert "销售收现比" in a["detail"], f"该跨期名被应收指标复用：{a['detail']}"
            if a["name"] == "应收增速超营收(跨期)":
                assert "应收" in a["detail"], f"该跨期名被其它指标复用：{a['detail']}"


@case("V11 报告层：字段缺失判「待核查」而非「正常」")
def t_report_nodata():
    d = base_data()
    for f in ("商誉", "在建工程", "存货"):
        d["balance_sheet"].pop(f, None)
    d["profit_statement"].pop("扣除非经常性损益后的净利润", None)
    r = run(d)
    items = {it["项目"]: it["判定"] for it in gr.build_anomaly_checklist(r["raw"], PERIODS, r)}
    # v1.9.0：判定值统一加〔〕锚点，供 HTML 色标单次正则替换；此处按锚点断言。
    for key in ("商誉过高且业绩不达标", "在建工程大额长期不转固", "扣非净利远低于净利",
                "存货异常与利润舞弊"):
        assert items[key] == "〔待核查〕", f"{key} 缺数据时应判〔待核查〕，实得：{items[key]}"
    fraud = {it["项目"]: it["结果"] for it in gr.build_fraud_checklist(r["raw"], r)}
    assert fraud["货币资金真实性"].startswith("〔待核查〕") or fraud["货币资金真实性"] == "〔通过〕", \
        "货币资金真实性判定异常"
    assert gr.assess_report_quality(r["raw"]) == "数据不足", "扣非缺失时报表质量应为数据不足"


@case("V12 资金体外占用：其他应收/预付大额净流出即触发红线")
def t_other_rec_drain():
    d = base_data()
    d["balance_sheet"]["其他应收款"] = series(1, 20, 30, 40)
    d["balance_sheet"]["预付款项"] = series(1, 2, 3, 4)
    r = run(d)
    assert any("资金体外占用" in fl for fl in r["fraud_lines"]), \
        f"其他应收款大额净流出应写入舞弊红线：{r['fraud_lines']}"
    assert "【坚决回避】" in r["summary"]["风险等级"], "应判坚决回避"


@case("V13 舞弊三态：未触发红线时不得输出裸「无」")
def t_fraud_tristate():
    d = base_data()
    r = run(d)
    assert not r["fraud_lines"], "基准数据不应触发红线"
    v = gr.fraud_verdict(r)
    assert v.startswith("无（"), f"应标注附注级红线项无数据：{v}"


@case("V14 模块八：50 项齐全且期数与数据一致")
def t_core_rows():
    r = run(base_data())
    items = gr.build_core_indicators(r["raw"])
    assert len(items) == 50, f"应为 50 项，实得 {len(items)}"
    for it in items:
        for i in range(len(PERIODS)):
            assert f"p{i+1}" in it, f"{it['name']} 缺少 p{i+1}"
        assert it["judge"], f"{it['name']} 缺判定"


@case("V15 利息费用警告：无可得口径时不得写成「按…近似」")
def t_interest_warn_wording():
    d = base_data()
    d["profit_statement"].pop("其中：利息费用", None)
    d["profit_statement"]["其中：利息收入"] = series(0.5, 0.5, 0.5, 0.5)
    d["profit_statement"]["财务费用"] = series(-1.0, -1.0, -1.0, -1.0)  # 财务费用+利息收入 ≤ 0
    r = run(d)
    warns = r["data_quality"]["warnings"]
    assert any("利息费用" in w for w in warns), "利息费用不可得必须有警告"
    assert not any("利息费用" in w and "近似" in w for w in warns), \
        f"无可得口径不得表述为近似：{[w for w in warns if '利息费用' in w]}"
    assert not any("按 无公开数据" in w for w in warns), "不得把「无公开数据」拼进近似句式"
    for x in r["raw"]:
        assert x["利息费用"] is None, "不应凭空造出利息费用"
        assert x["利息保障倍数"] is None, "利息费用缺失时利息保障倍数应为 None"
        assert x["存贷双高"] is not False, "不得返回 False 冒充确认未触发"


@case("V16 银票判定：应收账款缺失时不得用 0 冒充，也不得判「银票结算」")
def t_silver_note_nodata():
    d = base_data()
    d["balance_sheet"].pop("应收账款", None)                 # 数据源未分列票据与账款
    d["balance_sheet"]["预付款项"] = series(20, 20, 20, 20)  # 制造供应链净占款为负
    d["balance_sheet"]["应付票据"] = series(1, 1, 1, 1)
    d["balance_sheet"]["应付账款"] = series(1, 1, 1, 1)
    d["balance_sheet"]["合同负债"] = series(1, 1, 1, 1)
    r = run(d)
    names = {a["name"] for v in r["anomalies"].values() for a in v}
    assert "应收票据占比较高" not in names, \
        "应收账款缺失时票据占比恒为 100%，不得据此判银票结算"
    assert all(x["应收口径"] == "应收票据及应收账款合计(数据源未分列)" for x in r["raw"]), \
        "应收口径应如实标注未分列"
    assert all(x["应付合计"] is not None for x in r["raw"]), "应付明细存在时合计不应为空"
    assert any("应收票据及应收账款" in w for w in r["data_quality"]["warnings"]), \
        "应收口径未分列必须有数据警告"


@case("V17 信号族计数：同一信号的单期与跨期判定只计 1 项")
def t_family_count():
    import compute_indicators as ci
    d = base_data()
    d["balance_sheet"]["应收账款"] = series(120, 130, 140, 150)  # 应收占营收 > 40%，连续 4 期
    r = run(d)
    p_last = PERIODS[-1]
    names = [a["name"] for a in r["anomalies"][p_last]]
    assert "应收占比过高" in names and "应收占比过高(跨期)" in names, \
        f"本用例应同时出现单期与跨期条目：{names}"
    assert ci.anomaly_family("应收占比过高") == ci.anomaly_family("应收占比过高(跨期)"), \
        "同族异常必须归一到同一信号族"
    fams = r["summary"]["每期信号项数(去重族)"]
    rows = r["summary"]["每期明细条数"]
    assert fams[p_last] < rows[p_last], \
        f"去重后项数应少于明细条数：族={fams[p_last]} 条={rows[p_last]}"
    assert fams[p_last] == len(set(ci.anomaly_family(n) for n in names)), "族计数不一致"


@case("V18 HTML 色标：不得产生嵌套 span，且锚点全部上色")
def t_cell_colorize_no_nest():
    import re as _re
    d = base_data()
    d["balance_sheet"].pop("商誉", None)          # 制造〔待核查〕
    r = run(d)
    html = gr.generate_html(r, "")
    # 嵌套判定：任何 span 开标签后紧跟另一个 span 开标签，或 span 内再出现 span 开标签
    assert not _re.search(r'<span class="[^"]*-cell">\s*〔?\s*<span class="[^"]*-cell">', html), \
        "色标出现嵌套 span（说明替换规则被二次执行）"
    for anchor in ("〔待核查〕",):
        assert anchor in html, f"{anchor} 锚点应出现在 HTML 中"
    # 锚点被包裹后，正文中不应残留未上色的裸锚点
    stripped = _re.sub(r'<span class="[^"]*-cell">[^<]*</span>', "", html)
    for anchor in ("〔待核查〕", "〔正常〕"):
        assert anchor not in stripped, f"{anchor} 存在未上色残留"


def main():
    verbose = "-v" in sys.argv
    print(f"财报排雷 v{VERSION} 冒烟测试 | 用例 {len(CASES)} 个\n")
    failed = []
    for name, fn in CASES:
        try:
            fn()
            print(f"  [完成] {name}")
        except AssertionError as e:
            failed.append((name, str(e)))
            print(f"  [失败] {name}\n      {e}")
        except Exception:                        # noqa: BLE001
            failed.append((name, traceback.format_exc().splitlines()[-1]))
            print(f"  [失败] {name}\n      {traceback.format_exc().splitlines()[-1]}")
            if verbose:
                traceback.print_exc()
    print()
    if failed:
        print(f"结果：{len(CASES) - len(failed)}/{len(CASES)} 通过，{len(failed)} 个失败")
        for name, msg in failed:
            print(f"  · {name}: {msg}")
        sys.exit(1)
    print(f"结果：{len(CASES)}/{len(CASES)} 全部通过")


if __name__ == "__main__":
    main()
