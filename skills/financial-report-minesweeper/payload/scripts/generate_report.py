#!/usr/bin/env python3
"""
财报排雷 — 报告生成器
读取 compute_indicators.py 输出的 JSON，按 templates.md 模板生成 MD + HTML 双格式报告

用法：
    python generate_report.py <code>_排雷指标.json

版本号统一由 scripts/_version.py 管理（v1.7.0 起），本文件不再硬编码。
"""

import json
import re
import sys
import os
from datetime import datetime

# 强制UTF-8输出（Windows GBK兼容）
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from _version import VERSION
except ImportError:      # 单独拷走脚本时兜底
    VERSION = "unknown"

# ============================================================
# 数据缺失统计口径（v1.7.0）
# ============================================================
# 只统计「报告对外展示的指标字段」，排除 raw 里以 _ 开头的内部字段（_period / _cash_rich /
# _stock_signals / _npr_crit 等 70+ 个）。原实现 `for k, v in r.items() if v is None`
# 会把全部内部字段算进去，导致「共标注【无公开数据】316 项」这类虚高约一个量级的口径。
NODATA_TRACKED_FIELDS = (
    # 模块一 偿债
    "货币资金", "短期借款", "一年到期", "长期借款", "应付债券", "租赁负债", "InterestBearDebt",
    "短期有息负债", "有息负债总额", "货资比短债", "利息保障倍数", "现金利息保障倍数",
    "资金利息率", "存贷双高", "流动比率", "速动比率", "保守速动比率", "控股股东质押比例",
    # 模块二 经营类资产
    "应收票据", "应收账款", "应收款项融资", "应收合计", "应收占营收比", "应收营收增速差",
    "应收周转率", "存货", "存货占营收比", "存货营收增速差", "存货周转率", "合同负债",
    "合同负债占营收比",
    # 模块三 长期资产
    "在建工程", "在建工程占资产比", "在建工程增速", "商誉", "商誉占归母比", "资产减值损失",
    # 模块四 负债权益
    "总负债", "总资产", "资产负债率", "有息负债率", "经营性负债占比", "应付合计",
    "应付周转率", "少数股东损益", "供应链差额", "供应链差额占营收比",
    # 模块五 利润质量
    "营业收入", "营业成本", "毛利率", "销售收现比", "销售费用率", "管理费用率", "研发费用率",
    "财务费用率", "营业利润占利润比", "扣非净利润", "扣非占比", "扣非ROE", "加权ROE",
    "非经常依赖度", "扣非归母比", "归母占合并比", "虚假增长",
    # 模块六 现金流
    "CFO", "CFI", "CFF", "销售收现", "自由现金流", "净利润现金比率", "经营现金净额营收比",
    "现金分红率", "净利润含金量", "借款占筹资比", "分红总额", "纸面富贵",
)


def count_nodata(raw):
    """按「指标-期间」统计缺失项，并返回全期缺失的指标数。

    返回 (缺失指标×期间 组合数, 全期缺失指标数)
    """
    if not raw:
        return 0, 0
    total = 0
    all_missing = 0
    for f in NODATA_TRACKED_FIELDS:
        miss = sum(1 for r in raw if r.get(f) is None)
        total += miss
        if miss == len(raw):
            all_missing += 1
    return total, all_missing

# ============================================================
# 配置常量
# ============================================================
DAYS_PER_YEAR = 360       # 存货/应收周转天数计算用
DATA_ANOMALY_PCT = 100    # pct超过此值视为数据异常（10000%）


def assess_report_quality(raw, method="unified"):
    """统一评估报表质量（扣非占比 + 现金流质量双维度）

    v1.8.0 修复：原实现用
        deduct_vals = [... if not None]; avg_deduct = sum(...)/len(...) if deduct_vals else 0
    在扣非净利润整段缺失时 avg_deduct 落到 0，直接命中 else 分支返回「较差」——
    数据没取到被当成质量差。现改为显式返回「数据不足」，与「已确认质量差」区分
    （SKILL 要求缺失标【无公开数据】，禁止伪装成结论）。

    Args:
        raw: 各期原始数据列表
        method: "unified"(统一) / "deduct_only"(仅扣非，旧逻辑) / "strict"(严格)
    """
    deduct_vals = [r.get("扣非占比") for r in raw if r.get("扣非占比") is not None]
    cfo_vals = [r.get("净利润现金比率") for r in raw if r.get("净利润现金比率") is not None]
    if not deduct_vals:
        # 扣非口径不可得 → 不做质量分档（净利现金比率不足以单独定档）
        return "数据不足"
    if all(r.get("毛利率") is None for r in raw):
        # 毛利率是报表质量最基础的维度（营业成本缺失时不可算）。
        # 原实现只看扣非占比与现金流，实测成本整段缺失仍能评「优秀」——缺失被当成利好。
        return "数据不足"
    good_deduct = sum(1 for v in deduct_vals if 0.8 < v < 1.2)
    good_cfo = sum(1 for v in cfo_vals if v > 0.8)
    avg_deduct = sum(deduct_vals) / len(deduct_vals)

    if good_deduct >= 3 and good_cfo >= 2:
        return "优秀"
    elif avg_deduct > 0.7 and good_cfo >= 1:
        return "良好"
    elif avg_deduct > 0.5:
        return "一般"
    else:
        return "较差"


def quality_comment(quality):
    """报表质量 → 一句话说明（含「数据不足」分支，禁止缺数据时给出定性结论）"""
    return {
        "优秀": "扣非占比较高，主业盈利扎实",
        "良好": "扣非占比较高，主业盈利扎实",
        "一般": "扣非占比一般，利润与现金流匹配度偏低",
        "较差": "扣非占比低，依赖非经常性损益",
        "数据不足": "扣非净利润数据缺失，报表质量无法定量判定",
    }.get(quality, "扣非占比低，依赖非经常性损益")


def cfo_health_verdict(raw):
    """评估经营现金流健康度"""
    latest = raw[-1]
    latest_cfo = latest.get("CFO")
    latest_net = latest.get("归母净利润")

    if latest_cfo is None or latest_net is None:
        return "现金流数据缺失"

    if latest_net > 0:
        # 净利润为正：比较CFO/净利
        if latest_cfo > latest_net * 0.8:
            return "经营现金流充裕"
        elif latest_cfo > 0:
            return "经营现金流紧张"
        else:
            return "经营现金流为负"
    else:
        # 净利润为负：看CFO绝对规模与趋势
        cfo_up = sum(1 for i in range(1, len(raw))
                     if raw[i].get("CFO") is not None and raw[i - 1].get("CFO") is not None
                     and raw[i]["CFO"] > raw[i - 1]["CFO"])
        if latest_cfo > 0:
            return "经营现金流为正但利润亏损"
        elif cfo_up >= 2:
            return "经营现金流虽为负但边际改善"
        else:
            return "经营现金流持续为负，与净利润同向下降"


def fmt(val, decimals=2, suffix="", none_str="【无公开数据】"):
    """格式化数值"""
    if val is None or val == "__NODATA__":
        return none_str
    if isinstance(val, float):
        return f"{val:.{decimals}f}{suffix}"
    if isinstance(val, bool):
        return "是" if val else "否"
    return str(val) + suffix


def pct(val, decimals=2):
    """百分比格式化"""
    if val is None or val == "__NODATA__":
        return "【无公开数据】"
    if abs(val) > DATA_ANOMALY_PCT:  # 超过10000%视为数据异常
        return "【数据异常】"
    return f"{val * 100:.{decimals}f}%"


RATE_ANOMALY_MAX = 50000   # 比率/周转次数超过此值视为数据异常（如分母缺失导致的失真）

def rate(val):
    """比率格式化"""
    if val is None or val == "__NODATA__":
        return "【无公开数据】"
    if val == "NO_SHORT_DEBT":
        return "∞（无短债）"
    if isinstance(val, (int, float)) and abs(val) > RATE_ANOMALY_MAX:
        return "【数据异常】"
    return f"{val:.2f}"


def growth_fmt(val):
    """增速格式化"""
    if val is None:
        return "基期"
    return f"{val:+.2f}%"


# ============================================================
# 投资可投性判定（v1.6.2：严格挂钩五级风险矩阵）
# ============================================================
RISK_LEVELS = ("【正常】", "【谨慎关注】", "【关注】", "【规避】", "【坚决回避】")


def invest_verdict(risk_level, fraud_triggered, emoji=False):
    """投资判定挂钩五级风险矩阵（SKILL.md 排雷判定矩阵）

    v1.9.0：移除表情符号。原实现返回「带符号版/纯文字版」两套文案，
    `emoji` 参数仅决定用哪套；现两路统一为纯文字，参数保留以兼容既有调用。
    """
    # 容忍「【正常】— 未触发排雷阈值」这类带描述后缀的值，仅取【】内等级
    m = re.match(r"^【([^】]+)】", risk_level or "")
    level = f"【{m.group(1)}】" if m else (risk_level or "")
    mapping = {
        "【正常】": "可投",
        "【谨慎关注】": "可投（观察）",
        "【关注】": "谨慎投",
        "【规避】": "不建议持有",
        "【坚决回避】": "不可投",
    }
    if fraud_triggered:
        return "不可投"
    return mapping.get(level, "待评估")


def fraud_verdict(results):
    """舞弊风险三态判定（v1.8.0）

    原实现：`'高' if fraud_triggered else '无' if not results['fraud_lines'] else '待核查'`
    —— 第三个分支恒不可达（fraud_triggered 本身就是 len(fraud_lines) > 0）。
    而 5 条舞弊红线里「审计意见非标」恒无数据，其余 4 条也可能因字段缺失无法判定，
    此时输出「无」等于把「查不了」当成「没问题」。现如实标注不可完全排除部分。
    """
    if results.get("fraud_lines"):
        return "高"
    return "无（审计意见等附注级红线项无数据，无法完全排除）"


