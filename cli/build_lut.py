# -*- coding: utf-8 -*-
"""从你自己的 ICC 构建柱坐标 LUT —— 转发到 scripts/build_lut.py（同一份实现）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

from build_lut import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
