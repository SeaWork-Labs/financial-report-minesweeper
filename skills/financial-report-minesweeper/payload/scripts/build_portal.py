#!/usr/bin/env python3
"""
财报排雷 — 报告门户生成器

扫描指定目录下的财报排雷报告（HTML），生成统一门户页 <输出目录>/index.html，
并将所有报告复制到输出目录，便于一键部署获取在线链接。

用法：
    python build_portal.py [报告目录] [--out-dir 门户输出目录]

    # 默认：报告目录 = 当前工作目录，门户输出 = <报告目录>/reports
    python build_portal.py
    # 指定报告目录与门户输出目录
    python build_portal.py ./output --out-dir ./portal

输出：
    <out>/index.html — 门户页（卡片列表：公司/代码/风险等级/期间/异常统计）
    <out>/*.html     — 全部排雷报告副本（英文文件名）

v1.7.0 变更：门户产物不再写入技能安装目录（原 OUT_DIR 固定在技能包内，
             既污染安装目录，也让「生成到当前工作区」的直觉失效）。

部署（获取在线链接）：
    将输出目录部署到静态托管，门户页 URL 即在线入口，每份报告为 <门户URL>/<报告文件名>。
"""

import argparse
import json
import os
import re
import shutil
import sys
from datetime import datetime

# 强制UTF-8输出（Windows GBK兼容）
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from _version import VERSION
except ImportError:
    VERSION = "unknown"

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT_SUBDIR = "reports"

# 风险等级 → 色标/图标/排序（中国习惯：绿=好，红=差）
RISK_STYLE = {
    "【正常】": ("#16a34a", "", 0),
    "【谨慎关注】": ("#ca8a04", "", 1),
    "【关注】": ("#ea580c", "", 2),
    "【规避】": ("#dc2626", "", 3),
    "【坚决回避】": ("#b91c1c", "", 4),
}


def extract_meta(html_path, json_path):
    """从报告 HTML 与指标 JSON 提取门户卡片元信息

    v1.7.0 修复两处：
      ① 正则 `[shszbj]\\d{6}` 只匹配单个字母，`sh600519` 会被截断成 `h600519`，
         导致复制的报告文件名变成 `h600519_report.html`。改为 `(?:sh|sz|bj)\\d{6}`。
      ② 指标 JSON 实际命名是 `<代码>_排雷指标.json`（compute_indicators 输出），
         而报告是 `<代码>_公司名_财报排雷报告.html`，两者前缀不同，原实现直接
         `replace("_财报排雷报告.html", "_排雷指标.json")` 找不到文件，卡片信息退化为文件名解析。
    """
    company = stock_code = "未知"
    m = re.search(r"((?:sh|sz|bj)\d{6})_([^_]+)_财报排雷报告\.html$", os.path.basename(html_path))
    if m:
        stock_code, company = m.group(1), m.group(2)

    # 指标 JSON 兜底定位：候选名逐一尝试，最后按 <代码>_*_排雷指标.json 扫描同目录
    if not (json_path and os.path.exists(json_path)):
        here = os.path.dirname(os.path.abspath(html_path))
        candidates = [
            os.path.join(here, f"{stock_code}_排雷指标.json"),
            os.path.join(here, os.path.basename(html_path).replace("_财报排雷报告.html", "_排雷指标.json")),
        ]
        json_path = next((p for p in candidates if os.path.exists(p)), "")
        if not json_path and os.path.isdir(here):
            for f in sorted(os.listdir(here)):
                if f.endswith("_排雷指标.json") and f.startswith(stock_code + "_"):
                    json_path = os.path.join(here, f)
                    break

    summary = {"风险等级": "", "舞弊红线": "", "单期≥3异常": ""}
    periods = []
    fraud_lines = []
    if json_path and os.path.exists(json_path):
        try:
            with open(json_path, encoding="utf-8") as f:
                data = json.load(f)
            summary = data.get("summary", summary)
            periods = data.get("periods", [])
            fraud_lines = data.get("fraud_lines", [])
            company = data.get("company_name", company)
            stock_code = data.get("stock_code", stock_code)
        except Exception as e:
            print(f"  读取 {json_path} 失败: {e}")

    risk = summary.get("风险等级", "")
    # 容错提取【】内等级（如「【正常】— 未触发排雷阈值」）
    m_risk = re.match(r"^【([^】]+)】", risk)
    level_key = f"【{m_risk.group(1)}】" if m_risk else ""
    color, icon, _ = RISK_STYLE.get(level_key, ("#6b7280", "", 99))

    period_range = f"{periods[0][:4]}~{periods[-1][:4]}" if len(periods) >= 2 else ("、".join(periods) if periods else "")

    return {
        "company": company, "stock_code": stock_code,
        "risk": risk, "level_key": level_key, "color": color, "icon": icon,
        "red_line": summary.get("舞弊红线", ""),
        "anom": summary.get("单期≥3异常", ""),
        "period_range": period_range,
        "fraud_count": len(fraud_lines),
        "html_name": os.path.basename(html_path),
        "report_file": f"{stock_code}_report.html",  # 英文文件名（部署/URL 兼容）
        "mtime": datetime.fromtimestamp(os.path.getmtime(html_path)).strftime("%Y-%m-%d %H:%M"),
    }


