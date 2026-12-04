# k-boost-cmyk ｜ 提黑保色转 CMYK

把图片按**指定的 CMYK 印刷条件**重新分色：保持 Lab 颜色基本不变，同时把大量 CMY 换成黑版（K），从而**降低总墨量（TAC）**、更省油墨、干燥更快，并让大面积灰白区以「单色黑为主 + 少量 CMY 修正」的方式分色，避免灰部发脏。

Re-separate images for a **given CMYK print condition** while keeping the colour (Lab) essentially unchanged. Much of the CMY is replaced by black (K), which **cuts total ink coverage (TAC)**, saves ink, dries faster, and keeps large grey/white areas on a mostly-K separation with a small CMY trim instead of turning muddy.

![GUI](docs/images/gui.png)

## 适用场景 ｜ When to use it

产品目录 / 室内场景照要上 CMYK 印刷机，印厂要求更低的总墨量，而客户要求「颜色别变」；灰白背景多的图（白墙、浅灰底板）最容易被高 GCR 搞得发脏、跳阶，本工具重点处理这块。

Product catalogues and interior shots going to a CMYK press, where the print shop asks for lower total ink and the client asks you not to change the colour. Images with lots of grey/white background (walls, light-grey panels) most easily go dirty or band under aggressive GCR — that is what this tool is tuned for.

## 它不是什么 ｜ What it is not

不是通用色彩管理替代品，只做一件事：按你提供的目标 ICC 做保色增黑分色；**不附带 ICC，也不附带 LUT**（LUT 用你自己的 ICC 现场构建一次，约 12 分钟）；不承诺「绝对正确」的 GCR，双路径参数是针对产品/场景摄影调的，不适合艺术画稿和专色作业。

Not a general colour-management replacement — it does one job: K-boost separation against the target ICC **you** supply. It ships **no ICC profile and no LUT** (you build the LUT once from your own profile, ~12 min). It makes no claim of being a perfect GCR engine: the two-path tuning targets product/interior photography, not fine-art or spot-colour work.

## 原理 ｜ How it works

```
图片 image ──▶ Lab ──▶ [按彩色面积占比分流]
                        │  route by coloured-area fraction
                        ├─▶ lo LUT（强增黑：灰白区单色黑为主 / aggressive K）
                        └─▶ hi LUT（彩度优先：饱和区保彩度 / chroma-first）
                                  └─▶ CMYK（JPEG q100 4:4:4 / 透明 PSD）
```

LUT 是**柱坐标** `(L, C_rel, h)` 网格（120 × 65 × 120），由目标 ICC 的 B2A 表 + K 选择求解器构建，再做两步平滑消除 K 台阶；分流判据是**彩色面积占比**（`mean(C* > 5)`）。可选处理包括 RGB 暗部提亮、16bit 噪点、8bit Bayer 抖动、台阶软化、V 判据纯 K 保护、木色保护、极浅灰掺 CMY。

The LUTs are **cylindrical** `(L, C_rel, h)` grids (120 × 65 × 120) built from the target ICC's B2A table plus a K-selection solver, then smoothed twice to remove K stair-steps. Routing uses the **coloured-area fraction** (`mean(C* > 5)`). Optional passes: RGB shadow lift, 16-bit noise, 8-bit Bayer dither, 8-bit step softening, V-criterion pure-K protection, wood-tone guard, light-grey CMY blend.

## 安装 ｜ Install

用 Python 3.10+，Windows 下 lcms2 运行时已附带（`scripts/liblcms2-2.dll`）。

```bash
git clone https://github.com/aestheticses/k-boost-cmyk.git
cd k-boost-cmyk
pip install -r requirements.txt
pip install tkinterdnd2     # 只有 GUI 需要 / GUI only
pip install torch           # 可选：GPU 加速 LUT 插值 / optional GPU acceleration
```

Python 3.10+. The lcms2 runtime is bundled on Windows (`scripts/liblcms2-2.dll`).

