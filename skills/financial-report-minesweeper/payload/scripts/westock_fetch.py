#!/usr/bin/env python3
"""
财报排雷 — WeStock Data 财报获取脚本（版本号见 scripts/_version.py）
通过 westock-data-clawhub CLI 获取合并三大报表数据
输出标准合并财报 JSON，供 compute_indicators.py 使用

用法：
    python westock_fetch.py sh601006                           # 默认最近4期（sh+6位代码）
    python westock_fetch.py sh601006 --num 4                   # 指定期数
"""

import subprocess
import json
import sys
import os
import re
import time

# 强制UTF-8输出（Windows GBK兼容）
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from _version import VERSION
except ImportError:      # 单独拷走脚本时兜底
    VERSION = "unknown"

# npm registry 应对策略（v1.6.2）：
#   1) --prefer-offline：优先使用本地 npm 缓存，避免 registry 不可用时重新拉包
#   2) npm_config_registry：若设置了 NPM_REGISTRY 环境变量（如淘宝镜像 https://registry.npmmirror.com），
#      则通过该镜像拉取，绕过官方 registry 的 503/超时问题
#   3) 若仍失败：脚本输出「推荐走 westock-mcp 连接器取数」指引（MCP 通道由 WorkBuddy 管理，不依赖 npm）
WESTOCK_CLI = ["npx", "-y", "--prefer-offline", "westock-data-clawhub@1.0.4"]
RETRY_MAX = 2            # CLI 调用失败重试次数
RETRY_DELAY = 1.5        # 重试间隔（秒）


def _resolve_cli():
    """解析 npx 命令，处理 Windows 平台差异"""
    cmd = list(WESTOCK_CLI)
    if os.name == "nt":
        # Windows 优先使用 npx.cmd
        cmd[0] = "npx.cmd"
    return cmd


def run_cli(cmd):
    """运行 WeStock CLI 并返回 stdout，自动重试"""
    last_error = None
    env = dict(os.environ)
    if os.environ.get("NPM_REGISTRY"):
        env["npm_config_registry"] = os.environ["NPM_REGISTRY"]
    for attempt in range(RETRY_MAX + 1):
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=env
            )
            if result.returncode == 0:
                return result.stdout
            last_error = f"CLI 退出码 {result.returncode}: {result.stderr.strip()}"
        except FileNotFoundError:
            print(f"[错误] 未找到 {cmd[0]} 命令。请确保 Node.js 已安装且 npx 在 PATH 中。", flush=True)
            sys.exit(1)
        except subprocess.TimeoutExpired:
            last_error = f"CLI 超时（{attempt+1}/{RETRY_MAX+1} 次）"
        except Exception as e:
            last_error = f"CLI 异常: {e}"
        if attempt < RETRY_MAX:
            print(f"  第 {attempt+1} 次失败，{RETRY_DELAY}秒后重试...", flush=True)
            time.sleep(RETRY_DELAY)
    print(f"[错误] {last_error}", flush=True)
    print()
    print("npm registry 不可用时的解决方案（按优先级）：", flush=True)
    print("  1. 设置镜像源后重试：  export NPM_REGISTRY=https://registry.npmmirror.com  （Windows: set NPM_REGISTRY=...）", flush=True)
    print("  2. 预缓存包（网络好时执行一次）：  npm cache add westock-data-clawhub@1.0.4", flush=True)
    print("  3. 推荐：改用 westock-mcp 连接器取数（WorkBuddy 连接器，不依赖 npm registry）——", flush=True)
    print("     按 SKILL.md「MCP 取数路径」由 Agent 调用 westock-mcp 完成取数后继续计算。", flush=True)
    sys.exit(1)


def parse_markdown_table(text):
    """将 markdown 表格解析为 [{col: val}, ...]"""
    lines = text.strip().split('\n')
    if len(lines) < 3:
        return []
    # 表头 —— 去掉首尾空行和分隔行
    headers = [h.strip() for h in lines[0].split('|')[1:-1]]
    data = []
    for line in lines[2:]:
        if not line.strip() or re.match(r'^[\s\|\-:]+$', line):
            continue
        if '|' not in line:
            continue
        cells = [c.strip() for c in line.split('|')[1:-1]]
        if len(cells) == len(headers):
            row = {}
            for i, h in enumerate(headers):
                row[h] = cells[i]
            data.append(row)
    return data


