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

分色按**源文件类型走三条路线**，不是所有图都走同一条；随后再做**图级**（整张图）分流选 LUT。

Separation takes **one of three routes depending on the source type** — not every image follows the same path — and only then does it pick the LUT with a per-image routing decision.

**① RGB 源 / RGB source**

```
RGB ──▶ 暗部提亮（RGB 域加性鼓包）──▶ 16bit 加噪 ──▶ A2B 转 Lab
     ──▶ 图级分流 ──▶ 台阶软化（8bit 高低频分频软阈值）──▶ LUT 查表 ──▶ CMYK
```

先在 RGB 域做「按图定锚点」的暗部提亮（三通道加同一个增量，色相不动），再在 16bit 域加噪、转 Lab；分流后做台阶软化（**只对 RGB 源**，把 1 级灰度台阶摊成斜坡），然后查表。V 判据与木色/浅灰保护在这里不参与（RGB 源没有原 CMYK 可保护）。

Shadow lift is applied in RGB space first (the same additive bump on all three channels, so hue stays put), then noise is added in 16-bit before the A2B conversion; after routing, 8-bit step softening runs (**RGB sources only**, turning 1-level steps into ramps) and the LUT is sampled. The V-criterion and wood/light-grey guards do not apply here — an RGB source has no original CMYK to protect.

**② CMYK 源 · 同族 / CMYK source, same family**（源 ICC 与目标 ICC 的 A2B 中位差 < 1.0 / A2B median delta < 1.0）

```
源 CMYK ──▶ 源 profile A2B ──▶ Lab（不加噪、不走 RGB 往返）──▶ 固定 lo LUT
        ──▶ K 不倒退（保住原 K）──▶ 回读 ΔE 熔断（超标像素回退原分色）──▶ CMYK
```

这条路线**不做图级分流**：原图手里已经有真实 K，再用图级统计去猜「该提多少黑」既多余又更差（一图两况时任何图级阈值都会错一半）。固定走 lo LUT，把 LUT 给出的小于原 K 的像素保留原 K，最后逐像素回读 ΔE，超标的直接退回原分色。

This route **skips per-image routing**: the file already carries a real K, so guessing "how much black this image needs" from image statistics is both redundant and worse (any image-level threshold gets half of a mixed image wrong). It always uses the lo LUT, keeps the original K wherever the LUT would lower it, then re-reads ΔE per pixel and falls back to the original separation for offenders.

**③ CMYK 源 · 异族/无 ICC / CMYK source, foreign or untagged**

源 profile A2B → Lab + Lab 域微扰（±0.3）→ 图级分流 → LUT 查表 → V 判据纯 K 保护。

Source A2B → Lab with a ±0.3 Lab-domain jitter → per-image routing → LUT sampling → V-criterion pure-K protection.

② ③ 两条 CMYK 路线在查表之后还会过一遍 **V 判据纯 K 保护**：`v = max(0.93−K,0)·√[(C−0.06)(M−0.06)(Y−0.06)]`，v 低于阈值的像素（已是纯 K / 单色 / 没有 CMY 可换）原样保留原 CMYK，不重分色。

Both CMYK routes (② and ③) then pass through **V-criterion pure-K protection**: with `v = max(0.93−K,0)·√[(C−0.06)(M−0.06)(Y−0.06)]`, pixels whose v is below the threshold (already pure-K / uni-colour / no CMY left to trade) keep their original CMYK untouched.

**图级分流判据 / Routing criterion**

`colored = mean(C* > 5)`（C\*≈5 是肉眼勉强能辨出颜色的门槛 / the threshold where colour becomes just perceptible）：

- `colored > 0.475` → 高饱和图 → **hi LUT（彩度优先：ΔE 达标解里回读彩度最大）** / high-chroma image → hi LUT (among solutions within ΔE tolerance, keep the highest chroma)
- 否则 → **lo LUT（强增黑：ΔE 达标解里 TAC 最小）** / otherwise → lo LUT (among solutions within ΔE tolerance, minimise TAC)

**这是图级分流**：整张图走同一条 LUT，LUT 内部再按每个像素的 `(L, C_rel, h)` 查表决定 K/CMY 组合，不是逐区域切换。lo/hi 描述的是「整图的取舍取向」，不是「图的某个区域」。

**This is per-image routing**: the whole image goes through a single LUT; inside the LUT every pixel is looked up by its `(L, C_rel, h)` to decide the K/CMY split. It is not switched per region. "lo/lo" describes the trade-off taken for the *whole image*, not a region of it.

**LUT 本身 / The LUTs**

柱坐标 `(L, C_rel, h)` 网格（120 × 65 × 120），由目标 ICC 的 B2A 表 + K 选择求解器构建，再做两步平滑消除 K 台阶（先平滑 K → 用平滑 K 重解 CMY → 再轻平滑 CMY）。C_rel = C\* / Cmax(L,h) 是「相对色域饱和度」，超过 1.0 的部分由 5 档外扩格点兜住超色域像素。

Cylindrical `(L, C_rel, h)` grids (120 × 65 × 120), built from the target ICC's B2A table plus a K-selection solver, then smoothed twice to kill K stair-steps (smooth K → re-solve CMY with the smoothed K → lightly smooth CMY). `C_rel = C*/Cmax(L,h)` is saturation relative to the gamut boundary; the 1.0–1.2 band has 5 extra lattice steps for out-of-gamut pixels.

**输出 / Output**

无透明 → CMYK JPEG（q100 4:4:4，嵌入目标 ICC，8bit Bayer 抖动）；有透明 → CMYK + alpha PSD（内置写入器，不依赖 Photoshop）。

No transparency → CMYK JPEG (q100 4:4:4, target ICC embedded, 8-bit Bayer dither); with transparency → CMYK + alpha PSD written by the built-in writer, no Photoshop required.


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

Japan Color 2001 Coated, standard flow (noise + dither + step softening all on):

| 样本 ｜ Sample | ΔE 均值 ｜ mean | 路线 ｜ Route |
|---|---|---|
| 高饱和样本 A（彩色场景） ｜ high-chroma A | 3.71 | hi |
| 高饱和样本 B（彩色场景） ｜ high-chroma B | 4.26 | hi |
| 低饱和样本 A（灰白背景） ｜ low-chroma A | 0.25 | lo |
| 低饱和样本 B（灰白背景） ｜ low-chroma B | 0.24 | lo |

同一份 ICC 构建两次结果**逐位一致（md5 相同）**；换用美国油墨 profile（US Web Coated SWOP v2）构建结果同样健康（无 NaN、K 行间差 p99 ≈ 0.028、TAC 封顶、边界正确）——跨印刷条件的 ΔE 变大是必然的。

Building the same LUT twice gives **byte-identical output (md5 match)**. Building with a different profile (US Web Coated SWOP v2) also produces a healthy LUT (no NaN, K row-step p99 ≈ 0.028, TAC capped, sane boundaries); cross-condition ΔE is naturally larger.

## 许可 ｜ License

**GPL-3.0-only**，见 [LICENSE](LICENSE)。第三方组件与「不附带 ICC/LUT」的说明见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

**GPL-3.0-only**, see [LICENSE](LICENSE). Third-party components and the "no bundled ICC/LUT" policy are described in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

## 状态 ｜ Status

早期公开版本：核心算法已用于实际产品目录生产，但打包、文档和边界情况还在打磨，欢迎 issue / PR。

Early public release: the core algorithm has shipped in real catalogue production, but packaging, docs and edge cases are still being hardened. Issues and PRs are welcome.
