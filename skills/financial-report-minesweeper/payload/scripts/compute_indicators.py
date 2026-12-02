#!/usr/bin/env python3
"""
财报排雷 — 指标计算引擎（版本号见 scripts/_version.py）
读取 westock_fetch.py 输出的JSON，按模块一至六规则计算全部指标

用法：
    python compute_indicators.py <code>_合并财报数据.json
"""

import json
import math
import sys
from datetime import datetime

# 强制UTF-8输出（Windows GBK兼容）
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')

# ============================================================
# 配置常量（可调阈值）
# ============================================================
CHG_WARNING = 30             # 营收/利润/CFO 邻期突变告警阈值 (%)
SHORT_DEBT_ASSET_HIGH = 0.2  # 短债/资产 > 此值视为偏高
RECEIVABLE_REVENUE_HIGH = 0.4  # 应收/营收 > 此值视为高风险
RECEIVABLE_MIN_MATERIAL = 0.05  # 应收/营收 < 此值跳过增速检查
INVENTORY_REVENUE_HIGH = 0.10  # 存货/营收 > 此值视为偏高
TURNOVER_DECLINE = 0.3       # 周转率下降 > 30% 告警
PPE_LONG_TERM = 0.05         # 在建工程/资产 > 5% 且增长告警
PPE_HIGH = 0.10              # 在建工程/资产 > 10% 告警
DEBT_RATIO_HIGH = 0.7        # 资产负债率 > 70% 高危
DEBT_RATIO_SURGE = 0.1       # 资产负债率单期上升 > 10pp 告警
INTEREST_DEBT_HIGH = 0.5     # 有息负债/资产 > 50% 且利息保障<2
SILVER_NOTE_RATIO = 0.8      # 应收票据/应收合计 > 80% 判定银票
SILVER_NOTE_AR_MAX = 0.05    # 应收账款/营收 < 5% 判定银票
MARGIN_SURGE = 0.05          # 毛利率单期波动 > 5pp 告警
NONRECUR_HIGH = 0.5          # 非经常依赖度 > 50% 高风险
ROE_HIGH = 0.15              # 加权ROE > 15% 优秀
ROE_LOW = 0.10               # 扣非ROE < 10% 偏低
LOAN_RATIO_HIGH = 0.8        # 借款/筹资流入 > 80% 告警
OVERDIVIDEND = 0.5           # 每股经营现金流<0 且分红率>50% 透支
CFO_MIN = 0.01               # CFO 绝对值低于此跳过验证（亿）
MONEY_YIELD_LOW = 0.0015     # 资金收益率 < 0.15% 舞弊红线
CASH_COVER_LOW = 0.5         # 货资/短债 < 0.5 资金链脆弱
CASH_COVER_WEAK = 0.8        # 净利现金比率 < 0.8 现金流偏低
CASH_COVER_CRIT = 0.5        # 净利现金比率 < 0.5 偏弱
ASSET_IMPAIR_SURGE = 1.0     # 资产减值损失同比 > 100% 告警
MIN_SIGNAL_AMOUNT = 0.01     # 绝对值低于此的科目忽略（亿）

# ---- v1.8.0 新增阈值（此前以字面量散落各处，现集中定义） ----
QUICK_CASH_COVER_LOW = 0.5   # 保守速动比率 < 0.5 流动性偏紧（SKILL 1.10）
INVENTORY_TURNOVER_DECLINE = 0.30  # 存货周转率单期同比下降 > 30% 跌价风险（SKILL 2.6）
REC_TURNOVER_DECLINE = 0.30  # 应收周转率单期同比下降 > 30% 坏账风险（SKILL 2.3）
FEE_RATE_DROP_PP = 0.10      # 四项费用率单期显著下降 > 10pp 费用确认偏低迹象（SKILL 5.2.1）
OP_PROFIT_LOW = 0.5          # 营业利润/利润总额 < 50% 依赖副业（SKILL 5.2.3）
OP_PROFIT_STRONG = 0.8       # 营业利润/利润总额 < 80% 主业偏弱（SKILL 5.2.3 跨期）
ROE_PERSIST_LOW = 2          # 扣非ROE 连续 N 期 < 10% 升级高风险（SKILL 5.2.7）
DIV_ALMOST_ZERO = 0.01       # 分红率 < 1% 视同几乎不分红（SKILL 6.2.4）
OTHER_REC_SURGE = 0.5        # 其他应收+预付 净流出 > 上期 50%（SKILL 6.3 第5项）
OTHER_REC_CFO_RATIO = 0.3    # 且占 CFO 绝对值 > 30%（SKILL 6.3 第5项）
GOV_REV_RATIO = 0.03         # CFO/营收 < 3% 且营收增长 → 收入质量极低（SKILL 6.2.2）
CASH_INT_COVER_LOW = 5.0     # 现金利息保障倍数 < 5 偿付能力弱化（SKILL 6.2.7）
SUPPLY_NEG_REV = -0.10       # 4期全周期供应链差额为负且占营收 < -10%（SKILL 4.7）
SUPPLY_WEAK_REV = -0.05      # 单期供应链差额占营收 < -5% 才计入异常（避免差额微负普遍触发）
MINORITY_HIDE = -0.02        # 少数损益占净利 < -2% 体外藏亏（SKILL 4.6）
IMPAIR_MATERIAL_ASSET = 0.005  # 资产减值「大额」口径：绝对额占总资产 ≥ 0.5%（SKILL 3.4）

# ---- 数据源限制（MCP 与 CLI 同源，以下科目「现金流量表」不返回） ----
# 实测 westock data_finance(type=cashflow, fields=all) 仅返回 8 个科目，不含资本开支/
# 支付的各项税费/分配股利付息/取得借款/筹资流入小计/处置资产收回现金。
# 依赖这些科目的指标必须标【无公开数据】，禁止用 0 或近似值伪装（数据源铁律）。
CF_UNAVAILABLE_FIELDS = (
    "购建固定资产、无形资产和其他长期资产支付的现金",
    "支付的各项税费",
    "分配股利、利润或偿付利息支付的现金",
    "取得借款收到的现金",
    "筹资活动现金流入小计",
    "处置固定资产、无形资产和其他长期资产收回的现金净额",
)

# ============================================================
# 工具函数
# ============================================================

def get(d, field, p):
    """安全取值，支持多别名回退。返回 None 表示数据缺失。
    field 可以是字符串或字符串列表，按顺序尝试取值。

    v1.7.0 修复：科目值可能是 None（JSON 中写作 null），也可能是标量/列表，
    原实现 `d.get(f, {}).get(p)` 在值为 null 时抛 AttributeError。
    """
    fields = field if isinstance(field, list) else [field]
    for f in fields:
        sub = d.get(f)
        if not isinstance(sub, dict):   # None / 标量 / 列表 一律视为该科目缺失
            continue
        v = sub.get(p)
        if v is None or (isinstance(v, float) and math.isnan(v)):  # NaN
            continue
        return v
    return None


def avg_two(cur, prev):
    """两期平均（v1.7.0）。

    任一期缺失 → 返回 None，禁止 `(x or 0)` 把缺失当 0。
    原实现 `((当前 or 0) + (上期 or 0)) / 2` 在当期缺失时用「上期的一半」做分母，
    会使周转率凭空翻倍（如应收周转率 2.0 → 4.0），属静默失真。
    """
    if cur is None:
        return None
    if prev is None:
        return cur          # 首期无上期，用期末值（口径已在报告注明）
    return (cur + prev) / 2

def safe_div(a, b):
    """安全除法，None/0 除数为 None"""
    if a is None or b is None or b == 0:
        return None
    return a / b

def safe_ratio(numerator, denominator,
               min_denom=0.001,      # 分母最小阈值（亿），低于此值视为无效
               lower=-1000.0,        # 比值下限
               upper=1000.0):        # 比值上限
    """
    安全比值计算，带异常值截断。
    返回 (value, is_valid)
    - is_valid=True: value 是正常计算结果
    - is_valid=False: value=None，需标记【数据异常】
    """
    if numerator is None or denominator is None or abs(denominator) < min_denom:
        return None, False
    raw = numerator / denominator
    if lower <= raw <= upper:
        return raw, True
    return None, False


def growth(new, old):
    """计算增速(%)，基期或分母不可用时返回 None。

    v1.8.0 修复负基数符号反转：
      SKILL.md 全文公式为 (本期-上期)/上期。原实现用 abs(old) 做分母，
      亏损公司会出现「减亏被算成增长」的方向反转 ——
      实测 上期 -10、本期 -5：原实现输出 +50%（看似增长 50%），
      而 (本期-上期)/上期 = -50%（亏损收窄），两者方向完全相反。
      分子分母同为负数时，真实含义是「亏损收窄/扩大」，不能与正基数的增长混为一谈。
      处理：old <= 0 一律返回 None（标注为基数无效），由调用方按「无公开数据/不适用」处理，
      禁止再用 abs() 制造假增长。营收、成本、资产等科目恒为正，不受影响。
    """
    if old is None or new is None or old <= 0:
        return None
    return (new - old) / old * 100


def max_consecutive_run(raw, field, condition_fn):
    """找到所有期中满足条件的最长连续期数"""
    max_run = 0
    current = 0
    for r in raw:
        val = r.get(field)
        if val is not None and condition_fn(val):
            current += 1
            max_run = max(max_run, current)
        else:
            current = 0
    return max_run


def consecutive_run_periods(raw, field, condition_fn):
    """返回所有满足条件的连续期区间列表 [(start_idx, end_idx, length), ...]"""
    runs = []
    start = None
    for i, r in enumerate(raw):
        val = r.get(field)
        if val is not None and condition_fn(val):
            if start is None:
                start = i
        else:
            if start is not None and (i - start) >= 2:
                runs.append((start, i - 1, i - start))
            start = None
    if start is not None and (len(raw) - start) >= 2:
        runs.append((start, len(raw) - 1, len(raw) - start))
    return runs

def count_total(raw, field, condition_fn):
    """统计所有期中满足条件的总期数（不要求连续）"""
    return sum(1 for r in raw if r.get(field) is not None and condition_fn(r[field]))


def max_consecutive_over(anomalies, min_count):
    """最长连续 N 期且每期异常数≥min_count（v1.6.2，禁止累计期数代替连续期数）"""
    best = 0
    cur = 0
    for a in anomalies.values():
        if len(a) >= min_count:
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


# ============================================================
# 异常「信号族」归一（v1.9.0）
# ============================================================
# 风险分档按「每期触发≥3项 / ≥5项异常」判定，这里的「项」指 SKILL.md 里的指标条目，
# 不是标签条数。同一个指标既有单期判定又有「持续N期」升级，两条同时落表时
# 描述的是同一个现象，必须合并成 1 项计数；否则健康公司会被自己的重复标签抬级。
#   实例：海康威视 2024 年实际只有「应收占营收偏高」「供应链净占款为负」两个信号，
#         却因单期+跨期各记一条变成 6 项，被判成【坚决回避】。
ANOMALY_FAMILY = {
    "供应链话语权弱势": "供应链差额",
    "供应链资金被占用增加": "供应链差额",
    "供应链占用极高(跨期)": "供应链差额",
    "收入质量异常(收现比)": "收入质量",
    "核心盈利能力丧失": "核心盈利能力",
    "核心盈利能力弱(跨期)": "核心盈利能力",
    "负债扩张(跨期)": "负债扩张过快",
    "资产减值异常": "资产减值",
    "资产减值持续(跨期)": "资产减值",
    "毛利率异常下跌": "毛利率下滑",
    "毛利率下滑(跨期)": "毛利率下滑",
    "少数股东损益占比异常": "体外藏亏",
    "体外藏亏(跨期)": "体外藏亏",
    "非经常依赖度过高": "非经常依赖度",
    "非经常依赖度极高": "非经常依赖度",
    "非经常依赖度高风险(跨期)": "非经常依赖度",
    "主业持续亏损危险(跨期)": "主业亏损",
    "流动性偏紧(保守,跨期)": "流动性偏紧(保守)",
}


def anomaly_family(name):
    """把异常名归一到「信号族」：显式映射优先，否则去掉「(跨期)」后缀"""
    n = (name or "").strip()
    if n in ANOMALY_FAMILY:
        return ANOMALY_FAMILY[n]
    for suf in ("(跨期)", "（跨期）", "，跨期", ",跨期"):
        if n.endswith(suf):
            return n[: -len(suf)]
    return n


def count_families(anomalies):
    """按信号族去重后的每期项数：{period: [family, ...]}"""
    out = {}
    for p, lst in anomalies.items():
        fams = []
        for a in lst:
            f = anomaly_family(a.get("name"))
            if f not in fams:
                fams.append(f)
        out[p] = fams
    return out


# ============================================================
# 金融业判定（v1.7.0 新增）
# ============================================================
FINANCIAL_NAME_KEYWORDS = ("银行", "证券", "保险", "人寿", "财险", "信托", "期货", "农商行", "信用社", "金融租赁")
# 银行/保险独有科目：普通工商企业报表绝不会出现
FINANCIAL_EXCLUSIVE_FIELDS = ("吸收存款", "存放中央银行款项", "已赚保费", "保险合同准备金", "独立账户资产")
# 需按规模判定的科目：工商企业也可能有小额（实测贵州茅台有 4.06 亿「买入返售金融资产」），
# 因此必须结合占总资产比，不能「命中即判金融」。阈值见 detect_financial。
FINANCIAL_HEAVY_LOAN_RATIO = 0.30     # 客户贷款及垫款 / 总资产
FINANCIAL_HEAVY_BRS_RATIO = 0.20      # 买入返售金融资产 / 总资产（且无存货）


def _first_series_value(series):
    """取科目序列中第一个非 None 值（用于类型/规模判断）"""
    if isinstance(series, dict):
        for v in series.values():
            if v is not None:
                return v
    return None


def detect_financial(data):
    """金融业判定（v1.7.0）：上游显式标记优先，未标记时按公司名 + 专属科目 + 规模兜底。

    修复动因：westock_mcp2json.py 原把 is_financial 写死为 False，
    走技能推荐路径（MCP）时银行股不会被拦下，排雷框架对金融企业结论无效。

    判定优先级：
      ① 显式标记；② 公司名关键词；③ 银行/保险独有科目；
      ④ 客户贷款及垫款占资产>30%；⑤ 大额买入返售金融资产且无存货。
    第 ③ 项以后必须防误伤：工商企业（如白酒、零售）也会有买入返售理财，
    单看「命中科目」会把贵州茅台判成金融企业，故 ④⑤ 加规模/无存货条件。
    返回 (bool, reason)。
    """
    flag = data.get("is_financial")
    if flag:
        # 上游明确判为金融业 → 直接采信
        return True, "上游显式标记 is_financial=True"
    # 注意：上游写 False 时不能短路。westock_fetch.py 的 CLI 路径只按 EnterpriseType 判定，
    # 银行股的 EnterpriseType 偶尔仍为「一般企业」，若直接采信 False 会漏拦。
    name = str(data.get("company_name") or "")
    for kw in FINANCIAL_NAME_KEYWORDS:
        if kw in name:
            return True, f"公司名含「{kw}」"

    bs = data.get("balance_sheet") or {}
    pl = data.get("profit_statement") or {}

    # ③ 独有科目
    for f in FINANCIAL_EXCLUSIVE_FIELDS:
        if _first_series_value(bs.get(f)) is not None or _first_series_value(pl.get(f)) is not None:
            return True, f"含银行/保险专属科目「{f}」"

    ta = _first_series_value(bs.get("资产总计")) or _first_series_value(bs.get("资产合计"))
    if ta and abs(ta) > 0:
        # ④ 贷款及垫款为主业资产
        loan = _first_series_value(bs.get("客户贷款及垫款"))
        if loan is not None and abs(loan) / abs(ta) > FINANCIAL_HEAVY_LOAN_RATIO:
            return True, f"客户贷款及垫款占总资产{abs(loan)/abs(ta)*100:.1f}%"
        # ⑤ 大额买入返售且无存货（券商/银行特征；工商企业通常仍有存货）
        brs = _first_series_value(bs.get("买入返售金融资产"))
        inv = _first_series_value(bs.get("存货"))
        if (brs is not None and inv is None
                and abs(brs) / abs(ta) > FINANCIAL_HEAVY_BRS_RATIO):
            return True, f"大额买入返售金融资产占总资产{abs(brs)/abs(ta)*100:.1f}%且无存货"

    return False, "未命中金融业特征"