def parse_finance_output(stdout):
    """解析 finance 命令输出中的三大报表 markdown 表格"""
    result = {}
    # 按 **xxx** 分割
    parts = re.split(r'\*\*(lrb|zcfz|xjll)\*\*', stdout)
    for i, keyword in enumerate(parts):
        if keyword in ('lrb', 'zcfz', 'xjll') and i + 1 < len(parts):
            table_text = parts[i + 1]
            result[keyword] = parse_markdown_table(table_text)
    return result


def parse_value(val, scale=True):
    """将 WeStock 返回的字符串值转为 float。默认按元→亿元缩放。"""
    if val is None or val in ('', '-', '—'):
        return None
    try:
        v = float(val.replace(',', '').replace('−', '-'))
        # 防御：inf 和 NaN
        import math
        if math.isinf(v) or math.isnan(v):
            return None
        # 每股类字段不需要缩放，保持元
        if scale:
            return round(v / 100000000, 6)
        return round(v, 6)
    except (ValueError, AttributeError):
        return None


# 每股类字段（WeStock 返回时已是每股金额，禁止按亿元缩放）
PER_SHARE_FIELDS = {
    "（一）基本每股收益",
    "（二）稀释每股收益",
}


# ============================================================
# 字段映射：WeStock 列名 → 模板字段名
# ============================================================

LRB_MAPPING = {
    "OperatingRevenue": "营业收入",
    "OperatingCost": "营业成本",
    "OperatingProfit": "营业利润",
    "TotalProfit": "利润总额",
    "NPParentCompanyOwners": "归属于母公司所有者的净利润",
    "FinancialExpense": "财务费用",
    "TotalAdminExpense": "管理费用",
    "RAndD": "研发费用",
    "OperatingExpense": "销售费用",
    "BasicEPS": "（一）基本每股收益",
    "DilutedEPS": "（二）稀释每股收益",
    "TotalOperatingRevenue": "一、营业总收入",
}

ZCFZ_MAPPING = {
    "CashEquivalents": "货币资金",
    "BillAccReceivable": "应收票据",
    "ReceivablesFin": "应收款项融资",
    "Inventories": "存货",
    "ContractLiability": "合同负债",
    "ContractAssets": "合同资产",
    "AdvancePayment": "预付款项",
    "OtherReceivableED": "其他应收款",
    "LeaseLiabilities": "租赁负债",
    "ShortTermLoan": "短期借款",
    "LongtermLoan": "长期借款",
    "BondsPayable": "应付债券",
    # v1.7.0：数据源「有息负债总额」汇总字段，原映射表缺失，
    # 导致借款明细为 0/未返回的标的（如贵州茅台）有息负债被按明细加总严重低估
    "InterestBearDebt": "InterestBearDebt",
    "TConstruInProcess": "在建工程",
    "GoodWill": "商誉",
    "IntangibleAssets": "无形资产",
    "TotalAssets": "资产总计",
    "TotalCurrentAssets": "流动资产合计",
    "TotalFixedAsset": "固定资产",
    "TotalNonCurrentAssets": "非流动资产合计",
    "TotalLiability": "负债总计",
    "TotalCurrentLiability": "流动负债合计",
    "TotalNonCurrentLiability": "非流动负债合计",
    "TotalShareholderEquity": "所有者权益合计",
    "SEWithoutMI": "归属于母公司所有者权益合计",
    "PaidInCapital": "实收资本（或股本）",
    "CapitalReserveFund": "资本公积",
    "SurplusReserveFund": "盈余公积",
    "RetainedProfit": "未分配利润",
    "SalariesPayable": "应付职工薪酬",
    "NonCurrentLiabilityIn1Year": "一年内到期的非流动负债",
    "NotAccountsPayable": "应付账款",
    "OtherPayableED": "其他应付款",
    "OtherCurrentAssets": "其他流动资产",
    "OtherCurrentLiability": "其他流动负债",
    "OtherNonCurrentAssets": "其他非流动资产",
    "OtherNonCurrentLiability": "其他非流动负债",
    "LongtermEquityInvest": "长期股权投资",
    "NPDeductNonRecurringPL": "扣除非经常性损益后的净利润",
    "WorkingCapital": "营运资本",
    "NonCurrentAssetIn1Year": "一年内到期的非流动资产",
    "InvestmentProperty": "投资性房地产",
    "BoughtSellbackAssets": "买入返售金融资产",
    "AdvanceReceipts": "预收款项",
    "LTAccountPayableTotal": "长期应付款",
    "TradingAssets": "交易性金融资产",
    "TradingLiability": "交易性金融负债",
}

