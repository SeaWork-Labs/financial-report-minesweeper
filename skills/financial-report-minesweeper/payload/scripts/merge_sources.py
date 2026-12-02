#!/usr/bin/env python3
"""
财报排雷 — 双数据源合并脚本（版本号见 scripts/_version.py）

合并 westock-mcp（第一来源）+ wind-mcp（第二来源补缺/交叉验证）。

输入：
  1. <code>_合并财报数据.json   — westock-mcp 获取的三大报表基础数据
  2. <code>_wind补丁.json       — wind-mcp 获取的补缺字段（agent 按 SKILL.md「wind 查询模板」整理，统一亿元口径）

输出：
  <code>_合并财报数据.json（覆盖写入）— 合并后的完整数据，含：
    - wind 补入的缺失字段（应收账款/应付票据/少数股东权益/少数股东损益/合并净利润/所得税费用/
      利息费用/利息收入/资本开支/支付税费/分配股利付息等）
    - 分字段数据源标注 _field_sources
    - 交叉验证结果 _cross_check（两源同科目差异>1% 时输出数据警告）
    - 合并说明 _merge_report

用法：
    python merge_sources.py <code>_合并财报数据.json <code>_wind补丁.json
"""

import json
import sys
import os

# 强制UTF-8输出（Windows GBK兼容）
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')

# ============================================================
# wind 补丁 → 三大报表模板字段映射（与 westock 字段名对齐）
# ============================================================
WIND_BS_MAP = {
    "应收账款": "应收账款",
    "应付票据": "应付票据",
    "少数股东权益": "少数股东权益",
    "应收款项融资": "应收款项融资",   # 可选：wind 也提供时交叉验证
    "InterestBearDebt": "InterestBearDebt",  # 有息负债总额（wind 汇总值，MCP 路径下明细缺失时的兜底）
}
WIND_PL_MAP = {
    "净利润": "净利润",                   # 合并净利润（真实值，覆盖归母近似）
    "四、净利润": "四、净利润",
    "少数股东损益": "少数股东损益",
    "所得税费用": "所得税费用",
    "其中：利息费用": "其中：利息费用",
    "其中：利息收入": "其中：利息收入",
    "资产减值损失": "资产减值损失",         # v1.6.3：westock 不返回，wind 提供 → 恢复模块三 3.4 判定
    "信用减值损失": "信用减值损失",         # v1.6.3：应收类资产减值参考项
}
WIND_CF_MAP = {
    "购建固定资产、无形资产和其他长期资产支付的现金": "购建固定资产、无形资产和其他长期资产支付的现金",  # 资本开支
    "支付的各项税费": "支付的各项税费",
    "分配股利、利润或偿付利息支付的现金": "分配股利、利润或偿付利息支付的现金",
}

# 交叉验证科目（两源都有时对比，westock 优先）
CROSS_CHECK_BS = ["货币资金", "存货", "资产总计", "负债总计", "应收款项融资", "合同负债"]
CROSS_CHECK_PL = ["营业收入", "营业成本", "财务费用", "归属于母公司所有者的净利润", "扣除非经常性损益后的净利润"]
CROSS_CHECK_CF = ["经营活动产生的现金流量净额", "投资活动产生的现金流量净额", "筹资活动产生的现金流量净额", "销售商品、提供劳务收到的现金"]

CROSS_DIFF_TOLERANCE = 0.01   # 相对差异 > 1% 视为不一致（数据警告）
CROSS_ABS_TOLERANCE = 0.01    # 绝对差异 > 0.01 亿元时才算（极小值豁免）


def load_json(path, required=True):
    if not os.path.exists(path):
        if required:
            print(f"[错误] 文件不存在: {path}")
            sys.exit(1)
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def merge_field(westock_stmt, wind_stmt, template_field, field_sources, source="wind-mcp"):
    """将 wind 字段合并进 westock 报表结构（仅补缺，不覆盖已有值）"""
    if template_field not in wind_stmt:
        return False
    wind_vals = wind_stmt[template_field]
    if not wind_vals:
        return False
    merged = False
    for period, val in wind_vals.items():
        cur = westock_stmt.get(template_field, {}).get(period)
        if cur is None and val is not None:
            westock_stmt.setdefault(template_field, {})[period] = val
            field_sources.setdefault(template_field, {})[period] = source
            merged = True
    return merged