def total_signal_items(results):
    """异常项数（v1.9.0）

    按「信号族」计数：同一指标的单期判定与「持续N期」升级描述的是同一个现象，
    合并计 1 项。否则海康威视这类应收/供应链结构性偏高的公司，
    两个信号会被记成 4~6 条，财务风险被抬到「高」而综合等级是「正常」，自相矛盾。
    """
    fam = (results.get("summary") or {}).get("每期信号项数(去重族)") or {}
    if fam:
        return sum(fam.values())
    return sum(len(v) for v in (results.get("anomalies") or {}).values())


def _rec_merged(results):
    """数据源是否把「应收票据」与「应收账款」合并返回（v1.9.0）"""
    for x in results.get("raw") or []:
        if (x.get("应收口径") or "").startswith("应收票据及应收账款合计"):
            return True
    return False


# ============================================================
# HTML 输出辅助函数
# ============================================================

def risk_label(level):
    """风险等级色标"""
    mapping = {"低": "low", "中": "medium", "高": "high", "极高": "critical"}
    cls = mapping.get(level, "low")
    return f'<span class="risk-label risk-label-{cls}">{level}</span>'

def anomaly_item_html(name, detail, is_critical=False):
    """生成异常列表项HTML

    v1.9.0：移除字符图标，改由 anomaly-critical 样式（红底色 + 左侧红边）区分。
    """
    cls = "anomaly-item anomaly-critical" if is_critical else "anomaly-item"
    return f'<li class="{cls}"><span class="anomaly-name">{name}</span><span class="anomaly-detail">：{detail}</span></li>'


# ============================================================
# 模块七/八/九 辅助生成函数
# ============================================================

def build_anomaly_checklist(raw, periods, results):
    """构建 23 项排雷异常清单

    v1.8.0 修复：所有判定在依赖字段缺失时返回【无公开数据】，不再默认落到「否」。
    原实现 `"是" if r.get("商誉占归母比") and r["商誉占归母比"]>0.3 else "否"` 这类写法，
    在字段为 None 时走 else 分支输出「〔正常〕」—— 数据源没给的项被渲染成「确认无异常」。
    实测 MCP 路径（商誉/在建工程/少数股东损益/利息收入常缺）下，23 项里有 4 项恒为「正常」。
    """
    items = []
    NA = "【无公开数据】"

    def check_periods(fn):
        return "；".join(f"P{i+1}:{fn(r, i)}" for i, r in enumerate(raw))

    # 数据缺失占位符（前缀匹配：兼容「【无公开数据-舞弊红线项】」等带后缀变体；
    # 命中即判定「待核查」，禁止归入「〔正常〕」）
    # v1.8.0 新增「不适用」：亏损期比值类判定无意义，同样不得算作「正常」
    NODATA_MARKERS = ("【无公开数据", "【需查年报", "【数据不足", "【数据异常", "不适用")

    for seq, name, fn, risk in [
        # 1.6 存贷双高：三个条件任一输入缺失即无法判定（原实现缺失时输出「否」）
        (1, "存贷双高",
         lambda r, i: (NA if (r.get("有息负债总额") is None or r.get("利息收入") is None
                              or r.get("利息费用") is None or r.get("货币资金") is None)
                       else ("是" if r.get("存贷双高") else "否")), "高"),
        # 2.2 应收增速远超营收（v1.7.0 起仅正差告警；v1.8.0 起基期与缺失分开标注）
        (2, "应收增速远超营收",
         lambda r, i: "基期" if i == 0 else (
             NA if r.get("应收营收增速差") is None
             else ("是" if r["应收营收增速差"] > 20 else "否")), "中"),
        (3, "存货增速远超营收",
         lambda r, i: "基期" if i == 0 else (
             NA if r.get("存货营收增速差") is None
             else ("是" if r["存货营收增速差"] > 20 else "否")), "中"),
        # 6.2.1 经营现金流长期低于净利：亏损期比率无意义，标「不适用」
        (4, "经营现金流长期低于净利",
         lambda r, i: ("不适用(净利润≤0)" if (r.get("净利润") is not None and r["净利润"] <= 0)
                       else (NA if r.get("净利润现金比率") is None
                             else ("是" if r["净利润现金比率"] < 0.8 else "否"))), "高"),
        (5, "在建工程大额长期不转固",
         lambda r, i: "基期" if i == 0 else (
             NA if (r.get("在建工程占资产比") is None or r.get("在建工程增速") is None
                    or raw[i-1].get("在建工程增速") is None)
             else ("是" if (r["在建工程占资产比"] > 0.05
                            and raw[i-1]["在建工程增速"] > 0
                            and r["在建工程增速"] > 0) else "否")), "中"),
        (6, "商誉过高且业绩不达标",
         lambda r, i: NA if r.get("商誉占归母比") is None else (
             "是" if r["商誉占归母比"] > 0.3 else "否"), "高"),
        (7, "扣非净利远低于净利",
         lambda r, i: NA if r.get("扣非占比") is None else (
             "是" if r["扣非占比"] < 0.6 else "否"), "中"),
        (8, "货币资金无法覆盖短债",
         lambda r, i: (NA if r.get("货资比短债") is None
                       else ("否" if r["货资比短债"] == "NO_SHORT_DEBT"
                             or (isinstance(r["货资比短债"], (int, float)) and r["货资比短债"] >= 1)
                             else "是")), "高"),
        # 5.1.2 仅「下跌 > 5pp」告警，与引擎一致
        (9, "毛利率异常波动",
         lambda r, i: "基期" if i == 0 else (
             NA if (r.get("毛利率") is None or raw[i-1].get("毛利率") is None)
             else ("是" if raw[i-1]["毛利率"] - r["毛利率"] > 0.05 else "否")), "中"),
        (10, "研发资本化合理性", lambda r, i: NA, "中"),
        (11, "频繁变更会计政策", lambda r, i: NA, "中"),
        (12, "审计意见非标", lambda r, i: "【无公开数据-舞弊红线项】", "极高"),
        (13, "控股股东高比例质押",
         lambda r, i: (NA if r.get("控股股东质押比例") is None
                       else ("是" if r["控股股东质押比例"] > 50
                             else ("关注" if r["控股股东质押比例"] > 30 else "否"))), "高"),
        (14, "关联交易占比过高", lambda r, i: NA, "高"),
        (15, "利息收入/货币资金<0.15%",
         lambda r, i: NA if not isinstance(r.get("资金利息率"), (int, float)) else (
             "是" if r["资金利息率"] < 0.0015 else "否"), "高"),
        (16, "归母与合并净利偏离",
         lambda r, i: (NA if r.get("归母占合并比") is None
                       else ("是" if (r["归母占合并比"] < 0.9 or r["归母占合并比"] > 1.1) else "否")), "极高"),
        (17, "供应链话语权持续弱势",
         lambda r, i: NA if r.get("供应链差额") is None else (
             "是" if r["供应链差额"] < 0 else "否"), "高"),
        # 5.2.9 依赖度：归母≤0 时引擎已置 None → 标【无公开数据】，不再输出「否」
        (18, "非经常性损益依赖度过高",
         lambda r, i: NA if r.get("非经常依赖度") is None else (
             "是" if r["非经常依赖度"] > 0.5 else "否"), "高"),
        # 5.2.10 主业盈亏：按扣非净利润符号判定（与引擎一致）；
        #          原实现用「扣非/归母」<0，归母为负时比值反转会误判
        (19, "主业持续亏损",
         lambda r, i: (NA if r.get("扣非净利润") is None
                       else ("是" if r["扣非净利润"] < 0 else "否")), "极高"),
        (20, "净利润虚假增长",
         lambda r, i: "基期" if i == 0 else (
             "不适用(基期亏损)" if r.get("净利增速") is None
             else (NA if r.get("扣非增速") is None
                   else ("是" if r.get("虚假增长") else "否"))), "高"),
        # v1.9.0：存货缺失时 _stock_signals 恒为 0，原实现据此判「否（正常）」= 缺数据判正常
        (21, "存货异常与利润舞弊",
         lambda r, i: (NA if r.get("存货") is None
                       else ("是" if r.get("_stock_signals", 0) >= 3
                             else ("部分信号" if r.get("_stock_signals", 0) >= 2 else "否"))), "极高"),
        # v1.9.0：亏损年度「纸面富贵」概念不成立，应标不适用而非「否」
        (22, "净利润纸面富贵",
         lambda r, i: ("不适用(净利润≤0)"
                       if isinstance(r.get("净利润"), (int, float)) and r["净利润"] <= 0
                       else (NA if r.get("纸面富贵") is None
                             else ("是" if r["纸面富贵"] else "否"))), "高"),
        (23, "净利润含金量不足",
         lambda r, i: (NA if not isinstance(r.get("净利润含金量"), (int, float))
                       else ("是" if r["净利润含金量"] <= 0.3 else "否")), "高"),
    ]:
        basis = check_periods(fn)
        # 判定：先判数据缺失（命中占位符 → 待核查，禁止归入正常），再判连续触发（禁止累计误判）
        period_results = [fn(r, i) for i, r in enumerate(raw)]
        has_nodata = any(any(m in str(v) for m in NODATA_MARKERS) for v in period_results)
        if has_nodata:
            verdict = "〔待核查〕"
        else:
            trig_flags = [v in ("是", "部分信号", "需同行对比") for v in period_results]
            # 连续2期及以上触发（从前向后扫描）
            max_run = 0
            cur_run = 0
            for t in trig_flags:
                cur_run = cur_run + 1 if t else 0
                max_run = max(max_run, cur_run)
            if any(trig_flags):
                verdict = "〔连续异常〕" if max_run >= 2 else "〔单期异常〕"
            else:
                verdict = "〔正常〕"
        items.append({"序号": seq, "项目": name, "判定": verdict, "依据": basis, "风险": risk})

    return items