## 三步上手 ｜ Quick start

**1. 准备一个你有权使用的 CMYK 打印机 profile** —— Adobe/Corel 安装目录里通常有整套，或直接问印厂要他们实际印刷条件的 profile。必须是 CMYK 且带 B2A 表。

**1. Get a CMYK printer profile you are allowed to use** — Adobe/Corel install directories usually carry a full set, or ask your print shop for the profile of their actual condition. It must be CMYK and have a B2A table.

**2. 构建 LUT（一次性，约 12 分钟）**

**2. Build the LUT once (~12 min)**

```bash
python cli/build_lut.py --icc "C:/Profiles/JapanColor2001Coated.icc" --out luts/japan2001
```

TAC 上限 / K 上限会按 profile 名自动推荐（日本 330%/93%、美国 SWOP 300%/90%、非涂布 300%/88%），也可用 `--tac 300 --kmax 90` 手动指定——**不同印刷条件必须用不同上限**。

TAC and K limits are recommended from the profile name (Japan 330%/93%, US SWOP 300%/90%, uncoated 300%/88%) and can be overridden with `--tac 300 --kmax 90`. **Different print conditions need different limits.**

**3. 转换**

**3. Convert**

```bash
python cli/run.py --out 输出目录 --lut-dir luts/japan2001 --prefix CMYK_ --prefix-hi HI_ 图片文件夹
python gui/app.py     # 图形界面 / GUI
```

详细说明（ICC 从哪找、构建耗时、什么时候必须重建）：[docs/icc-workflow.md](docs/icc-workflow.md)

Full details (where to find profiles, build times, when a rebuild is required): [docs/icc-workflow.md](docs/icc-workflow.md)

## 参数 ｜ Parameters

共 22 个可调参数（主要 11 + 高级 11），每个都带中英双语物理意义；其中 `tac_max` / `k_max` 是**构建期参数**，改了必须重建 LUT。

22 adjustable parameters (11 main + 11 advanced), each documented with its physical meaning in Chinese and English. `tac_max` / `k_max` are **build-time** limits — changing them requires rebuilding the LUT.

- [docs/switches.zh.md](docs/switches.zh.md)
- [docs/switches.en.md](docs/switches.en.md)

## 实测数据 ｜ Verified numbers

Japan Color 2001 Coated、标准流程（噪点 + 抖动 + 台阶软化全开）：

| 样本 sample | ΔE 均值 mean | 路线 route |
|---|---|---|
| 1.jpg（高饱和 high chroma） | 3.71 | hi |
| 3.jpg（高饱和 high chroma） | 4.26 | hi |
| 18_key-west.jpg（低饱和 low chroma） | 0.25 | lo |
| 11_plumes.jpg（低饱和 low chroma） | 0.24 | lo |

同一份 ICC 构建两次结果**逐位一致（md5 相同）**；换用美国油墨 profile（US Web Coated SWOP v2）构建结果同样健康（无 NaN、K 行间差 p99 ≈ 0.028、TAC 封顶、边界正确）——跨印刷条件的 ΔE 变大是必然的。

Building the same LUT twice gives **byte-identical output (md5 match)**. Building with a different profile (US Web Coated SWOP v2) also produces a healthy LUT (no NaN, K row-step p99 ≈ 0.028, TAC capped, sane boundaries); cross-condition ΔE is naturally larger.

## 许可 ｜ License

**GPL-3.0-only**，见 [LICENSE](LICENSE)。第三方组件与「不附带 ICC/LUT」的说明见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

**GPL-3.0-only**, see [LICENSE](LICENSE). Third-party components and the "no bundled ICC/LUT" policy are described in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## 状态 ｜ Status

早期公开版本：核心算法已用于实际产品目录生产，但打包、文档和边界情况还在打磨，欢迎 issue / PR。

Early public release: the core algorithm has shipped in real catalogue production, but packaging, docs and edge cases are still being hardened. Issues and PRs are welcome.