# ============================================================
# 主计算函数
# ============================================================

def compute_all(data):
    bs = data['balance_sheet']
    pl = data['profit_statement']
    cf = data['cash_flow_statement']
    periods = data['periods']
    stock_code = data['stock_code']
    mode = data.get('mode', 'annual')  # 年报/季报模式，用于利息年化

    # 金融业判定（v1.7.0）
    is_financial, financial_reason = detect_financial(data)

    results = {"stock_code": stock_code, "company_name": data.get("company_name", stock_code),
               "periods": periods,
               "period_labels": [f"第{i+1}期" for i in range(len(periods))],
               "anomalies": {}, "fraud_lines": [],
               "is_financial": is_financial, "is_financial_reason": financial_reason,
               "data_quality": {}, "summary": {}}

    # ---- 第一期：提取原始数据 ----
    raw = []
    for i, period in enumerate(periods):
        r = {"_period": period}
        r["货币资金"] = get(bs, "货币资金", period)
        r["利息收入"] = get(pl, "其中：利息收入", period)
        r["利息费用"] = get(pl, "其中：利息费用", period)
        r["短期借款"] = get(bs, "短期借款", period)
        r["一年到期"] = get(bs, "一年内到期的非流动负债", period)
        r["长期借款"] = get(bs, "长期借款", period)
        r["应付债券"] = get(bs, "应付债券", period)
        r["租赁负债"] = get(bs, "租赁负债", period)
        # 有息负债总额（数据源汇总值，MCP 路径下明细缺失时的兜底；wind 补丁经 merge 写入）
        r["InterestBearDebt"] = get(bs, ["InterestBearDebt", "有息负债总额"], period)
        r["应收票据"] = get(bs, "应收票据", period)
        r["应收账款"] = get(bs, "应收账款", period)
        r["预付款项"] = get(bs, "预付款项", period)
        r["其他应收款"] = get(bs, "其他应收款", period)
        r["存货"] = get(bs, "存货", period)
        r["合同负债"] = get(bs, "合同负债", period)
        r["应收款项融资"] = get(bs, "应收款项融资", period)
        r["合同资产"] = get(bs, "合同资产", period)
        r["应付票据"] = get(bs, "应付票据", period)
        r["应付账款"] = get(bs, "应付账款", period)
        r["实收资本（或股本）"] = get(bs, "实收资本（或股本）", period)
        r["总资产"] = get(bs, ["资产总计", "资产合计"], period)
        r["总负债"] = get(bs, ["负债总计", "负债合计"], period)
        r["归母净资产"] = get(bs, "归属于母公司所有者权益合计", period)
        r["少数股东权益"] = get(bs, "少数股东权益", period)
        r["营业收入"] = get(pl, "营业收入", period)
        r["营业成本"] = get(pl, "营业成本", period)
        r["净利润"] = get(pl, ["净利润", "四、净利润"], period)
        r["归母净利润"] = get(pl, ["归母净利润", "归属于母公司所有者的净利润"], period)
        r["扣非净利润"] = get(pl, ["扣非净利润", "扣除非经常性损益后的净利润"], period) or \
                          get(bs, "扣除非经常性损益后的净利润", period)  # westock CLI 的 zcfz 表也返回该字段
        r["少数股东损益"] = get(pl, "少数股东损益", period)
        r["所得税费用"] = get(pl, ["所得税费用", "减：所得税费用"], period)
        r["销售费用"] = get(pl, "销售费用", period)
        r["管理费用"] = get(pl, "管理费用", period)
        r["研发费用"] = get(pl, "研发费用", period)
        r["财务费用"] = get(pl, "财务费用", period)
        r["其他收益"] = get(pl, ["其他收益", "加：其他收益"], period)
        r["利润总额"] = get(pl, ["利润总额", "三、利润总额"], period)
        r["营业利润"] = get(pl, ["营业利润", "二、营业利润"], period)
        r["资产减值损失"] = get(pl, "资产减值损失", period)
        r["资产处置收益"] = get(pl, "资产处置收益", period)
        r["在建工程"] = get(bs, "在建工程", period)
        r["CFO"] = get(cf, "经营活动产生的现金流量净额", period)
        r["CFI"] = get(cf, "投资活动产生的现金流量净额", period)
        r["CFF"] = get(cf, "筹资活动产生的现金流量净额", period)
        r["销售收现"] = get(cf, "销售商品、提供劳务收到的现金", period)
        # 自由现金流（数据源直接返回的 FCFF/FCFE，westock_fetch 已映射；优先于 CFO-资本开支）
        r["FCFF"] = get(cf, "FCFF", period)
        r["FCFE"] = get(cf, "FCFE", period)
        r["经营现金流入小计"] = get(cf, "经营活动现金流入小计", period)
        r["资本开支"] = get(cf, "购建固定资产、无形资产和其他长期资产支付的现金", period)
        r["支付的各项税费"] = get(cf, "支付的各项税费", period)
        r["分配股利付息"] = get(cf, "分配股利、利润或偿付利息支付的现金", period)
        r["投资收益收现"] = get(cf, "取得投资收益收到的现金", period)
        r["取得借款收现"] = get(cf, "取得借款收到的现金", period)
        r["筹资现金流入小计"] = get(cf, "筹资活动现金流入小计", period)
        r["处置资产收回现金"] = get(cf, "处置固定资产、无形资产和其他长期资产收回的现金净额", period)
        # 间接法（钩稽验证用）
        r["间接净利"] = get(cf, "间接法-净利润", period)
        r["间接减值准备"] = get(cf, "间接法-资产减值准备", period)
        r["间接折旧"] = get(cf, "间接法-固定资产折旧", period)
        r["间接无形资产摊销"] = get(cf, "间接法-无形资产摊销", period)
        r["间接长期摊销"] = get(cf, "间接法-长期待摊费用摊销", period)
        r["间接财务费用"] = get(cf, "间接法-财务费用", period)
        r["间接投资损失"] = get(cf, "间接法-投资损失", period)
        r["间接递延所得税减少"] = get(cf, "间接法-递延所得税资产减少", period)
        r["间接递延负债增加"] = get(cf, "间接法-递延所得税负债增加", period)
        r["间接存货减少"] = get(cf, "间接法-存货的减少", period)
        r["间接应收减少"] = get(cf, "间接法-经营性应收项目的减少", period)
        r["间接应付增加"] = get(cf, "间接法-经营性应付项目的增加", period)

        raw.append(r)

    # ---- 补入质押数据 ----
    pledge_ratio = data.get('pledge_ratio')
    for r in raw:
        r["控股股东质押比例"] = pledge_ratio

    # ---- 补入财务摘要数据（ROE等）----
    abstract = data.get('abstract', {})
    for r in raw:
        period = r["_period"]
        if period in abstract:
            abs_row = abstract[period]
            r["加权ROE"] = abs_row.get("净资产收益率")
            r["加权ROE来源"] = "摘要" if abs_row.get("净资产收益率") is not None else None
            r["流动比率"] = abs_row.get("流动比率")
            r["速动比率"] = abs_row.get("速动比率")
            r["保守速动比率"] = abs_row.get("保守速动比率")
            r["每股净资产"] = abs_row.get("每股净资产")
            r["每股经营现金流"] = abs_row.get("每股经营现金流")
            r["每股未分配利润"] = abs_row.get("每股未分配利润")
            r["每股资本公积金"] = abs_row.get("每股资本公积金")
            r["总资产周转率"] = abs_row.get("总资产周转率")

    # ---- WeStock Data 兼容：摘要缺失时，从三大报表直接推导部分指标 ----
    for i, r in enumerate(raw):
        period = r["_period"]
        current_assets = get(bs, "流动资产合计", period)
        current_liabilities = get(bs, "流动负债合计", period)
        inventory = r.get("存货")
        cash = r.get("货币资金")
        receivable = (r.get("应收票据") or 0) + (r.get("应收账款") or 0) + (r.get("应收款项融资") or 0)
        if r.get("流动比率") is None:
            r["流动比率"] = safe_div(current_assets, current_liabilities)
        if r.get("速动比率") is None:
            r["速动比率"] = safe_div((current_assets - inventory) if current_assets is not None and inventory is not None else None, current_liabilities)
        if r.get("保守速动比率") is None:
            r["保守速动比率"] = safe_div((cash or 0) + receivable, current_liabilities)
        if r.get("加权ROE") is None:
            # v1.7.0：任一期净资产缺失 → 不计算，避免分母失真
            prev_equity = raw[i - 1].get("归母净资产") if i > 0 else None
            avg_equity = avg_two(r.get("归母净资产"), prev_equity)
            r["加权ROE"] = safe_div(r.get("归母净利润"), avg_equity)
            r["加权ROE来源"] = "推导" if r["加权ROE"] is not None else None

    # ---- WeStock 兼容：从三大报表字段推导每股类指标 ----
    for i, r in enumerate(raw):
        paid_in = r.get("实收资本（或股本）") or get(bs, "实收资本（或股本）", r["_period"])
        if paid_in and paid_in > 0:
            # 每股经营现金流 = CFO / 总股本（A股面值默认1元，PaidInCapital即总股本）
            if r.get("每股经营现金流") is None:
                r["每股经营现金流"] = safe_div(r.get("CFO"), paid_in)
            # 每股净资产 = 归母净资产 / 总股本
            if r.get("每股净资产") is None:
                r["每股净资产"] = safe_div(r.get("归母净资产"), paid_in)
        # 所得税费用若缺失，由利润总额与净利润的差值估算（与利息无关，独立处理）
        fin_exp = r.get("财务费用")
        profit_total = r.get("利润总额")
        if r.get("所得税费用") is None and profit_total is not None and r.get("净利润") is not None:
            r["所得税费用"] = profit_total - r["净利润"]

        # 利息费用口径（v1.8.0 修复：原实现直接令 利息费用 = 财务费用）
        #   财务费用 = 利息支出 - 利息收入 + 汇兑损益 + 手续费。
        #   直接用财务费用替代利息费用会系统性低估利息支出：
        #     实测 利息收入 1.0、真实利息支出 3.5、财务费用 2.5 时，
        #     存贷双高第3条件按 2.5 算不成立（2.5/1.0=2.5≤3），按 3.5 算成立（3.5>3）→ 漏报。
        #   修正：优先用利润表「其中：利息费用」；缺失时用「财务费用 + 利息收入」还原利息支出
        #        （忽略汇兑损益与手续费，属近似，须在报告口径说明中披露）。
        if r.get("利息费用") is not None:
            r["利息费用口径"] = "利润表「其中：利息费用」"
        elif fin_exp is not None and r.get("利息收入") is not None:
            approx = fin_exp + r["利息收入"]
            if approx > 0:
                r["利息费用"] = approx
                r["利息费用口径"] = "财务费用+利息收入(近似，忽略汇兑与手续费)"
            else:
                r["利息费用口径"] = "无公开数据(财务费用+利息收入≤0)"
        elif fin_exp is not None and fin_exp > 0:
            r["利息费用"] = fin_exp
            r["利息费用口径"] = "财务费用(近似，系统性低估利息支出)"
        else:
            r["利息费用口径"] = "无公开数据"

    # ---- 补入分红数据 ----
    # v1.8.0 修复：原实现把「没有分红数据」与「确认 0 分红」混为一谈。
    #   `payout is None or payout < 0.01` 在 dividend 数组为空（数据源未返回）时，
    #   四期全部命中「连续 4 期几乎 0 分红」，直接生成「货币资金真实性存疑」这一资金舞弊迹象。
    #   SKILL.md 6.2.4 的前提是「已确认分红为零」，不是「没取到数据」。
    #   现分开处理：
    #     ① dividend 数组为空 → 全部分红数据不可得，不参与任何分红判定，并输出数据警告；
    #     ② 数组非空但某期无记录 → 该期确认为 0 分红（明确记为 0，而非 None）。
    dividend_list = data.get('dividend', [])
    dividend_map = {}
    for d in dividend_list:
        period = d["期间"]
        div_amt = d.get("分红总额") or 0
        dividend_map[period] = dividend_map.get(period, 0) + div_amt
    dividend_available = bool(dividend_map)
    for r in raw:
        period = r["_period"]
        r["分红数据可得"] = dividend_available
        if not dividend_available:
            r["分红总额"] = None
            continue
        if period in dividend_map:
            r["分红总额"] = dividend_map[period]
        elif period.endswith("-12-31"):
            # 该年度无分红记录 → 确认为 0
            r["分红总额"] = 0
        else:
            # 季报模式：沿用该年度年报分红
            r["分红总额"] = dividend_map.get(f"{period[:4]}-12-31", 0)

    # ---- 第二期：计算派生指标 ----
    for i, r in enumerate(raw):
        period = r["_period"]
        # 短期有息负债（v1.6.2 兜底规则）：
        #   ① 短借明细齐全（CLI 路径）→ 短借+一年内到期
        #   ② 短借缺失（MCP 路径）但 InterestBearDebt 汇总可用 → 汇总倒推：汇总-长借-债券-租赁
        #      （否则大量短期借款会被漏掉，货资比短债虚高、短期流动性危机判定失效）
        #   ③ 均缺失 → 仅一年内到期，并标注口径不完整
        if r["短期借款"] is not None:
            r["短期有息负债"] = r["短期借款"] + (r["一年到期"] or 0)
            r["短债口径"] = "短借+一年内到期"
        elif r.get("InterestBearDebt") is not None:
            r["短期有息负债"] = max(0.0, r["InterestBearDebt"]
                                     - (r["长期借款"] or 0) - (r["应付债券"] or 0) - (r["租赁负债"] or 0))
            r["短债口径"] = "InterestBearDebt倒推(短借明细缺失)"
        else:
            r["短期有息负债"] = (r["短期借款"] or 0) + (r["一年到期"] or 0)
            r["短债口径"] = "仅一年内到期(短借明细缺失)" if r["一年到期"] is not None else "无公开数据"
        # 有息负债总额（v1.6.2 兜底规则）：
        #   ① 短期借款+长期借款明细齐全（westock CLI 路径）→ 明细加总（短借+一年到期+长借+债券+租赁）
        #   ② 明细不齐（westock-mcp 接口路径不返回短借/长借/债券）且 InterestBearDebt 汇总值可用 → 用汇总值
        #      （否则部分加总会严重低估，如三安光电 70 亿短期借款会被漏掉）
        #   ③ 均缺失 → 退回可用明细部分加总，并标注口径不完整；严禁按 0 处理
        # 有息负债总额（v1.7.0 优先级调整）：
        #   ① 数据源汇总值 InterestBearDebt 优先 —— 它是数据源的权威口径，覆盖明细字段遗漏的情形。
        #      实例（贵州茅台 sh600519 2025）：明细只有租赁负债 1.90 亿 + 一年内到期 0.44 亿 = 2.34 亿，
        #      但 InterestBearDebt = 182.72 亿（含财务公司吸收成员单位存款），用明细加总会低估约 78 倍。
        #   ② 无汇总值时用明细加总（短借+一年内到期+长借+债券+租赁）。
        #   ③ 均缺失 → 退回部分加总并标注口径不完整；严禁按 0 处理。
        _debt_parts = [r["短期借款"], r["一年到期"], r["长期借款"], r["应付债券"], r["租赁负债"]]
        _has_debt_detail = all(v is not None for v in [r["短期借款"], r["长期借款"]])
        if r.get("InterestBearDebt") is not None:
            r["有息负债总额"] = r["InterestBearDebt"]
            r["有息负债口径"] = "InterestBearDebt(数据源汇总)"
        elif _has_debt_detail:
            r["有息负债总额"] = sum(v for v in _debt_parts if v is not None)
            r["有息负债口径"] = "明细加总"
        else:
            _partial = [v for v in _debt_parts if v is not None]
            r["有息负债总额"] = sum(_partial) if _partial else None
            r["有息负债口径"] = "明细不完整(部分加总)" if _partial else "无公开数据"
        # 应收合计（含应收款项融资；WeStock 数据源不返回「应收账款」明细，故以票据+融资项为主）
        # 三科目全部缺失 → 置 None（【无公开数据】），严禁用 0 近似（否则应收周转率会失真为天文数字）
        _rec_parts = [r["应收票据"], r["应收账款"], r["应收款项融资"]]
        if all(v is None for v in _rec_parts):
            r["应收合计"] = None
        else:
            r["应收合计"] = sum(v for v in _rec_parts if v is not None)
        # 应收口径（v1.9.0）：A 股 MCP 的 BillAccReceivable 是「应收票据及应收账款」合并科目，
        #   数据源不单列「应收账款」。此时票据与账款无法拆分，银票类判定一律不可用。
        if r["应收票据"] is not None and r["应收账款"] is None:
            r["应收口径"] = "应收票据及应收账款合计(数据源未分列)"
        elif r["应收票据"] is None and r["应收账款"] is not None:
            r["应收口径"] = "应收账款(数据源未返回票据)"
        elif r["应收票据"] is not None and r["应收账款"] is not None:
            r["应收口径"] = "票据与账款已分列"
        else:
            r["应收口径"] = "无公开数据"
        # 应付合计（v1.9.0：两项全缺失置 None，不用 0 冒充）
        _pay_parts = [r["应付票据"], r["应付账款"]]
        r["应付合计"] = (sum(v for v in _pay_parts if v is not None)
                         if any(v is not None for v in _pay_parts) else None)
        # 1.4 货资比短债
        r["货资比短债"] = safe_div(r["货币资金"], r["短期有息负债"])
        if r["货资比短债"] is None and r.get("货币资金") and r.get("货币资金") > 0 and (r["短期有息负债"] == 0):
            # 无短期有息负债 → 用特殊字符串表示
            r["货资比短债"] = "NO_SHORT_DEBT"

        # 1.5 利息保障倍数
        if r["利息费用"] and r["利息费用"] > 0:
            r["利息保障倍数"] = ((r["净利润"] or 0) + (r["所得税费用"] or 0) + r["利息费用"]) / r["利息费用"]
        else:
            r["利息保障倍数"] = None

        # 1.6 存贷双高（v1.8.0：三态判定 —— 输入缺失返回 None，不再用 False 冒充「未触发」）
        #   原实现 cond2 在 有息负债总额 缺失时取 False，三个条件全体为 False，
        #   结果 `存贷双高=False` 被报告侧渲染成「否 / 正常」，而实际是「无法判定」。
        if r["总资产"] is not None and r["总资产"] > 0 and r["货币资金"] is not None \
                and r["有息负债总额"] is not None:
            cond1 = r["货币资金"] / r["总资产"] >= 0.1
            cond2 = r["有息负债总额"] / r["总资产"] >= 0.2
        else:
            cond1 = None
            cond2 = None
        if r["利息收入"] and r["利息收入"] > 0 and r["利息费用"] is not None:
            ratio = safe_div(r["利息费用"], r["利息收入"])
            cond3 = (ratio or 0) > 3
        else:
            cond3 = None
        if cond1 is None or cond2 is None or cond3 is None:
            r["存贷双高"] = None          # 不可判定
            r["存贷双高口径"] = "输入缺失(货币资金/有息负债/利息收入/利息费用)"
        else:
            r["存贷双高"] = bool(cond1 and cond2 and cond3)
            r["存贷双高口径"] = ("触发" if r["存贷双高"] else "未触发")

        # 1.7 资金利息率（需按 SKILL.md 1.7 规则年化处理）
        # WeStock 不返回「其中：利息收入」字段；若缺失则标记数据不足，禁止用0近似
        if r["利息收入"] is None:
            r["资金利息率"] = None
        else:
            if i > 0:
                prev_mf = raw[i-1].get("货币资金")
            else:
                prev_mf = r["货币资金"]
            avg_mf = ((r["货币资金"] or 0) + (prev_mf or 0)) / 2
            r["平均货币资金"] = avg_mf
            annual_multiplier = 4 if mode == "quarterly" else 1
            annual_interest = (r["利息收入"] or 0) * annual_multiplier
            r["资金利息率"] = safe_div(annual_interest, avg_mf)

        # 增速（第一期基期）
        if i == 0:
            r["营收增速"] = None; r["应收增速"] = None; r["存货增速"] = None
            r["有息负债增速"] = None; r["净利增速"] = None; r["扣非增速"] = None
            r["应付增速"] = None; r["营业成本增速"] = None
        else:
            prev = raw[i-1]
            r["营收增速"] = growth(r["营业收入"], prev["营业收入"])
            r["应收增速"] = growth(r["应收合计"], prev["应收合计"])
            r["存货增速"] = growth(r["存货"], prev["存货"])
            r["有息负债增速"] = growth(r["有息负债总额"], prev["有息负债总额"])
            r["净利增速"] = growth(r["净利润"], prev["净利润"])
            r["扣非增速"] = growth(r["扣非净利润"], prev["扣非净利润"])
            r["应付增速"] = growth(r["应付合计"], prev["应付合计"])
            r["营业成本增速"] = growth(r["营业成本"], prev["营业成本"])

        # 2.2 应收增速差（v1.7.0：任一分量缺失 → 不计算，禁止 `(x or 0)` 把缺失当负差）
        if i >= 1:
            r["应收营收增速差"] = (r["应收增速"] - r["营收增速"]
                                   if r["应收增速"] is not None and r["营收增速"] is not None else None)
            r["存货营收增速差"] = (r["存货增速"] - r["营收增速"]
                                   if r["存货增速"] is not None and r["营收增速"] is not None else None)

        # 2.3 应收周转率（v1.7.0：任一期应收缺失 → 不计算，避免分母取半导致周转率翻倍）
        prev_rec = raw[i-1]["应收合计"] if i > 0 else None
        avg_rec = avg_two(r["应收合计"], prev_rec)
        r["应收周转率"] = safe_div(r["营业收入"], avg_rec)

        # 2.6 存货周转率
        prev_inv = raw[i-1]["存货"] if i > 0 else None
        avg_inv = avg_two(r["存货"], prev_inv)
        r["存货周转率"] = safe_div(r["营业成本"], avg_inv)

        # 2.7 合同负债占营收比
        r["合同负债占营收比"] = safe_div(r["合同负债"], r["营业收入"])
        r["应收占营收比"] = safe_div(r["应收合计"], r["营业收入"])
        r["存货占营收比"] = safe_div(r["存货"], r["营业收入"])

        # 3.1 在建工程分析
        r["在建工程占资产比"] = safe_div(r["在建工程"], r["总资产"])
        if i > 0:
            r["在建工程增速"] = growth(r["在建工程"], raw[i-1]["在建工程"])
        else:
            r["在建工程增速"] = None

        # 3.2 商誉占比（v1.6.2：商誉缺失时置 None 标【无公开数据】，严禁按 0 判安全）
        r["商誉"] = get(bs, "商誉", period)
        r["商誉占归母比"] = safe_div(r["商誉"], r["归母净资产"]) if r["商誉"] is not None else None

        # 4.1 资产负债率
        r["资产负债率"] = safe_div(r["总负债"], r["总资产"])
        r["有息负债率"] = safe_div(r["有息负债总额"], r["总资产"])

        # 4.3 经营性负债占比
        r["经营性负债"] = (r["应付票据"] or 0) + (r["应付账款"] or 0) + (r["合同负债"] or 0)
        r["经营性负债占比"] = safe_div(r["经营性负债"], r["总负债"])

        # 4.5 应付周转率（v1.7.0：任一期缺失 → 不计算）
        prev_pay = raw[i-1]["应付合计"] if i > 0 else None
        avg_pay = avg_two(r["应付合计"], prev_pay)
        r["应付周转率"] = safe_div(r["营业成本"], avg_pay)

        # 4.6 少数损益占净利比（v1.8.0：净利润≤0 → None，禁止符号反转）
        #   实测 合并净利 -8、少数股东损益 +2 → 比值 -0.25，被判「少数股东损益占比异常」，
        #   而实际是少数股东按比例承担了亏损（结构正常）。分母为负时比值失去比较意义。
        if r["净利润"] is not None and r["净利润"] > 0 and r["少数股东损益"] is not None:
            r["少数损益占净利比"] = r["少数股东损益"] / r["净利润"]
        else:
            r["少数损益占净利比"] = None

        # 4.7 供应链差额
        # v1.9.0：两侧科目全缺失 → None（禁止 0-0=0 伪装成「占款平衡」）；
        #         部分缺失只能按可得科目计算，并在口径字段中如实标注。
        _sup_left = [r["应付票据"], r["应付账款"], r["合同负债"]]
        _sup_right = [r["应收票据"], r["应收账款"], r["应收款项融资"], r["预付款项"], r["合同资产"]]
        if all(v is None for v in _sup_left) and all(v is None for v in _sup_right):
            r["供应链差额"] = None
            r["供应链差额口径"] = "无公开数据"
        else:
            r["供应链差额"] = (sum(v for v in _sup_left if v is not None)
                               - sum(v for v in _sup_right if v is not None))
            _sup_missing = sum(1 for v in (_sup_left + _sup_right) if v is None)
            r["供应链差额口径"] = ("完整" if _sup_missing == 0
                                   else f"部分科目缺失({_sup_missing}项按0计)")
        r["供应链差额占营收比"] = safe_div(r["供应链差额"], r["营业收入"])

        # 5.1.2 毛利率（v1.8.0：营业成本缺失 → None，禁止按 0 处理）
        #   原实现 `(营业成本 or 0)` 在成本整段缺失时得出毛利率 100%，既不报异常也不标缺失，
        #   报告侧 assess_report_quality 还据此评为「报表质量 优秀」——缺失被当成了利好。
        if r["营业收入"] is not None and r["营业成本"] is not None and r["营业收入"] != 0:
            r["毛利率"] = (r["营业收入"] - r["营业成本"]) / r["营业收入"]
            r["毛利率口径"] = "营业收入-营业成本"
        else:
            r["毛利率"] = None
            r["毛利率口径"] = ("无公开数据(营业成本缺失)" if r["营业收入"] is not None
                              else "无公开数据(营业收入缺失)")

        # 5.1.3 销售收现比
        r["销售收现比"] = safe_div(r["销售收现"], r["营业收入"])

        # 5.2.1 四项费用率
        r["销售费用率"] = safe_div(r["销售费用"], r["营业收入"])
        r["管理费用率"] = safe_div(r["管理费用"], r["营业收入"])
        r["研发费用率"] = safe_div(r["研发费用"], r["营业收入"])
        r["财务费用率"] = safe_div(r["财务费用"], r["营业收入"])

        # 5.2.3 营业利润/利润总额（v1.8.0：利润总额≤0 → None，避免负分母令比值反转）
        if r["利润总额"] is not None and r["利润总额"] > 0 and r["营业利润"] is not None:
            r["营业利润占利润比"] = r["营业利润"] / r["利润总额"]
        else:
            r["营业利润占利润比"] = None

        # 5.2.5 扣非（v1.8.0：净利润≤0 → None。实测 净利 -8、扣非 +2 → 比值 -0.25，
        #        原实现据此判「利润质量差」，实际是亏损年度的符号假象）
        if r["净利润"] is not None and r["净利润"] > 0:
            r["扣非占比"], _ = safe_ratio(r["扣非净利润"], r["净利润"], lower=-50.0, upper=50.0)
        else:
            r["扣非占比"] = None
        # 5.2.8 归母占合并比
        # 数据源限制：WeStock 不返回「少数股东损益」→ 合并净利润无法还原，
        # 偏离度标记 None（【无公开数据】）并输出数据警告，严禁用「归母/归母=100%」伪装正常
        # （否则舞弊红线「归母与合并净利显著偏离」将永远无法触发）。
        if r["少数股东损益"] is None:
            r["合并净利润"] = None
            r["归母占合并比"] = None
        else:
            r["合并净利润"] = (r["归母净利润"] or 0) + r["少数股东损益"]
            if r["合并净利润"] and r["合并净利润"] != 0:
                r["归母占合并比"] = safe_div(r["归母净利润"], r["合并净利润"])
            else:
                r["归母占合并比"] = None
        # 5.2.7 扣非ROE（扣非净利润 / 平均归母净资产，v1.7.0：任一期缺失 → 不计算）
        prev_eq = raw[i-1]["归母净资产"] if i > 0 else None
        avg_equity = avg_two(r["归母净资产"], prev_eq)
        r["扣非ROE"] = safe_div(r["扣非净利润"], avg_equity)

        # 5.2.9 非经常依赖度（v1.6.2：归母净利润≤0 时符号反转失真，置 None 标无公开数据）
        if r["归母净利润"] is not None and r["归母净利润"] > 0 and r["扣非净利润"] is not None:
            r["非经常依赖度"] = safe_div(r["归母净利润"] - r["扣非净利润"], r["归母净利润"])
        else:
            r["非经常依赖度"] = None
        # 5.2.10 扣非归母比（v1.8.0：归母≤0 → None。实测 归母 -10、扣非 +2 → 比值 -0.2，
        #        原实现据此判「主业亏损」，而实际扣非为正、主业并未亏损，属分母符号反转）
        if r["归母净利润"] is not None and r["归母净利润"] > 0:
            r["扣非归母比"] = safe_div(r["扣非净利润"], r["归母净利润"])
        else:
            r["扣非归母比"] = None

        # 5.2.11 虚假增长
        if i >= 1:
            prev = raw[i-1]
            net_up = r["净利增速"] is not None and r["净利增速"] >= 20
            deduct_down = r["扣非增速"] is not None and r["扣非增速"] <= -10
            r["虚假增长"] = bool(net_up and deduct_down)
        else:
            r["虚假增长"] = False

        # 6.1 现金流类型（v1.8.0：任一分量缺失 → 数据不足）
        #   原实现 `(CFO or 0) > 0` 在 CFO 缺失时得 False，被当成「CFO 为负」，
        #   四期全缺失即判「全面收缩型」，属凭空定性。
        if r["CFO"] is None or r["CFI"] is None or r["CFF"] is None:
            r["现金流类型"] = "数据不足"
        else:
            cfo_pos = r["CFO"] > 0
            cfi_pos = r["CFI"] > 0
            cff_pos = r["CFF"] > 0
            if cfo_pos and not cfi_pos and not cff_pos:
                r["现金流类型"] = "优质现金牛"
            elif cfo_pos and not cfi_pos and cff_pos:
                r["现金流类型"] = "扩张成长型"
            elif not cfo_pos and not cfi_pos and cff_pos:
                r["现金流类型"] = "烧钱续命型"
            elif not cfo_pos and cfi_pos and not cff_pos:
                r["现金流类型"] = "困境变卖型"
            else:
                types = {
                    (True, True, True):   "全面扩张型",
                    (True, True, False):  "投资扩张型",
                    (True, False, True):  "融资扩张型",
                    (False, False, False):"全面收缩型",
                    (False, True, True):  "变卖+融资型",
                    (False, True, False): "困境变卖型",
                }
                r["现金流类型"] = types.get((cfo_pos, cfi_pos, cff_pos), "其他")

        r["净利润现金比率"], _ = safe_ratio(r["CFO"], r["净利润"], lower=-200.0, upper=200.0)
        r["经营现金净额营收比"] = safe_div(r["CFO"], r["营业收入"])
        # 6.2.3 自由现金流（v1.6.2 实战修正口径）：
        #   SKILL.md 定义 = CFO - 购建固定资产支付的现金（股权视角"简易自由现金流"）
        #   严禁用 FCFF 替代：FCFF 是企业自由现金流（EBIT×税后+折旧摊销-资本开支-营运资本变动），
        #      对营运资本变动大的公司（实测美的 2025：FCFF=-327亿 vs CFO-资本开支=+422亿）方向都可能相反！
        #   FCFF 仅在资本开支缺失时作近似参考并标注口径。
        # v1.8.0：CFO 缺失时不再按 0 处理（原 `(r["CFO"] or 0) - 资本开支` 会得出「负的资本开支」，
        #         凭空产生大额负自由现金流并触发「利润水分极大」）。
        if r.get("资本开支") is not None and r.get("CFO") is not None:
            r["自由现金流"] = r["CFO"] - r["资本开支"]
            r["自由现金流口径"] = "CFO-资本开支"
        elif r.get("FCFF") is not None:
            r["自由现金流"] = r["FCFF"]
            r["自由现金流口径"] = "FCFF近似(资本开支缺失)"
        else:
            r["自由现金流"] = None
            r["自由现金流口径"] = "无公开数据(数据源未返回资本开支与FCFF)"

        # 6.2.4 现金分红率（v1.8.0：分红数据不可得 → None，与「确认 0 分红」区分开）
        if r.get("分红数据可得") and r["分红总额"] is not None and r["归母净利润"] is not None and r["归母净利润"] > 0:
            r["现金分红率"] = r["分红总额"] / r["归母净利润"]
        else:
            r["现金分红率"] = None

        # 6.2.6 纸面富贵（v1.8.0：净利润或 CFO 缺失 → None 表「不可判定」，不再返回 False 冒充确认无异常）
        if r["净利润"] is None or r["CFO"] is None:
            r["纸面富贵"] = None
        else:
            r["纸面富贵"] = bool(r["净利润"] > 0 and r["CFO"] < 0)

        # 6.2.7 现金利息保障倍数（v1.8.0：分子不再含股利）
        #   SKILL 公式 =（CFO + 支付的各项税费 + 利息支付现金）÷ 利息费用。
        #   数据源只给「分配股利、利润或偿付利息支付的现金」合并值（股利与利息不可拆分），
        #   原实现 abs(该值) 全额计入分子 → 分红越高的公司倍数越高，系统性高估偿付能力。
        #   现改用权责发生制的利息费用近似「利息支付现金」（无大额应付利息变动时差异很小），
        #   税费科目数据源未返回时按 SKILL 口径省略，并标注口径。
        if r["CFO"] is not None and r["利息费用"] is not None and r["利息费用"] > 0:
            tax_cash = r["支付的各项税费"] or 0
            r["现金利息保障倍数"] = (r["CFO"] + tax_cash + r["利息费用"]) / r["利息费用"]
            r["现金利息保障倍数口径"] = ("CFO+税费+利息费用(费用制近似)"
                                        if r["支付的各项税费"] is not None
                                        else "CFO+利息费用(税费科目数据源未返回)")
        else:
            r["现金利息保障倍数"] = None
            r["现金利息保障倍数口径"] = "无公开数据"

        # 6.2.8 净利润含金量（优先用CF处置现金，无则用PL近似）
        if r["归母净利润"] and r["归母净利润"] != 0:
            disposal_cash = r.get("处置资产收回现金") or r.get("资产处置收益") or 0
            numerator = (r["CFO"] or 0) + (r["投资收益收现"] or 0) - (r["财务费用"] or 0) + disposal_cash
            r["净利润含金量"], _ = safe_ratio(numerator, r["归母净利润"], lower=-1000.0, upper=1000.0)
        else:
            r["净利润含金量"] = None

        # 6.3 借款占筹资流入比
        r["借款占筹资比"] = safe_div(r["取得借款收现"], r["筹资现金流入小计"])

    # ---- 豁免标志预计算（用于后续异常判定的场景过滤） ----
    for i, r in enumerate(raw):
        # 现金充裕豁免：货资 > 2倍有息负债 → 借钱不是问题
        r["_cash_rich"] = (r.get("货币资金") is not None and 
                           r.get("有息负债总额") is not None and 
                           r["有息负债总额"] > 0 and
                           r["货币资金"] / r["有息负债总额"] > 2)
        # 高速成长期豁免：营收增速 > 50% → 应收/存货大幅增长可能正常
        r["_high_growth"] = (r.get("营收增速") is not None and r["营收增速"] > 50)
        # 白酒特征：合同负债/营收 > 10% → 预收款模式，合同负债波动是经营常态
        r["_baijiu_mode"] = (r.get("合同负债") is not None and 
                             r.get("营业收入") is not None and 
                             r["营业收入"] > 0 and
                             r["合同负债"] / r["营业收入"] > 0.1)
        # 净利润现金比率跨期判定的净利润为正前置（v1.6.2：亏损期比率无意义，不触发跨期判定）
        _net_pos = (r.get("净利润") or 0) > 0
        _npr = r.get("净利润现金比率")
        r["_npr_crit"] = bool(_net_pos and _npr is not None and _npr < CASH_COVER_CRIT)
        r["_npr_warn"] = bool(_net_pos and _npr is not None and CASH_COVER_CRIT <= _npr < CASH_COVER_WEAK)
        # 跨期升级预标记（v1.6.2）：单期判定条件固化为字段，供跨期连续判定复用
        r["短期有息负债占资产"] = safe_div(r.get("短期有息负债"), r.get("总资产"))
        # v1.7.0 新增：1.2 短期流动性危机必须两条件同时满足
        #   （短债占资产>20% 且 货币资金不足以覆盖短债）。原跨期升级只取「短债占资产」一条，
        #   现金充裕公司会被误升级为「短期流动性危机(跨期)」。
        r["_short_debt_crisis"] = bool(
            r["短期有息负债占资产"] is not None
            and r["短期有息负债占资产"] > SHORT_DEBT_ASSET_HIGH
            and r.get("货币资金") is not None
            and r.get("短期有息负债") is not None
            and r["货币资金"] < r["短期有息负债"])
        _ibd_g = r.get("有息负债增速")
        _rev_g = r.get("营收增速")
        r["杠杆扩张过快"] = bool(_ibd_g is not None and _rev_g is not None and _ibd_g > _rev_g + 30 and not r.get("_cash_rich"))
        # v1.7.0 新增：2.2 / 2.5 的跨期升级必须继承单期判定的小分母过滤
        #   （应收/存货占营收 <5% / <10% 时，增速差会被极小基数放大成 1000%+）。
        #   实例：贵州茅台应收合计 0.74→20.03→44.60 亿，占营收仅 1.17%/2.64%，
        #   原实现跨期升级无门槛，直接报「收入质量异常(跨期)」，属误报。
        r["_rec_growth_anomaly"] = bool(
            r.get("应收占营收比") is not None and r["应收占营收比"] > RECEIVABLE_MIN_MATERIAL
            and r.get("应收营收增速差") is not None and r["应收营收增速差"] > 20
            and not r.get("_high_growth"))
        r["_inv_growth_anomaly"] = bool(
            r.get("存货占营收比") is not None and r["存货占营收比"] > INVENTORY_REVENUE_HIGH
            and r.get("存货营收增速差") is not None and r["存货营收增速差"] > 20)
        # 合同负债异常（单期已判定的结果固化为字段，供跨期复用，避免两套逻辑漂移）
        _prev_ct = raw[i - 1].get("合同负债") if i > 0 else None
        r["合同负债异常"] = bool(
            i >= 1 and _prev_ct is not None and r.get("合同负债") is not None and _prev_ct > 0
            and (r["合同负债"] - _prev_ct) / _prev_ct < -0.3
            and r.get("营收增速") is not None and r["营收增速"] > 0 and not r.get("_baijiu_mode"))

        # ---- v1.8.0：跨期判定所需预计算标志（SKILL.md 承诺的「持续N期」升级依赖这些字段） ----
        # 资产减值「大额」：绝对额占总资产 ≥ 0.5%（SKILL 3.4 只要求「大额」，此处给出可复核口径）
        _impair = r.get("资产减值损失")
        r["_impair_material"] = bool(
            _impair is not None and abs(_impair) >= MIN_SIGNAL_AMOUNT
            and r.get("总资产") and r["总资产"] > 0
            and abs(_impair) / r["总资产"] >= IMPAIR_MATERIAL_ASSET)

        # 毛利率环比下跌 > MARGIN_SURGE（供「持续2期下滑」升级）
        _prev_margin = raw[i - 1].get("毛利率") if i > 0 else None
        r["_margin_down"] = bool(
            i >= 1 and r.get("毛利率") is not None and _prev_margin is not None
            and (_prev_margin - r["毛利率"]) > MARGIN_SURGE)

        # 少数股东损益异常（体外藏亏，或占比 <5% 但归母高增的高估迹象）
        _minor = r.get("少数损益占净利比")
        _parent_g = r.get("净利增速")
        _prev_parent = raw[i - 1].get("归母净利润") if i > 0 else None
        r["_minority_abnormal"] = bool(
            (_minor is not None and _minor < MINORITY_HIDE)
            or (_minor is not None and 0 <= _minor < 0.05
                and i >= 1 and _parent_g is not None and _parent_g > 30
                and _prev_parent is not None and _prev_parent > 0))

        # 供应链差额为负（话语权弱势；SKILL 4.7 单期判定）
        r["_supply_neg"] = bool(r.get("供应链差额") is not None and r["供应链差额"] < 0)
        # 供应链差额为负且达 -10% 营收量级（SKILL 4.7 4期全周期极高风险条件）
        r["_supply_heavy_neg"] = bool(
            r["_supply_neg"] and isinstance(r.get("供应链差额占营收比"), (int, float))
            and r["供应链差额占营收比"] < SUPPLY_NEG_REV)

        # 资产负债率环比上升且已超阈值（SKILL 4.1「持续2期上升且超阈值」）
        _prev_dr = raw[i - 1].get("资产负债率") if i > 0 else None
        r["_debt_ratio_up"] = bool(
            i >= 1 and r.get("资产负债率") is not None and _prev_dr is not None
            and r["资产负债率"] > _prev_dr and r["资产负债率"] > DEBT_RATIO_HIGH)

        # 其他应收款 + 预付款项 净流出（SKILL 6.3 第5项：关联方资金占用）
        #   净流出 = 本期(其他应收款+预付款项) - 上期同口径之和 > 上期 50%，
        #   且该增量 > |CFO| 的 30% → 明确存在资金体外占用。单期即触发，按 SKILL 判【坚决回避】。
        _other_cur = (r.get("其他应收款") + r.get("预付款项")
                      if r.get("其他应收款") is not None and r.get("预付款项") is not None else None)
        _other_prev = None
        if i >= 1:
            _p_or, _p_pp = raw[i - 1].get("其他应收款"), raw[i - 1].get("预付款项")
            if _p_or is not None and _p_pp is not None:
                _other_prev = _p_or + _p_pp
        r["_other_rec_drain"] = False
        r["_other_rec_drain_detail"] = None
        if (_other_cur is not None and _other_prev is not None and _other_prev > 0
                and r.get("CFO") is not None):
            _delta = _other_cur - _other_prev
            _cfo_abs = abs(r["CFO"])
            if _delta > _other_prev * OTHER_REC_SURGE and _cfo_abs > CFO_MIN and _delta > _cfo_abs * OTHER_REC_CFO_RATIO:
                r["_other_rec_drain"] = True
                r["_other_rec_drain_detail"] = (
                    f"其他应收款+预付款项由{_other_prev:.2f}亿增至{_other_cur:.2f}亿"
                    f"（净流出{_delta:.2f}亿，占CFO绝对值{_delta / _cfo_abs * 100:.1f}%）")

    # ---- 存货异常信号预计算（供异常判定和舞弊红线使用） ----
    # 信号说明（SKILL.md 2.8）：
    #   信号1: 存货增速 > 营收增速 30%以上
    #   信号2: 毛利率逆势上涨（营收同比下滑时毛利率反而上升）
    #   信号3: 存货周转天数环比拉长10%以上（周转率下降>10%）
    #   原信号4（存货跌价准备计提比例）已移除：WeStock Data 当前不提供该数据
    for i, r in enumerate(raw):
        signals = 0
        # 信号1: 存货增速 vs 营收增速差异 > 30%
        if i >= 1 and r.get("存货营收增速差") is not None and r["存货营收增速差"] > 30:
            signals += 1
        # 信号2: 毛利率逆势上涨（v1.8.0 修复）
        #   SKILL.md 2.8 的原文是「毛利率逆势上涨且涨幅≥0.5个百分点」，
        #   其中「逆势」指**营收下滑**（增速为负），不是原实现理解的「增速放缓」。
        #   原实现两处错误：
        #     ① `prev_rev_g is None`（第二期，上一期是基期）时该信号无条件成立；
        #     ② 用「本期增速 < 上期增速」判逆势 —— 实测营收 200→205→210→215（仍在增长，
        #        只是增速放缓）叠加毛利率 40%→42%，从第二期起三信号齐发，
        #        写入 3 条舞弊红线，把营收正增长的公司判成【坚决回避】。
        if i >= 1 and r.get("毛利率") is not None and raw[i-1].get("毛利率") is not None:
            margin_up = r["毛利率"] - raw[i-1]["毛利率"]
            if margin_up >= 0.005 and r.get("营收增速") is not None and r["营收增速"] < 0:
                signals += 1
        # 信号3: 存货周转率环比下降 > 10%
        if i >= 1 and r.get("存货周转率") is not None and raw[i-1].get("存货周转率") is not None:
            if r["存货周转率"] < raw[i-1]["存货周转率"] * 0.9:
                signals += 1
        r["_stock_signals"] = signals

    # ---- 第三期：异常判定 ----
    for i, r in enumerate(raw):
        period = r["_period"]
        anoms = []

        # 模块一
        if r["利息保障倍数"] is not None and r["利息保障倍数"] < 1:
            anoms.append(("债务违约高风险", "利息保障倍数<1"))
        if r["存贷双高"]:
            anoms.append(("存贷双高", "三项条件同时满足"))
        if r["资金利息率"] is not None and r["资金利息率"] < MONEY_YIELD_LOW:
            anoms.append(("货币资金真实性存疑", f"资金利息率={r['资金利息率']*100:.4f}%"))
        # 1.7 资金利息率趋势标注
        if i >= 2 and r.get("资金利息率") is not None and raw[i-1].get("资金利息率") is not None and raw[i-2].get("资金利息率") is not None:
            if r["资金利息率"] < raw[i-1]["资金利息率"] < raw[i-2]["资金利息率"]:
                anoms.append(("资金利息率持续下降", f"资金利息率连续3期下降：{raw[i-2]['资金利息率']*100:.4f}%→{raw[i-1]['资金利息率']*100:.4f}%→{r['资金利息率']*100:.4f}%"))
        # 控股股东质押：WeStock Data 当前不返回该字段（westock_fetch.py 将 pledge_ratio 置 None），
        # 因此本判定在数据源未覆盖时不会触发；报告侧将该项标注【无公开数据】。
        # 严禁从其他数据源补数（数据源铁律）。
        if r.get("控股股东质押比例") is not None:
            if r["控股股东质押比例"] > 50:
                anoms.append(("控股股东高比例质押", f"质押比例={r['控股股东质押比例']:.2f}%"))
            elif r["控股股东质押比例"] > 30:
                anoms.append(("控股股东质押关注", f"质押比例={r['控股股东质押比例']:.2f}%"))
        # 1.2 短期有息负债/资产>20%且货币资金不足覆盖
        if r.get("短期有息负债") and r.get("总资产") and r["总资产"] > 0:
            if r["短期有息负债"] / r["总资产"] > SHORT_DEBT_ASSET_HIGH and r.get("货币资金") is not None and r["货币资金"] < r["短期有息负债"]:
                anoms.append(("短期流动性危机", f"短债占资产{r['短期有息负债']/r['总资产']*100:.1f}%，货币资金不足覆盖"))
        # 1.3 有息负债增速 > 营收增速30%（现金充裕公司豁免）
        if i >= 1 and r.get("有息负债总额") and raw[i-1].get("有息负债总额"):
            债增 = growth(r["有息负债总额"], raw[i-1]["有息负债总额"])
            收增 = r.get("营收增速")
            if 债增 is not None and 收增 is not None and 债增 > 收增 + 30:
                if not r.get("_cash_rich"):
                    anoms.append(("杠杆扩张过快", f"有息负债增速{债增:.1f}%远超营收增速{收增:.1f}%"))
        # 1.4 货资/短债 < 0.5
        if r.get("货资比短债") is not None and isinstance(r["货资比短债"], (int, float)) and r["货资比短债"] < CASH_COVER_LOW:
            anoms.append(("资金链脆弱", f"货资/短债仅{r['货资比短债']:.2f}"))
        # 1.8 流动比率（优先摘要，缺失时由报表推导）
        if r.get("流动比率") is not None:
            if r["流动比率"] < 1:
                anoms.append(("短期偿债危机", f"流动比率仅{r['流动比率']:.2f}"))
        # 1.9 速动比率
        if r.get("速动比率") is not None:
            if r["速动比率"] < 0.5:
                anoms.append(("流动性偏紧", f"速动比率仅{r['速动比率']:.2f}"))
        # 1.10 保守速动比率（v1.6.2 补：单期<0.5 → 流动性偏紧）
        if r.get("保守速动比率") is not None:
            if r["保守速动比率"] < QUICK_CASH_COVER_LOW:
                anoms.append(("流动性偏紧(保守)", f"保守速动比率仅{r['保守速动比率']:.2f}"))
        # 1.10 流动比率持续走弱
        if i >= 2 and r.get("流动比率") is not None and raw[i-1].get("流动比率") is not None and raw[i-2].get("流动比率") is not None:
            if r["流动比率"] < raw[i-1]["流动比率"] < raw[i-2]["流动比率"]:
                anoms.append(("偿债能力持续下降", f"流动比率连续3期下降：{raw[i-2]['流动比率']:.2f}→{raw[i-1]['流动比率']:.2f}→{r['流动比率']:.2f}"))

        # 模块二：应收/存货质量排雷
        # 应收占比过高（高速成长豁免）
        if r["应收占营收比"] is not None and r["应收占营收比"] > RECEIVABLE_REVENUE_HIGH:
            if not r.get("_high_growth"):
                anoms.append(("应收占比过高", f"应收占营收{r['应收占营收比']*100:.2f}%"))
        # 应收增速差异常（v1.6.2 实战修复：仅正差告警——应收增速远超营收=赊销扩张/收入与现金流不匹配；
        # 负差（应收增速远低于营收）是回款改善，不应告警收入质量异常）
        if r["应收占营收比"] is not None and r["应收占营收比"] > RECEIVABLE_MIN_MATERIAL:
            if i >= 1 and r["应收营收增速差"] is not None and r["应收营收增速差"] > 20:
                if not r.get("_high_growth"):
                    anoms.append(("收入质量异常", f"应收营收增速差{r['应收营收增速差']:.2f}%"))
        # 存货增速差异常（加小分母过滤：存货/营收 < 10% 时跳过）
        # 存货增速差异常（v1.6.2 实战修复：仅正差告警——存货增速远超营收=积压滞销；
        # 负差（存货增速远低于营收）是去库存，不应告警滞销）
        if r["存货占营收比"] is not None and r["存货占营收比"] > INVENTORY_REVENUE_HIGH:
            if i >= 1 and r["存货营收增速差"] is not None and r["存货营收增速差"] > 20:
                anoms.append(("存货滞销风险", f"存货营收增速差{r['存货营收增速差']:.2f}%"))
        # 2.1 应收占比偏高且增速远超营收 → 信用政策异常（高速成长豁免）
        if r["应收占营收比"] is not None and r["应收占营收比"] > 0.2:
            if i >= 1 and r.get("应收营收增速差") is not None and r["应收营收增速差"] > 20:
                if not r.get("_high_growth"):
                    anoms.append(("信用政策异常", f"应收占营收{r['应收占营收比']*100:.1f}%，增速差{r['应收营收增速差']:.1f}%"))
        # 2.3 应收周转率同比下降>30% → 应收周转率显著下降（高速成长豁免）
        # v1.7.0：增加「应收占营收>5%」门槛——应收极小的公司（如茅台应收仅占营收 2.6%）
        #         周转率会被微小基数放大成剧烈下降，不构成坏账风险
        if (i >= 1 and r.get("应收周转率") is not None and raw[i-1].get("应收周转率") is not None
                and r.get("应收占营收比") is not None
                and r["应收占营收比"] > RECEIVABLE_MIN_MATERIAL):
            if raw[i-1]["应收周转率"] > 0:
                decline = (raw[i-1]["应收周转率"] - r["应收周转率"]) / raw[i-1]["应收周转率"]
                if decline > REC_TURNOVER_DECLINE:
                    if not r.get("_high_growth"):
                        anoms.append(("应收周转率显著下降", f"应收周转率下降{decline*100:.1f}%"))
        # 2.4 存货大幅增长但营收未同步增长 → 存货积压异常
        if i >= 1 and r.get("存货增速") is not None and r.get("营收增速") is not None:
            if r["存货增速"] > 50 and r["营收增速"] < 10:
                anoms.append(("存货积压异常", f"存货大幅增长{r['存货增速']:.1f}%但营收仅增{r['营收增速']:.1f}%"))
        # 2.7 合同负债大降但营收增长 → 收入与现金流不匹配（白酒/预收款模式豁免）
        if i >= 1:
            prev_ct = raw[i-1].get("合同负债")
            cur_ct = r.get("合同负债")
            if prev_ct is not None and cur_ct is not None and prev_ct > 0:
                ct_change = (cur_ct - prev_ct) / prev_ct
                if ct_change < -0.3 and r.get("营收增速") is not None and r["营收增速"] > 0:
                    if not r.get("_baijiu_mode"):
                        anoms.append(("合同负债异常", f"合同负债大降{abs(ct_change)*100:.1f}%但营收增长{r['营收增速']:.1f}%"))

        # 模块三：在建工程异常（余额+增速替代转固金额判定）
        # v1.7.0 修复：原 `i >= 2` 但只比较 i 与 i-1 两期，导致 P1→P2 这一组连续增长永远漏判
        if r.get("在建工程占资产比") is not None and r["在建工程占资产比"] > PPE_LONG_TERM:
            if i >= 1:  # 比较 i-1 与 i 两期增速，即「连续2期增长」
                g1 = raw[i-1].get("在建工程增速")
                g2 = r.get("在建工程增速")
                if g1 is not None and g2 is not None and g1 > 0 and g2 > 0:
                    anoms.append(("在建工程持续增长", "可能长期不转固，需核查附注"))
        if r.get("在建工程占资产比") is not None and r["在建工程占资产比"] > PPE_HIGH:
            anoms.append(("在建工程占比过高", f"占资产{r['在建工程占资产比']*100:.2f}%"))
        # 3.2 商誉占比（v1.6.2 补：单期>50% → 极高风险异常，SKILL.md 3.2）
        if isinstance(r.get("商誉占归母比"), (int, float)) and r["商誉占归母比"] > 0.5:
            anoms.append(("商誉占比极高", f"商誉占归母权益{r['商誉占归母比']*100:.1f}%（极高风险）"))
        # 3.4 资产减值损失大额波动 → 资产质量问题/前期差错
        if i >= 1 and r.get("资产减值损失") is not None and raw[i-1].get("资产减值损失") is not None:
            prev_loss = raw[i-1]["资产减值损失"]
            cur_loss = r["资产减值损失"]
            if prev_loss != 0:
                change = abs(cur_loss - prev_loss) / abs(prev_loss)
                if change > ASSET_IMPAIR_SURGE:
                    anoms.append(("资产减值异常", f"资产减值损失变动{change*100:.1f}%（{prev_loss:.2f}→{cur_loss:.2f}亿）"))

        # 模块四
        if r["资产负债率"] is not None and r["资产负债率"] > DEBT_RATIO_HIGH:
            anoms.append(("资产负债率过高", f"{r['资产负债率']*100:.2f}%"))
        # 4.1 资产负债率同比上升>10个百分点 → 负债扩张过快
        if i >= 1 and r.get("资产负债率") is not None and raw[i-1].get("资产负债率") is not None:
            increase = r["资产负债率"] - raw[i-1]["资产负债率"]
            if increase > DEBT_RATIO_SURGE:
                anoms.append(("负债扩张过快", f"资产负债率上升{increase*100:.1f}个百分点"))
        # 4.2 有息负债率>50%且利息保障倍数<2 → 利润吞噬风险
        if r.get("有息负债率") is not None and r.get("利息保障倍数") is not None:
            if r["有息负债率"] > INTEREST_DEBT_HIGH and r["利息保障倍数"] < 2:
                anoms.append(("利润吞噬风险", f"有息负债率{r['有息负债率']*100:.1f}%且利息保障倍数仅{r['利息保障倍数']:.2f}"))
        # 4.3 经营性负债占比持续下降 → 产业链地位下滑
        if i >= 1 and r.get("经营性负债占比") is not None and raw[i-1].get("经营性负债占比") is not None:
            if r["经营性负债占比"] < raw[i-1]["经营性负债占比"]:
                # 检查是否持续3期下降
                declining = 1
                for j in range(i-1, 0, -1):
                    if raw[j].get("经营性负债占比") is not None and raw[j-1].get("经营性负债占比") is not None:
                        if raw[j]["经营性负债占比"] < raw[j-1]["经营性负债占比"]:
                            declining += 1
                        else:
                            break
                if declining >= 3:
                    anoms.append(("产业链地位下滑", f"经营性负债占比连续{declining}期下降"))
        # 4.5 应付账款周转率同比变动超30% → 成本与利润变动背离
        if i >= 1 and r.get("应付周转率") is not None and raw[i-1].get("应付周转率") is not None:
            if raw[i-1]["应付周转率"] > 0:
                pay_turn_change = abs(r["应付周转率"] - raw[i-1]["应付周转率"]) / raw[i-1]["应付周转率"]
                if pay_turn_change > TURNOVER_DECLINE:
                    anoms.append(("成本与利润变动背离", f"应付周转率变动{pay_turn_change*100:.1f}%"))
        # 4.6 少数股东损益异常 → 体外藏亏/归母净利润与少数股东损益背离
        if r.get("少数损益占净利比") is not None:
            # 少数损益为负且绝对值>2%（跳过极小额的持续异常）
            if r["少数损益占净利比"] < -0.02:
                anoms.append(("少数股东损益占比异常", f"少数损益占净利{r['少数损益占净利比']*100:.1f}%（体外藏亏迹象）"))
            # 少数损益占比<5%但归母净利增速>30% → 归母与少数股东损益背离
            # v1.6.2 实战修复：排除扭亏为盈基数效应（上一期归母≤0 时增速被 |old| 分母放大，>30% 必然触发）
            elif 0 <= r["少数损益占净利比"] < 0.05:
                prev_parent = raw[i - 1].get("归母净利润") if i >= 1 else None
                if (i >= 1 and r.get("净利增速") is not None and r["净利增速"] > 30
                        and prev_parent is not None and prev_parent > 0):
                    anoms.append(("归母净利润与少数股东损益背离", f"少数损益占比仅{r['少数损益占净利比']*100:.1f}%但归母净利增速{r['净利增速']:.1f}%"))
        if r["供应链差额"] is not None and r["供应链差额"] < 0:
            # 银票结算特征：应收票据占「票据+账款」> 80% 且 应收账款/营收 < 5% → 仅提示，不升级异常
            # v1.9.0 修复：原实现写 (r.get("应收账款") or 0)，数据源不返回「应收账款」时该项恒为 0，
            #   判定条件被平白满足 —— 海康威视 328.6 亿应收因此被判成「银票结算」，
            #   而该数实际是数据源的「应收票据及应收账款」合并科目，票据与账款无法拆开。
            #   缺失即不可判定，不得用 0 冒充，也不得据此下结论。
            _notes = r.get("应收票据")
            _ar = r.get("应收账款")
            _rev = r.get("营业收入")
            _silver = False
            if _notes is not None and _ar is not None and _rev is not None and _rev > 0:
                _tot = _notes + _ar
                if _tot > 0:
                    _silver = (_notes / _tot > SILVER_NOTE_RATIO) and (_ar / _rev < SILVER_NOTE_AR_MAX)
            if _silver:
                anoms.append(("应收票据占比较高", f"应收票据{_notes:.1f}亿（可能为银票结算）"))
            # 非银票场景：单期差额为负不报警，仅作数据提示
        # 4.7 供应链差额扩大（连续2期为负且绝对值扩大 → 才升级为异常）
        # v1.7.0 修复：原 `i >= 2` 只比较 i-1 与 i，P1→P2 这一组被漏判
        if i >= 1 and r.get("供应链差额") is not None and raw[i-1].get("供应链差额") is not None:
            prev_diff = raw[i-1]["供应链差额"]
            if r["供应链差额"] < 0 and prev_diff < 0 and r["供应链差额"] < prev_diff:
                anoms.append(("供应链资金被占用增加", f"差额从{prev_diff:.2f}→{r['供应链差额']:.2f}亿"))
        # 4.4 应付增速 vs 营业成本增速 — 连续2期背离才报警
        # v1.7.0 修复：原 `i >= 2` 只比较 i-1 与 i，P1→P2 这一组被漏判
        if i >= 1 and r.get("应付增速") is not None and r.get("营业成本增速") is not None:
            prev_pay = raw[i-1].get("应付增速")
            prev_cost = raw[i-1].get("营业成本增速")
            if prev_pay is not None and prev_cost is not None:
                cur_pay_diff = r["应付增速"] - r["营业成本增速"]
                prev_pay_diff = prev_pay - prev_cost
                if abs(cur_pay_diff) > 30 and abs(prev_pay_diff) > 30:
                    anoms.append(("应付成本增速持续背离", f"连续2期应付与成本增速差>30%"))

        # 模块五
        if r["销售收现比"] is not None and r["销售收现比"] < 0.9:
            anoms.append(("收入质量异常(收现比)", f"收现比={r['销售收现比']:.2f}"))
        # 5.1.1 营收大幅增长+收现比低 联合判定（v1.6.2 修复：原实现受 _high_growth 豁免自相矛盾，永不触发）
        # 营收增速>50% 且销售收现比<0.9 → 收入与现金流不匹配（高速成长不豁免：真金白银未收回是硬信号）
        if i >= 1 and r.get("营收增速") is not None and r["营收增速"] > 50 and r.get("销售收现比") is not None and r["销售收现比"] < 0.9:
            anoms.append(("收入与现金流不匹配", f"营收大幅增长{r['营收增速']:.2f}%但收现比仅{r['销售收现比']:.2f}"))
        # 5.1.1 营收持续下滑 → 主业收入持续下降
        # v1.7.0 修复：原 `i >= 2` 只比较 i-1 与 i，P1→P2 这一组被漏判
        if i >= 1 and r.get("营收增速") is not None and raw[i-1].get("营收增速") is not None:
            if r["营收增速"] < -30 and raw[i-1]["营收增速"] < -30:
                anoms.append(("主业收入持续下降", f"连续2期营收下滑超30%（P{i-1}：{raw[i-1]['营收增速']:.1f}%，P{i}：{r['营收增速']:.1f}%）"))
        # 5.1.2 毛利率单期下跌>5pp（上涨不告警，属于经营改善）
        if i >= 1 and r.get("毛利率") is not None and raw[i-1].get("毛利率") is not None:
            margin_drop = raw[i-1]["毛利率"] - r["毛利率"]
            if margin_drop > MARGIN_SURGE:
                anoms.append(("毛利率异常下跌", f"下跌{margin_drop*100:.2f}个百分点（{raw[i-1]['毛利率']*100:.1f}%→{r['毛利率']*100:.1f}%）"))
        # 5.2.3 营业利润/利润总额<50%且营收持续下滑 → 核心盈利能力丧失
        if r.get("营业利润占利润比") is not None and r["营业利润占利润比"] < 0.5:
            if i >= 1 and r.get("营收增速") is not None and r["营收增速"] < 0:
                anoms.append(("核心盈利能力丧失", f"营业利润仅占利润{r['营业利润占利润比']*100:.1f}%且营收下滑{r['营收增速']:.1f}%"))
        if r["扣非占比"] is not None and r["扣非占比"] < 0.6:
            anoms.append(("利润质量差", f"扣非占比{r['扣非占比']*100:.2f}%"))
        # 5.2.9 非经常依赖度两档判定
        if r["非经常依赖度"] is not None:
            if r["非经常依赖度"] > 1.0:
                anoms.append(("非经常依赖度极高", f"依赖度={r['非经常依赖度']*100:.2f}%，主业完全亏损"))
            elif r["非经常依赖度"] > NONRECUR_HIGH:
                anoms.append(("非经常依赖度过高", f"{r['非经常依赖度']*100:.2f}%"))
        if r["扣非归母比"] is not None and r["扣非归母比"] < 0:
            anoms.append(("主业亏损", "扣非净利润<0"))
        elif r.get("扣非净利润") is not None and r["扣非净利润"] < 0 and r.get("归母净利润") is not None and r["归母净利润"] < 0:
            # v1.6.2：归母/扣非双负时比值>0 会漏报主业亏损，直接按扣非符号判定
            anoms.append(("主业亏损", "扣非净利润与归母净利润双负"))
        if r.get("虚假增长"):
            anoms.append(("净利润虚假增长", "净利增速≥20%且扣非增速下降≥10%"))
        # 5.2.5 净利润增长但扣非下降 → 利润不可持续
        if i >= 1 and r.get("净利增速") is not None and r.get("扣非增速") is not None:
            if r["净利增速"] > 0 and r["扣非增速"] < 0:
                anoms.append(("利润不可持续", f"净利润增{r['净利增速']:.1f}%但扣非降{r['扣非增速']:.1f}%"))
        # 5.2.7 加权ROE>15%但扣非ROE<10% → 盈利质量虚高
        if r.get("加权ROE") is not None and r.get("扣非ROE") is not None:
            if r["加权ROE"] > ROE_HIGH and r["扣非ROE"] < ROE_LOW:
                anoms.append(("盈利质量虚高", f"加权ROE {r['加权ROE']*100:.1f}%但扣非ROE仅{r['扣非ROE']*100:.1f}%"))

        # 存货异常信号
        if r.get("_stock_signals", 0) >= 3:
            anoms.append(("存货异常高风险", f"触发{r['_stock_signals']}/3个存货异常信号"))
        elif r.get("_stock_signals", 0) == 2:
            anoms.append(("存货异常关注", "触发2/3个存货异常信号"))

        # 模块六
        if r["净利润现金比率"] is not None and r["净利润现金比率"] < CASH_COVER_CRIT and (r.get("净利润") or 0) > 0:
            anoms.append(("利润与现金流背离", f"净利现金比率={r['净利润现金比率']:.2f}"))
        # 现金流偏低改为连续2期判定，单期不做异常（v1.6.2：删除 8% 自创阈值，SKILL.md 仅 5%/1% 两档，见下方 6.2.2 判定）
        if r["纸面富贵"]:
            anoms.append(("纸面富贵", "净利润为正但CFO为负"))
        if r["净利润含金量"] is not None and r["净利润含金量"] <= 0.3:
            anoms.append(("利润水分极大", f"含金量={r['净利润含金量']*100:.2f}%"))
        # 6.2.5 经营现金净额/营收 < 5% → 现金流质量偏弱
        if r["经营现金净额营收比"] is not None and r["经营现金净额营收比"] < 0.05:
            anoms.append(("现金流质量偏弱", f"经营现金净额仅占营收{r['经营现金净额营收比']*100:.2f}%"))
        # 6.3 变卖资产补现金流（CFI为正且>50%净利润）
        if r.get("CFI") is not None and r["CFI"] > 0 and r.get("净利润") is not None and r["净利润"] > 0:
            if r["CFI"] > r["净利润"] * 0.5:
                anoms.append(("变卖资产补现金流", f"CFI={r['CFI']:.2f}亿，占净利润{r['CFI']/r['净利润']*100:.1f}%"))
        # 6.3 筹资流入中借款占比>80% 且 利息保障倍数<2（现金充裕豁免）
        if r.get("借款占筹资比") is not None and r["借款占筹资比"] > LOAN_RATIO_HIGH:
            if not r.get("_cash_rich") and (r.get("利息保障倍数") is None or r.get("利息保障倍数", 999) < 2):
                anoms.append(("过度依赖借款", f"借款占筹资流入{r['借款占筹资比']*100:.1f}%，利息保障倍数{r.get('利息保障倍数', 'N/A')}"))
        # 6.4 透支分红：经营现金流为负仍大额分红
        if r.get("每股经营现金流") is not None and r.get("现金分红率") is not None:
            if r["每股经营现金流"] < 0 and r["现金分红率"] > OVERDIVIDEND:
                anoms.append(("透支分红", f"经营现金流为负，分红率仍达{r['现金分红率']*100:.1f}%"))
        # 6.4 分红不可持续：靠老本或借钱分红
        # SKILL.md 6.4.3: 分红率＞100%且经营现金流/净利＜0.3
        if r.get("现金分红率") is not None and r.get("CFO") is not None and r.get("归母净利润") is not None and r["归母净利润"] > 0:
            cfo_to_net = safe_div(r["CFO"], r["归母净利润"])
            if r["现金分红率"] > 1.0 and cfo_to_net is not None and cfo_to_net < 0.3:
                anoms.append(("分红不可持续", f"分红率{r['现金分红率']*100:.1f}%但经营现金流/净利仅{cfo_to_net:.2f}"))

        # ============================================================
        # v1.8.0 补充单期判定（SKILL.md 已明文定义、原实现整条缺失）
        # ============================================================

        # 2.6 存货周转率单期同比下降 > 30% → 【存货跌价风险上升】
        if (i >= 1 and r.get("存货周转率") is not None and raw[i-1].get("存货周转率") is not None
                and raw[i-1]["存货周转率"] > 0):
            _inv_decline = (raw[i-1]["存货周转率"] - r["存货周转率"]) / raw[i-1]["存货周转率"]
            if _inv_decline > INVENTORY_TURNOVER_DECLINE:
                anoms.append(("存货跌价风险上升",
                              f"存货周转率下降{_inv_decline*100:.1f}%"
                              f"（{raw[i-1]['存货周转率']:.2f}→{r['存货周转率']:.2f}次）"))

        # 5.2.1 四项费用率单期显著下降 > 10pp → 费用确认偏低/利润与现金流不匹配
        for _fee_key, _fee_name in (("销售费用率", "销售"), ("管理费用率", "管理"),
                                    ("研发费用率", "研发"), ("财务费用率", "财务")):
            if i >= 1 and r.get(_fee_key) is not None and raw[i-1].get(_fee_key) is not None:
                _drop = raw[i-1][_fee_key] - r[_fee_key]
                if _drop > FEE_RATE_DROP_PP:
                    anoms.append(("费用率显著下降",
                                  f"{_fee_name}费用率由{raw[i-1][_fee_key]*100:.2f}%"
                                  f"降至{r[_fee_key]*100:.2f}%（降{_drop*100:.1f}pp）"))

        # 6.2.2 CFO/营收 < 3% 且营收增长 → 【收入质量极低】
        if (r.get("经营现金净额营收比") is not None and r["经营现金净额营收比"] < GOV_REV_RATIO
                and i >= 1 and r.get("营收增速") is not None and r["营收增速"] > 0):
            anoms.append(("收入质量极低",
                          f"经营现金净额仅占营收{r['经营现金净额营收比']*100:.2f}%"
                          f"但营收增长{r['营收增速']:.1f}%"))

        # 6.2.7 现金利息保障倍数 < 5 → 【利息偿付能力不足】（<1 已由更严重的条目覆盖）
        if (r.get("现金利息保障倍数") is not None and 1 <= r["现金利息保障倍数"] < CASH_INT_COVER_LOW):
            anoms.append(("利息偿付能力偏弱",
                          f"现金利息保障倍数仅{r['现金利息保障倍数']:.2f}（<{CASH_INT_COVER_LOW:.0f}）"))

        # 6.3 第5项 其他应收款/预付款项净流出 → 资金体外占用（SKILL 定义：触发且持续1期即坚决回避）
        if r.get("_other_rec_drain"):
            anoms.append(("资金体外占用",
                          r["_other_rec_drain_detail"] + "（关联方资金占用，利润真实性存疑）"))

        # 4.7 供应链差额为负且达量级 → 【供应链话语权弱势】
        if (r.get("_supply_neg") and isinstance(r.get("供应链差额占营收比"), (int, float))
                and r["供应链差额占营收比"] < SUPPLY_WEAK_REV):
            anoms.append(("供应链话语权弱势",
                          f"供应链净占款差额{r['供应链差额']:.2f}亿"
                          f"（占营收{r['供应链差额占营收比']*100:.2f}%）"))

        # 1.3 有息负债率 > 50% → 高危（SKILL 1.3 核心判定：＜30% 健康，30%-50% 谨慎，＞50% 高危）
        if r.get("有息负债率") is not None and r["有息负债率"] > INTEREST_DEBT_HIGH:
            anoms.append(("有息负债过高", f"有息负债率{r['有息负债率']*100:.1f}%（>50% 高危）"))

        results["anomalies"][period] = [{"name": n, "detail": d} for n, d in anoms]

    # ---- 跨期异常升级判定 ----
    # 对单期已标记的异常，按SKILL.md规则进行跨期升级
    # 使用 consecutive_run_periods 精确标记实际触发异常的期数，不再广播到所有期
    
    # 1.5 利息保障倍数：持续2期及以上<1 → 极高风险异常（SKILL.md 1.5）
    for start, end, length in consecutive_run_periods(raw, "利息保障倍数", lambda v: v is not None and v < 1):
        for i in range(start, end + 1):
            results["anomalies"][raw[i]["_period"]].append({"name": "债务违约高风险(跨期)", "detail": f"连续{length}期利息保障倍数<1（极高风险异常）"})
    
    # 6.2.1 净利润现金比率：连续2期<0.5 且净利润为正（v1.6.2：亏损期比率无意义，不触发）→ 极高舞弊
    for start, end, length in consecutive_run_periods(raw, "_npr_crit", lambda v: v is True):
        for i in range(start, end + 1):
            results["anomalies"][raw[i]["_period"]].append({"name": "利润与现金流背离(跨期)", "detail": f"连续{length}期净利现金比率<0.5（极高舞弊风险）"})
    
    # 6.2.1b 净利润现金比率：连续2期<0.8（但未触发<0.5）且净利润为正 → 高风险
    for start, end, length in consecutive_run_periods(raw, "_npr_warn", lambda v: v is True):
        for i in range(start, end + 1):
            results["anomalies"][raw[i]["_period"]].append({"name": "现金流偏低(跨期)", "detail": f"连续{length}期净利现金比率<0.8（高风险）"})
    
    # 6.2.2 经营现金净额营收比：连续2期<0.01 → 极高舞弊
    for start, end, length in consecutive_run_periods(raw, "经营现金净额营收比", lambda v: v < 0.01):
        for i in range(start, end + 1):
            results["anomalies"][raw[i]["_period"]].append({"name": "收入真实性异常(跨期)", "detail": f"连续{length}期经营现金净额/营收<1%（极高舞弊风险）"})
    
    # 6.2.5 经营现金净额/营收：连续2期<5% → 高风险
    for start, end, length in consecutive_run_periods(raw, "经营现金净额营收比", lambda v: v < 0.05):
        for i in range(start, end + 1):
            results["anomalies"][raw[i]["_period"]].append({"name": "收入质量极低(跨期)", "detail": f"连续{length}期经营现金净额/营收<5%（高风险）"})
    
    # 6.2.6 纸面富贵：所有期均触发 → 极高舞弊；连续2期 → 高风险
    paper_wealth_run = max_consecutive_run(raw, "纸面富贵", lambda v: v == True)
    if paper_wealth_run >= 4:
        for start, end, length in consecutive_run_periods(raw, "纸面富贵", lambda v: v == True):
            for i in range(start, end + 1):
                results["anomalies"][raw[i]["_period"]].append({"name": "纸面富贵(全周期)", "detail": f"连续{length}期净利润为正但CFO为负（极高舞弊风险）"})
    else:
        for start, end, length in consecutive_run_periods(raw, "纸面富贵", lambda v: v == True):
            for i in range(start, end + 1):
                results["anomalies"][raw[i]["_period"]].append({"name": "纸面富贵(跨期)", "detail": f"连续{length}期净利润为正但CFO为负（高风险）"})
    
    # 6.2.7 现金利息保障倍数：持续2期<5 → 高风险（优先判定<1的极高风险）
    cash_int_lt1 = count_total(raw, "现金利息保障倍数", lambda v: v < 1)
    if cash_int_lt1 >= 1:
        for r in raw:
            if r.get("现金利息保障倍数") is not None and r["现金利息保障倍数"] < 1:
                results["anomalies"][r["_period"]].append({"name": "利息偿付能力极弱", "detail": "现金利息保障倍数<1（债务违约极高风险）"})
    else:
        for start, end, length in consecutive_run_periods(raw, "现金利息保障倍数", lambda v: v < 5):
            for i in range(start, end + 1):
                results["anomalies"][raw[i]["_period"]].append({"name": "利息偿付能力不足(跨期)", "detail": f"连续{length}期现金利息保障倍数<5（高风险）"})
    
    # 6.2.8 净利润含金量：持续2期≤30% → 极高风险
    for start, end, length in consecutive_run_periods(raw, "净利润含金量", lambda v: v <= 0.3):
        for i in range(start, end + 1):
            results["anomalies"][raw[i]["_period"]].append({"name": "利润水分极大(跨期)", "detail": f"连续{length}期净利润含金量≤30%（极高风险）"})
    
    # 6.2.3 自由现金流全周期为负 → 高风险
    for start, end, length in consecutive_run_periods(raw, "自由现金流", lambda v: v < 0):
        if length >= 4:
            for i in range(start, end + 1):
                results["anomalies"][raw[i]["_period"]].append({"name": "自由现金流持续为负", "detail": "4期全周期自由现金流为负（高风险）"})
    
    # 6.2.4 现金分红率异常：货币资金充足 + 净利润为正，但【连续】2期及以上几乎0分红
    # v1.7.0 修复：原实现用 `len(命中期数) >= 2` 判「连续2期」，第1、3期命中（中间期有分红）
    #             也会被判成连续，与本技能「禁止累计期数代替连续期数」的铁律自相矛盾。
    # v1.8.0 修复：加「分红数据可得」前置 —— 数据源没返回分红时不再判「连续零分红」
    #             （原实现会把 dividend=[] 的公司四期全判成零分红，生成资金舞弊迹象）。
    for r in raw:
        has_cash = r.get("货币资金") is not None and r["货币资金"] > 0
        has_profit = r.get("归母净利润") is not None and r["归母净利润"] > 0
        payout = r.get("现金分红率")
        r["_div_almost_zero"] = bool(
            has_cash and has_profit and r.get("分红数据可得")
            and (payout is None or payout < DIV_ALMOST_ZERO))
    for start, end, length in consecutive_run_periods(raw, "_div_almost_zero", lambda v: v is True):
        for i in range(start, end + 1):
            results["anomalies"][raw[i]["_period"]].append(
                {"name": "长期零分红(资金真实性存疑)",
                 "detail": f"货币资金充足+净利润为正，但连续{length}期几乎0分红"})

    # ---- v1.6.2 补充跨期升级（SKILL.md 定义的「持续N期」升级规则，原实现缺失，导致风险等级系统性低估） ----
    # 统一使用 consecutive_run_periods 精确连续期判定，禁止累计期数代替

    def _upgrade(field, condition, name, min_run, detail_fmt):
        """跨期升级通用实现：连续≥min_run 期触发 → 对触发期追加异常"""
        for start, end, length in consecutive_run_periods(raw, field, condition):
            if length >= min_run:
                for i in range(start, end + 1):
                    detail = detail_fmt(length, raw[i])
                    results["anomalies"][raw[i]["_period"]].append({"name": name, "detail": detail})

    _num = lambda v: isinstance(v, (int, float))

    # 1.6 存贷双高：任意2期及以上触发 → 极高舞弊风险（SKILL.md 1.6）
    _upgrade("存贷双高", lambda v: v is True, "存贷双高(跨期)", 2,
             lambda l, r: f"连续{l}期触发存贷双高（极高舞弊风险）")
    # 1.4 货资比短债<0.5：持续2期及以上 → 极高风险异常（SKILL.md 1.4）
    _upgrade("货资比短债", lambda v: _num(v) and v < CASH_COVER_LOW, "资金链脆弱(跨期)", 2,
             lambda l, r: f"连续{l}期货资/短债<0.5（极高风险异常）")
    # 1.2 短期流动性危机：持续2期 → 高风险异常（SKILL.md 1.2）
    #   v1.7.0：改用两条件同时满足的 _short_debt_crisis，原实现丢了「货币资金不足覆盖」半条条件
    _upgrade("_short_debt_crisis", lambda v: v is True, "短期流动性危机(跨期)", 2,
             lambda l, r: f"连续{l}期短期有息负债占资产>20%且货币资金不足覆盖（高风险）")
    # 1.3 杠杆扩张过快：持续2期 → 高风险异常（SKILL.md 1.3）
    _upgrade("杠杆扩张过快", lambda v: v is True, "杠杆扩张过快(跨期)", 2,
             lambda l, r: f"连续{l}期有息负债增速>营收增速30%以上（高风险）")
    # 1.8 流动比率<1：持续3期及以上 → 偿债能力持续下降（SKILL.md 1.8）
    _upgrade("流动比率", lambda v: _num(v) and v < 1, "偿债能力持续下降(跨期)", 3,
             lambda l, r: f"连续{l}期流动比率<1（偿债能力持续下降，高风险）")
    # 2.1 应收占营收比>40%：持续2期 → 高风险异常（SKILL.md 2.1）
    _upgrade("应收占营收比", lambda v: _num(v) and v > 0.4, "应收占比过高(跨期)", 2,
             lambda l, r: f"连续{l}期应收占营收>40%（高风险）")
    # 2.2 应收营收增速差>20%：持续2期 → 高风险异常（SKILL.md 2.2）
    #   v1.7.0：改用带小分母过滤的预计算字段，与单期判定口径一致
    #   v1.8.0：异常名与 5.1.3「收入质量异常(跨期)」重名 → 改为「应收增速超营收(跨期)」。
    #     原两个不同指标共用同一名称，同一期会出现两条同名条目，实测单期异常因此高估 2 项，
    #     风险分档（≥3/≥5 项）更容易跨门槛。
    _upgrade("_rec_growth_anomaly", lambda v: v is True, "应收增速超营收(跨期)", 2,
             lambda l, r: f"连续{l}期应收增速远超营收增速20%以上（高风险）")
    # 2.5 存货营收增速差>20%：持续2期 → 高风险异常（SKILL.md 2.5）
    _upgrade("_inv_growth_anomaly", lambda v: v is True, "存货滞销风险(跨期)", 2,
             lambda l, r: f"连续{l}期存货增速远超营收增速20%以上（高风险）")
    # 2.6 存货周转率持续下降：连续3期环比下降 → 高风险异常（SKILL.md 2.6，需相邻期比较）
    _turn_down = 0
    for i in range(1, len(raw)):
        _cur, _prev = raw[i].get("存货周转率"), raw[i - 1].get("存货周转率")
        if _cur is not None and _prev is not None and _cur < _prev:
            _turn_down += 1
            if _turn_down >= 3:
                for j in range(i - _turn_down + 1, i + 1):
                    results["anomalies"][raw[j]["_period"]].append(
                        {"name": "存货跌价风险(跨期)", "detail": f"存货周转率连续{_turn_down}期下降（高风险）"})
        else:
            _turn_down = 0
    # 2.7 合同负债大降但营收增长：持续2期 → 高风险异常（SKILL.md 2.7）
    _upgrade("合同负债异常", lambda v: v is True, "合同负债异常(跨期)", 2,
             lambda l, r: f"连续{l}期合同负债大降但营收增长（收入与现金流不匹配，高风险）")
    # 3.2 商誉占归母比>30%：持续2期 → 高风险异常（SKILL.md 3.2）
    _upgrade("商誉占归母比", lambda v: _num(v) and v > 0.3, "商誉减值风险(跨期)", 2,
             lambda l, r: f"连续{l}期商誉占归母权益>30%（高风险）")
    # 4.2 利润吞噬（有息负债率>50%且利息保障<2）：持续2期 → 极高风险异常（SKILL.md 4.2）
    _upgrade("利润吞噬风险", lambda v: v is True, "利润吞噬风险(跨期)", 2,
             lambda l, r: f"连续{l}期有息负债率>50%且利息保障倍数<2（极高风险）")
    # 5.2.3 营业利润占利润比<50%：持续2期 → 高风险异常（SKILL.md 5.2.3）
    _upgrade("营业利润占利润比", lambda v: _num(v) and v < 0.5, "核心盈利能力弱(跨期)", 2,
             lambda l, r: f"连续{l}期营业利润占利润总额<50%（依赖非主业收益，高风险）")
    # 5.2.6 扣非占比<60%：持续2期 → 高风险异常（SKILL.md 5.2.6）
    _upgrade("扣非占比", lambda v: _num(v) and v < 0.6, "利润质量差(跨期)", 2,
             lambda l, r: f"连续{l}期扣非净利润占比<60%（高风险）")
    # 5.2.9 非经常依赖度>50%：持续2期 → 极高风险异常（SKILL.md 5.2.9）
    _upgrade("非经常依赖度", lambda v: _num(v) and v > 0.5, "非经常依赖度高风险(跨期)", 2,
             lambda l, r: f"连续{l}期非经常性损益依赖度>50%（极高风险）")
    # 5.2.11 净利润虚假增长：持续2期 → 高风险异常（SKILL.md 5.2.11）
    _upgrade("虚假增长", lambda v: v is True, "净利润虚假增长(跨期)", 2,
             lambda l, r: f"连续{l}期净利润增速≥20%且扣非增速下降≥10%（高风险）")
    # 6.2.2 经营现金净额营收比<5%：持续2期 → 高风险异常（SKILL.md 6.2.2，已由 6.2.5 跨期块覆盖）
    # 6.2.3 自由现金流持续为负：4期全周期 → 高风险异常（SKILL.md 6.2.3，已由既有块覆盖）

    # ---- v1.6.2 补充判定（SKILL.md 6.3/5.1.3/5.2.10 承诺但原实现缺失） ----

    # 6.3 第1项：CFO 连续2期及以上为负 → 经营造血能力丧失（高风险）
    _upgrade("CFO", lambda v: _num(v) and v < 0, "经营现金流持续为负(跨期)", 2,
             lambda l, r: f"连续{l}期经营活动现金流量净额为负（经营造血能力丧失，高风险）")
    # 5.1.3 销售收现比连续2期<0.9 → 收入质量异常升级（极高风险，SKILL.md 5.1.3）
    _upgrade("销售收现比", lambda v: _num(v) and v < 0.9, "收入质量异常(跨期)", 2,
             lambda l, r: f"连续{l}期销售收现比<0.9（赊销比例偏高/收入与现金流不匹配，极高风险）")
    # 5.2.10 扣非净利润连续2期为负 → 主业持续亏损危险（SKILL.md 5.2.10）
    _upgrade("扣非净利润", lambda v: _num(v) and v < 0, "主业持续亏损危险(跨期)", 2,
             lambda l, r: f"连续{l}期扣非净利润为负（主业持续亏损危险）")

    # ============================================================
    # v1.8.0 补充跨期升级（SKILL.md 已明文承诺、原实现整条缺失）
    # ============================================================

    # 1.10 保守速动比率持续2期 < 0.5 → 高风险（SKILL 1.10）
    _upgrade("保守速动比率", lambda v: _num(v) and v < QUICK_CASH_COVER_LOW,
             "流动性偏紧(保守,跨期)", 2,
             lambda l, r: f"连续{l}期保守速动比率<{QUICK_CASH_COVER_LOW}（高风险）")
    # 4.1 资产负债率持续2期上升且超70% → 高风险（SKILL 4.1）
    _upgrade("_debt_ratio_up", lambda v: v is True, "负债扩张(跨期)", 2,
             lambda l, r: f"连续{l}期资产负债率上升且>{DEBT_RATIO_HIGH * 100:.0f}%（高风险）")
    # 4.6 少数股东损益持续2期异常 → 极高舞弊风险（SKILL 4.6）
    _upgrade("_minority_abnormal", lambda v: v is True, "体外藏亏(跨期)", 2,
             lambda l, r: f"连续{l}期少数股东损益异常（体外藏亏/归母与少数股东损益背离，极高舞弊风险）")
    # 4.7 供应链差额4期全周期为负且占营收 < -10% → 极高风险（SKILL 4.7）
    _upgrade("_supply_heavy_neg", lambda v: v is True, "供应链占用极高(跨期)", 4,
             lambda l, r: f"连续{l}期供应链差额为负且占营收<{SUPPLY_NEG_REV * 100:.0f}%（极高风险）")
    # 3.4 资产减值连续2期大额 → 高风险（SKILL 3.4）
    _upgrade("_impair_material", lambda v: v is True, "资产减值持续(跨期)", 2,
             lambda l, r: f"连续{l}期大额资产减值（占总资产≥{IMPAIR_MATERIAL_ASSET * 100:.1f}%，"
                          f"资产质量问题或前期差错）")
    # 5.1.2 毛利率持续2期下跌 > 5pp → 高风险（SKILL 5.1.2）
    _upgrade("_margin_down", lambda v: v is True, "毛利率下滑(跨期)", 2,
             lambda l, r: f"连续{l}期毛利率下跌超{MARGIN_SURGE * 100:.0f}个百分点（毛利率持续下滑，高风险）")
    # 5.2.3 营业利润占利润总额 50%-80% 持续2期 → 高风险（<50% 档已由上方「核心盈利能力弱」覆盖，两档不重叠）
    _upgrade("营业利润占利润比", lambda v: _num(v) and OP_PROFIT_LOW <= v < OP_PROFIT_STRONG,
             "主业盈利偏弱(跨期)", 2,
             lambda l, r: f"连续{l}期营业利润占利润总额仅50%-80%（依赖非主业收益，高风险）")
    # 5.2.7 扣非ROE 持续2期 < 10% → 高风险（SKILL 5.2.7）
    _upgrade("扣非ROE", lambda v: _num(v) and v < ROE_LOW, "资本效率低下(跨期)", ROE_PERSIST_LOW,
             lambda l, r: f"连续{l}期扣非ROE<{ROE_LOW * 100:.0f}%（资本使用效率差，高风险）")
    # 5.2.8 归母占合并净利偏离持续2期 → 极高舞弊风险（SKILL 5.2.8）
    _upgrade("归母占合并比", lambda v: _num(v) and (v < 0.9 or v > 1.1),
             "利润质量迹象(跨期)", 2,
             lambda l, r: f"连续{l}期归母占合并净利润偏离90%-110%（极高舞弊风险）")

    # 2.3 应收周转率连续3期下降 → 高风险（SKILL 2.3；与存货周转率同法，需相邻期比较）
    _rec_down = 0
    for i in range(1, len(raw)):
        _cur, _prev = raw[i].get("应收周转率"), raw[i - 1].get("应收周转率")
        if _cur is not None and _prev is not None and _cur < _prev:
            _rec_down += 1
            if _rec_down >= 3:
                for j in range(i - _rec_down + 1, i + 1):
                    results["anomalies"][raw[j]["_period"]].append(
                        {"name": "坏账风险持续(跨期)",
                         "detail": f"应收周转率连续{_rec_down}期下降（高风险）"})
        else:
            _rec_down = 0

    # 6.2.4 4期0分红且存贷双高 → 高风险（SKILL 6.2.4）
    if len(raw) >= 4:
        _zero_div_n = sum(1 for r in raw if r.get("_div_almost_zero"))
        if _zero_div_n == len(raw) and any(r.get("存贷双高") for r in raw):
            for r in raw:
                results["anomalies"][r["_period"]].append(
                    {"name": "零分红叠加存贷双高",
                     "detail": "4期全周期几乎0分红且存在存贷双高（资金真实性高风险）"})

    # ---- 舞弊红线检测 ----
    fraud_lines = []
    data_warnings = []  # 提前定义，供红线检测中使用
    # 红线4: 归母与合并净利偏离（加少数股东损益前置筛选，避免大集团正常结构被误判）
    #  条件A: 归母占合并比超出[90%,110%]
    #  条件B: 少数股东损益为负（绝对值>2%净利，即体外藏亏）
    #  A+B同时满足 → 舞弊红线；仅A → 普通异常
    deviations = []
    minority_hiding = False
    for r in raw:
        if r["归母占合并比"] is not None:
            deviations.append(r["归母占合并比"])
        if r.get("少数损益占净利比") is not None and r["少数损益占净利比"] < -0.02:
            minority_hiding = True
    if deviations and any(d < 0.9 or d > 1.1 for d in deviations):
        if minority_hiding:
            fraud_lines.append("归母与合并净利润偏离度超出90%-110%区间（且少数股东体外藏亏）")
        else:
            # 仅偏离但少数股东正常 → 降级为普通异常，标记为"关注"而非舞弊红线
            for period in periods:
                results["anomalies"][period].append({"name": "归母合并偏离(关注)", "detail": "归母占合并比偏离90%-110%，但少数股东损益正常，非舞弊信号，注意核实合并范围"})

    # 红线5: 存货异常（SKILL.md 舞弊红线第3条：**同一期同时触发全部3个信号**才算红线）
    # v1.7.0 修复：原实现把「连续2期触发≥2信号」也塞进 fraud_lines，直接把标的判成【坚决回避】，
    #             与 SKILL.md 红线清单不一致（红线被扩大适用）。现降级为普通高风险异常。
    for r in raw:
        if r.get("_stock_signals", 0) >= 3:
            fraud_lines.append(f"{r['_period']} 触发存货异常与利润舞弊全部3信号")
    # 连续2期及以上触发≥2信号（禁止用累计期数误判「连续」）→ 普通高风险异常，不计入舞弊红线
    for start, end, length in consecutive_run_periods(raw, "_stock_signals", lambda v: v >= 2):
        if length >= 2:
            for i in range(start, end + 1):
                results["anomalies"][raw[i]["_period"]].append(
                    {"name": "存货异常信号持续(高风险)",
                     "detail": f"连续{length}期触发≥2/3个存货异常信号（未达舞弊红线，需核查存货跌价准备与产能利用率）"})

    # 红线6: 扣非净利连续3期及以上为负（禁止用累计期数误判"连续"）
    deduct_run = max_consecutive_run(raw, "扣非净利润", lambda v: v is not None and v < 0)
    if deduct_run >= 3:
        fraud_lines.append(f"扣非净利润连续{deduct_run}期为负")

    # 红线7: 货币资金收益率<0.15%且持续2期及以上（禁止用累计期数误判"连续"）
    low_rate_run = max_consecutive_run(raw, "资金利息率", lambda v: v is not None and v < MONEY_YIELD_LOW)
    if low_rate_run >= 2:
        fraud_lines.append(f"货币资金收益率<0.15%且连续{low_rate_run}期")

    # 红线8（v1.8.0 新增）: 其他应收款/预付款项大额净流出 → 资金体外占用
    #   SKILL.md 6.3 第5项：「触发第5项异常且持续1期 → 坚决回避」，
    #   是全文唯一单期即可定性的规则，原实现整条缺失。
    for r in raw:
        if r.get("_other_rec_drain"):
            fraud_lines.append(f"{r['_period']} {r['_other_rec_drain_detail']} → 资金体外占用")

    results["fraud_lines"] = fraud_lines
    results["raw"] = raw

    # ---- 数据质量异常检测 ----
    # 检查核心字段是否缺失（仅检查通用必备字段，跳过可选负债类科目）
    critical_fields = [
        ("货币资金", "货币资金"),
        ("营业收入", "营业收入"),
        ("营业成本", "营业成本"),
        ("净利润", "净利润"),
        ("归母净利润", "归母净利润"),
        ("总资产", "资产总计"),
        ("总负债", "负债总计"),
    ]
    
    for r in raw:
        period = r["_period"]
        for field, name in critical_fields:
            if r.get(field) is None:
                data_warnings.append(f"警告：{period} {name}数据缺失，可能影响指标计算准确性")
    
    # 检查所有相邻期之间的数据突变（仅提示走弱方向，向好变化不提示）
    # v1.9.0：措辞改为中性——本路径的期数已由 EndDate 筛选为年报期，
    #   「变动幅度大」不等于「数据有错」，原「需核实数据完整性」把真实经营变化误报成数据问题。
    for i in range(1, len(raw)):
        cur = raw[i]
        prev = raw[i-1]
        for field, name in [("营业收入", "营收"), ("净利润", "净利润"), ("CFO", "CFO")]:
            if cur[field] is not None and prev[field] is not None:
                chg = growth(cur[field], prev[field])
                if chg is not None and chg < -CHG_WARNING:  # 仅下降方向提示
                    data_warnings.append(
                        f"警告：{name} P{i+1}较P{i}下降{abs(chg):.1f}%（{prev[field]:.2f}→{cur[field]:.2f}亿），"
                        "变动幅度较大，建议核对是否由合并范围变更或一次性损益所致")
    # ---- 现金流钩稽验证（仅内部计算用，不对外告警） ----
    # 间接法 vs 直接法 CFO 差异受多因素影响（非现金项目口径、合并范围变动等），
    # 非数据质量问题，不再产生用户可见告警
    # 年报未发布检测
    if len(raw) > 0:
        latest_date = raw[-1]["_period"]
        if latest_date.endswith("-12-31"):
            year = int(latest_date[:4])
            now = datetime.now()
            if now.year > year and now.month <= 4:
                data_warnings.append(f"警告：{latest_date} 年报可能在{year+1}年4月后才发布，当前数据可能不完整")

    # ---- 财报重述检测（来自 download 阶段） ----
    if data.get("has_restated"):
        restated_list = ", ".join(data.get("restated_periods", []))
        data_warnings.append(f"警告：财报重述警告：以下报告期存在多版本数据（{restated_list}），当前使用最新版，历史更正可能影响趋势分析")

    # ---- 金融企业不适用警告（v1.7.0：显式标记 + 名称/专属科目兜底，修复 MCP 路径恒为 False 的问题）----
    if is_financial:
        data_warnings.append(
            f"警告：目标公司为金融类企业（判定依据：{financial_reason}），本排雷框架不适用，以下结果不可采信！建议中止分析")

    # ---- 数据口径近似声明（如实披露，禁止掩盖） ----
    # 1) WeStock 利润表不返回「净利润/少数股东损益」，westock_fetch.py 用归母净利润近似合并净利润
    if any(r.get("净利润") is not None and r.get("归母净利润") is not None
           and abs((r["净利润"] or 0) - (r["归母净利润"] or 0)) < 1e-9 for r in raw):
        data_warnings.append("警告：净利润按归母净利润口径近似（WeStock 未返回合并净利润与少数股东损益），涉及归母/合并偏离度、少数股东损益类指标以【无公开数据】标注")
    # 2) 资本开支与 FCFF 均缺失 → 自由现金流不可计算
    if all(r.get("自由现金流") is None for r in raw):
        data_warnings.append("警告：数据源未返回资本开支与FCFF，自由现金流标注【无公开数据】")
    # 3) 加权ROE口径：WeStock 财务摘要为空 → 加权ROE 由「归母净利/平均归母净资产」推导，非财报披露的证监会加权口径
    if all(r.get("加权ROE") is not None for r in raw) and not any(r.get("加权ROE来源") == "摘要" for r in raw):
        data_warnings.append("说明：加权ROE 由「归母净利润/平均归母净资产」推导（WeStock 未返回财务摘要），与财报披露的加权口径存在差异")
    # 4) 分红数据缺失 → 6.2.4 分红类判定不参与，禁止按 0 分红处理（v1.8.0）
    if not any(r.get("分红数据可得") for r in raw):
        data_warnings.append("警告：数据源未返回分红数据，现金分红率与「长期零分红」判定标注【无公开数据】（不得按 0 分红处理）")
    # 5) 现金流量表明细科目缺失 → 相关指标不可算（v1.8.0 如实披露数据源限制）
    _cf_missing = [f for f in CF_UNAVAILABLE_FIELDS if f not in cf]
    if _cf_missing:
        data_warnings.append(
            "说明：数据源现金流量表仅返回净额类科目，以下明细未返回：" + "、".join(_cf_missing)
            + "；受影响的资本开支/自由现金流、支付的各项税费、现金利息保障倍数、"
              "净利润含金量、借款占筹资比按【无公开数据】或已注明的近似口径处理")
    # 7) 应收口径未分列（v1.9.0）
    if any(r.get("应收口径") == "应收票据及应收账款合计(数据源未分列)" for r in raw):
        data_warnings.append(
            "说明：数据源返回的「应收票据」实为「应收票据及应收账款」合并科目，票据与账款未分列；"
            "应收占比、应收周转率按合计口径计算，银票结算判定不可用（标注【无公开数据】）")
    # 8) 利息费用口径如实披露（v1.8.0：区分「无公开数据」与「近似口径」，
    #    修复把「无公开数据」也拼成「按…近似」的措辞错误）
    _int_scopes = {r.get("利息费用口径") for r in raw if r.get("利息费用口径")}
    _int_nodata = sorted(x for x in _int_scopes if x.startswith("无公开数据"))
    _int_approx = sorted(x for x in _int_scopes
                         if not x.startswith("无公开数据") and "利润表「其中：利息费用」" not in x)
    if _int_approx:
        _msg = ("说明：利润表未单列「其中：利息费用」，利息支出按 " + "、".join(_int_approx)
                + " 近似；利息保障倍数、存贷双高第3条件、现金利息保障倍数均基于该近似口径")
        if _int_nodata:
            _msg += "（另有期间无可得口径：" + "、".join(_int_nodata) + "，已标注【无公开数据】）"
        data_warnings.append(_msg)
    elif _int_nodata:
        data_warnings.append(
            "说明：利息费用无可得口径（" + "、".join(_int_nodata)
            + "）；利息保障倍数、现金利息保障倍数、存贷双高第3条件均标注【无公开数据】，不得按 0 利息处理")

    results["data_quality"] = {"warnings": data_warnings}

    # ---- 透传三大报表原始数据（供报告生成器渲染「三大财务报表」章节） ----
    results["financial_statements"] = {
        "balance_sheet": bs,
        "profit_statement": pl,
        "cash_flow_statement": cf,
    }

    # ---- 报表科目可用性（v1.8.0）----
    # 报告侧必须区分「数据源没有这个科目」与「该科目确为 0」，
    # 否则缺失会被渲染成「〔正常〕」。只记录键名，不记录数值。
    results["field_availability"] = {
        "balance_sheet": sorted(bs.keys()),
        "profit_statement": sorted(pl.keys()),
        "cash_flow_statement": sorted(cf.keys()),
    }

    # ---- 异常去重（v1.8.0）----
    # 同一期可能出现「同名同详情」的重复条目（单期判定与跨期升级叠加所致）。
    # 风险分档按「每期异常项数 ≥3/≥5」判定，重复会高估项数并把等级抬高一级。
    for _p in periods:
        _seen, _uniq = set(), []
        for _a in results["anomalies"].get(_p, []):
            _k = (_a.get("name"), _a.get("detail"))
            if _k in _seen:
                continue
            _seen.add(_k)
            _uniq.append(_a)
        results["anomalies"][_p] = _uniq

    # ---- 总异常统计（v1.6.2 精确连续期判定；v1.9.0 改按信号族计数） ----
    summary = {}
    anom_by_period = count_families(results["anomalies"])  # {period: [信号族, ...]}
    anom_rows = results["anomalies"]                        # 明细条目（报告展示用，不去重族）

    max_run_3 = max_consecutive_over(anom_by_period, 3)   # 连续 N 期、每期异常≥3项
    max_run_5 = max_consecutive_over(anom_by_period, 5)   # 连续 N 期、每期异常≥5项
    total_anom_periods = sum(1 for a in anom_by_period.values() if len(a) >= 3)

    # 排雷判定矩阵（与 SKILL.md 完全一致，禁止组合近似）
    if fraud_lines:
        summary["风险等级"] = "【坚决回避】— 触发舞弊红线"
    elif max_run_5 >= 3:
        summary["风险等级"] = "【坚决回避】— 持续3期每期触发≥5项异常"
    elif max_run_5 >= 2:
        summary["风险等级"] = "【规避】— 持续2期每期触发≥5项异常"
    elif max_run_5 >= 1 or max_run_3 >= 2:
        summary["风险等级"] = "【关注】— 单期≥5项 或 持续2期每期≥3项异常"
    elif total_anom_periods >= 1:
        summary["风险等级"] = "【谨慎关注】— 存在少量异常项（单期≥3项）"
    else:
        summary["风险等级"] = "【正常】— 未触发排雷阈值"

    summary["舞弊红线"] = f"触发{len(fraud_lines)}条" if fraud_lines else "未触发"
    summary["单期≥3异常"] = f"{total_anom_periods}/{len(periods)}期"
    # v1.9.0：同时给出「明细条数」与「信号族项数」，避免两条口径打架时无从复核
    summary["每期信号项数(去重族)"] = {p: len(v) for p, v in anom_by_period.items()}
    summary["每期明细条数"] = {p: len(v) for p, v in anom_rows.items()}
    results["summary"] = summary

    return results


def main():
    if len(sys.argv) < 2:
        print("用法: python compute_indicators.py <code>_合并财报数据.json")
        sys.exit(1)

    input_file = sys.argv[1]
    with open(input_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    print(f"计算 {data.get('company_name', data['stock_code'])} 排雷指标...")
    results = compute_all(data)

    output_file = input_file.replace("_合并财报数据.json", "_排雷指标.json")
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2, default=str)

    print(f"[完成] 指标计算完成 → {output_file}")
    print(f"  风险等级: {results['summary']['风险等级']}")
    print(f"  舞弊红线: {results['summary']['舞弊红线']}")
    print(f"  异常统计: {results['summary']['单期≥3异常']}")

    if results["data_quality"]["warnings"]:
        print(f"  数据警告: {len(results['data_quality']['warnings'])}条")
        for w in results["data_quality"]["warnings"]:
            print(f"    {w}")
    if results["fraud_lines"]:
        print(f"  舞弊红线触发!")
        for fl in results["fraud_lines"]:
            print(f"    • {fl}")


if __name__ == "__main__":
    main()