XJLL_MAPPING = {
    "NetOperateCashFlow": "经营活动产生的现金流量净额",
    "NetInvestCashFlow": "投资活动产生的现金流量净额",
    "NetFinanceCashFlow": "筹资活动产生的现金流量净额",
    "GoodsSaleServiceRenderCash": "销售商品、提供劳务收到的现金",
    # 自由现金流（数据源直接返回，替代「CFO-资本开支」；资本开支明细数据源不返回）
    "FCFF": "FCFF",
    "FCFE": "FCFE",
}


def extract_data(rows, mapping, period_field="_date"):
    """
    从解析的 markdown 行中按 mapping 提取数据
    返回: {template_field: {period_date: value}}
    """
    result = {}
    for westock_field, template_field in mapping.items():
        result[template_field] = {}
        is_per_share = template_field in PER_SHARE_FIELDS
        for row in rows:
            period = str(row.get(period_field, ""))
            if not period:
                continue
            val = parse_value(row.get(westock_field), scale=not is_per_share)
            result[template_field][period] = val
    return result


def filter_annual_periods(period_labels, start_year=None, end_year=None):
    """筛选年报期（-12-31），且可选年份区间过滤"""
    filtered = []
    for p in period_labels:
        p_str = str(p)
        if not p_str.endswith("-12-31"):
            continue
        year_str = p_str[:4]
        try:
            year = int(year_str)
        except ValueError:
            continue
        if start_year is not None and year < start_year:
            continue
        if end_year is not None and year > end_year:
            continue
        filtered.append(p_str)
    return sorted(filtered)


def filter_data_fields(data_dict, selected_periods):
    """仅保留指定期间的数据"""
    result = {}
    for field, periods in data_dict.items():
        result[field] = {p: periods.get(p) for p in selected_periods}
    return result


