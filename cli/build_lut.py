# -*- coding: utf-8 -*-
"""从你自己的 ICC 构建柱坐标 LUT —— 转发到 scripts/build_lut.py（同一份实现）。

注意（v1.3）：**只有 ICC 与 TAC/K 上限会改变 LUT 内容**（`--tac/--kmax`，默认按 ICC 推荐）。
GUI/CLI 里的其它构建期参数（木色保护、平滑、ΔE 容差等 12 项）当前未接线，改它们不会改变 LUT。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

from build_lut import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