def cross_check(westock_stmt, wind_stmt, template_fields, warnings, field_sources):
    """同科目两源交叉验证：差异>阈值 → 数据警告（保留 westock 值）"""
    for tf in template_fields:
        if tf not in westock_stmt or tf not in wind_stmt:
            continue
        for period in westock_stmt[tf]:
            w = westock_stmt[tf].get(period)
            v = wind_stmt[tf].get(period)
            if w is None or v is None:
                continue
            diff = abs(w - v)
            rel = diff / abs(w) if w != 0 else diff
            if diff > CROSS_ABS_TOLERANCE and rel > CROSS_DIFF_TOLERANCE:
                warnings.append(
                    f"警告：交叉验证差异：{tf} {period} westock={w:.4f}亿 vs wind={v:.4f}亿"
                    f"（差异{rel*100:.1f}%，保留 westock 第一来源值）"
                )


def sanity_check(data, warnings):
    """绝对合理性校验（v1.6.2）：防 wind 补丁单位换算错误在无参照字段时漏检"""
    bs = data.get("balance_sheet", {})
    pl = data.get("profit_statement", {})
    periods = data.get("periods", [])
    checks = [
        ("应付票据", bs.get("应付票据"), "资产总计", bs.get("资产总计")),
        ("应收账款", bs.get("应收账款"), "营业收入", pl.get("营业收入")),
        ("存货", bs.get("存货"), "资产总计", bs.get("资产总计")),
        ("少数股东权益", bs.get("少数股东权益"), "所有者权益合计", bs.get("所有者权益合计")),
        ("少数股东损益", pl.get("少数股东损益"), "净利润", pl.get("净利润")),
    ]
    for name, val_map, ref_name, ref_map in checks:
        if not val_map or not ref_map:
            continue
        for p in periods:
            v, ref = val_map.get(p), ref_map.get(p)
            if v is not None and ref is not None and ref != 0 and abs(v) > abs(ref):
                warnings.append(
                    f"警告：数据合理性异常：{name} {p}={v:.4f}亿 大于参照 {ref_name}={ref:.4f}亿，"
                    f"疑似 wind 补丁单位换算错误，请核对（单位约定：亿元）"
                )