def build_core_indicators(raw):
    """构建 50 项核心指标汇总表，含逐期数值与逐行判定

    v1.8.0 改动：
      1. 期数动态 —— 原实现固定只生成 p1..p4，报告侧 HTML 版按 len(periods) 取
         p5/p6 时直接 KeyError（实测 6 期数据：MD 已写出、HTML 崩溃、一键入口中止）。
         现按实际期数生成 p1..pN，并额外保留 p1..p4 兼容键。
      2. 判定缺失 →「数据不足」—— 原 any_below() 在全期缺失时返回 False，
         判定列一律显示「正常」，把「没取到数据」渲染成「确认正常」。
      3. 阈值与引擎对齐：扣非ROE 0.06 → 0.10（引擎 ROE_LOW）；
         有息负债率 0.30 → 0.40（SKILL 4.2「＞40% 高风险」，异常升级仍为 50%+利息保障<2）。
      4. 「短期有息负债」列改用引擎字段：原实现 (短期借款 or 0)+(一年到期 or 0)，
         MCP 路径短借明细缺失时输出 0，与真实短债相差数倍。
    """
    def trend(key):
        """趋势判定：有效值不足 4 个 → 数据不足（禁止用 3 个点冒充 4 期趋势）"""
        vals = [r.get(key) for r in raw if isinstance(r.get(key), (int, float))]
        if len(vals) < 4:
            return "数据不足"
        diffs = []
        for i in range(1, len(vals)):
            if vals[i] > vals[i - 1]:
                diffs.append(1)
            elif vals[i] < vals[i - 1]:
                diffs.append(-1)
            else:
                diffs.append(0)
        signs = [d for d in diffs if d != 0]
        if len(signs) >= 2 and any(signs[i] != signs[i - 1] for i in range(1, len(signs))):
            return "波动异常"
        if signs and all(s == 1 for s in signs):
            return "持续增长"
        if signs and all(s == -1 for s in signs):
            return "持续下滑"
        up_count = sum(1 for d in diffs if d > 0)
        down_count = sum(1 for d in diffs if d < 0)
        if up_count >= 2:
            return "增长"
        if down_count >= 2:
            return "下滑"
        return "稳定"

    def judge(key, cond, hit, ok="正常", mode="any"):
        """按期判定：数值全缺失 → 「数据不足」；否则任一/全部满足 → hit

        原实现 any_below() 在无有效值时返回 False，判定列输出「正常」，
        等于把「没取到数据」当成「确认正常」，与 SKILL「缺失标【无公开数据】」相悖。
        """
        vals = [r.get(key) for r in raw if isinstance(r.get(key), (int, float))]
        if not vals:
            return "数据不足"
        check = any if mode == "any" else all
        return hit if check(cond(v) for v in vals) else ok

    def trend_judge(key, bad_trends, hit, ok="正常"):
        t = trend(key)
        if t == "数据不足":
            return "数据不足"
        return hit if t in bad_trends else ok

    def judge_cash_cover():
        """货资/短债：无短债 → 无短债；有数值 → 按 <1 判偏低"""
        vals = [r.get("货资比短债") for r in raw]
        nums = [v for v in vals if isinstance(v, (int, float))]
        if any(v == "NO_SHORT_DEBT" for v in vals):
            return "无短债"
        if not nums:
            return "数据不足"
        return "偏低" if any(v < 1.0 for v in nums) else "安全"

    def judge_npr():
        """净利现金比率两档：<0.5 偏低；0.5-0.8 略低"""
        nums = [r.get("净利润现金比率") for r in raw
                if isinstance(r.get("净利润现金比率"), (int, float))]
        if not nums:
            return "数据不足"
        if any(v < 0.5 for v in nums):
            return "偏低"
        if any(v < 0.8 for v in nums):
            return "略低"
        return "正常"

    def judge_dividend():
        """现金分红率：分红数据不可得 → 数据不足（不得判「偏低」或「正常」）"""
        if not any(r.get("分红数据可得") for r in raw):
            return "数据不足"
        nums = [r.get("现金分红率") for r in raw if isinstance(r.get("现金分红率"), (int, float))]
        if not nums:
            return "数据不足"
        return "偏低" if all(v < 0.01 for v in nums) else "正常"

    def judge_supply():
        """供应链差额：全缺失 → 数据不足；全为正 → 强势；否则弱势"""
        if all(r.get("供应链差额") is None for r in raw):
            return "数据不足"
        nums = [r.get("供应链差额") for r in raw if isinstance(r.get("供应链差额"), (int, float))]
        if len(nums) < len(raw):
            return "数据不足"
        return "强势" if all(v > 0 for v in nums) else "弱势"

    def judge_free_cash():
        if all(r.get("自由现金流") is None for r in raw):
            return "数据不足"
        nums = [r.get("自由现金流") for r in raw if isinstance(r.get("自由现金流"), (int, float))]
        if len(nums) < len(raw):
            return "数据不足"
        return "充裕" if all(v > 0 for v in nums) else "紧张"

    # (name, value_fn, judge_fn)
    rows = [
        ("货币资金(亿)", lambda r: fmt(r.get("货币资金"), 2), lambda: trend("货币资金")),
        # v1.8.0：改用引擎字段，避免 MCP 路径短借缺失时显示 0
        ("短期有息负债(亿)", lambda r: fmt(r.get("短期有息负债"), 2), lambda: trend("短期有息负债")),
        ("有息负债总额(亿)", lambda r: fmt(r.get("有息负债总额"), 2), lambda: trend("有息负债总额")),
        ("货资/短期有息负债", lambda r: rate(r.get("货资比短债")), judge_cash_cover),
        ("利息保障倍数", lambda r: rate(r.get("利息保障倍数")),
         lambda: judge("利息保障倍数", lambda v: v < 3, "偏低", "安全")),
        ("存贷双高", lambda r: "是" if r.get("存贷双高") else "否",
         lambda: judge("存贷双高", lambda v: v is True, "〔异常〕")),
        ("资金利息率", lambda r: pct(r.get("资金利息率"), 4),
         lambda: judge("资金利息率", lambda v: v < 0.0015, "偏低")),
        ("应收合计(亿)", lambda r: fmt(r.get("应收合计"), 2),
         lambda: trend_judge("应收合计", ("持续增长", "增长"), "增长")),
        ("应收占营收比", lambda r: pct(r.get("应收占营收比")),
         lambda: judge("应收占营收比", lambda v: v > 0.4, "偏高")),
        ("应收周转率(次)", lambda r: rate(r.get("应收周转率")),
         lambda: trend_judge("应收周转率", ("持续下滑", "下滑"), "下滑")),
        ("存货(亿)", lambda r: fmt(r.get("存货"), 2), lambda: trend("存货")),
        ("存货周转率(次)", lambda r: rate(r.get("存货周转率")),
         lambda: trend_judge("存货周转率", ("持续下滑", "下滑"), "下滑")),
        ("存货周转天数(天)",
         lambda r: fmt(360 / r.get("存货周转率"), 0)
         if isinstance(r.get("存货周转率"), (int, float)) and r["存货周转率"] > 0 else "【无公开数据】",
         lambda: trend_judge("存货周转率", ("持续下滑", "下滑"), "拉长")),
        ("应付合计(亿)", lambda r: fmt(r.get("应付合计"), 2), lambda: trend("应付合计")),
        ("营业收入(亿)", lambda r: fmt(r.get("营业收入"), 2), lambda: trend("营业收入")),
        ("毛利率", lambda r: pct(r.get("毛利率")),
         lambda: trend_judge("毛利率", ("持续下滑", "下滑"), "下滑", "稳定")),
        ("销售收现比", lambda r: rate(r.get("销售收现比")),
         lambda: judge("销售收现比", lambda v: v < 0.9, "偏低")),
        ("经营现金净额营收比", lambda r: rate(r.get("经营现金净额营收比")),
         lambda: judge("经营现金净额营收比", lambda v: v < 0.05, "偏低")),
        ("净利润(亿)", lambda r: fmt(r.get("净利润"), 2), lambda: trend("净利润")),
        ("归母净利润(亿)", lambda r: fmt(r.get("归母净利润"), 2), lambda: trend("归母净利润")),
        ("扣非净利润(亿)", lambda r: fmt(r.get("扣非净利润"), 2), lambda: trend("扣非净利润")),
        ("扣非占比", lambda r: pct(r.get("扣非占比")),
         lambda: judge("扣非占比", lambda v: v < 0.6, "偏低")),
        ("加权ROE", lambda r: pct(r.get("加权ROE")),
         lambda: judge("加权ROE", lambda v: v < 0.10, "偏低")),
        # v1.8.0：0.06 → 0.10，与引擎 ROE_LOW / SKILL 5.2.7「＜10% 资本效率差」一致
        ("扣非ROE", lambda r: pct(r.get("扣非ROE")),
         lambda: judge("扣非ROE", lambda v: v < 0.10, "偏低")),
        ("营业利润/利润总额", lambda r: pct(r.get("营业利润占利润比")),
         lambda: judge("营业利润占利润比", lambda v: v < 0.5, "偏低")),
        ("归母占合并比", lambda r: pct(r.get("归母占合并比")),
         lambda: judge("归母占合并比", lambda v: v < 0.9 or v > 1.1, "偏离")),
        ("CFO(亿)", lambda r: fmt(r.get("CFO"), 2), lambda: trend("CFO")),
        ("CFI(亿)", lambda r: fmt(r.get("CFI"), 2),
         lambda: judge("CFI", lambda v: v < 0, "持续净流出", mode="all")),
        ("CFF(亿)", lambda r: fmt(r.get("CFF"), 2),
         lambda: judge("CFF", lambda v: v < 0, "持续净流出", mode="all")),
        ("净利现金比率", lambda r: rate(r.get("净利润现金比率")), judge_npr),
        ("资本开支(亿)", lambda r: fmt(r.get("资本开支"), 2), lambda: trend("资本开支")),
        ("自由现金流(亿)", lambda r: fmt(r.get("自由现金流"), 2), judge_free_cash),
        ("现金分红率", lambda r: pct(r.get("现金分红率")), judge_dividend),
        ("总资产(亿)", lambda r: fmt(r.get("总资产"), 2), lambda: trend("总资产")),
        ("总负债(亿)", lambda r: fmt(r.get("总负债"), 2), lambda: trend("总负债")),
        ("资产负债率", lambda r: pct(r.get("资产负债率")),
         lambda: judge("资产负债率", lambda v: v > 0.7, "过高")),
        # v1.8.0：0.30 → 0.40（SKILL 4.2「＞40% 高风险」；异常升级仍为 50% 且利息保障<2）
        ("有息负债率", lambda r: pct(r.get("有息负债率")),
         lambda: judge("有息负债率", lambda v: v > 0.40, "偏高")),
        ("归母净资产(亿)", lambda r: fmt(r.get("归母净资产"), 2), lambda: trend("归母净资产")),
        ("商誉/归母权益", lambda r: pct(r.get("商誉占归母比")),
         lambda: judge("商誉占归母比", lambda v: v > 0.3, "偏高")),
        ("控股股东质押率",
         lambda r: f"{r.get('控股股东质押比例'):.2f}%" if r.get('控股股东质押比例') is not None
         else "【无公开数据】",
         lambda: judge("控股股东质押比例", lambda v: v > 50, "偏高",
                       ok=("关注" if any(isinstance(r.get("控股股东质押比例"), (int, float))
                                        and r["控股股东质押比例"] > 30 for r in raw) else "正常"))),
        ("审计意见", lambda r: "【无公开数据】", lambda: "【无公开数据】"),
        ("供应链差额(亿)", lambda r: fmt(r.get("供应链差额"), 2), judge_supply),
        ("非经常依赖度", lambda r: pct(r.get("非经常依赖度")),
         lambda: judge("非经常依赖度", lambda v: abs(v) > 0.5, "偏高")),
        ("扣非/归母", lambda r: rate(r.get("扣非归母比")),
         lambda: judge("扣非归母比", lambda v: v < 0, "亏损")),
        ("现金利息保障倍数", lambda r: rate(r.get("现金利息保障倍数")),
         lambda: judge("现金利息保障倍数", lambda v: v < 5, "偏低")),
        ("净利润含金量", lambda r: pct(r.get("净利润含金量")),
         lambda: judge("净利润含金量", lambda v: v <= 0.3, "偏低")),
        ("流动比率", lambda r: rate(r.get("流动比率")),
         lambda: judge("流动比率", lambda v: v < 1, "偏低")),
        ("速动比率", lambda r: rate(r.get("速动比率")),
         lambda: judge("速动比率", lambda v: v < 0.5, "偏低")),
        ("每股净资产(元)", lambda r: fmt(r.get("每股净资产"), 2), lambda: trend("每股净资产")),
        ("每股经营现金流(元)", lambda r: fmt(r.get("每股经营现金流"), 2),
         lambda: judge("每股经营现金流", lambda v: v < 0, "偏低")),
    ]

    items = []
    n = len(raw)
    for name, fn, judge_fn in rows:
        vals = [fn(raw[i]) for i in range(n)]
        item = {"name": name, "judge": judge_fn()}
        # 按实际期数生成 p1..pN（v1.8.0：原实现固定 p1..p4，六期数据时 HTML 侧 KeyError）
        for i in range(n):
            item[f"p{i+1}"] = vals[i]
        items.append(item)
    return items


