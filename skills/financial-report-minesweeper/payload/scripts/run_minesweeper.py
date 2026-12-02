#!/usr/bin/env python3
"""
财报排雷 — 一键执行入口（版本号见 scripts/_version.py）
串联 WeStock Data → compute → generate 三步流程

用法：
    python run_minesweeper.py sh601006                 # 默认最近4期财报
    python run_minesweeper.py sz000858 --num 4         # 指定期数
"""

import subprocess
import sys
import os
import platform

# ============================================================
# VENV 自举：自动定位并使用持久化 minesweeper venv
# ============================================================
_VENV_NAME = "minesweeper"
_HOME = os.path.expanduser("~")
if platform.system() == "Windows":
    _VENV_PYTHON = os.path.join(_HOME, ".workbuddy", "binaries", "python", "envs", _VENV_NAME, "Scripts", "python.exe")
else:
    _VENV_PYTHON = os.path.join(_HOME, ".workbuddy", "binaries", "python", "envs", _VENV_NAME, "bin", "python")

if os.path.exists(_VENV_PYTHON) and not sys.executable.lower().startswith(_VENV_PYTHON.lower()):
    # 当前不在 minesweeper venv 中，自动 rerun
    os.execv(_VENV_PYTHON, [_VENV_PYTHON] + sys.argv)
elif not os.path.exists(_VENV_PYTHON):
    print("警告：未找到 minesweeper 虚拟环境，将使用当前 Python 运行。")
    print("   如需完整依赖（akshare/pandas），请先执行：")
    print(f"   python -m venv {os.path.dirname(_VENV_PYTHON)}  # 注意使用完整路径")
    print(f"   {os.path.join(os.path.dirname(_VENV_PYTHON), 'Scripts', 'pip') if platform.system() == 'Windows' else os.path.join(os.path.dirname(_VENV_PYTHON), 'bin', 'pip')} install -r requirements.txt")
    print("   或使用受管 Python 创建：python -m venv ~/.workbuddy/binaries/python/envs/minesweeper", flush=True)

# 强制UTF-8输出（Windows GBK兼容）
if sys.stdout.encoding != 'utf-8':
    sys.stdout.reconfigure(encoding='utf-8')

SKILL_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = SKILL_DIR


def run_step(name, cmd):
    """运行一个步骤"""
    print(f"\n{'='*60}", flush=True)
    print(f"  {name}", flush=True)
    print(f"{'='*60}", flush=True)
    result = subprocess.run(cmd, shell=False, cwd=os.getcwd())
    if result.returncode != 0:
        print(f"\n[错误] 步骤失败: {name}")
        sys.exit(1)