def build_portal(items):
    """生成门户页 HTML"""
    cards = []
    # 按风险等级排序（低→高）；原实现有一段 `for ...: pass` 的空循环，v1.7.0 已删除
    items_sorted = sorted(items, key=lambda x: RISK_STYLE.get(x["level_key"], (None, None, 99))[2])
    for it in items_sorted:
        red_line_txt = it["red_line"] if it["red_line"] else ("触发" + str(it["fraud_count"]) + "条舞弊红线" if it["fraud_count"] else "未触发")
        cards.append(f'''
      <a class="card" href="{it['report_file']}" target="_blank" style="border-top:4px solid {it['color']}">
        <div class="card-head">
          <span class="company">{it['company']}</span>
          <span class="badge" style="background:{it['color']}">{it['icon']} {it['level_key']}</span>
        </div>
        <div class="card-code">{it['stock_code']}</div>
        <div class="card-body">
          <p><span class="label">风险等级</span>{it['risk'] or '未判定'}</p>
          <p><span class="label">报告期间</span>{it['period_range'] or '—'}</p>
          <p><span class="label">异常统计</span>{it['anom'] or '—'}</p>
          <p><span class="label">舞弊红线</span>{red_line_txt}</p>
        </div>
        <div class="card-foot">更新于 {it['mtime']} · 点击查看报告 →</div>
      </a>''')

    today = datetime.now().strftime("%Y-%m-%d %H:%M")
    return f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>财报排雷报告门户</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{
    font-family:"方正兰亭宋GBK","Songti SC","SimSun",serif;
    background:#f5f6f8; color:#1f2937; padding:32px 20px 60px;
  }}
  .container {{ max-width:1200px; margin:0 auto; }}
  h1 {{ font-size:26px; margin-bottom:6px; }}
  .sub {{ color:#6b7280; font-size:14px; margin-bottom:24px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(320px,1fr)); gap:20px; }}
  .card {{
    display:block; background:#fff; border-radius:10px; padding:18px;
    text-decoration:none; color:inherit; box-shadow:0 1px 3px rgba(0,0,0,.08);
    transition:transform .15s ease, box-shadow .15s ease;
  }}
  .card:hover {{ transform:translateY(-3px); box-shadow:0 6px 16px rgba(0,0,0,.12); }}
  .card-head {{ display:flex; justify-content:space-between; align-items:center; margin-bottom:6px; }}
  .company {{ font-size:18px; font-weight:bold; }}
  .badge {{ color:#fff; font-size:12px; padding:3px 8px; border-radius:999px; white-space:nowrap; }}
  .card-code {{ color:#9ca3af; font-size:12px; margin-bottom:10px; }}
  .card-body p {{ font-size:13px; margin:4px 0; display:flex; }}
  .label {{ color:#9ca3af; width:64px; flex-shrink:0; }}
  .card-foot {{ color:#9ca3af; font-size:12px; margin-top:12px; border-top:1px solid #f0f0f0; padding-top:10px; }}
  .footer {{ margin-top:32px; color:#9ca3af; font-size:12px; text-align:center; }}
  @media print {{ .card {{ box-shadow:none; border:1px solid #ddd; }} }}
</style>
</head>
<body>
<div class="container">
  <h1>财报排雷报告门户</h1>
  <div class="sub">共 {len(items_sorted)} 份排雷报告 · 生成于 {today} · 数据源：westock-mcp(第一) + wind-mcp(第二)</div>
  <div class="grid">{''.join(cards)}
  </div>
  <div class="footer">本门户所有报告不构成任何投资建议 · 财报排雷 v{VERSION}</div>
</div>
</body>
</html>'''


def main():
    ap = argparse.ArgumentParser(description="生成财报排雷报告门户页")
    ap.add_argument("src_dir", nargs="?", default=None, help="报告所在目录，默认当前工作目录")
    ap.add_argument("--out-dir", default=None, help="门户输出目录，默认 <报告目录>/reports")
    args = ap.parse_args()

    src_dir = args.src_dir or os.getcwd()
    if not os.path.isdir(src_dir):
        print(f"[错误] 目录不存在: {src_dir}")
        sys.exit(1)
    # v1.7.0：默认写到报告所在目录下，绝不写进技能安装目录
    out_dir = args.out_dir or os.path.join(src_dir, DEFAULT_OUT_SUBDIR)
    out_dir = os.path.abspath(out_dir)

    os.makedirs(out_dir, exist_ok=True)
    html_files = sorted(f for f in os.listdir(src_dir) if f.endswith("_财报排雷报告.html"))
    if not html_files:
        print(f"在 {src_dir} 未找到排雷报告，请先运行 generate_report.py")
        sys.exit(1)

    items = []
    for f in html_files:
        html_path = os.path.join(src_dir, f)
        json_path = os.path.join(src_dir, f.replace("_财报排雷报告.html", "_排雷指标.json"))
        print(f"· {f}")
        items.append(extract_meta(html_path, json_path))

    # 复制报告到输出目录（英文文件名，部署/URL 兼容）
    copied = 0
    for it in items:
        src = os.path.join(src_dir, it["html_name"])
        dst = os.path.join(out_dir, it["report_file"])
        if not os.path.exists(dst) or os.path.getmtime(src) > os.path.getmtime(dst):
            shutil.copy2(src, dst)
            copied += 1

    # 生成门户
    index_path = os.path.join(out_dir, "index.html")
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(build_portal(items))

    print(f"\n[完成] 门户已生成: {index_path}（{len(items)} 份报告，复制 {copied} 份）")
    print(f"  报告目录: {out_dir}")
    print("  部署该目录后，门户 URL 即在线入口，每份报告为 <门户URL>/<报告文件名>")


if __name__ == "__main__":
    main()