def main():
    if len(sys.argv) < 2:
        print("用法: python westock_fetch.py <股票代码> [--num N] [--start-year YYYY] [--end-year YYYY]")
        print("示例: python westock_fetch.py sh601006 --start-year 2022 --end-year 2025")
        sys.exit(1)

    stock_code = sys.argv[1]
    num_periods = 4
    start_year = None
    end_year = None

    if "--num" in sys.argv:
        idx = sys.argv.index("--num")
        if idx + 1 < len(sys.argv):
            num_periods = int(sys.argv[idx + 1])
    if "--start-year" in sys.argv:
        idx = sys.argv.index("--start-year")
        if idx + 1 < len(sys.argv):
            start_year = int(sys.argv[idx + 1])
    if "--end-year" in sys.argv:
        idx = sys.argv.index("--end-year")
        if idx + 1 < len(sys.argv):
            end_year = int(sys.argv[idx + 1])

    # 默认取最近4年年报：拉足够期数保证覆盖
    # 说明：WeStock CLI 的 finance 命令仅支持 --num N（期数），不支持按年份过滤；
    #       年份区间由本脚本在本地完成（拉取后筛 -12-31 年报）。
    #       期数需按年份跨度动态扩展（每财年至少4期+8期缓冲），否则长区间会拉取不足。
    fetch_num = max(num_periods, 20)
    if start_year is not None and end_year is not None and end_year >= start_year:
        span_needed = (end_year - start_year + 1) * 4 + 8
        fetch_num = max(fetch_num, span_needed)

    print(f"\n{'='*60}")
    print(f"财报排雷 v{VERSION} — WeStock Data 数据获取")
    print(f"股票代码: {stock_code}")
    annual_hint = f"（年报 {start_year}-{end_year}）" if start_year else "（自动筛选最近4年年报）"
    print(f"期数: {fetch_num}{annual_hint}")
    print(f"数据源: 腾讯自选股 (westock-data-clawhub)")
    print(f"{'='*60}\n")

    # ========================================
    # Step 1: 获取公司名称
    # ========================================
    print("[1/5] 获取公司简况...", end=" ", flush=True)
    profile_out = run_cli(_resolve_cli() + ["profile", stock_code])
    company_name = stock_code
    for line in profile_out.split('\n'):
        if line.strip().startswith('|') and stock_code in line:
            cells = [c.strip() for c in line.split('|')[1:-1]]
            if len(cells) >= 2:
                company_name = cells[1]
                break
    print(f"[完成] {company_name}")

    # ========================================
    # Step 2: 获取三大报表
    # ========================================
    print("[2/5] 下载合并财务报表...", end=" ", flush=True)
    finance_out = run_cli(_resolve_cli() + ["finance", stock_code, "--num", str(fetch_num)])
    parsed = parse_finance_output(finance_out)
    print(f"[完成] (LRB={len(parsed.get('lrb', []))}行, ZCFZ={len(parsed.get('zcfz', []))}行, XJLL={len(parsed.get('xjll', []))}行)")

    # ========================================
    # Step 3: 提取并映射数据
    # ========================================
    print("[3/5] 映射字段...", end=" ", flush=True)

    lrb_data = extract_data(parsed.get("lrb", []), LRB_MAPPING)
    zcfz_data = extract_data(parsed.get("zcfz", []), ZCFZ_MAPPING)
    xjll_data = extract_data(parsed.get("xjll", []), XJLL_MAPPING)

    # WeStock 的利润表字段较精简：若缺合并净利润，先用归母净利润替代，避免核心指标空转。
    # 口径近似声明：合并净利润 ≠ 归母净利润（未含少数股东损益）。
    #    compute_indicators.py 会在数据质量警告中如实标注该近似；
    #    涉及「归母/合并净利润偏离度」「少数股东损益」类指标将标注【无公开数据】，不得伪装为真实值。
    if "归属于母公司所有者的净利润" in lrb_data:
        lrb_data.setdefault("净利润", dict(lrb_data["归属于母公司所有者的净利润"]))
        lrb_data.setdefault("四、净利润", dict(lrb_data["归属于母公司所有者的净利润"]))
    # WeStock 将扣非净利润字段放在资产负债表输出中，复制到利润表口径供计算脚本读取。
    if "扣除非经常性损益后的净利润" in zcfz_data:
        lrb_data["扣除非经常性损益后的净利润"] = dict(zcfz_data["扣除非经常性损益后的净利润"])
        lrb_data["扣非净利润"] = dict(zcfz_data["扣除非经常性损益后的净利润"])

    # 确定报告期：优先使用资产负债表日期
    period_labels = []
    for row in parsed.get("zcfz", []):
        d = str(row.get("_date", ""))
        if d:
            period_labels.append(d)
    # 如果没有 zcfz 数据，fallback 到 lrb
    if not period_labels:
        for row in parsed.get("lrb", []):
            d = str(row.get("_date", ""))
            if d:
                period_labels.append(d)

    period_names = ["第一期", "第二期", "第三期", "第四期"]

    # ---- 年报过滤：默认取最近4年年报，支持 --start-year / --end-year 区间 ----
    # 若未指定年份区间，自动筛选全部年报并取最近4期
    annual_periods = filter_annual_periods(period_labels, start_year, end_year)
    if not annual_periods:
        print(f"\n警告：未找到{' ' + str(start_year) + '-' + str(end_year) + ' 区间内的' if start_year else ''}年报数据，回退到原始数据")
    else:
        # 未指定区间时取最近4年年报
        if start_year is None and end_year is None:
            annual_periods = annual_periods[-4:]
        period_labels = annual_periods
        lrb_data = filter_data_fields(lrb_data, period_labels)
        zcfz_data = filter_data_fields(zcfz_data, period_labels)
        xjll_data = filter_data_fields(xjll_data, period_labels)
        print(f"  年报过滤后：{len(period_labels)} 期 ({period_labels[0]} ~ {period_labels[-1]})", flush=True)

    period_names = period_names[:len(period_labels)]

    print(f"[完成] ({len(period_labels)}期)")

    # ========================================
    # Step 4: 获取分红数据
    # ========================================
    print("[4/5] 下载分红数据...", end=" ", flush=True)
    dividend_list = []
    try:
        dividend_out = run_cli(_resolve_cli() + ["dividend", stock_code, "--years", "10"])
        # 解析分红 markdown 表格（在 "**分红历史**" 之后）
        if "**分红历史**" in dividend_out:
            div_parts = dividend_out.split("**分红历史**")
            if len(div_parts) > 1:
                div_table = parse_markdown_table(div_parts[1].strip())
                for row in div_table:
                    report_end_date = row.get("reportEndDate", "")
                    total_cash_div = parse_value(row.get("totalCashDiviComRMB"))
                    if report_end_date and total_cash_div is not None:
                        date_digits = re.sub(r"\D", "", report_end_date)
                        if len(date_digits) >= 8:
                            year = date_digits[:4]
                            month = date_digits[4:6]
                            day = date_digits[6:8]
                            period_date = f"{year}-{month}-{day}"
                        else:
                            continue
                        # 映射分红报告期
                        if month in ("12",):
                            rep = f"{year}年报"
                        elif month == "09":
                            rep = f"{year}三季报"
                        elif month == "06":
                            rep = f"{year}中报"
                        elif month == "03":
                            rep = f"{year}一季报"
                        else:
                            rep = f"{year}年报"
                        dividend_list.append({
                            "报告期": rep,
                            "期间": period_date,
                            "分红总额": total_cash_div,
                            "股利支付率": None,
                        })
    except Exception as e:
        print(f"\n  分红数据获取失败: {e}", flush=True)
    print(f"[完成] ({len(dividend_list)}条)")

    # ========================================
    # Step 5: 输出结果 JSON
    # ========================================
    print("[5/5] 生成输出文件...", end=" ", flush=True)

    # 行业检测（简单判断）
    is_financial = False
    zcfz_rows = parsed.get("zcfz", [])
    if zcfz_rows:
        first_row = zcfz_rows[0]
        enterprise_type = first_row.get("EnterpriseType", "")
        if enterprise_type in ("商业银行", "保险公司", "证券公司", "金融"):
            is_financial = True

    # v1.6.2：金融企业检测到即输出警告（SKILL.md 适用范围限制），由 compute 输出"结果不可采信"
    if is_financial:
        print(f"\n警告：{company_name}（{stock_code}）属于金融类企业（EnterpriseType={enterprise_type}）", flush=True)
        print(f"   本排雷框架不适用于银行/保险/证券等金融企业，排雷分析结果不可采信！", flush=True)
        print(f"   建议中止分析或使用金融业专用指标体系（资本充足率、不良贷款率等）。", flush=True)

    # 合并报表验证（有 SEWithoutMI = 归母净资产 = 合并口径）
    has_se_without_mi = False
    for template_field in zcfz_data:
        if template_field == "归属于母公司所有者权益合计":
            vals = [v for v in zcfz_data[template_field].values() if v is not None]
            if vals:
                has_se_without_mi = True
                break

    output = {
        "stock_code": stock_code,
        "company_name": company_name,
        "mode": "annual",
        "is_financial": is_financial,
        "is_consolidated": has_se_without_mi,
        "has_restated": False,
        "restated_periods": [],
        "periods": period_labels,
        "period_names": period_names[:len(period_labels)],
        "balance_sheet": zcfz_data,
        "profit_statement": lrb_data,
        "cash_flow_statement": xjll_data,
        "abstract": {},       # WeStock 不提供财务摘要数据
        "dividend": dividend_list,
        "pledge_ratio": None, # WeStock 不提供质押数据
        "_data_source": "westock-data-clawhub",
    }

    # 保存 JSON
    output_file = f"{stock_code}_合并财报数据.json"
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"[完成]")
    print(f"\n{'='*60}")
    print(f"[完成] 数据已保存至: {output_file}")
    print(f"{'='*60}")

    print(f"\n数据摘要:")
    print(f"  资产负债表: {len(zcfz_data)} 个科目")
    print(f"  利润表: {len(lrb_data)} 个科目")
    print(f"  现金流量表: {len(xjll_data)} 个科目")
    print(f"  分红数据: {len(dividend_list)} 条")
    print(f"  数据源: WeStock (westock-data-clawhub)")

    return output


if __name__ == "__main__":
    main()