def main():
    if len(sys.argv) < 3:
        print("用法: python merge_sources.py <westock_合并财报数据.json> <wind补丁.json>")
        print("示例: python merge_sources.py sh600809_山西汾酒_合并财报数据.json sh600809_山西汾酒_wind补丁.json")
        sys.exit(1)

    westock_path, wind_path = sys.argv[1], sys.argv[2]
    data = load_json(westock_path)
    wind = load_json(wind_path)

    warnings = []
    field_sources = data.get("_field_sources", {})

    bs = data.setdefault("balance_sheet", {})
    pl = data.setdefault("profit_statement", {})
    cf = data.setdefault("cash_flow_statement", {})

    wind_bs = wind.get("balance_sheet", {})
    wind_pl = wind.get("profit_statement", {})
    wind_cf = wind.get("cash_flow_statement", {})

    merged_count = {"bs": 0, "pl": 0, "cf": 0}

    # ---- 0. wind 财务摘要（加权ROE 等）合并 ----
    # wind get_stock_fundamentals 提供「加权ROE/摊薄ROE/平均ROE」（单位 %），
    # 合入 data["abstract"]（结构 {period: {净资产收益率: 小数}}，与 compute 期望一致），
    # compute 优先取真实值，不再推导近似
    wind_abs = wind.get("abstract", {})
    if wind_abs:
        abstract = data.setdefault("abstract", {})
        for tf, period_map in wind_abs.items():
            if tf != "净资产收益率":
                continue  # 当前仅消费加权ROE
            for period, val in period_map.items():
                if val is None:
                    continue
                # % → 小数（如 19.7% → 0.197）
                # v1.8.0 防护：wind 偶尔直接返回小数（0.197），原实现一律再除以 100，
                #            会把 19.7% 缩小成 0.197% → 加权ROE 恒判「偏低」，还会连带影响
                #            「加权ROE>15% 但扣非ROE<10%」的盈利质量虚高判定。
                try:
                    raw_val = float(val)
                except (ValueError, TypeError):
                    continue
                roe_val = round(raw_val if abs(raw_val) <= 1.0 else raw_val / 100.0, 6)
                abstract.setdefault(period, {})[tf] = roe_val
                field_sources.setdefault(f"abstract.{tf}", {})[period] = "wind-mcp"

    # ---- 1. wind 补缺 ----
    for wf, tf in WIND_BS_MAP.items():
        if wf in wind_bs and merge_field(bs, wind_bs, tf, field_sources):
            merged_count["bs"] += 1
    for wf, tf in WIND_PL_MAP.items():
        if wf in wind_pl and merge_field(pl, wind_pl, tf, field_sources):
            merged_count["pl"] += 1
    for wf, tf in WIND_CF_MAP.items():
        if wf in wind_cf and merge_field(cf, wind_cf, tf, field_sources):
            merged_count["cf"] += 1

    # ---- 1b. 净利润口径强制修正 ----
    # westock 的「净利润」是归母净利润近似（无合并口径）；wind 提供真实合并净利润时**必须覆盖**
    # （补缺逻辑只填 None，无法覆盖近似值，故单独处理）。
    for tf in ("净利润", "四、净利润"):
        if tf in wind_pl and wind_pl[tf]:
            overwritten = False
            for period, val in wind_pl[tf].items():
                if val is not None:
                    pl.setdefault(tf, {})[period] = val
                    field_sources.setdefault(tf, {})[period] = "wind-mcp"
                    overwritten = True
            if overwritten and tf not in ("四、净利润",):
                merged_count["pl"] += 0  # 已在补缺循环中计数；此处仅做覆盖

    # ---- 2. 特殊口径修正：westock 的「应付账款」实为含应付票据的合并口径 ----
    # 交叉验证实测：westock NotAccountsPayable(42.18亿) = wind 应付账款(32.29亿) + wind 应付票据(9.89亿)
    # 若 wind 提供了应付票据，则用 wind 应付账款覆盖 westock 应付账款，避免应付合计重复计算
    if "应付票据" in bs and any(v is not None for v in bs["应付票据"].values()):
        wind_ap = wind_bs.get("应付账款")
        if wind_ap:
            replaced = 0
            for period, val in wind_ap.items():
                if val is not None and period in bs.get("应付账款", {}):
                    bs["应付账款"][period] = val
                    field_sources.setdefault("应付账款", {})[period] = "wind-mcp"
                    replaced += 1
            if replaced > 0:
                warnings.append("说明：口径修正：westock「应付账款」实为含应付票据合并口径，已用 wind 应付账款（不含票）替换，应付票据单列，避免重复计算")

    # ---- 2b. 特殊口径修正：westock 的「应收票据」实为含应收账款的合并口径（v1.6.3 新增）----
    # 实测（海康威视 sz002415）：westock BillAccReceivable(2025=328.6374亿)
    #   = wind 应收票据(30.5136亿) + wind 应收账款(298.1238亿)，四期恒等式全部吻合。
    # 原实现仅对应付做口径修正、对应收缺失 → wind 应收账款补入后
    #   「应收合计 = 应收票据 + 应收账款 + 应收款项融资」会把应收账款重复计一次（多计约300亿），
    #   导致应收占营收比、应收周转率、保守速动比率、供应链净占款差额等指标系统性失真。
    # 修正策略（带恒等式校验，避免误改纯票据口径的公司）：
    #   仅当 |westock应收票据 - (wind应收票据 + wind应收账款)| / westock应收票据 < 2% 时，
    #   确认为合并口径，用 wind 应收票据（不含账款）覆盖，应收账款单列。
    wind_br = wind_bs.get("应收票据")
    wind_ar = wind_bs.get("应收账款")
    if wind_br and wind_ar and bs.get("应收票据"):
        replaced_rec = 0
        for period in list(bs["应收票据"].keys()):
            w_combined = bs["应收票据"].get(period)
            v_br, v_ar = wind_br.get(period), wind_ar.get(period)
            if w_combined is None or v_br is None or v_ar is None or w_combined == 0:
                continue
            if abs(w_combined - (v_br + v_ar)) / abs(w_combined) < 0.02:
                bs["应收票据"][period] = v_br
                field_sources.setdefault("应收票据", {})[period] = "wind-mcp"
                replaced_rec += 1
        if replaced_rec > 0:
            warnings.append(
                f"说明：口径修正：westock「应收票据」实为含应收账款合并口径（{replaced_rec}期经恒等式校验确认），"
                "已用 wind 应收票据（不含账款）替换，应收账款单列，避免应收合计重复计算")

    # ---- 3. 净利润口径修正 ----
    # westock 无合并净利润（用归母近似）；wind 提供真实合并净利润 → 已通过 merge_field 覆盖。
    # 若合并净利润与归母不同，则记录说明（compute 的「归母/合并偏离度」指标恢复可用）
    if "净利润" in pl and "归属于母公司所有者的净利润" in pl:
        net_vals = pl["净利润"]
        parent_vals = pl["归属于母公司所有者的净利润"]
        diff_periods = [p for p in net_vals
                        if net_vals.get(p) is not None and parent_vals.get(p) is not None
                        and abs(net_vals[p] - parent_vals[p]) > 0.005]
        if diff_periods:
            warnings.append(f"说明：净利润已用 wind 合并口径（归母+少数股东损益），与归母净利润存在差异的期间：{', '.join(diff_periods)}")
        data["_net_profit_source"] = "wind-mcp" if diff_periods else "westock-mcp(归母近似)"

    # ---- 3b. 分红数据补缺（v1.6.3 新增）----
    # westock data_dividend 对部分标的返回空（实测海康威视 sz002415 空），
    # wind get_stock_events 可提供「年度现金分红总额」→ 补入 data["dividend"]，
    # 恢复模块六 6.2.4「现金分红率」及 6.4.2「分红可持续性」判定（原缺失时标【无公开数据】）。
    # 补丁格式：{"dividend": [{"期间": "2025-12-31", "分红总额": 105.396}, ...]}（单位亿元）
    # v1.8.0：改为「逐期补缺」而非「仅在整体为空时整体替换」。
    #   原实现 `if wind_div and not data.get("dividend")` 只在 westock 完全没返回时才用 wind；
    #   一旦 westock 返回了 1 期、wind 有 4 期，缺失的 3 期既不补也不提示，
    #   6.2.4「连续 2 期 0 分红」会因缺数据被算成「确认为 0」。
    #   现按「期间」逐期合并：westock 已有该期则不覆盖（第一来源优先），缺的才补。
    wind_div = wind.get("dividend", [])
    if wind_div:
        cur_div = data.setdefault("dividend", [])
        have = {d.get("期间") for d in cur_div if d.get("期间")}
        added = 0
        for d in wind_div:
            p_div = d.get("期间")
            if not p_div or p_div in have:
                continue
            cur_div.append(d)
            have.add(p_div)
            field_sources.setdefault("分红总额", {})[p_div] = "wind-mcp"
            added += 1
        if added:
            warnings.append(
                f"说明：分红数据由 wind 第二来源补入 {added} 期"
                f"（合并后共 {len(cur_div)} 期，westock 原覆盖 {len(have) - added} 期）")

    # ---- 4. 交叉验证（基础科目两源对比） ----
    wind_cross = wind.get("cross_check", {})
    if wind_cross:
        cross_check(bs, wind_cross, CROSS_CHECK_BS, warnings, field_sources)
        cross_check(pl, wind_cross, CROSS_CHECK_PL, warnings, field_sources)
        cross_check(cf, wind_cross, CROSS_CHECK_CF, warnings, field_sources)

    # ---- 4b. 绝对合理性校验（防单位换算错误） ----
    sanity_check(data, warnings)

    # ---- 5. 数据源标注 ----
    data["_data_source"] = "westock-mcp(第一来源) + wind-mcp(第二来源)"
    data["_field_sources"] = field_sources
    data["_wind_queries"] = wind.get("_queries", [])
    data["_merge_report"] = {
        "merged_fields": {"balance_sheet": merged_count["bs"], "profit_statement": merged_count["pl"],
                          "cash_flow_statement": merged_count["cf"]},
        "warnings": warnings,
    }

    # ---- 保存 ----
    with open(westock_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"[完成] 双源合并完成: {westock_path}")
    print(f"  wind 补缺: 资产负债表 {merged_count['bs']} 科目 / 利润表 {merged_count['pl']} 科目 / 现金流量表 {merged_count['cf']} 科目")
    if warnings:
        print(f"  合并说明与警告 {len(warnings)} 条:")
        for w in warnings:
            print(f"    {w}")
    print(f"  数据源: {data['_data_source']}")


if __name__ == "__main__":
    main()