def build_fraud_checklist(raw, results):
    """构建舞弊识别专项核查表（含逐期说明）

    v1.8.0 修复：核查结果在依赖字段缺失时输出「〔待核查〕」，不再默认「〔通过〕」。
    原实现 `"〔通过〕" if not any(资金利息率 < 0.0015 for r in raw) else "〔连续异常〕"`，
    在资金利息率整段缺失时 any(...) 为 False → 输出「〔通过〕」，
    等于用「没取到数据」证明「没有问题」。
    """
    NA = "【无公开数据】"

    def per_period(fn):
        return "；".join(f"P{i+1}:{fn(r)}" for i, r in enumerate(raw))

    def verdict(key, cond):
        """单指标核查：无有效值 → 待核查；否则任一满足 → 异常"""
        vals = [r.get(key) for r in raw if isinstance(r.get(key), (int, float))]
        if not vals:
            return "〔待核查〕"
        return "〔连续异常〕" if any(cond(v) for v in vals) else "〔通过〕"

    def combo_verdict(avail_fn, hit_fn):
        """组合条件核查：可用期为空 → 待核查"""
        avail = [r for r in raw if avail_fn(r)]
        if not avail:
            return "〔待核查〕"
        return "〔连续异常〕" if any(hit_fn(r) for r in avail) else "〔通过〕"

    checks = [
        (1, "货币资金真实性", verdict("资金利息率", lambda v: v < 0.0015),
         per_period(lambda r: f"资金利息率{pct(r.get('资金利息率'), 4)}"),
         "核查银行函证、受限说明", "低"),
        (2, "关联交易合理性", "〔待核查〕", per_period(lambda r: NA), "核查隐性关联方、定价公允性", "低"),
        (3, "体外关联交易", "〔待核查〕", per_period(lambda r: NA), "核查隐性关联方、未披露交易", "低"),
        (4, "利润质量",
         verdict("归母占合并比", lambda v: v < 0.9 or v > 1.1),
         per_period(lambda r: f"归母占合并比{pct(r.get('归母占合并比'))}"),
         "核查少数股东损益、非并表主体利润", "低"),
        (5, "资产计价异常",
         verdict("在建工程占资产比", lambda v: v > 0.1),
         per_period(lambda r: f"在建工程占资产比{pct(r.get('在建工程占资产比'))}"),
         "核查在建工程转固、商誉减值", "低"),
        (6, "费用体外转移",
         combo_verdict(lambda r: r.get("销售费用率") is not None and r.get("营收增速") is not None,
                       lambda r: r["销售费用率"] < 0.01 and r["营收增速"] > 0.3),
         per_period(lambda r: f"销售费用率{pct(r.get('销售费用率'))}"),
         "核查费用明细、服务协议", "低"),
        (7, "研发资本化合理性", "【无公开数据-WeStock未提供资本化金额】",
         per_period(lambda r: NA),
         "如需判断需等待 WeStock 字段覆盖；不得切换其他数据源补数", "低"),
        (8, "存货利润质量",
         "〔连续异常〕" if any(r.get("_stock_signals", 0) >= 2 for r in raw) else "〔通过〕",
         per_period(lambda r: f"{r.get('_stock_signals', 0)}/3信号"),
         "核查存货明细、库龄结构（全部3信号=舞弊红线）",
         "低" if not any(r.get("_stock_signals", 0) >= 2 for r in raw) else "中"),
    ]

    items = []
    for seq, name, result, detail, points, risk in checks:
        items.append({"序号": seq, "项目": name, "结果": result, "逐期": detail,
                      "要点": points, "风险": risk})
    return items


# ============================================================
# 报告生成
# ============================================================

# 排雷效果提示（SKILL.md 强制：每次分析结束后必须输出）
MINESWEEPER_TIP = (
    "默认使用连续4年年报数据进行排雷分析，指标计算标准，趋势判定可靠。\n"
    "- 年报模式（默认）：自动筛选最近4期-12-31年报，覆盖完整财年 —— 已启用\n"
    "- 季报模式：季节性波动大，部分科目口径不一致，效果打折扣 —— 不推荐\n"
    "- 少于4期：无法覆盖完整的风险升级规则（持续2期/4期全周期），异常判定不完整 —— 不推荐\n"
    "如需指定年报区间：--start-year 2022 --end-year 2025"
)


def render_financial_statements_md(results):
    """渲染三大财务报表章节（Markdown）——对应模板第一节"""
    fs = results.get("financial_statements", {})
    if not fs:
        return ""
    periods = results["periods"]
    lines = []
    tables = [
        ("表1：资产负债表（合并口径，亿元）", fs.get("balance_sheet", {})),
        ("表2：利润表（合并口径，亿元）", fs.get("profit_statement", {})),
        ("表3：现金流量表（合并口径，亿元）", fs.get("cash_flow_statement", {})),
    ]
    for title, stmt in tables:
        if not stmt:
            continue
        lines.append(f"### {title}")
        lines.append("")
        lines.append("| 科目 | " + " | ".join(f"P{i+1}" for i in range(len(periods))) + " |")
        lines.append("|------|" + "|".join("---" for _ in range(len(periods))) + "|")
        for field, period_map in stmt.items():
            vals = [fmt(period_map.get(p)) for p in periods]
            lines.append(f"| {field} | {' | '.join(vals)} |")
        lines.append("")
        if title.startswith("表1") and _rec_merged(results):
            lines.append("> 注：本表「应收票据」为数据源的「应收票据及应收账款」合并科目，"
                         "票据与账款未分列，银票类判定不可用。")
            lines.append("")
    if not lines:
        return ""
    return "\n".join(lines)