def main():
    if len(sys.argv) < 2:
        print("用法: python run_minesweeper.py <股票代码> [--start-year YYYY] [--end-year YYYY]")
        print("示例: python run_minesweeper.py sh601006                 # 默认最近4年年报")
        print("      python run_minesweeper.py sz000100 --start-year 2022 --end-year 2025")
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

    python = sys.executable
    dl_script = os.path.join(SCRIPTS_DIR, "westock_fetch.py")
    patch_ii_script = os.path.join(SCRIPTS_DIR, "patch_interest_income.py")
    cp_script = os.path.join(SCRIPTS_DIR, "compute_indicators.py")
    gen_script = os.path.join(SCRIPTS_DIR, "generate_report.py")

    # 先通过 WeStock Data 获取公司名称和合并财报数据
    dl_cmd = [python, dl_script, stock_code, "--num", str(num_periods)]
    if start_year is not None:
        dl_cmd += ["--start-year", str(start_year)]
    if end_year is not None:
        dl_cmd += ["--end-year", str(end_year)]
    run_step("第一步：通过 WeStock Data 下载合并财报数据", dl_cmd)

    # 补丁：通过 akshare 补入「其中：利息收入」（唯一豁免数据源，仅补此字段）
    # 容错：补丁失败只警告、不中断主流程（利息收入缺失时相关指标自动标【无公开数据】）
    json_path = f"{stock_code}_合并财报数据.json"
    if os.path.exists(json_path):
        patch_cmd = [python, patch_ii_script, json_path]
        patch_result = subprocess.run(patch_cmd, shell=False, cwd=os.getcwd())
        if patch_result.returncode != 0:
            print("  利息收入补丁失败（不影响主流程）：相关指标将标注【无公开数据】", flush=True)

    # 双源合并：若存在 <code>_wind补丁.json（由 Agent 按 SKILL.md「wind 查询模板」从 wind-mcp 获取），
    # 则执行 merge_sources.py 完成 wind 补缺 + 交叉验证（wind-mcp 第二来源）
    wind_patch = f"{stock_code}_wind补丁.json"
    if os.path.exists(wind_patch):
        run_step("第一步-双源合并：wind-mcp 补缺与交叉验证",
                 [python, os.path.join(SCRIPTS_DIR, "merge_sources.py"), json_path, wind_patch])

    # 从下载的JSON中读取公司名称
    import json
    json_file = f"{stock_code}_合并财报数据.json"
    company_name = stock_code
    try:
        with open(json_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            company_name = data.get("company_name", stock_code)
    except (json.JSONDecodeError, FileNotFoundError, KeyError) as e:
        print(f"  读取公司名称失败({e.__class__.__name__})，使用代码 {stock_code}", flush=True)
        company_name = stock_code

    # 使用带公司名的文件名（清理旧文件避免rename失败）
    file_prefix = f"{stock_code}_{company_name}" if company_name != stock_code else stock_code
    json_file_renamed = f"{file_prefix}_合并财报数据.json"
    if json_file != json_file_renamed:
        try:
            os.replace(json_file, json_file_renamed)
            json_file = json_file_renamed
        except (OSError, PermissionError) as e:
            print(f"  文件重命名失败({e.__class__.__name__})，使用原名 {json_file}", flush=True)
    indicator_file = f"{file_prefix}_排雷指标.json"
    md_report = f"{file_prefix}_财报排雷报告.md"
    html_report = f"{file_prefix}_财报排雷报告.html"

    # Step 2: 计算 — compute从输入文件名推导输出文件名
    run_step("第二步：计算排雷指标",
             [python, cp_script, json_file])

    # Step 3: 生成报告 — 推导文件名
    cp_output = json_file.replace("_合并财报数据.json", "_排雷指标.json")
    if cp_output != indicator_file:
        try:
            os.rename(cp_output, indicator_file)
        except (OSError, PermissionError) as e:
            indicator_file = cp_output
            print(f"  指标文件重命名失败({e.__class__.__name__})，使用原名", flush=True)
    run_step("第三步：生成排雷报告(MD+HTML)",
             [python, gen_script, indicator_file])

    # 最终摘要
    print(f"\n{'='*60}")
    print(f"  排雷分析完成！")
    print(f"{'='*60}")
    print(f"  数据文件: {json_file}")
    print(f"  指标文件: {indicator_file}")
    print(f"  MD 报告:  {md_report}")
    print(f"  HTML报告: {html_report}")
    print()

    # 使用提示
    print(f"{'='*60}")
    print(f"  排雷效果提示")
    print(f"{'='*60}")
    print(f"  默认使用连续4年年报数据进行排雷分析。")
    print(f"    指定区间：--start-year 2022 --end-year 2025")
    print(f"    双源架构：westock(第一) + wind-mcp(第二来源补缺/交叉验证)")
    print(f"    若需要 wind 补缺，请先生成 {stock_code}_wind补丁.json（见 SKILL.md「wind 查询模板」）")
    print(f"    npm registry 不可用时：export NPM_REGISTRY=https://registry.npmmirror.com 重试，或走 MCP 取数路径")
    print()


if __name__ == "__main__":
    main()
