# -*- coding: utf-8 -*-
"""
术语与符号风格校验（v1.9.0）

背景
----
v1.9.0 做了一轮术语清洗：把「骤降 / 激增 / 嫌疑 / 造假 / 虚增 / 操纵 / 极差 / 恶化」
这类情绪化、主观定性的措辞，以及全部表情符号，从代码与报告中移除，改为客观量化的
表述（如「显著下降」「收入与现金流不匹配」「应收周转率显著下降」）。

单次清洗不构成长期约束——后续任何一次改动都可能把旧词写回来。本脚本把该约定固化
为可执行检查，纳入交付前流程。

用法
----
    python scripts/lint_terms.py                  # 检查整个技能目录（源码 + 文档）
    python scripts/lint_terms.py a.md b.html      # 只检查指定产物文件
    python scripts/lint_terms.py -v               # 显示每处命中的上下文

退出码：0 = 通过；1 = 存在违规。
"""

import io
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

import _glossary as G  # noqa: E402

# 豁免文件：术语表本身必须保留旧词作为对照；冒烟测试断言里也可能引用旧值
SKIP_FILES = {"_glossary.py", "lint_terms.py"}

# 判定值锚点：三态判定的展示值必须用〔〕包裹，HTML 色标依赖该锚点
ANCHOR_VALUES = ("〔正常〕", "〔通过〕", "〔连续异常〕", "〔单期异常〕", "〔异常〕", "〔待核查〕")

# 裸判定值：出现即说明漏加锚点（在字符串字面量里）
BARE_VERDICTS = ('"待核查"', '"连续异常"', '"单期异常"', "'待核查'", "'正常'")

SCAN_EXT = (".py", ".md")

# 显式豁免段标记：更新日志等需要「引用旧词作对照说明」的段落，用这两个标记包起来。
# 设计意图：豁免必须写在文件里、必须可审计，不允许通过改 lint 代码悄悄放行。
# 按关键字匹配（非全串相等），允许在标记后追加说明文字。
EXEMPT_OFF_KEY = "lint-terms: off"
EXEMPT_ON_KEY = "lint-terms: on"


def strip_exempt_segments(text):
    """把显式标记包住的段落替换为空行，保持行号不变"""
    lines = text.split("\n")
    out, skipping = [], False
    for line in lines:
        if EXEMPT_OFF_KEY in line:
            skipping = True
            out.append("")
            continue
        if EXEMPT_ON_KEY in line:
            skipping = False
            out.append("")
            continue
        out.append("" if skipping else line)
    return "\n".join(out)


def iter_files(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "__pycache__", ".workbuddy")]
        for fn in sorted(filenames):
            if fn.endswith(SCAN_EXT):
                yield os.path.join(dirpath, fn)


def check_file(path, verbose):
    """返回违规列表 [(类别, 行号, 内容)]"""
    problems = []
    raw_text = io.open(path, encoding="utf-8", errors="replace").read()
    text = strip_exempt_segments(raw_text)
    lines = text.split("\n")

    # 1) 表情符号
    for i, line in enumerate(lines, 1):
        em = G.find_emoji(line)
        if em:
            problems.append(("表情符号", i, "%s  %s" % ("".join(em), line.strip()[:100])))

    # 2) 禁用词（豁免短语自动遮蔽）
    for word, ctx in G.find_banned(text):
        # 定位行号
        ln = 0
        for i, line in enumerate(lines, 1):
            if word in line:
                ln = i
                break
        problems.append(("禁用词「%s」" % word, ln, ctx.strip()[:110]))

    # 3) 裸判定值（仅源码，且跳过 docstring 内的历史说明）
    if path.endswith(".py"):
        in_doc = False
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            # 三引号块状态切换（单行 """xxx""" 不改变状态）
            q = stripped.count('"""') + stripped.count("'''")
            if q % 2 == 1:
                in_doc = not in_doc
                continue
            if in_doc or stripped.startswith("#"):
                continue
            for bare in ('"待核查"', "'待核查'"):
                if bare in line and "in item" not in line and "in str" not in line:
                    # 映射表键 / 包含判断属正常用法，其余视为漏加锚点
                    if "warn-cell" in line or "good-cell" in line:
                        continue
                    problems.append(("裸判定值", i, line.strip()[:110]))
                    break

    # 4) 色标串联 replace：连续多条 str.replace 处理判定值会产生嵌套 span
    if path.endswith(".py"):
        run = 0
        for i, line in enumerate(lines, 1):
            if re.search(r"\.replace\(\s*['\"]〔", line):
                run += 1
                if run >= 3:
                    problems.append(
                        ("色标串联替换", i,
                         "连续 %d 条 .replace 处理〔〕锚点，易产生嵌套 span；请改用单次正则" % run))
                    break
            else:
                run = 0

    return problems


def main():
    verbose = "-v" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("-")]

    if args:
        files = args
        label = "指定文件（%d 个）" % len(files)
    else:
        root = os.path.dirname(_HERE)
        files = [p for p in iter_files(root) if os.path.basename(p) not in SKIP_FILES]
        label = "技能目录（%d 个文件）" % len(files)

    print("术语与符号风格校验 | %s\n" % label)

    total = 0
    for p in files:
        if not os.path.isfile(p):
            print("  [跳过] %s（文件不存在）" % p)
            continue
        probs = check_file(p, verbose)
        rel = os.path.relpath(p, os.path.dirname(_HERE)) if not args else p
        if probs:
            total += len(probs)
            print("  [违规] %s —— %d 处" % (rel, len(probs)))
            for kind, ln, ctx in probs:
                print("        L%-5s %-14s %s" % (ln, kind, ctx))
        elif verbose:
            print("  [通过] %s" % rel)

    print()
    if total:
        print("结果：发现 %d 处违规。\n" % total)
        print("处理方式：运行 python -c \"import sys;sys.path.insert(0,'scripts');"
              "import _glossary as G,io;"
              "p='目标文件';s=io.open(p,encoding='utf-8').read();"
              "io.open(p,'w',encoding='utf-8',newline='').write(G.clean_terms(s))\"")
        print("注意：异常名同时是 ANOMALY_FAMILY 归族键，改名后须复跑 smoke_test.py 确认等级不变。")
        return 1

    print("结果：通过，无违规。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