def render_financial_statements_html(results):
    """渲染三大财务报表章节（HTML）——对应模板第一节"""
    fs = results.get("financial_statements", {})
    if not fs:
        return ""
    periods = results["periods"]
    body = []
    tables = [
        ("表1：资产负债表（合并口径，亿元）", fs.get("balance_sheet", {})),
        ("表2：利润表（合并口径，亿元）", fs.get("profit_statement", {})),
        ("表3：现金流量表（合并口径，亿元）", fs.get("cash_flow_statement", {})),
    ]
    for title, stmt in tables:
        if not stmt:
            continue
        body.append(f'<h3>{title}</h3>')
        body.append(f'<table><thead><tr><th>科目</th>{"".join(f"<th>P{i+1}</th>" for i in range(len(periods)))}</tr></thead><tbody>')
        for field, period_map in stmt.items():
            vals = [fmt(period_map.get(p)) for p in periods]
            body.append(f'<tr><td>{field}</td>{"".join(f"<td>{v}</td>" for v in vals)}</tr>')
        body.append('</tbody></table>')
        if title.startswith("表1") and _rec_merged(results):
            body.append('<p class="note">注：本表「应收票据」为数据源的「应收票据及应收账款」合并科目，'
                        '票据与账款未分列，银票类判定不可用。</p>')
    if not body:
        return ""
    return "\n".join(body)


