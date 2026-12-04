# -*- coding: utf-8 -*-
"""k-boost-cmyk 参数配置层（S1，含 GUI 滑块元数据）

设计要点：
1. 参数集中在 PARAM_META：中英文名 / 物理意义 / 范围 / 滑块步长
2. 超出推荐范围**只警告不阻止**（策略 C）；违反硬约束（如 hi_r_hi<=hi_r_lo、枚举非法）才报错
3. `reset_to_default()` 供「恢复默认值」按钮调用
4. `lut_hash()` 只哈希影响 LUT 内容的参数，改运行时开关不触发重建
5. **诚实标注（v1.3 修复2）**：PARAM_META 里 22 个可见参数并非全部生效——
   运行期只有 8 个被 `core.py` 读取；另 2 个构建期参数（k_max/tac_max）只在
   GUI「构建 LUT」对话框的 TAC/K 输入框里生效；其余 12 个构建期参数当前
   **未接线**（GUI 标 ⚠，CLI --help 有说明，docs/switches.* 有状态列）。
   状态由下面 `_mark_param_status()` 写入 meta 的 status/status_zh/status_en。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Optional


# ============================================================================
# 参数元数据
#   group : main / advanced / hidden
#   gui   : widget = check | slider | combo ; step = 滑块步长
#   range : [min, max]（仅 slider）；超出只警告，不阻止
# ============================================================================
PARAM_META: dict[str, dict[str, Any]] = {

    # ==================== 主要设置 ====================
    "rgb_lighten": {
        "group": "main", "type": "bool", "default": True,
        "gui": {"widget": "check"},
        "zh": "RGB 暗部提亮", "en": "RGB Shadow Lift",
        "physics_zh": (
            "在 RGB 三通道加**同一个**平滑鼓包（低亮度最大、L*≥40 归零），"
            "模拟暗部反射率提升。三通道同加可保持色相不变；比只改 L* 的 Lab 曲线"
            "保饱和度好约 10 个百分点。仅对 RGB 源生效（CMYK 源暗部本来就在印刷色域内）。"
        ),
        "physics_en": (
            "Adds an IDENTICAL smooth bump to R/G/B (max at black, zero above L*=40), "
            "simulating increased reflectance in shadows. The same value on all three "
            "channels preserves hue; it retains ~10pp more saturation than an L*-only "
            "curve. RGB sources only (CMYK sources already sit inside the print gamut)."
        ),
    },
    "noise_level": {
        "group": "main", "type": "float", "default": 0.003,
        "range": [0.0, 0.01],
        "gui": {"widget": "slider", "step": 0.0005, "fmt": "{:.2%}"},
        "zh": "前噪点", "en": "Pre-pass Noise",
        "physics_zh": (
            "在**16bit 域**加随机噪声，打散 8bit 量化色带。必须加在 16bit（或 Lab）域——"
            "加在 8bit 域后又被 round 回 8bit 的话噪声大部分被吃掉。"
            "同族 CMYK 源（E 方案）不加，以免破坏原分色精度。\n"
            "建议 0.2~0.5%；超过 0.5% 浅色区会出现可见颗粒。"
        ),
        "physics_en": (
            "Random noise in the **16-bit** domain breaks 8-bit banding. It must be "
            "applied in 16-bit (or Lab) space; adding it in 8-bit and rounding back "
            "destroys most of it. Skipped for same-family CMYK sources (E-mode).\n"
            "Suggested 0.2–0.5%; above 0.5% visible grain appears in light areas."
        ),
    },
    "bayer_dither": {
        "group": "main", "type": "bool", "default": True,
        "gui": {"widget": "check"},
        "zh": "输出抖动", "en": "Output Dither (Bayer 8×8)",
        "physics_zh": (
            "8bit 化时按 8×8 Bayer 矩阵加 ±0.5 码值抖动，把量化台阶摊到空间上，"
            "换取更平滑的渐变。只影响输出码值，不改变分色精度。"
            "当前实现对**所有像素**（含纯 K）都施加抖动，幅度 ±0.5 码值、视觉不可见。"
        ),
        "physics_en": (
            "At final 8-bit quantization, ±0.5 code-value dither via an 8×8 Bayer "
            "matrix spreads quantization steps spatially for smoother gradients. "
            "Affects output code values only, not separation accuracy. The current "
            "implementation dithers **all** pixels (including pure-K) by ±0.5 code "
            "values, which is visually invisible."
        ),
    },
    "step_soften_enable": {
        "group": "main", "type": "bool", "default": True,
        "gui": {"widget": "check"},
        "zh": "台阶软化", "en": "Step Softening",
        "physics_zh": (
            "8bit 源图的高低频分频软阈值：8bit→16bit 后把低频（半径=长边/200+10）剥出来，"
            "高频只保留超过 ±0.75 个 8bit 级的部分，再重建。把 1 级灰度台阶摊成斜坡。\n"
            "**只对 RGB 源生效**（两条路径都做）；CMYK 源用源 ICC 的 A2B Lab，本来就没有 8bit 台阶。\n"
            "关掉它会看到 K 板台阶（特别是 LA 渐变的背景板）。"
        ),
        "physics_en": (
            "Band-split soft threshold for 8-bit sources: lift to 16-bit, extract the "
            "low band (radius = long edge/200+10), keep only the high-frequency part "
            "exceeding ±0.75 of an 8-bit level, then rebuild. Turns 1-level steps into ramps.\n"
            "**RGB sources only** (both lo and hi paths); CMYK sources use the source ICC's "
            "A2B Lab and have no 8-bit steps to begin with.\n"
            "Turning it off re-exposes K-plate steps, especially on LA gradient panels."
        ),
    },
    "v_protect_threshold": {
        "group": "main", "type": "float", "default": 0.010,
        "range": [0.0, 0.03],
        "gui": {"widget": "slider", "step": 0.001, "fmt": "{:.3f}"},
        "zh": "V 判据阈值", "en": "V-Criterion Threshold",
        "physics_zh": (
            "v = max(0.93−K, 0)·√[(C−0.06)(M−0.06)(Y−0.06)]。\n"
            "**v 小 = 该像素没法再增黑了**：三项中任一接近零，它已是纯 K / 单色 / "
            "没有 CMY 可换，重分色只会引入误差。v < 阈值 → 原样保留原 CMYK。\n"
            "建议 0.008~0.015。超过 0.03 会保护过多像素，等于没增黑。"
        ),
        "physics_en": (
            "v = max(0.93−K, 0)·√[(C−0.06)(M−0.06)(Y−0.06)].\n"
            "**Small v = the pixel cannot be darkened further**: if any factor nears "
            "zero it is already pure-K / uni-color / has no CMY left. v < threshold "
            "keeps the original CMYK.\n"
            "Suggested 0.008–0.015. Above 0.03 too many pixels are protected."
        ),
    },
    "v_transition_band": {
        "group": "main", "type": "float", "default": 0.004,
        "range": [0.0, 0.02],
        "gui": {"widget": "slider", "step": 0.001, "fmt": "{:.3f}"},
        "zh": "V 判据过渡带", "en": "V-Criterion Transition Band",
        "physics_zh": (
            "阈值到「阈值+过渡带」之间用 smoothstep 混合，避免保护区与非保护区出现硬边。\n"
            "建议 0.003~0.006；0 = 硬切换（可能出现边界线）。"
        ),
        "physics_en": (
            "Between threshold and threshold+band, smoothstep blending avoids a hard "
            "edge between protected and unprotected regions.\n"
            "Suggested 0.003–0.006; 0 gives a hard switch (visible boundary lines)."
        ),
    },
    "wood_guard": {
        "group": "main", "type": "bool", "default": True,
        "gui": {"widget": "check"},
        "zh": "木色保护鼓包", "en": "Wood-Tone Guard",
        "physics_zh": (
            "以「浅木 / 秘鲁」两个 Lab 中心做高斯鼓包，局部压低 K 上限，迫使青版回到分色。\n"
            "**为什么**：高 GCR 会把木色青版清零（实测浅木 C 从 21% 降到 0），而木色不发脏"
            "恰恰依赖那部分青；海德堡 Prinect 也指出木色/肤色区应减少 K+GCR。\n"
            "代价：TAC 上升（橡木 +61、胡桃 +116）。"
        ),
        "physics_en": (
            "Gaussian bumps at two Lab centres (light wood / Peru) lower the local K "
            "ceiling, forcing cyan back.\n"
            "**Why**: high GCR zeroes cyan in wood tones (measured: light wood C 21%→0), "
            "yet their non-muddy look depends on it; Heidelberg Prinect also reduces "
            "K+GCR in wood/skin hue sectors.\n"
            "Cost: TAC rises (oak +61, walnut +116)."
        ),
    },
    "wood_guard_strength": {
        "group": "main", "type": "float", "default": 0.60,
        "range": [0.0, 0.80],
        "gui": {"widget": "slider", "step": 0.05, "fmt": "{:.0%}"},
        "zh": "木色保护强度", "en": "Wood Guard Strength",
        "physics_zh": (
            "K 乘数 = 1 − 强度 × 鼓包值。0 = 不保护；0.60 = 木色区最多降 K 60%（v5.13ab 出厂值）。\n"
            "逐点还有 ΔE≤1.0 兜底：降 K 后回读超标就把强度折半（最多 4 次），所以调高不会失控。\n"
            "建议 0.4~0.7；超过 0.8 木色 TAC 会明显上涨。"
        ),
        "physics_en": (
            "K multiplier = 1 − strength × bump. 0 disables; 0.60 lowers K by up to 60% in "
            "wood tones (v5.13ab factory value).\n"
            "A per-point ΔE≤1.0 guard halves the strength (up to 4 rounds) whenever the "
            "round-trip error exceeds it, so raising this is safe.\n"
            "Suggested 0.4–0.7; above 0.8 wood TAC rises noticeably."
        ),
    },
    "light_gray_guard": {
        "group": "main", "type": "bool", "default": True,
        "gui": {"widget": "check"},
        "zh": "极浅灰鼓包（掺 CMY）", "en": "Light-Gray CMY Blend",
        "physics_zh": (
            "L*≥73 起平滑压低 K 上限，峰值在 L*=85（K 压到 k_pure×0.70），"
            "让极浅灰掺入 6~8% CMY。\n"
            "**为什么**：浅色区纯 K 网点太细、与纸白对比度太高，容易跳阶、显颗粒；"
            "掺一点 CMY 能把网点垫厚、过渡更平滑。\n"
            "代价：TAC 上升约 10~19pp。"
        ),
        "physics_en": (
            "From L*≥73 caps K smoothly (peak at L*=85, K ≤ 0.70×k_pure), blending "
            "6–8% CMY into very light grays.\n"
            "**Why**: pure-K halftones in highlights have tiny dots and high contrast "
            "against paper white — they band and look grainy. A little CMY thickens the "
            "screen.\n"
            "Cost: TAC rises 10–19pp."
        ),
    },
    "light_gray_strength": {
        "group": "main", "type": "float", "default": 0.30,
        "range": [0.0, 0.40],
        "gui": {"widget": "slider", "step": 0.05, "fmt": "{:.0%}"},
        "zh": "极浅灰掺入强度", "en": "Light-Gray Blend Strength",
        "physics_zh": (
            "鼓包深度 A。0 = 保持纯 K；0.30 = L*=85 处 K 最多降 30%。\n"
            "建议 0.2~0.35；超过 0.4 浅灰 TAC 涨超 20pp、K 压太低会显灰。"
        ),
        "physics_en": (
            "Bump depth A. 0 = pure K kept; 0.30 = K lowered up to 30% at L*=85.\n"
            "Suggested 0.2–0.35; above 0.4 light-gray TAC rises >20pp and the gray looks flat."
        ),
    },
    "lut_smooth": {
        "group": "main", "type": "bool", "default": True,
        "gui": {"widget": "check"},
        "zh": "LUT 平滑（防跳变）", "en": "LUT Lattice Smoothing",
        "physics_zh": (
            "在 **LUT 格点**上做高斯平滑（v5.13 出厂 LUT 是柱坐标 (L, C_rel, h) 格点，"
            "不是旧均匀网格的 (L,a,b)）：\n"
            "① 平滑 K 场 → ② 用平滑 K **重解 CMY** → ③ 再轻平滑 CMY。\n"
            "**为什么分两步**：相邻格点若分成差异大的组合，插值后在图上显出 K 阶梯；"
            "先让 K 连续再重解 CMY，既不丢精度又消除阶梯（一起平滑会让 ΔE 涨 70%）。\n"
            "**注意**：平滑对象是 LUT 格点，不是图像像素——后者会把图糊掉。\n"
            "v1.3.2 起已接线：GUI 点「构建 LUT」时按面板当前值传给构建器（命令行用 build_lut.py --config）。"
        ),
        "physics_en": (
            "Gaussian smoothing on the **LUT lattice** (the v5.13 shipped LUT is a cylindrical "
            "(L, C_rel, h) lattice, not the old uniform (L,a,b) cube):\n"
            "① smooth K → ② re-solve CMY with smoothed K → ③ lightly smooth CMY.\n"
            "**Why two stages**: divergent neighbours cause K stair-steps after "
            "interpolation; making K continuous then re-solving removes them without "
            "losing accuracy (smoothing both together raises ΔE by 70%).\n"
            "**Note**: the target is the LUT lattice, NOT image pixels (that blurs the image).\n"
            "Not wired in this version (the builder always smooths; see Status column)."
        ),
    },
    "lut_grid": {
        "group": "hidden", "type": "int", "default": 128,
        "enum": [33, 65, 128, 129, 193],
        "gui": {"widget": "combo", "labels": {
            33: "33³（10 秒，预览）", 65: "65³（1 分钟，日常）",
            128: "128³（18 分钟，出厂用）", 129: "129³（约 8 分钟）",
            193: "193³（25~70 分钟，出版级）"}},
        "zh": "LUT 网格精度", "en": "LUT Grid Size",
        "physics_zh": (
            "**v5.13 出厂改用柱坐标 LUT**（L 120 × C_rel 65 × h 120，94.5% 格点在色域内），"
            "构建 lo 184 秒 / hi 479 秒，本参数只影响**回退的均匀网格路径**（KBOOST_LUT_UNIFORM=1）。\n"
            "均匀网格：33³ ≈ 10 秒 / 65³ ≈ 1 分钟 / 128³ ≈ 18 分钟 / 129³ ≈ 8 分钟 / 193³ ≈ 25~70 分钟。\n"
            "**出厂 LUT 用 128³**：体积 8.7 MB（193³ 是 29.8 MB），灰轴 ΔE 略差（0.9 vs 0.16）"
            "但在 1.5 容差内，构建时间只有 193³ 的 1/3~1/4。"
        ),
        "physics_en": (
            "Denser lattices reduce interpolation error but build slower and grow larger; "
            "error scales with step².\n"
            "33³ ≈10s / 65³ ≈1min / 128³ ≈18min (1068 s measured) / 129³ ≈8min / "
            "193³ ≈25–70min.\n"
            "**Shipped LUTs use 128³**: 8.7 MB (vs 29.8 MB at 193³); grey-axis ΔE is slightly "
            "worse (0.9 vs 0.16) but stays inside the 1.5 tolerance, for 1/3–1/4 the build time."
        ),
    },

    # ==================== 高级设置 ====================
    "color_c_thr": {
        "group": "advanced", "type": "float", "default": 5.0,
        "range": [1.0, 15.0],
        "gui": {"widget": "slider", "step": 0.5, "fmt": "{:.1f}"},
        "zh": "彩色判据的 C* 门槛", "en": "Colour C* Threshold",
        "physics_zh": (
            "分流判据 colored = mean(C* > 本值)。C*≈5 是「肉眼勉强能辨出颜色」的门槛，"
            "低于它就当灰/白算。\n"
            "调高 → colored 变小 → 更多图被判低饱和走 lo（更省墨）；调低反之。\n"
            "一般不用动；改它等于改分流的统计口径。"
        ),
        "physics_en": (
            "Routing criterion is colored = mean(C* > this). C*≈5 is where colour becomes "
            "just perceptible; below it the pixel counts as grey/white.\n"
            "Higher → smaller colored → more images routed to lo (more ink saving); lower → the opposite.\n"
            "Rarely needs changing; it shifts the routing statistics, not the separation itself."
        ),
    },
    "split_threshold": {
        "group": "advanced", "type": "float", "default": 0.475,
        "range": [0.20, 0.70],
        "gui": {"widget": "slider", "step": 0.005, "fmt": "{:.1%}"},
        "zh": "彩色面积占比阈值", "en": "Colored-Area Threshold",
        "physics_zh": (
            "colored = mean(C* > 5)，即「图上有颜色的面积占比」。C*≈5 是肉眼勉强能辨出颜色的门槛。\n"
            "colored > 阈值 → **彩度优先 hi LUT**；否则 **强增黑 lo LUT**。\n"
            "为什么不用旧的 v 判据：v 要求四色同时高且 K 不足，对暗调彩图（K 已高）和单通道饱和"
            "会系统性判成低饱和——22 张有标签样本旧判据错 10 张、新判据 22/22 全对。\n"
            "零错区间实测 0.272~0.677，取 0.475 居中；调低更容易走 hi（更保彩度），调高更容易走 lo（更省墨）。"
        ),
        "physics_en": (
            "colored = mean(C* > 5) — the fraction of the image area that has visible colour. "
            "C*≈5 is the threshold where colour becomes just perceptible.\n"
            "colored > threshold → **chroma-first hi LUT**; otherwise **aggressive-K lo LUT**.\n"
            "Why not the old v-criterion: v requires all four inks high and K insufficient, so it "
            "systematically misroutes dark chroma-rich images (K already high) and single-channel "
            "saturated images — 10 of 22 labelled samples were wrong; the C* criterion gets 22/22.\n"
            "Measured zero-error band 0.272–0.677, default 0.475 sits in the middle; lower → more hi, "
            "higher → more lo."
        ),
    },
    "k_max": {
        "group": "advanced", "type": "float", "default": 0.93,
        "range": [0.80, 0.96],
        "gui": {"widget": "slider", "step": 0.01, "fmt": "{:.0%}"},
        "zh": "K 硬上限", "en": "Hard K Ceiling",
        "physics_zh": (
            "**构建期参数**：真正构建 LUT 时，以「构建 LUT」对话框里填的 TAC/K 为准"
            "（默认按目标 ICC 推荐，见 docs/icc-workflow.md）。本参数的数值**不会**传给"
            "构建器——当前版本它只是记录值，改它不会改变已建或新建的 LUT。\n"
            "93% 以上网点接近实地，印刷易糊版。**推荐值按目标 ICC 推荐**："
            "Japan/FOGRA 涂布纸 93%、SWOP/GRACoL 90%、非涂布纸 88%。\n"
            "低于 0.80 暗部印不够深，高于 0.96 网点并连。"
        ),
        "physics_en": (
            "**Build-time parameter**: the actual build uses the TAC/K values typed in the "
            "Build-LUT dialog (defaults recommended from the target ICC, see docs/icc-workflow.md). "
            "This field's value is **not** passed to the builder — in this version it is a "
            "record-only value and changing it does not affect any LUT.\n"
            "Above 93% the screen is nearly solid and plugs. **Recommended values come from the "
            "target ICC**: Japan/FOGRA coated 93%, SWOP/GRACoL 90%, uncoated 88%.\n"
            "Below 0.80 shadows print too light, above 0.96 dots merge."
        ),
    },
    "tac_max": {
        "group": "advanced", "type": "float", "default": 3.30,
        "range": [2.80, 3.50],
        "gui": {"widget": "slider", "step": 0.05, "fmt": "{:.0%}"},
        "zh": "总墨量上限", "en": "Total Ink Limit (TAC)",
        "physics_zh": (
            "**构建期参数**：真正构建 LUT 时，以「构建 LUT」对话框里填的 TAC/K 为准"
            "（默认按目标 ICC 推荐）。本参数的数值**不会**传给构建器，改它不会改变任何 LUT。\n"
            "C+M+Y+K 上限；超限时只按比例压 CMY、K 不动。\n"
            "**推荐值按目标 ICC**：Japan 330%、FOGRA/ISO 涂布 330%、"
            "**美国 SWOP/GRACoL 300%**、非涂布/新闻纸 300%。\n"
            "低于 2.8 色域明显收缩，高于 3.5 多数印刷机印不干。"
        ),
        "physics_en": (
            "**Build-time parameter**: the actual build uses the TAC/K values typed in the "
            "Build-LUT dialog (defaults recommended from the target ICC). This field's value is "
            "**not** passed to the builder and changing it does not affect any LUT.\n"
            "Upper bound on C+M+Y+K; when exceeded only CMY is scaled down proportionally.\n"
            "**Recommended values come from the target ICC**: Japan 330%, FOGRA/ISO coated 330%, "
            "**US SWOP/GRACoL 300%**, uncoated/newsprint 300%.\n"
            "Below 2.8 the gamut shrinks noticeably; above 3.5 most presses cannot dry it."
        ),
    },
    "de_tol": {
        "group": "advanced", "type": "float", "default": 1.0,
        "range": [0.30, 2.00],
        "gui": {"widget": "slider", "step": 0.05, "fmt": "{:.2f}"},
        "zh": "ΔE 容差", "en": "ΔE Tolerance",
        "physics_zh": (
            "扫描 k_t 时判定「这个解够好了」的门槛，达标解再按目标函数排序。\n"
            "收得更紧（0.3）色相更准但更多点落入兜底；放到 2.0 以上会用明显偏色的解。\n"
            "建议 0.8~1.2。"
        ),
        "physics_en": (
            "Threshold for 'good enough' during the k_t sweep; passing solutions are "
            "then ranked by the objective.\n"
            "Tighter (0.3) improves hue but pushes more points into fallback; above 2.0 "
            "visibly off-color solutions are accepted.\n"
            "Suggested 0.8–1.2."
        ),
    },
    "hi_r_lo": {
        "group": "advanced", "type": "float", "default": 0.5,
        "range": [0.20, 0.80],
        "gui": {"widget": "slider", "step": 0.05, "fmt": "{:.2f}"},
        "zh": "hi 满额 K 提升的饱和度上界", "en": "hi: full-ΔK below this r",
        "physics_zh": (
            "r = C*/Cmax。r 低于此值时，高饱和路径允许满额 K 提升（10pp）。\n"
            "必须小于下面的 hi_r_hi。建议 0.4~0.6。"
        ),
        "physics_en": (
            "r = C*/Cmax. Below this r the hi path allows the full 10pp K lift.\n"
            "Must be smaller than hi_r_hi. Suggested 0.4–0.6."
        ),
    },
    "hi_r_hi": {
        "group": "advanced", "type": "float", "default": 0.9,
        "range": [0.60, 1.50],
        "gui": {"widget": "slider", "step": 0.05, "fmt": "{:.2f}"},
        "zh": "hi 禁止 K 提升的饱和度下界", "en": "hi: no ΔK above this r",
        "physics_zh": (
            "r 高于此值时完全不提 K（保持原分色）。中间区间 smoothstep 过渡。\n"
            "建议 0.8~1.0；高于 1.5 等于 hi 路径不增黑。"
        ),
        "physics_en": (
            "Above this r no K lift is applied (original separation kept); the range in "
            "between is a smoothstep ramp.\n"
            "Suggested 0.8–1.0; above 1.5 the hi path effectively stops darkening."
        ),
    },
    "smooth_lo_k": {
        "group": "advanced", "type": "list", "default": [2, 2.4],
        "range": [[1, 4], [0.8, 4.0]],
        "gui": {"widget": "slider2", "step": [1, 0.1], "fmt": ["r{:.0f}", "σ{:.1f}"]},
        "zh": "lo 的 K 平滑核", "en": "lo: K smoothing kernel",
        "physics_zh": (
            "[半径, σ]。半径 2 = 5³ 格，σ2.4（v5.13ab 从 σ1.2 加强）。\n"
            "lo 没有「解 K」这一步，K 板台阶全靠这里压：加强前 LUT float K 行间差 p99 16.9 / max 36.1，"
            "加强后 max 0.16（台阶消失）。\n"
            "半径 >4 会过度平滑、细节丢失；σ<0.8 等于没平滑。"
        ),
        "physics_en": (
            "[radius, σ]. radius 2 = 5³ lattice, σ2.4 (raised from σ1.2 in v5.13ab).\n"
            "lo has no 'solve-K' step, so this kernel is the only thing suppressing K "
            "stair-steps: before, the LUT's float-K row delta had p99 16.9 / max 36.1; "
            "after, max 0.16 (steps gone).\n"
            "radius >4 over-smooths; σ<0.8 has no effect."
        ),
    },
    "smooth_lo_cmy": {
        "group": "advanced", "type": "list", "default": [1, 1.0],
        "range": [[0, 3], [0.5, 3.0]],
        "gui": {"widget": "slider2", "step": [1, 0.1], "fmt": ["r{:.0f}", "σ{:.1f}"]},
        "zh": "lo 的 CMY 平滑核", "en": "lo: CMY smoothing kernel",
        "physics_zh": (
            "[半径, σ]。半径 1 = 3³ 格，σ1.0（v5.13ab 从 σ0.7 加强）。\n"
            "CMY 平滑直接伤精度，所以核比 K 小。半径 >3 ΔE 明显恶化。"
        ),
        "physics_en": (
            "[radius, σ]. radius 1 = 3³ lattice, σ1.0 (raised from σ0.7 in v5.13ab).\n"
            "CMY smoothing costs accuracy directly, so the kernel stays smaller than K. "
            "radius >3 degrades ΔE noticeably."
        ),
    },
    "smooth_hi_k": {
        "group": "advanced", "type": "list", "default": [6, 3.6],
        "range": [[4, 8], [1.0, 5.0]],
        "gui": {"widget": "slider2", "step": [1, 0.1], "fmt": ["r{:.0f}", "σ{:.1f}"]},
        "zh": "hi 的 K 平滑核", "en": "hi: K smoothing kernel",
        "physics_zh": (
            "[半径, σ]。半径 6 = 13³ 格，σ3.6（v5.13e 大幅加强；hi 是四步平滑的第①步）。\n"
            "高饱和路径用宽核，因为 K 平滑不伤精度；半径 >8 会抹掉色域边界。"
        ),
        "physics_en": (
            "[radius, σ]. radius 6 = 13³ lattice, σ3.6 (greatly widened in v5.13e; step ① of "
            "hi's four-step smoothing).\n"
            "The hi path can afford a wide kernel because K smoothing costs no accuracy; "
            "radius >8 erases gamut boundaries."
        ),
    },
    "smooth_hi_cmy": {
        "group": "advanced", "type": "list", "default": [3, 2.2],
        "range": [[2, 5], [0.7, 3.5]],
        "gui": {"widget": "slider2", "step": [1, 0.1], "fmt": ["r{:.0f}", "σ{:.1f}"]},
        "zh": "hi 的 CMY 平滑核", "en": "hi: CMY smoothing kernel",
        "physics_zh": "[半径, σ]。半径 3 = 7³ 格，σ2.2。半径 >5 ΔE 恶化。",
        "physics_en": "[radius, σ]. radius 3 = 7³ lattice, σ2.2. radius >5 degrades ΔE.",
    },

    # ---- v5.11 hi 中性灰补 K（只影响 hi LUT）----
    "neutral_k_mix": {
        "group": "hidden", "type": "float", "default": 0.80,
        "range": [0.0, 1.0],
        "gui": {"widget": "slider", "step": 0.01, "fmt": "{:.0%}"},
        "zh": "hi 中性灰掺入 lo 黑版的比例", "en": "hi: neutral grey K mix from lo",
        "physics_zh": (
            "hi 路径的目标是「de 达标 → 回读彩度最大」，这个目标对**中性色方向是错的**："
            "灰轴会被解成 K 只有 7~8% 的四色灰（L*50 = C61 M52 Y49 K8 / TAC 170%），"
            "套印稍微不准就出色偏。\n"
            "修法：在低饱和中等亮度区把 **lo LUT 的黑版** 按本比例掺进 hi（只增不减），"
            "剩下的黑量由 CMY 重解补上。用 lo 的 K 而不是自造曲线，是因为 lo 的 K 已经包含"
            "浅灰压 K、木色保护、TAC 最小化，天然一致。\n"
            "**实测（80%，本机 128³）**：L*50 = C37 M30 Y30 K48 / TAC 145%（灰轴 K 7→48%）；"
            "100% 等于完全走 lo（K67 / TAC 82%）。\n"
            "**注意掺入会被 K 格点平滑稀释**：80% 实际落实约 68%，这是有意的取舍"
            "（挪到平滑之后能拿回 80% 但中性→彩色过渡变陡、ΔE 升到 1.5~2.0）。"
        ),
        "physics_en": (
            "The hi path optimises 'ΔE met → largest back-solved C*', which is **wrong for "
            "neutrals**: the grey axis lands on a 4-colour grey with only 7–8% K "
            "(L*50 = C61 M52 Y49 K8 / TAC 170%), so any misregistration shifts the hue.\n"
            "Fix: in the low-saturation mid-lightness zone, mix the **lo LUT's black** into hi "
            "by this ratio (additive only); CMY is re-solved to make up the remaining darkness. "
            "Using lo's K avoids inventing a second curve: it already carries the light-grey K "
            "dip, wood protection and TAC minimisation.\n"
            "**Measured (80%, 128³)**: L*50 = C37 M30 Y30 K48 / TAC 145% (grey-axis K 7→48%); "
            "100% equals the lo path entirely (K67 / TAC 82%).\n"
            "**K lattice smoothing dilutes the mix**: 80% lands at ~68%; this is a deliberate "
            "trade (applying it after smoothing restores 80% but steepens the neutral→colour "
            "ramp and pushes ΔE to 1.5–2.0)."
        ),
    },
    "neutral_r_max": {
        "group": "hidden", "type": "float", "default": 0.22,
        "range": [0.10, 0.40],
        "gui": {"widget": "slider", "step": 0.01, "fmt": "{:.2f}"},
        "zh": "补 K 的饱和度窗上界 r", "en": "Neutral-K chroma window (max r)",
        "physics_zh": (
            "r = C*/Cmax（相对饱和度）。r < 0.08 满额掺入，0.08→0.22 平滑收尾，"
            "高于 0.22 完全不掺（木色 r≈0.32、秘鲁棕 r≈0.74 因此零影响）。\n"
            "调大会把补 K 扩散到更彩的颜色（更省墨但伤彩度），调小则只有近中性色受益。"
        ),
        "physics_en": (
            "r = C*/Cmax (relative saturation). Full mix below 0.08, smoothstep 0.08→0.22, "
            "none above 0.22 (wood r≈0.32 and Peru brown r≈0.74 are therefore untouched).\n"
            "Larger spreads the K into more saturated colours (ink saving, chroma cost); "
            "smaller limits it to near-neutrals."
        ),
    },
    "neutral_l_lo": {
        "group": "hidden", "type": "float", "default": 20.0,
        "range": [10.0, 45.0],
        "gui": {"widget": "slider", "step": 1, "fmt": "{:.0f}"},
        "zh": "补 K 亮度窗下界 L*", "en": "Neutral-K lightness window (low L*)",
        "physics_zh": (
            "低于此亮度不补（更暗不掺）。L*<20 处原分色本身就带 62~81% 的 K，"
            "再补只是把暗部压闷。\n"
            "往下调到 10~15 能让 L*20~30 的四色灰也降下来（L*25 的 TAC 268%→198%），"
            "但暗部层次会变闷。"
        ),
        "physics_en": (
            "No mix below this lightness. At L*<20 the original separation already carries "
            "62–81% K, so extra K only muddies the shadows.\n"
            "Lowering to 10–15 also fixes 4-colour greys at L*20–30 (L*25 TAC 268%→198%) "
            "at the cost of flatter shadow gradation."
        ),
    },
    "neutral_l_hi": {
        "group": "hidden", "type": "float", "default": 70.0,
        "range": [55.0, 90.0],
        "gui": {"widget": "slider", "step": 1, "fmt": "{:.0f}"},
        "zh": "补 K 亮度窗上界 L*", "en": "Neutral-K lightness window (high L*)",
        "physics_zh": (
            "高于此亮度不补。浅灰处 K 的网点颗粒最显眼，且 lo 的浅灰压 K 鼓包"
            "（L*73 起）本来就是让 CMY 补位；hi 在亮部保持原样更干净。\n"
            "实测 L*80/85/90 现状 TAC 只有 64/48/32%，四色灰问题本来就不重。"
        ),
        "physics_en": (
            "No mix above this lightness: K dots are most visible in light greys, and lo's "
            "light-grey K dip (from L*73) deliberately hands the job to CMY; hi stays cleaner.\n"
            "At L*80/85/90 the current TAC is only 64/48/32%, so the 4-colour grey problem is "
            "minor there anyway."
        ),
    },

    # ==================== 不暴露（内部固定） ====================
    "neutral_l_fade": {
        "group": "hidden", "type": "float", "default": 8.0,
        "range": [4.0, 15.0],
        "gui": {"widget": "none"},
        "zh": "补 K 亮度窗过渡宽度", "en": "Neutral-K lightness fade width",
        "physics_zh": (
            "上下界各用多宽的 smoothstep 收尾（L*）。太窄 → K 在 L 轴上出现台阶；"
            "太宽 → 补 K 效果被摊薄。8 是实测的平衡点。"
        ),
        "physics_en": (
            "smoothstep width at both lightness bounds (L*). Too narrow → a K step along L; "
            "too wide → the mix gets diluted. 8 is the measured balance."
        ),
    },
    "oog_fallback": {
        "group": "hidden", "type": "str", "default": "avg",
        "enum": ["de_min", "avg", "k_avg_resolve", "clip"],
        "gui": {"widget": "none"},
        "zh": "超色域兜底策略", "en": "Out-of-Gamut Fallback",
        "physics_zh": "内部固定 avg（de最小解与色相clip解各半）。不暴露给用户。",
        "physics_en": "Fixed to avg internally (halfway between de-min and hue-clip). Not exposed.",
    },
}


# ============================================================================
# 参数状态（v1.3.2：构建期参数接线）
#   runtime             → 运行期参数，转换时由 core.py 读取，立即生效
#   buildtime_dialog    → 构建期参数，只在 GUI「构建 LUT」对话框的 TAC/K 输入框生效
#   buildtime_connected → 构建期参数，**已接线**：点「构建 LUT」时按主面板当前值传入构建器
#   buildtime_unwired   → 旧 hi 算法参数，当前 hi 爬山算法不使用（保留字段兼容旧 run_config）
# ============================================================================
STATUS_RUNTIME = "runtime"
STATUS_BUILDTIME_DIALOG = "buildtime_dialog"
STATUS_BUILDTIME_CONNECTED = "buildtime_connected"
STATUS_BUILDTIME_UNWIRED = "buildtime_unwired"

# 10 个已接线的构建期参数：build_lut.build(cfg=...) → lut_cyl.build_cyl(cfg=...)
#   wood_guard*/light_gray_guard* → 局部保护开关与强度
#   de_tol                        → 求解容差
#   lut_smooth / smooth_lo_* / smooth_hi_* → 平滑开关与核
_BUILDTIME_CONNECTED_KEYS = (
    "wood_guard", "wood_guard_strength",
    "light_gray_guard", "light_gray_strength",
    "lut_smooth",
    "de_tol", "smooth_lo_k", "smooth_lo_cmy", "smooth_hi_k", "smooth_hi_cmy",
)
# 2 个旧 hi 算法参数：旧版用 r=C*/Cmax 自适应控制 K 提升量；现 hi 改用
# 「以 lo 的 K 为基准双向爬山 + 4 项加权评分」，不再有 r 门控 → 保留字段但无效果。
_BUILDTIME_UNWIRED_KEYS = ("hi_r_lo", "hi_r_hi")
# 2 个构建期参数：值只在构建对话框里生效（config 字段本身不传给构建器）
_BUILDTIME_DIALOG_KEYS = ("k_max", "tac_max")

_STATUS_TEXT = {
    STATUS_RUNTIME: ("运行期生效", "effective at run time"),
    STATUS_BUILDTIME_DIALOG: (
        "构建期参数 · 仅在构建 LUT 时生效（GUI「构建 LUT」对话框，或 build_lut.py --tac/--kmax）；"
        "本参数的值不传给构建器",
        "build-time only: applied when building the LUT (TAC/K fields in the Build-LUT dialog, "
        "or build_lut.py --tac/--kmax); this field's value is not passed to the builder",
    ),
    STATUS_BUILDTIME_CONNECTED: (
        "构建期参数 · 已接线：点「构建 LUT」时按主面板当前值传给构建器（改完需重建 LUT 才生效）",
        "build-time parameter · wired: passed to the builder when you click Build LUT "
        "(rebuild the LUT to apply)",
    ),
    STATUS_BUILDTIME_UNWIRED: (
        "旧 hi 算法参数 · 当前 hi 爬山算法不使用（保留字段以兼容旧 run_config，改它无效果）",
        "legacy hi-algorithm parameter · unused by the current hill-climb hi path "
        "(kept for old run_config compatibility; no effect)",
    ),
}


def _mark_param_status() -> None:
    """把状态写进 PARAM_META（不新增可见参数，只加标注字段）。"""
    for key in _BUILDTIME_CONNECTED_KEYS:
        if key in PARAM_META:
            PARAM_META[key].update({
                "status": STATUS_BUILDTIME_CONNECTED,
                "status_zh": _STATUS_TEXT[STATUS_BUILDTIME_CONNECTED][0],
                "status_en": _STATUS_TEXT[STATUS_BUILDTIME_CONNECTED][1],
            })
    for key in _BUILDTIME_UNWIRED_KEYS:
        if key in PARAM_META:
            PARAM_META[key].update({
                "status": STATUS_BUILDTIME_UNWIRED,
                "status_zh": _STATUS_TEXT[STATUS_BUILDTIME_UNWIRED][0],
                "status_en": _STATUS_TEXT[STATUS_BUILDTIME_UNWIRED][1],
            })
    for key in _BUILDTIME_DIALOG_KEYS:
        if key in PARAM_META:
            PARAM_META[key].update({
                "status": STATUS_BUILDTIME_DIALOG,
                "status_zh": _STATUS_TEXT[STATUS_BUILDTIME_DIALOG][0],
                "status_en": _STATUS_TEXT[STATUS_BUILDTIME_DIALOG][1],
            })
    for key, meta in PARAM_META.items():
        meta.setdefault("status", STATUS_RUNTIME)


_mark_param_status()


def param_status(meta: dict[str, Any]) -> str:
    """返回参数状态：runtime / buildtime_dialog / buildtime_unwired。"""
    return meta.get("status", STATUS_RUNTIME)


def is_effective(meta: dict[str, Any]) -> bool:
    """该参数是否在**当前版本的转换**里生效（构建期参数不算）。"""
    return param_status(meta) == STATUS_RUNTIME


def is_unwired(meta: dict[str, Any]) -> bool:
    """该参数是否当前完全未接线（改它什么都不影响）。"""
    return param_status(meta) == STATUS_BUILDTIME_UNWIRED


def is_buildtime_connected(meta: dict[str, Any]) -> bool:
    """该参数是否构建期已接线（改完重建 LUT 才生效）。"""
    return param_status(meta) == STATUS_BUILDTIME_CONNECTED


def param_status_text(meta: dict[str, Any], zh: bool = True) -> str:
    """状态的中/英文一句话说明。"""
    return (meta.get("status_zh") if zh else meta.get("status_en")) or (
        "运行期生效" if zh else "effective at run time")


def visible_param_keys() -> list[str]:
    """22 个可见参数（main + advanced，不含 hidden），保持 PARAM_META 顺序。"""
    return [k for k, m in PARAM_META.items()
            if m.get("group") in ("main", "advanced")]


def visible_param_counts() -> dict[str, int]:
    """可见参数按状态计数，供文档/README/GUI 统一引用。"""
    out = {STATUS_RUNTIME: 0, STATUS_BUILDTIME_DIALOG: 0,
           STATUS_BUILDTIME_CONNECTED: 0, STATUS_BUILDTIME_UNWIRED: 0}
    for k in visible_param_keys():
        out[param_status(PARAM_META[k])] += 1
    out["total"] = len(visible_param_keys())
    return out


# ============================================================================
# 配置对象
# ============================================================================
def _defaults() -> dict[str, Any]:
    return {k: v["default"] for k, v in PARAM_META.items()}


def _coerce_param(key: str, meta: dict[str, Any], value: Any) -> Any:
    """把 JSON 里的值强制成 BoostConfig 字段类型；类型不对时抛 ValueError。

    这么做是为了让「参数文件写错类型」变成一条清楚的中文错误，
    而不是运行到 `float()`/比较运算时才 traceback（C 报告 C14）。
    """
    t = meta.get("type")
    if t == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return bool(value)
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("true", "1", "yes", "on", "开"):
                return True
            if low in ("false", "0", "no", "off", "关"):
                return False
        raise ValueError("参数 %s 需要布尔值（true/false），得到 %r" % (key, value))
    if t == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ValueError("参数 %s 需要数字，得到 %r" % (key, value))
    if t == "int":
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("参数 %s 需要整数，得到 %r" % (key, value))
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ValueError("参数 %s 需要整数，得到 %r" % (key, value))
    if t == "list":
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            raise ValueError("参数 %s 需要两个值 [半径, σ]，得到 %r" % (key, value))
        try:
            return [float(value[0]), float(value[1])]
        except (TypeError, ValueError):
            raise ValueError("参数 %s 的两个值都必须是数字，得到 %r" % (key, value))
    if t == "str":
        if not isinstance(value, str):
            raise ValueError("参数 %s 需要字符串，得到 %r" % (key, value))
        return value
    return value


@dataclass
class BoostConfig:
    """运行时（处理图片）用到的参数。字段默认值 = PARAM_META 的 default。"""
    # main
    rgb_lighten: bool = True
    noise_level: float = 0.003
    bayer_dither: bool = True
    step_soften_enable: bool = True
    v_protect_threshold: float = 0.010
    v_transition_band: float = 0.004
    wood_guard: bool = True
    wood_guard_strength: float = 0.60
    light_gray_guard: bool = True
    light_gray_strength: float = 0.30
    lut_smooth: bool = True
    lut_grid: int = 128
    # advanced
    split_threshold: float = 0.475
    color_c_thr: float = 5.0
    k_max: float = 0.93
    tac_max: float = 3.30
    de_tol: float = 1.0
    hi_r_lo: float = 0.5
    hi_r_hi: float = 0.9
    smooth_lo_k: list = field(default_factory=lambda: [2, 2.4])
    smooth_lo_cmy: list = field(default_factory=lambda: [1, 1.0])
    smooth_hi_k: list = field(default_factory=lambda: [6, 3.6])
    smooth_hi_cmy: list = field(default_factory=lambda: [3, 2.2])
    neutral_k_mix: float = 0.80
    neutral_r_max: float = 0.22
    neutral_l_lo: float = 20.0
    neutral_l_hi: float = 70.0
    # hidden
    neutral_l_fade: float = 8.0
    oog_fallback: str = "avg"

    # ------------------------------------------------------------------
    def validate(self, strict: bool = False) -> list[str]:
        """返回问题列表。strict=False（默认，策略 C）时超出范围只警告不阻止。

        每条消息前缀：'[错误]' 表示违反硬约束（如 hi_r_hi <= hi_r_lo、枚举非法、
        类型不可转换），'[警告]' 表示超出推荐范围但仍可运行。
        注意：本方法**不抛异常**——类型错误会以 [错误] 消息返回，供 GUI/CLI 统一处理。
        """
        msgs: list[str] = []
        for key, meta in PARAM_META.items():
            if not hasattr(self, key):
                continue
            v = getattr(self, key)
            t = meta.get("type")
            if t == "float":
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    msgs.append("[错误] %s=%r 不是数字" % (key, v))
                    continue
                rng = meta.get("range")
                if rng and not (rng[0] <= fv <= rng[1]):
                    msgs.append("[警告] %s=%g 超出推荐范围 [%g, %g]（仍会按你填的值运行）"
                                % (key, fv, rng[0], rng[1]))
            elif t == "int":
                try:
                    iv = int(v)
                except (TypeError, ValueError):
                    msgs.append("[错误] %s=%r 不是整数" % (key, v))
                    continue
                en = meta.get("enum")
                if en and iv not in en:
                    msgs.append("[错误] %s=%s 必须是 %s 之一" % (key, v, en))
            elif t == "str":
                en = meta.get("enum")
                if en and v not in en:
                    msgs.append("[错误] %s=%r 必须是 %s 之一" % (key, v, en))
            elif t == "list":
                if not isinstance(v, (list, tuple)) or len(v) != 2:
                    msgs.append("[错误] %s=%r 需要两个值 [半径, σ]" % (key, v))
                    continue
                rng = meta.get("range")   # [[rmin,rmax],[smin,smax]]
                if rng:
                    for i, (val, (lo, hi)) in enumerate(zip(v, rng)):
                        try:
                            fv = float(val)
                        except (TypeError, ValueError):
                            msgs.append("[错误] %s[%d]=%r 不是数字" % (key, i, val))
                            continue
                        if not (lo <= fv <= hi):
                            msgs.append("[警告] %s[%d]=%g 超出推荐范围 [%g, %g]"
                                        % (key, i, fv, lo, hi))
        if self.hi_r_hi <= self.hi_r_lo:
            msgs.append("[错误] hi_r_hi(%g) 必须大于 hi_r_lo(%g)" % (self.hi_r_hi, self.hi_r_lo))
        if self.neutral_l_hi <= self.neutral_l_lo:
            msgs.append("[错误] neutral_l_hi(%g) 必须大于 neutral_l_lo(%g)"
                        % (self.neutral_l_hi, self.neutral_l_lo))
        if self.neutral_k_mix <= 0:
            msgs.append("[警告] neutral_k_mix=%g，hi 灰轴的四色灰问题不会被修正" % self.neutral_k_mix)
        # 说明（v1.3 修复2）：原 `tac_max <= k_max*1.5` 恒为假——tac_max∈[2.8,3.5]，
        # 而 k_max*1.5 ≤ 1.44，永远不可能成立，只会误导读者。TAC 与 K 的物理关系
        # 由构建器保证（tac_top 必须 ≥ k_max），这里不做恒假校验；两者互相矛盾时
        # 由 build_lut 侧另行处理。
        if strict:
            msgs = [m for m in msgs if m.startswith("[错误]")]
        return msgs

    def errors(self) -> list[str]:
        return [m for m in self.validate() if m.startswith("[错误]")]

    def warnings(self) -> list[str]:
        return [m for m in self.validate() if m.startswith("[警告]")]

    # ------------------------------------------------------------------
    def reset_to_default(self) -> "BoostConfig":
        """「恢复默认值」按钮：把所有字段改回 PARAM_META 的 default。"""
        for k, meta in PARAM_META.items():
            if hasattr(self, k):
                d = meta["default"]
                setattr(self, k, list(d) if isinstance(d, list) else d)
        return self

    def to_dict(self) -> dict[str, Any]:
        """纯参数 dict（run_config.json 的 config 字段用它；可被 from_dict 原样读回）。"""
        return asdict(self)

    def to_json(self, path: Optional[str] = None) -> str:
        s = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        if path:
            open(path, "w", encoding="utf-8").write(s)
        return s

    @classmethod
    def from_dict(cls, d: "dict[str, Any]", ignore_unknown: bool = False) -> "BoostConfig":
        """从 dict 建配置：类型强制 + 未知键报错（拼错参数名不会被静默忽略）。"""
        if not isinstance(d, dict):
            raise ValueError("配置必须是 JSON 对象，得到 %s" % type(d).__name__)
        cfg = cls()
        known = set(asdict(cfg).keys())
        unknown = sorted(k for k in d if k not in known)
        if unknown and not ignore_unknown:
            raise ValueError("未知参数：%s（参数名见 config.PARAM_META）" % ", ".join(unknown))
        for k, v in d.items():
            if k in known:
                setattr(cfg, k, _coerce_param(k, PARAM_META.get(k, {}), v))
        return cfg

    @classmethod
    def from_json(cls, path_or_str: str, ignore_unknown: bool = False) -> "BoostConfig":
        """读参数 JSON，兼容三种输入：

        1. 纯参数 JSON：{"split_threshold": 0.5, ...}
        2. run_config.json（v1.3 修复2 起）：顶层含 "config" 对象
        3. 旧 run_config.json："config" 是 JSON 字符串（双层编码，自动解一层）

        未知键默认报错（防止参数文件拼错被静默忽略）；旧的顶层字段（target/files 等）
        在 "config" 存在时不会被当成参数。
        """
        s = path_or_str.strip()
        if s.startswith("{"):
            raw = json.loads(s)
        else:
            # utf-8-sig：兼容 Windows 编辑器/旧脚本保存的带 BOM 的 JSON
            with open(path_or_str, encoding="utf-8-sig") as fh:
                raw = json.load(fh)
        if isinstance(raw, dict) and "config" in raw:
            inner = raw["config"]
            if isinstance(inner, str):
                inner = json.loads(inner)          # 兼容旧版双层编码
            if isinstance(inner, dict):
                raw = inner
        return cls.from_dict(raw, ignore_unknown=ignore_unknown)

    def lut_hash(self) -> str:
        """参数指纹：只哈希影响 LUT 内容的参数。改噪点/抖动不需要重建 LUT。

        payload 先做数值归一（list 里的 2 与 2.0 视为同一个数），这样
        `to_dict() → from_json() → lut_hash()` 往返后指纹不变（v1.3 修复2）。
        """
        AFFECTING = (
            "wood_guard", "wood_guard_strength",
            "light_gray_guard", "light_gray_strength",
            "lut_smooth", "lut_grid", "k_max", "tac_max", "de_tol",
            "hi_r_lo", "hi_r_hi", "oog_fallback",
            "smooth_lo_k", "smooth_lo_cmy", "smooth_hi_k", "smooth_hi_cmy",
            "neutral_k_mix", "neutral_r_max", "neutral_l_lo", "neutral_l_hi",
            "neutral_l_fade",
        )
        payload = {}
        for k in AFFECTING:
            if not hasattr(self, k):
                continue
            v = getattr(self, k)
            if isinstance(v, (list, tuple)):
                v = [float(x) for x in v]
            payload[k] = v
        return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:12]


@dataclass
class LutBuildConfig:
    """构建 LUT 的额外参数（不直接暴露给用户，但参与 lut_hash）。

    这些值在 lut_cmyk.py 里目前是模块级常量，接进来后由本类统一驱动；
    neutral_* 对应 lut_cmyk.py 的 NEUTRAL_*（v5.11 hi 中性灰补 K）。
    """
    k_cap_a: float = 0.30
    k_cap_mu: float = 85.0
    k_cap_sig: float = 9.0
    k_cap_l0: float = 73.0
    k_cap_gate: float = 6.0
    wood_centers: list = field(default_factory=lambda: [
        [75.23, 6.95, 24.67], [62.25, 23.96, 48.40]])
    wood_sig: list = field(default_factory=lambda: [18.0, 12.0, 16.0])
    wood_strength: float = 0.25
    # v5.11 中性灰补 K
    neutral_on: bool = True
    neutral_k_mix: float = 0.80
    neutral_r_full: float = 0.08
    neutral_r_max: float = 0.22
    neutral_l_lo: float = 20.0
    neutral_l_hi: float = 70.0
    neutral_l_fade: float = 8.0


if __name__ == "__main__":
    cfg = BoostConfig()
    print("默认校验:", cfg.validate() or "无问题")
    print("lut_hash:", cfg.lut_hash())
    print()
    print("超出范围的警告示例（策略 C）：")
    bad = BoostConfig(noise_level=0.05, tac_max=4.0)
    for m in bad.validate():
        print("  " + m)
    print("  errors:", len(bad.errors()), " warnings:", len(bad.warnings()))
    print()
    print("硬错误示例：")
    bad2 = BoostConfig(hi_r_lo=0.9, hi_r_hi=0.5, oog_fallback="nope")
    for m in bad2.errors():
        print("  " + m)
    print()
    cfg2 = BoostConfig(noise_level=0.009).reset_to_default()
    print("reset_to_default 生效:", cfg2.noise_level == 0.003)
    print()
    print("主/高级/隐藏 分组:")
    for g in ("main", "advanced", "hidden"):
        ks = [k for k, v in PARAM_META.items() if v["group"] == g]
        print("  %-9s (%d): %s" % (g, len(ks), ", ".join(ks)))
    print()
    print("可见参数状态计数:", visible_param_counts())
    print()
    print("JSON 往返 / 未知键 / 类型强制 自检:")
    d = cfg.to_dict()
    back = BoostConfig.from_dict(json.loads(json.dumps(d)))
    print("  to_dict→from_dict 指纹一致:", back.lut_hash() == cfg.lut_hash())
    legacy = json.dumps({"config": cfg.to_json(), "target": {}, "files": []})
    back2 = BoostConfig.from_json(legacy)
    print("  旧双层编码 run_config 可读:", back2.lut_hash() == cfg.lut_hash())
    newfmt = json.dumps({"config": d, "lut_hash": cfg.lut_hash(), "target": {}})
    back3 = BoostConfig.from_json(newfmt)
    print("  新 run_config 可读:", back3.lut_hash() == cfg.lut_hash())
    try:
        BoostConfig.from_json(json.dumps({"split_threshod": 0.5}))
        print("  未知键报错: FAIL（未抛异常）")
    except ValueError as e:
        print("  未知键报错: OK ->", str(e)[:40])
    try:
        BoostConfig.from_dict({"k_max": "abc"})
        print("  类型强制报错: FAIL（未抛异常）")
    except ValueError as e:
        print("  类型强制报错: OK ->", str(e)[:40])
    bc = BoostConfig()
    bc.k_max = "abc"
    print("  手工错误类型 errors:", bc.errors())
