#!/usr/bin/env python3
"""
财报排雷 — 利息收入补丁脚本（版本号见 scripts/_version.py）
仅通过 akshare (同花顺 THS) 获取「其中：利息收入」字段，
其余数据仍使用 WeStock Data。

用法：
    python patch_interest_income.py <WeStock_JSON文件>
    python patch_interest_income.py sz000100_TCL科技_合并财报数据.json
"""

import akshare as ak
import json
import sys

# 强制UTF-8输出（Windows GBK兼容）
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')


def main():
    if len(sys.argv) < 2:
        print("用法: python patch_interest_income.py <WeStock_合并财报数据.json>")
        sys.exit(1)

    json_path = sys.argv[1]

    # 读取 WeStock JSON
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    stock_code = data.get("stock_code", "")
    periods = data.get("periods", [])
    company_name = data.get("company_name", stock_code)

    if not periods:
        print("警告：未找到报告期数据，跳过利息收入补丁")
        sys.exit(0)

    # 去掉 WeStock 前缀 (sh/sz/bj/hk/us) → 纯数字代码
    # v1.6.2：原 lstrip("shszbj") 是字符集剥离（会误删代码中的 s/h/z/b/j 字符），改为前缀正则剥离
    import re as _re
    raw_code = _re.sub(r"^(sh|sz|bj|hk|us)", "", stock_code)

    print(f">>> 利息收入补丁：{company_name} ({raw_code})")
    print(f"    目标期间：{periods}")

    # ============================================================
    # Step 1: 通过 akshare 获取同花顺利润表
    # ============================================================
    print("[1/2] 通过 akshare 获取利润表...", end=" ", flush=True)
    try:
        df_pl = ak.stock_financial_benefit_ths(symbol=raw_code, indicator="按报告期")
    except Exception as e:
        print(f"\n[错误] akshare 利润表获取失败: {e}")
        sys.exit(1)

    # 筛选目标列：报告期 + 其中：利息收入
    col_period = None
    col_interest = None
    for col in df_pl.columns:
        if "报告期" in col:
            col_period = col
        if "利息收入" in col and "其中" in col:
            col_interest = col

    # 兜底：部分版本列名可能不带"其中"
    if col_interest is None:
        for col in df_pl.columns:
            if col == "利息收入":
                col_interest = col
                break

    if col_period is None:
        print(f"\n[错误] 未找到「报告期」列，实际列名: {list(df_pl.columns[:5])}")
        sys.exit(1)

    if col_interest is None:
        print(f"\n[错误] 未找到「利息收入」列，实际列名: {list(df_pl.columns)}")
        sys.exit(1)

    print(f"[完成] (列={col_interest}, 共{len(df_pl)}行)")

    # ============================================================
    # Step 2: 提取利息收入，注入 WeStock JSON
    # ============================================================
    print("[2/2] 匹配期间并注入利息收入...", end=" ", flush=True)

    ps = data.get("profit_statement", {})
    matched = 0

    for _, row in df_pl.iterrows():
        period = str(row[col_period]).strip()
        # THS 返回的报告期可能是不同格式，统一为 YYYY-MM-DD
        if len(period) == 10 and period.count("-") == 2:
            pass  # already YYYY-MM-DD
        else:
            continue

        if period not in periods:
            continue

        raw_val = row[col_interest]
        # 同花顺返回格式：数值、None、"False"、"—" 或带单位字符串（如"1.23亿"）
        val = None
        try:
            if raw_val is None or raw_val is False or raw_val == "False" or raw_val == "":
                val = None
            elif isinstance(raw_val, (int, float)):
                import math
                if math.isinf(raw_val) or math.isnan(raw_val):
                    val = None
                else:
                    val = raw_val / 100000000  # 元 → 亿元
            else:
                s = str(raw_val).replace(",", "").strip()
                if "—" in s or s == "":
                    val = None
                elif "万亿" in s:
                    s = s.replace("万亿", "")
                    val = float(s) * 10000
                elif "亿" in s:
                    s = s.replace("亿", "")
                    val = float(s)
                elif "万" in s:
                    s = s.replace("万", "")
                    val = float(s) / 10000
                else:
                    v = float(s)
                    val = v / 100000000
        except (ValueError, TypeError):
            val = None

        # 注入到两个口径：工具名 和 别名
        ps.setdefault("其中：利息收入", {})[period] = val
        # 同时也填充利息收入别名，兼容计算脚本多别名查找
        if ps.get("利息收入") is None:
            ps.setdefault("利息收入", {})[period] = val
        else:
            ps["利息收入"][period] = val

        matched += 1
        status = f"{val:.6f}亿" if val is not None else "无数据"
        print(f"\n    {period}: {status}", end="", flush=True)

    if matched == 0:
        print(f"\n警告：未匹配到任何目标期间的利息收入数据")

    print(f"\n    总计匹配 {matched}/{len(periods)} 期")
    data["_interest_income_source"] = "akshare-THS"
    print("[完成]")

    # ============================================================
    # 保存
    # ============================================================
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f">>> 已更新：{json_path}")


if __name__ == "__main__":
    main()