def generate_markdown(results):
    """生成 Markdown 格式报告"""
    periods = results["periods"]
    raw = results["raw"]
    rl = ["P" + str(i+1) for i in range(len(raw))]  # P1, P2, P3, P4

    lines = []
    w = lines.append

    w(f"# 财报排雷分析报告")
    w(f"")
    w(f"**股票代码：{results['stock_code']} | 分析期间：{periods[0]} ~ {periods[-1]} | 合并报表口径**")
    if results["data_quality"]["warnings"]:
        w(f"")
        for dq in results["data_quality"]["warnings"]:
            w(f"> {dq}")
    w(f"")
    w(f"---")
    w(f"")

    # 速览
    w(f"## 排雷速览")
    w(f"")
    s = results["summary"]
    w(f"| 维度 | 结果 |")
    w(f"|------|------|")
    w(f"| 综合风险等级 | {s.get('风险等级','')} |")
    w(f"| 舞弊红线 | {s.get('舞弊红线','')} |")
    w(f"| 单期≥3异常 | {s.get('单期≥3异常','')} |")
    _fam = s.get("每期信号项数(去重族)") or {}
    if _fam:
        w(f"| 每期信号项数 | " + "、".join(f"P{i+1}={v}" for i, v in enumerate(_fam.values()))
          + "（同一信号的单期与跨期判定合并计 1 项） |")
    w(f"")

    # ---- 一、三大财务报表（模板第一节，第一步强制填充产物） ----
    fs_md = render_financial_statements_md(results)
    if fs_md:
        w(f"## 一、三大财务报表（合并口径）")
        w(f"")
        w(fs_md)
        w(f"")

    if results["fraud_lines"]:
        w(f"### 触发舞弊红线")
        for fl in results["fraud_lines"]:
            w(f"- {fl}")
        w(f"")

    # ---- 核心结论卡片（前置，快速了解全局） ----
    fraud_triggered = len(results["fraud_lines"]) > 0
    total_anoms = total_signal_items(results)
    # 报表质量（统一判定）
    quality = assess_report_quality(raw)
    deduct_verdict = quality_comment(quality)
    # 财务风险
    risk_level = "极高" if fraud_triggered else ("高" if total_anoms >= 8 else ("中" if total_anoms >= 4 else "低"))
    # 投资判定（挂钩五级风险矩阵）
    invest = invest_verdict(s.get("风险等级", ""), fraud_triggered, emoji=True)
    # 现金流健康度
    cfo_verdict = cfo_health_verdict(raw)

    w(f"## 核心结论")
    w(f"")
    w(f"| 维度 | 判定 | 一句话 |")
    w(f"|------|------|--------|")
    w(f"| 报表质量 | {quality} | {deduct_verdict} |")
    w(f"| 财务风险 | {risk_level} | {cfo_verdict}，各期异常项合计{total_anoms}项（单期与跨期同族合并计 1 项） |")
    w(f"| 舞弊风险 | {'触发' + str(len(results['fraud_lines'])) + '条红线' if fraud_triggered else '未触发'} | {'舞弊信号明确，需人工核查附注' if fraud_triggered else '未发现明显舞弊信号'} |")
    w(f"| 投资判定 | {invest} | {'综合风险过高，建议回避' if fraud_triggered else ('风险可控，可纳入观察池' if risk_level != '高' else '需谨慎，建议等待更明确的改善信号')} |")
    w(f"")

    # 四期核心数据表
    w(f"## 核心指标四期一览")
    w(f"")
    indicators = [
        ("营业收入(亿)", lambda r: fmt(r.get("营业收入"), 2)),
        ("归母净利润(亿)", lambda r: fmt(r.get("归母净利润"), 2)),
        ("扣非净利润(亿)", lambda r: fmt(r.get("扣非净利润"), 2)),
        ("毛利率", lambda r: pct(r.get("毛利率"))),
        ("扣非占比", lambda r: pct(r.get("扣非占比"))),
        ("货币资金(亿)", lambda r: fmt(r.get("货币资金"), 2)),
        ("有息负债(亿)", lambda r: fmt(r.get("有息负债总额"), 2)),
        ("资产负债率", lambda r: pct(r.get("资产负债率"))),
        ("销售收现比", lambda r: rate(r.get("销售收现比"))),
        ("经营现净额/营收", lambda r: rate(r.get("经营现金净额营收比"))),
        ("净利现金比率", lambda r: rate(r.get("净利润现金比率"))),
        ("自由现金流(亿)", lambda r: fmt(r.get("自由现金流"), 2)),
        ("现金流类型", lambda r: r.get("现金流类型", "")),
        ("存货周转天数(天)", lambda r: fmt(360 / r.get("存货周转率"), 0) if r.get("存货周转率") else "【无公开数据】"),
        ("非经常依赖度", lambda r: pct(r.get("非经常依赖度"))),
        ("流动比率", lambda r: rate(r.get("流动比率"))),
        ("速动比率", lambda r: rate(r.get("速动比率"))),
        ("每股净资产(元)", lambda r: fmt(r.get("每股净资产"), 2)),
        ("每股经营现金流(元)", lambda r: fmt(r.get("每股经营现金流"), 2)),
    ]

    header = "| 指标 | " + " | ".join(f"P{i+1}({periods[i][:4]})" for i in range(len(periods))) + " |"
    sep = "|" + "|".join("---" for _ in range(len(periods)+1)) + "|"
    w(header)
    w(sep)
    for name, fn in indicators:
        vals = [fn(raw[i]) for i in range(len(raw))]
        w(f"| {name} | {' | '.join(vals)} |")
    w(f"")

    # 异常汇总
    w(f"## 异常项汇总")
    w(f"")
    anomalies = results["anomalies"]
    for period in periods:
        anoms = anomalies.get(period, [])
        idx = periods.index(period) + 1
        if anoms:
            w(f"**P{idx} ({period})：{len(anoms)}项异常**")
            for a in anoms:
                w(f"- {a['name']}：{a['detail']}")
        else:
            w(f"**P{idx} ({period})：无异常**")
    w(f"")

    # 数据质量
    if results["data_quality"]["warnings"]:
        w(f"## 数据质量警告")
        for dq in results["data_quality"]["warnings"]:
            w(f"- {dq}")
        w(f"")

    # 模块详细分析
    modules = [
        ("模块一：偿债能力与资金真实性", [
            ("货资/短债", lambda r: rate(r.get("货资比短债"))),
            ("利息保障倍数", lambda r: rate(r.get("利息保障倍数"))),
            ("存贷双高", lambda r: "是" if r.get("存贷双高") else "否"),
            ("资金利息率", lambda r: pct(r.get("资金利息率"), 4)),
            ("流动比率", lambda r: rate(r.get("流动比率"))),
            ("速动比率", lambda r: rate(r.get("速动比率"))),
        ]),
        ("模块二：经营类资产质量", [
            ("应收合计(亿)", lambda r: fmt(r.get("应收合计"), 2)),
            ("应收占营收比", lambda r: pct(r.get("应收占营收比"))),
            ("应收周转率(次)", lambda r: rate(r.get("应收周转率"))),
            ("存货(亿)", lambda r: fmt(r.get("存货"), 2)),
            ("存货周转率(次)", lambda r: rate(r.get("存货周转率"))),
            ("合同负债(亿)", lambda r: fmt(r.get("合同负债"), 2)),
        ]),
        ("模块三：长期资产", [
            ("资产减值损失(亿)", lambda r: fmt(r.get("资产减值损失"), 2)),
            ("商誉/归母权益", lambda r: pct(r.get("商誉占归母比"))),
        ]),
        ("模块四：负债与权益", [
            ("应付合计(亿)", lambda r: fmt(r.get("应付合计"), 2)),
            ("经营性负债占比", lambda r: pct(r.get("经营性负债占比"))),
            ("少数损益占净利比", lambda r: pct(r.get("少数损益占净利比"))),
            ("供应链差额(亿)", lambda r: fmt(r.get("供应链差额"), 2)),
            ("供应链差额占营收比", lambda r: pct(r.get("供应链差额占营收比"))),
        ]),
        ("模块五：利润质量", [
            ("营收增速", lambda r: growth_fmt(r.get("营收增速"))),
            ("四项费率(销/管/研/财)", lambda r: f"{pct(r.get('销售费用率'))} / {pct(r.get('管理费用率'))} / {pct(r.get('研发费用率'))} / {pct(r.get('财务费用率'))}"),
            ("营业利润/利润总额", lambda r: pct(r.get("营业利润占利润比"))),
            ("归母占合并比", lambda r: pct(r.get("归母占合并比"))),
            ("非经常依赖度", lambda r: pct(r.get("非经常依赖度"))),
            ("扣非/归母", lambda r: rate(r.get("扣非归母比"))),
            ("加权ROE", lambda r: pct(r.get("加权ROE"))),
            ("扣非ROE", lambda r: pct(r.get("扣非ROE"))),
            ("虚假增长", lambda r: "是" if r.get("虚假增长") else "否"),
        ]),
        ("模块六：现金流", [
            ("CFO(亿)", lambda r: fmt(r.get("CFO"), 2)),
            ("CFI(亿)", lambda r: fmt(r.get("CFI"), 2)),
            ("CFF(亿)", lambda r: fmt(r.get("CFF"), 2)),
            ("现金流类型", lambda r: r.get("现金流类型", "")),
            ("净利现金比率", lambda r: rate(r.get("净利润现金比率"))),
            ("自由现金流(亿)", lambda r: fmt(r.get("自由现金流"), 2)),
            ("经营现金净额/营收", lambda r: pct(r.get("经营现金净额营收比"))),
            ("现金利息保障倍数", lambda r: rate(r.get("现金利息保障倍数"))),
            ("净利润含金量", lambda r: pct(r.get("净利润含金量"))),
            ("纸面富贵", lambda r: "是" if r.get("纸面富贵") else "否"),
            ("每股经营现金流", lambda r: fmt(r.get("每股经营现金流"), 2)),
        ]),
    ]

    for mod_name, indicators in modules:
        w(f"## {mod_name}")
        w(f"")
        header = "| 指标 | " + " | ".join(f"P{i+1}" for i in range(len(periods))) + " |"
        w(header)
        w(sep)
        for name, fn in indicators:
            vals = [fn(raw[i]) for i in range(len(raw))]
            w(f"| {name} | {' | '.join(vals)} |")
        w(f"")

    # ---- 模块七：23项排雷异常清单（v1.7.0 修正注释：实际 23 项，原注释写 24 项）----
    w(f"## 模块七：4期全周期排雷异常清单")
    w(f"")
    checklist = build_anomaly_checklist(raw, periods, results)
    w(f"| 序号 | 项目 | 正常/异常 | 4期判定依据 | 风险等级 | 影响 |")
    w(f"|------|------|----------|------------|---------|------|")
    for item in checklist:
        # 根据判定自动生成影响描述
        # v1.9.0：判定值改为「〔待核查〕」等带括号锚点后，必须用包含判断而非等值判断
        if "待核查" in item['判定']:
            impact = "数据源未覆盖，需人工核查附注"
        elif "异常" in item['判定']:
            impact = "影响投资决策" if item['风险'] in ("高", "极高") else "需关注跟踪"
        elif "单期" in item['判定']:
            impact = "单期波动，持续跟踪"
        else:
            impact = "无显著影响"
        w(f"| {item['序号']} | {item['项目']} | {item['判定']} | {item['依据']} | {item['风险']} | {impact} |")
    w(f"")

    # ---- 模块八：50项核心指标汇总表 ----
    w(f"## 模块八：4期核心指标汇总表")
    w(f"")
    n_periods = len(periods)   # v1.8.0：引擎按实际期数生成 p1..pN，不再截断为 4 期
    p_labels = [f"P{i+1}({periods[i][:4]})" for i in range(n_periods)]
    w(f"| 指标名称 | {' | '.join(p_labels)} | 判定 |")
    w(f"|---------|" + "|".join("---" for _ in range(n_periods+1)) + "|")
    for item in build_core_indicators(raw):
        vals = [str(item.get(f"p{i+1}", "—")) for i in range(n_periods)]
        w(f"| {item['name']} | {' | '.join(vals)} | {item['judge']} |")
    w(f"")

    # ---- 模块九：舞弊识别专项核查表 ----
    w(f"## 模块九：舞弊识别专项核查表")
    w(f"")
    w(f"| 序号 | 核查项目 | 核查结果 | 4期逐期说明 | 核查要点落实 | 风险等级 |")
    w(f"|------|---------|---------|------------|------------|---------|")
    for item in build_fraud_checklist(raw, results):
        w(f"| {item['序号']} | {item['项目']} | {item['结果']} | {item['逐期']} | {item['要点']} | {item['风险']} |")
    w(f"")

    # ---- 模块十：最终分析结论 ----
    w(f"## 模块十：最终分析结论")
    w(f"")
    s = results["summary"]
    fraud_triggered = len(results["fraud_lines"]) > 0
    total_anoms = total_signal_items(results)
    # 统一评估报表质量
    quality = assess_report_quality(raw)

    risk_level = "极高" if fraud_triggered else ("高" if total_anoms >= 8 else ("中" if total_anoms >= 4 else "低"))
    invest = invest_verdict(s.get("风险等级", ""), fraud_triggered, emoji=False)
    
    w(f"**1. 报表质量判定：{quality}**")
    w(f"> 扣非占比{pct(raw[-1].get('扣非占比'))}、净利现金比率{fmt(raw[-1].get('净利润现金比率'),2)}，{results['summary']['单期≥3异常']}")
    w(f"")
    w(f"**2. 财务风险等级：{risk_level}**")
    w(f"> 资产负债率{pct(raw[-1].get('资产负债率'))}、有息负债率{pct(raw[-1].get('有息负债率'))}，异常项共{total_anoms}项")
    w(f"")
    w(f"**3. 舞弊风险判定：{fraud_verdict(results)}**")
    w(f"> 舞弊红线{'触发' + str(len(results['fraud_lines'])) + '条' if fraud_triggered else '未触发'}")
    w(f"")
    w(f"**4. 投资可投性判定：{invest}**")
    w(f"> 综合报表质量、财务风险、舞弊风险，并结合行业环境与估值水平综合判定（详见模块十一行业特殊性说明）")
    w(f"")
    w(f"**5. 核心风险提示**")
    if results["data_quality"]["warnings"]:
        for dq in results["data_quality"]["warnings"]:
            w(f"> {dq}")
    else:
        w(f"> 无核心风险")
    w(f"")
    w(f"**6. 后续跟踪重点**")
    w(f"> 关注最新期年报正式披露后的数据完整性，核查附注中的受限资金、研发资本化、关联交易明细")
    w(f"")

    # ---- 模块十一：补充说明 ----
    w(f"## 模块十一：补充说明")
    w(f"")
    w(f"**1. 行业特殊性说明**")
    w(f"> 不同行业具有不同的财务特征（高毛利率行业关注销售费用率，重资产行业关注折旧与资本开支匹配，周期行业关注存货与应收的周期波动等），部分指标阈值需结合行业基准调整。本次分析使用通用阈值，未做行业专项校准。")
    w(f"")
    w(f"**2. 会计政策变更说明**")
    w(f"> WeStock Data 当前未提供会计政策变更信息，统一标注【无公开数据】。")
    w(f"")
    w(f"**3. 其他特殊事项说明**")
    w(f"> 若分析期间存在重大资产重组、大额政府补贴或重大诉讼，需人工补充。")
    w(f"> 指标口径说明：①现金利息保障倍数分子含「分配股利、利润或偿付利息支付的现金」（股利与利息无法拆分），可能系统性高估；②净利润含金量中「取得投资收益收到的现金/处置长期资产收回现金」数据源未返回时，以利润表「投资收益/资产处置收益」科目近似；③加权ROE 未由财报摘要提供时按「归母净利润/平均归母净资产」推导。")
    w(f"")
    w(f"**4. 数据缺失说明**")
    nodata_count, nodata_fields = count_nodata(raw)
    w(f"> 本次分析共标注【无公开数据】{nodata_count} 项（口径：{len(NODATA_TRACKED_FIELDS)} 项追踪指标 × {len(raw)} 期，其中 {nodata_fields} 项指标全期缺失）。主要为数据源未返回字段和附注级数据，不影响已覆盖字段的定量排雷结论。")
    w(f"")

    w(f"---")
    w(f"")
    w(f"## 排雷效果提示")
    w(f"")
    for tip_line in MINESWEEPER_TIP.split("\n"):
        w(f"> {tip_line}")
    w(f"")
    w(f"---")
    w(f"*报告由财报排雷 v{VERSION} 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M')} | 合并报表口径 | 数据源：westock-mcp(第一来源) + wind-mcp(第二来源)*")
    w(f"")
    w(f"> **免责声明**：本报告基于公开财务报表数据的客观排雷分析，**不构成任何投资建议**；风险判定均为概率性提示，投资决策请独立判断。")
    w(f"")

    return "\n".join(lines)


def generate_html(results, css_content):
    """生成 HTML 格式报告"""
    periods = results["periods"]
    raw = results["raw"]

    # 将 Markdown 转换为 HTML（简化版转换）
    html_body = []
    w = html_body.append

    # 速览卡
    s = results["summary"]
    risk_class = "risk-safe"
    if "坚决回避" in s.get("风险等级", ""):
        risk_class = "risk-critical"
    elif "规避" in s.get("风险等级", ""):
        risk_class = "risk-high"
    elif "关注" in s.get("风险等级", ""):
        risk_class = "risk-warn"

    w(f'<div class="header">')
    w(f'<h1>财报排雷分析报告</h1>')
    w(f'<div class="meta">股票代码：{results["stock_code"]} | 分析期间：{periods[0]} ~ {periods[-1]} | 合并报表口径 | {datetime.now().strftime("%Y-%m-%d %H:%M")}</div>')
    w(f'</div>')
    w(f'<div class="content">')

    # 数据质量警告
    if results["data_quality"]["warnings"]:
        w(f'<div class="warning-box">')
        w(f'<strong>数据质量警告</strong><br>')
        for dq in results["data_quality"]["warnings"]:
            w(f'{dq}<br>')
        w(f'</div>')

    if results["fraud_lines"]:
        w(f'<div class="danger-box">')
        w(f'<strong>舞弊红线触发！</strong><br>')
        for fl in results["fraud_lines"]:
            w(f'• {fl}<br>')
        w(f'</div>')

    # 速览
    w(f'<h2>排雷速览</h2>')
    w(f'<div class="summary-box">')
    w(f'<p><strong>综合风险等级：</strong><span class="{risk_class}">{s.get("风险等级", "")}</span></p>')
    w(f'<p><strong>舞弊红线：</strong>{s.get("舞弊红线", "")}</p>')
    w(f'<p><strong>单期≥3异常：</strong>{s.get("单期≥3异常", "")}</p>')
    _fam = s.get("每期信号项数(去重族)") or {}
    if _fam:
        w('<p><strong>每期信号项数：</strong>'
          + "、".join(f"P{i+1}={v}" for i, v in enumerate(_fam.values()))
          + "（同一信号的单期与跨期判定合并计 1 项）</p>")
    w(f'</div>')

    # ---- 一、三大财务报表（模板第一节，第一步强制填充产物） ----
    fs_html = render_financial_statements_html(results)
    if fs_html:
        w(f'<h2>一、三大财务报表（合并口径）</h2>')
        w(fs_html)

    # ---- 核心结论卡片（HTML） ----
    fraud_triggered = len(results["fraud_lines"]) > 0
    total_anoms = total_signal_items(results)
    quality_html = assess_report_quality(raw)
    risk_html = "极高" if fraud_triggered else ("高" if total_anoms >= 8 else ("中" if total_anoms >= 4 else "低"))
    invest_html = invest_verdict(s.get("风险等级", ""), fraud_triggered, emoji=True)
    cfo_verdict_html = cfo_health_verdict(raw)
    deduct_verdict_html = quality_comment(quality_html)

    w(f'<h2>核心结论</h2>')
    w(f'<div class="summary-box">')
    w(f'<p><strong>报表质量：</strong>{quality_html} — {deduct_verdict_html}</p>')
    w(f'<p><strong>财务风险：</strong>{risk_html} — {cfo_verdict_html}，异常项共{total_anoms}项</p>')
    w(f'<p><strong>舞弊风险：</strong>{"触发" + str(len(results["fraud_lines"])) + "条红线" if fraud_triggered else "未触发"}</p>')
    w(f'<p><strong>投资判定：</strong>{invest_html}</p>')
    w(f'</div>')

    # 核心指标四期一览表（与 MD 版共用同一指标集，禁止两套不一致）
    w(f'<h2>核心指标四期一览</h2>')
    indicators = [
        ("营业收入(亿)", lambda r: fmt(r.get("营业收入"), 2)),
        ("归母净利润(亿)", lambda r: fmt(r.get("归母净利润"), 2)),
        ("扣非净利润(亿)", lambda r: fmt(r.get("扣非净利润"), 2)),
        ("毛利率", lambda r: pct(r.get("毛利率"))),
        ("扣非占比", lambda r: pct(r.get("扣非占比"))),
        ("货币资金(亿)", lambda r: fmt(r.get("货币资金"), 2)),
        ("有息负债(亿)", lambda r: fmt(r.get("有息负债总额"), 2)),
        ("资产负债率", lambda r: pct(r.get("资产负债率"))),
        ("销售收现比", lambda r: rate(r.get("销售收现比"))),
        ("经营现净额/营收", lambda r: rate(r.get("经营现金净额营收比"))),
        ("净利现金比率", lambda r: rate(r.get("净利润现金比率"))),
        ("自由现金流(亿)", lambda r: fmt(r.get("自由现金流"), 2)),
        ("现金流类型", lambda r: r.get("现金流类型", "")),
        ("存货周转天数(天)", lambda r: fmt(360 / r.get("存货周转率"), 0) if r.get("存货周转率") else "【无公开数据】"),
        ("非经常依赖度", lambda r: pct(r.get("非经常依赖度"))),
        ("流动比率", lambda r: rate(r.get("流动比率"))),
        ("速动比率", lambda r: rate(r.get("速动比率"))),
        ("每股净资产(元)", lambda r: fmt(r.get("每股净资产"), 2)),
        ("每股经营现金流(元)", lambda r: fmt(r.get("每股经营现金流"), 2)),
    ]

    w(f'<table><thead><tr><th>指标</th>{"".join(f"<th>P{i+1}({periods[i][:4]})</th>" for i in range(len(periods)))}</tr></thead><tbody>')
    for name, fn in indicators:
        vals = [fn(raw[i]) for i in range(len(raw))]
        w(f'<tr><td>{name}</td>{"".join(f"<td>{v}</td>" for v in vals)}</tr>')
    w(f'</tbody></table>')

    # 异常汇总
    w(f'<h2>异常项汇总</h2>')
    anomalies = results["anomalies"]
    for period in periods:
        anoms = anomalies.get(period, [])
        idx = periods.index(period) + 1
        if anoms:
            w(f'<p><strong>P{idx} ({period})：{len(anoms)}项异常</strong></p><ul class="anomaly-list">')
            for a in anoms:
                w(anomaly_item_html(a["name"], a["detail"]))
            w(f'</ul>')
        else:
            w(f'<p><strong>P{idx} ({period})：</strong><span class="risk-safe">无异常</span></p>')
    w(f'')

    # 模块详情表
    modules = [
        ("模块一：偿债能力与资金真实性", [
            ("货资/短债", lambda r: rate(r.get("货资比短债"))),
            ("利息保障倍数", lambda r: rate(r.get("利息保障倍数"))),
            ("存贷双高", lambda r: "是" if r.get("存贷双高") else "否"),
            ("资金利息率", lambda r: pct(r.get("资金利息率"), 4)),
            ("流动比率", lambda r: rate(r.get("流动比率"))),
            ("速动比率", lambda r: rate(r.get("速动比率"))),
        ]),
        ("模块二：经营类资产质量", [
            ("应收合计(亿)", lambda r: fmt(r.get("应收合计"), 2)),
            ("应收占营收比", lambda r: pct(r.get("应收占营收比"))),
            ("应收周转率(次)", lambda r: rate(r.get("应收周转率"))),
            ("存货(亿)", lambda r: fmt(r.get("存货"), 2)),
            ("存货周转率(次)", lambda r: rate(r.get("存货周转率"))),
            ("合同负债(亿)", lambda r: fmt(r.get("合同负债"), 2)),
        ]),
        ("模块三：长期资产", [
            ("资产减值损失(亿)", lambda r: fmt(r.get("资产减值损失"), 2)),
            ("商誉/归母权益", lambda r: pct(r.get("商誉占归母比"))),
        ]),
        ("模块四：负债与权益", [
            ("应付合计(亿)", lambda r: fmt(r.get("应付合计"), 2)),
            ("经营性负债占比", lambda r: pct(r.get("经营性负债占比"))),
            ("少数损益占净利比", lambda r: pct(r.get("少数损益占净利比"))),
            ("供应链差额(亿)", lambda r: fmt(r.get("供应链差额"), 2)),
            ("供应链差额占营收比", lambda r: pct(r.get("供应链差额占营收比"))),
        ]),
        ("模块五：利润质量", [
            ("营收增速", lambda r: growth_fmt(r.get("营收增速"))),
            ("四项费率(销/管/研/财)", lambda r: f"{pct(r.get('销售费用率'))} / {pct(r.get('管理费用率'))} / {pct(r.get('研发费用率'))} / {pct(r.get('财务费用率'))}"),
            ("营业利润/利润总额", lambda r: pct(r.get("营业利润占利润比"))),
            ("归母占合并比", lambda r: pct(r.get("归母占合并比"))),
            ("非经常依赖度", lambda r: pct(r.get("非经常依赖度"))),
            ("加权ROE", lambda r: pct(r.get("加权ROE"))),
            ("扣非ROE", lambda r: pct(r.get("扣非ROE"))),
            ("虚假增长", lambda r: "是" if r.get("虚假增长") else "否"),
        ]),
        ("模块六：现金流", [
            ("CFO / CFI / CFF(亿)", lambda r: f"{fmt(r.get('CFO'),1)} / {fmt(r.get('CFI'),1)} / {fmt(r.get('CFF'),1)}"),
            ("现金流类型", lambda r: r.get("现金流类型", "")),
            ("净利现金比率", lambda r: rate(r.get("净利润现金比率"))),
            ("自由现金流(亿)", lambda r: fmt(r.get("自由现金流"), 2)),
            ("净利润含金量", lambda r: pct(r.get("净利润含金量"))),
            ("每股经营现金流(元)", lambda r: fmt(r.get("每股经营现金流"), 2)),
        ]),
    ]

    for mod_name, indicators in modules:
        w(f'<h2>{mod_name}</h2>')
        w(f'<table><thead><tr><th>指标</th>{"".join(f"<th>P{i+1}</th>" for i in range(len(periods)))}</tr></thead><tbody>')
        for name, fn in indicators:
            vals = [fn(raw[i]) for i in range(len(raw))]
            w(f'<tr><td>{name}</td>{"".join(f"<td>{v}</td>" for v in vals)}</tr>')
        w(f'</tbody></table>')

    # ---- 模块七：23项排雷异常清单（HTML） ----
    w(f'<h2>模块七：4期全周期排雷异常清单</h2>')
    checklist = build_anomaly_checklist(raw, periods, results)
    w(f'<table><thead><tr><th>序号</th><th>项目</th><th>判定</th><th>4期判定依据</th><th>风险</th><th>影响</th></tr></thead><tbody>')
    for item in checklist:
        # v1.9.0：判定值统一为「〔待核查〕」带锚点形式，此处用包含判断（等值判断会恒假）
        if "待核查" in item['判定']:
            impact = "数据源未覆盖，需人工核查附注"
        elif "异常" in item['判定']:
            impact = "影响投资决策" if item['风险'] in ("高", "极高") else "需关注跟踪"
        elif "单期" in item['判定']:
            impact = "单期波动，持续跟踪"
        else:
            impact = "无显著影响"
        w(f'<tr><td>{item["序号"]}</td><td>{item["项目"]}</td><td>{item["判定"]}</td><td style="font-size:11px">{item["依据"]}</td><td>{risk_label(item["风险"])}</td><td>{impact}</td></tr>')
    w(f'</tbody></table>')

    # ---- 模块八：50项核心指标汇总表（HTML） ----
    w(f'<h2>模块八：4期核心指标汇总表</h2>')
    p_labels_html = [f"P{i+1}" for i in range(len(periods))]
    w(f'<table><thead><tr><th>指标</th>{"".join(f"<th>{l}</th>" for l in p_labels_html)}<th>判定</th></tr></thead><tbody>')
    for item in build_core_indicators(raw):
        vals = [str(item.get(f"p{i+1}", "—")) for i in range(len(periods))]
        w(f'<tr><td>{item["name"]}</td>{"".join(f"<td>{v}</td>" for v in vals)}<td>{item["judge"]}</td></tr>')
    w(f'</tbody></table>')

    # ---- 模块九：舞弊识别专项核查表（HTML） ----
    w(f'<h2>模块九：舞弊识别专项核查表</h2>')
    w(f'<table><thead><tr><th>序号</th><th>项目</th><th>结果</th><th>4期逐期说明</th><th>核查要点</th><th>风险</th></tr></thead><tbody>')
    for item in build_fraud_checklist(raw, results):
        w(f'<tr><td>{item["序号"]}</td><td>{item["项目"]}</td><td>{item["结果"]}</td><td style="font-size:11px">{item["逐期"]}</td><td>{item["要点"]}</td><td>{risk_label(item["风险"])}</td></tr>')
    w(f'</tbody></table>')

    # ---- 模块十：最终分析结论（HTML） ----
    s = results["summary"]
    fraud_triggered = len(results["fraud_lines"]) > 0
    total_anoms = total_signal_items(results)
    # 统一评估报表质量
    quality = assess_report_quality(raw)
    risk_level = "极高" if fraud_triggered else ("高" if total_anoms >= 8 else ("中" if total_anoms >= 4 else "低"))
    invest = invest_verdict(s.get("风险等级", ""), fraud_triggered, emoji=False)

    w(f'<h2>模块十：最终分析结论</h2>')
    w(f'<div class="summary-box">')
    w(f'<p><strong>1. 报表质量判定：{quality}</strong></p>')
    w(f'<p>2. 财务风险等级：{risk_level}</p>')
    w(f'<p>3. 舞弊风险判定：{fraud_verdict(results)}</p>')
    w(f'<p>4. 投资可投性判定：{invest}</p>')
    risk_tips = "; ".join(results["data_quality"]["warnings"]) if results["data_quality"]["warnings"] else "无核心风险"
    w(f'<p>5. 核心风险提示：{risk_tips}</p>')
    w(f'<p>6. 后续跟踪重点：关注最新期年报正式披露后的数据完整性，核查附注中的受限资金、研发资本化、关联交易明细</p>')
    w(f'</div>')

    # ---- 模块十一：补充说明（HTML） ----
    w(f'<h2>模块十一：补充说明</h2>')
    w(f'<p><strong>1. 行业特殊性：</strong>不同行业具有不同的财务特征，部分指标阈值需结合行业基准调整。本次分析使用通用阈值，未做行业专项校准。</p>')
    w(f'<p><strong>2. 会计政策变更：</strong>WeStock Data 当前未提供此信息，统一标注【无公开数据】。</p>')
    w(f'<p><strong>3. 其他特殊事项：</strong>若存在重大资产重组、大额政府补贴或重大诉讼，需人工补充。</p>')
    w(f'<p><strong>指标口径说明：</strong>①现金利息保障倍数分子含「分配股利、利润或偿付利息支付的现金」（股利与利息无法拆分），可能系统性高估；②净利润含金量中「取得投资收益收到的现金/处置长期资产收回现金」数据源未返回时，以利润表「投资收益/资产处置收益」科目近似；③加权ROE 未由财报摘要提供时按「归母净利润/平均归母净资产」推导。</p>')
    nodata_count, nodata_fields = count_nodata(raw)
    w(f'<p><strong>4. 数据缺失：</strong>本次分析共标注【无公开数据】{nodata_count} 项（口径：{len(NODATA_TRACKED_FIELDS)} 项追踪指标 × {len(raw)} 期，其中 {nodata_fields} 项指标全期缺失），不影响定量排雷核心结论。</p>')

    # ---- 排雷效果提示（SKILL.md 强制：每次分析结束后必须输出） ----
    w(f'<h2>排雷效果提示</h2>')
    w(f'<div class="tip-box">')
    for tip_line in MINESWEEPER_TIP.split("\n"):
        w(f'<p>{tip_line}</p>')
    w(f'</div>')

    w(f'</div>')
    w(f'<div class="footer">报告由 财报排雷 v{VERSION} 自动生成 | {datetime.now().strftime("%Y-%m-%d %H:%M")} | 数据源：westock-mcp(第一来源) + wind-mcp(第二来源) | 合并报表口径 | 本报告不构成任何投资建议</div>')

    body = "\n".join(html_body)
    # 统一包装表格 + 格式化异常列表
    body = body.replace('<table>', '<div class="table-wrap"><table>')
    body = body.replace('</table>', '</table></div>')
    # 给判定列添加色标
    # v1.9.0：改为单次正则替换。原实现逐条 str.replace 串联，先用「〔待核查〕」包裹成 span，
    # 紧接着的裸「待核查」规则又匹配到刚插入的 span 内层，产出
    # <span class="warn-cell">〔<span class="warn-cell">待核查</span>〕</span> 这类嵌套标签。
    _CELL_CLASS = {
        "〔正常〕": "good-cell",
        "〔通过〕": "good-cell",
        "〔连续异常〕": "warn-cell",
        "〔单期异常〕": "warn-cell",
        "〔异常〕": "warn-cell",
        "〔待核查〕": "warn-cell",
        "待核查": "warn-cell",
    }
    _cell_pat = re.compile(
        "|".join(re.escape(k) for k in sorted(_CELL_CLASS, key=len, reverse=True))
    )
    body = _cell_pat.sub(
        lambda m: f'<span class="{_CELL_CLASS[m.group(0)]}">{m.group(0)}</span>', body
    )

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>财报排雷报告 — {results['stock_code']} {results.get('company_name', '')}</title>
<style>
{css_content}
</style>
</head>
<body>
<div class="container">
{body}
</div>
</body>
</html>"""
    return html


def main():
    import argparse
    ap = argparse.ArgumentParser(description=f"财报排雷 v{VERSION} — 报告生成器（MD + HTML）")
    ap.add_argument("input_file", help="<code>_排雷指标.json")
    ap.add_argument("--out-dir", default=None,
                    help="报告输出目录，默认=输入 JSON 所在目录（v1.7.0 起不再写当前工作目录）")
    args = ap.parse_args()

    input_file = args.input_file
    with open(input_file, "r", encoding="utf-8") as f:
        results = json.load(f)

    # 读取 CSS
    css_path = os.path.join(SKILL_DIR, "references", "report_style.css")
    with open(css_path, "r", encoding="utf-8") as f:
        css_content = f.read()

    stock_code = results["stock_code"]
    company_name = results.get("company_name", stock_code)
    # 文件名非法字符替换（Windows: * ? < > | " : / \）
    safe_name = company_name.replace("*ST", "ST").translate(str.maketrans({
        "*": "", "?": "", "<": "(", ">": ")", "|": "-",
        '"': "'", ":": "-", "/": "-", "\\": "-"
    }))

    # 输出文件前缀：股票代码_公司名称
    prefix = f"{stock_code}_{safe_name}" if safe_name != stock_code else stock_code

    # 输出目录：默认与输入 JSON 同目录（原实现写 cwd，从其他目录调用时报告会散落）
    out_dir = args.out_dir or os.path.dirname(os.path.abspath(input_file))
    os.makedirs(out_dir, exist_ok=True)

    # 生成 MD
    md_content = generate_markdown(results)
    md_file = os.path.join(out_dir, f"{prefix}_财报排雷报告.md")
    with open(md_file, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"[完成] MD 报告 → {md_file}")

    # 生成 HTML
    html_content = generate_html(results, css_content)
    html_file = os.path.join(out_dir, f"{prefix}_财报排雷报告.html")
    with open(html_file, "w", encoding="utf-8") as f:
        f.write(html_content)
    print(f"[完成] HTML 报告 → {html_file}")


if __name__ == "__main__":
    main()
