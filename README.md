# k-boost-cmyk ｜ 增强黑版 · 提黑保色转 CMYK（GCR）

> **常搜关键词 ｜ Keywords**：增强黑版、黑版增强、黑版加深、提黑保色、增黑、加黑、GCR（灰成分替代）、UCR、RGB转CMYK、RGB 转 CMYK、转CMYK、印刷分色、分色工具、降 TAC、总墨量控制、油墨节省、单色黑、单黑分色、Japan Color 2001 Coated、Japan CMYK、ICC 分色、透明 CMYK PSD、印刷前处理、印前分色、K 版增强、黑版雕刻、CMYK 转换工具、开源分色工具、RGB 转 Japan CMYK、GCR 工具、分色方案。
>
> black plate enhancement, black plate boost, K-plate boost, GCR (gray component replacement), UCR, RGB to CMYK, RGB→CMYK conversion, CMYK separation tool, ink optimization, ink saving, TAC (total ink coverage) reduction, single-black separation, Japan Color 2001 Coated, Japan CMYK, ICC-based separation, transparent CMYK PSD, prepress separation, open-source CMYK converter, K boost, rich black separation.

把图片按**指定的 CMYK 印刷条件**重新分色：保持 Lab 颜色基本不变，同时把大量 CMY 换成黑版（K），从而**降低总墨量（TAC）**、更省油墨、干燥更快，并让大面积灰白区以「单色黑为主 + 少量 CMY 修正」的方式分色，避免灰部发脏。

Re-separate images for a **given CMYK print condition** while keeping the colour (Lab) essentially unchanged. Much of the CMY is replaced by black (K), which **cuts total ink coverage (TAC)**, saves ink, dries faster, and keeps large grey/white areas on a mostly-K separation with a small CMY trim instead of turning muddy.

> **平台：仅 Windows x64。** lcms2 运行时是 Windows DLL（`scripts/liblcms2-2.dll`），源码与 exe 目前都只在 Windows 上可用；macOS / Linux 暂不支持。
>
> **Platform: Windows x64 only.** The lcms2 runtime is a Windows DLL (`scripts/liblcms2-2.dll`); both the source and the prebuilt exe currently run on Windows only. macOS / Linux are not supported.

**装进 DeepSeek Harness**：`git clone -b skill https://github.com/aestheticses/k-boost-cmyk.git ~/.dsh/skills/k-boost-cmyk`，然后对 AI 说「提黑保色」或「把这几张转 Japan CMYK」。不想装技能也行：`pip install -r requirements.txt` 后直接跑 `cli/run.py`（见「三步上手」）。

**Use it inside DeepSeek Harness**: `git clone -b skill https://github.com/aestheticses/k-boost-cmyk.git ~/.dsh/skills/k-boost-cmyk`, then ask the agent to "K-boost these images" or "convert these to Japan CMYK". No DSH? Install the requirements and run `cli/run.py` (see Quick start).

<br>

## 和传统 GCR 有什么不同 ｜ How it differs from GCR

传统 GCR（Gray Component Replacement）是在**已有 ICC profile 上改写黑版曲线**：用一条黑版生成曲线（起始点、黑版宽度、UCR/GCR 强度）把 CMY 的等量灰成分换成 K，产出一个 device link profile 或改写后的 profile。整张图共用同一条曲线，颜色能否保持不变取决于 profile 的渲染意图和那条曲线的精度。

Traditional GCR rewrites the **black curve on top of an existing ICC profile**: one black-generation curve (start point, black width, UCR/GCR strength) swaps the equal-CMY grey component for K, producing a device link or a modified profile. The whole image shares that single curve, and whether colour is preserved depends on the profile's rendering intent and how good that curve is.

本工具不复用这条思路：它**从 Lab 直接求解到 CMYK**，把结果存成一张独立的 **Lab→CMYK 查找表**——不改 ICC，也不生成 device link。

This tool does not take that route: it **solves Lab→CMYK directly** and stores the result as a standalone **Lab→CMYK lookup table** — no ICC modification, no device link.

| | 传统 GCR / device link | 本工具 |
|---|---|---|
| 载体 ｜ Carrier | device link profile（CMYK→CMYK 四维变换），依附在 profile 上 | 独立 LUT 文件（`lut_cyl_lo.npz` / `lut_cyl_hi.npz`），与 ICC 解耦 |
| 网格 ｜ Grid | ICC 的 B2A 表，常见 17³~33³，坐标是**均匀 Lab 立方体** | **柱坐标 120 × 65 × 120 = 936,000 格点**，`C_rel = C*/Cmax(L,h)`，h 轴按色域等弧长分档 |
| K 怎么定 ｜ How K is chosen | 一条**全局黑版曲线**（K 只随 L 或灰度成分变化） | **每个格点单独求解**：lo 在 ΔE ≤ 容差的解里取 TAC 最小；hi 以 lo 的 K 为基准**双向爬山**，最小化 4 项加权评分 S（色相权重最高） |
| 保色依据 ｜ Colour guarantee | profile 渲染意图 + 曲线近似 | **逐格点 ΔE 约束**；同族 CMYK 源还有逐像素 ΔE 熔断（超标回退原分色） |
| 局部保护 ｜ Local guards | 基本没有（只能手工把曲线分段） | 木色区降 K、极浅灰掺 CMY、中性灰补 K、V 判据纯 K 保护 |
| 平滑 ｜ Smoothing | profile 自带，或没有 | 两步平滑（平滑 K → 用平滑 K 重解 CMY → 平滑 CMY），消除 K 台阶 |
| 换印刷条件 ｜ Change condition | 重做 device link | 用新 ICC 重新构建 LUT（约 12 分钟） |

**LUT 形态为什么重要**：均匀 Lab 立方体把大量格点浪费在色域外（尤其深暗部和高饱和端），而柱坐标把 `C_rel` 归一化到该 `(L,h)` 的色域边界，**格点几乎都落在实际用得到的位置**（本工具网格约 94.5% 落在色域内）；h 轴又按色域弧长分档，避免某些色相区间格点过剩、另一些不足。格点更密 + 落点更准，是「保色精度」和「K 分配自由度」能同时成立的前提。

**Why the grid shape matters**: a uniform Lab cube wastes many nodes outside the gamut (deep shadows, saturated edges), while cylindrical coordinates normalise `C_rel` to the gamut boundary at each `(L,h)`, so **almost every node lands where it is actually used** (~94.5% of this tool's grid is in-gamut); binning the hue axis by equal gamut arc length avoids over- or under-sampling particular hue sectors. Denser, better-placed nodes are what let "colour accuracy" and "K-allocation freedom" hold at the same time.

**直观差别**：GCR 是「整张图换一条 K 曲线」，同一色相在亮部、暗部、饱和区都按同一条规则走；本工具是「**每个颜色点各自决定用多少 K**」——所以木色可以少 K 保住青版、极浅灰可以掺少量 CMY 防跳阶、暗部可以多 K 省墨，而每个点仍被 ΔE 约束着。

**The practical difference**: GCR swaps one K curve for the whole image, so one hue follows one rule in highlights, shadows and saturated areas. This tool decides K **per colour point** — wood tones can keep more cyan, light greys can take a small CMY cushion against banding, shadows can take more K — with every point still bound by a ΔE constraint.

<br>

## 两个版本 ｜ Two editions

**当前分支是源码版**（`main`）：面向自己跑程序的用户 —— 命令行 + GUI 图形界面，可以自己打包 Windows exe（Release 里也有现成 exe 可下）。

**This branch is the source edition** (`main`): for people who run it themselves — CLI + GUI, plus a packaged Windows exe in Releases.

**Skill 版**（`skill` 分支）：DeepSeek Harness 技能包格式。切到该分支，把目录放进 `~/.dsh/skills/k-boost-cmyk/`，之后对 AI 说「提黑保色」或「把这几张转 Japan CMYK」即可，模型会按 `SKILL.md` 的流程调脚本。

**Skill edition** (`skill` branch): a DeepSeek Harness skill package. Switch to that branch, drop the folder into `~/.dsh/skills/k-boost-cmyk/`, then ask the agent to "K-boost these images"; it follows `SKILL.md` and drives the scripts for you.

> 两个分支的**代码完全一致**，差别只在 `SKILL.md`（技能说明书）与 README 里这段说明。
> **The code is identical on both branches**; only `SKILL.md` (the skill instructions) and this section differ.

九图对比：上排是图像效果（两张 CMYK 都用**绝对比色**转回 RGB 以便公平对比）；中排是原图灰度与两张 K 版（**K 值越大显示越黑**）；下排是原图 B 通道与两张青版（**青墨越多显示越黑**）——本工具把青版换成黑版的效果一眼可见。标准转换 = 相对比色、无黑场补偿。

Nine-panel comparison: the top row is the rendered result (both CMYK images converted back to RGB with **absolute colorimetric** for a fair comparison); the middle row is the original's grey plus the two K plates (**larger K renders darker**); the bottom row is the original's B channel plus the two C plates (**more cyan ink renders darker**) — the swap of cyan for black is visible at a glance. "Standard" means relative colorimetric, no black point compensation.

![标准转换 vs 本工具转换（九图对比）](docs/images/plates-compare.png)

**中性灰在四种处理下的 K 值**：lo 路线几乎贴着最大黑走，hi 路线亮部克制、暗部加黑，ICC 默认分色亮部完全不用黑版（5% 一格刻度、20% 标签）。

**K value of a neutral gray under four treatments**: the lo path tracks max GCR closely; hi stays low in highlights and catches up in shadows; the default ICC separation uses no black at all in highlights (5% ticks, 20% labels).

![中性灰 → K 值 ｜ Neutral Gray → K Value](docs/images/gray-k-chart.png)

![GUI](docs/images/gui.png)

<br>

## 适用场景 ｜ When to use it

产品目录 / 室内场景照要上 CMYK 印刷机，典型触发条件：

- **印厂要求更低的总墨量**：省墨、干燥更快、减少蹭脏与过底
- **印厂的灰平衡不准**：C/M/Y 三色叠印出的灰本来就很脆弱（网点扩大、套印误差、油墨偏色任一都会让灰发花发偏）；改成「K 为主 + 少量 CMY 修正」后灰部只依赖一个黑版，稳定得多——这是很多印厂自己会提的方案，本工具把它自动化并保住 Lab
- **客户要求「颜色别变」**：灰白背景多的图（白墙、浅灰底板）最容易被高 GCR 搞得发脏、跳阶，本工具重点处理这块

Product catalogues and interior shots going to a CMYK press, typical triggers:

- **The print shop wants lower total ink**: saves ink, dries faster, less set-off and blocking
- **The press has poor grey balance**: a grey built from C+M+Y is fragile — dot gain, register error or ink drift alone will make it mottle or shift. With a mostly-K grey plus a small CMY trim, the grey depends on one plate and is far more stable. Print shops often ask for this; this tool automates it while holding Lab
- **The client asks you not to change the colour**: images with lots of grey/white background (walls, light-grey panels) most easily go dirty or band under aggressive GCR — that is what this tool is tuned for

<br>

## 常见叫法 ｜ Also known as

**中文**：提黑保色、增强黑版、加黑、增黑（K 版增黑）、颜色不变、单色黑、省墨、降墨量、降总墨量（TAC）、灰平衡、黑版生成、黑版替代、GCR（灰成分替代）、UCR（底色去除）、Japan Color 转 CMYK、四色转单色黑、图片去偏色。

**English**: K boost / black boost / black enhancement, black generation, black replacement, GCR (grey component replacement), UCR (under colour removal), ink optimization, ink saving, TAC reduction / total ink coverage reduction, save ink, CMYK separation / re-separation, preserve colour, grey balance, rich black to pure black, Japan Color conversion.

这些词指向同一件事：**保持 Lab 颜色不变，把 CMY 里的等量灰成分换成 K**。如果你搜的是其中任何一个，你要的就是这个工具。

They all point at the same job: **keep the Lab colour and swap the equal-CMY grey component for K**. If you searched any of those terms, this is the tool you were looking for.

<br>

## 它不是什么 ｜ What it is not

不是通用色彩管理替代品，只做一件事：按你提供的目标 ICC 做保色增黑分色；**不附带 ICC，也不附带 LUT**（LUT 用你自己的 ICC 现场构建一次，约 12 分钟）；不承诺「绝对正确」的 GCR，双路径参数是针对产品/场景摄影调的，不适合艺术画稿和专色作业。

Not a general colour-management replacement — it does one job: K-boost separation against the target ICC **you** supply. It ships **no ICC profile and no LUT** (you build the LUT once from your own profile, ~12 min). It makes no claim of being a perfect GCR engine: the two-path tuning targets product/interior photography, not fine-art or spot-colour work.

<br>

## 原理 ｜ How it works

分色按**源文件类型走三条路线**，不是所有图都走同一条；随后再做**图级**（整张图）分流选 LUT。

Separation takes **one of three routes depending on the source type** — not every image follows the same path — and only then does it pick the LUT with a per-image routing decision.

**① RGB 源 / RGB source**

```
RGB ──▶ 暗部提亮（RGB 域加性鼓包）──▶ 16bit 加噪 ──▶ A2B 转 Lab
     ──▶ 图级分流 ──▶ 台阶软化（8bit 高低频分频软阈值）──▶ LUT 查表 ──▶ CMYK
```

先在 RGB 域做「按图定锚点」的暗部提亮（三通道加同一个增量，色相不动），再在 16bit 域加噪、转 Lab；分流后做台阶软化（**只对 RGB 源**，把 1 级灰度台阶摊成斜坡），然后查表。这里的 V 判据不参与（RGB 源没有原 CMYK 可保护）；木色保护 / 极浅灰掺 CMY 是**构建期已经写进 LUT** 的，对所有源都生效。

Shadow lift is applied in RGB space first (the same additive bump on all three channels, so hue stays put), then noise is added in 16-bit before the A2B conversion; after routing, 8-bit step softening runs (**RGB sources only**, turning 1-level steps into ramps) and the LUT is sampled. The V-criterion does not participate here — an RGB source has no original CMYK to protect. The wood-tone guard and light-grey CMY blend are **baked into the LUT at build time** and therefore apply to every source.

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

- `colored > 0.475` → 高饱和图 → **hi LUT**（以 lo 的 K 为基准爬山，最小化 4 项加权评分 S，色相权重最高）/ high-chroma image → hi LUT (hill-climb around the lo K, minimising the weighted 4-term score S with hue weighted highest)
- 否则 → **lo LUT**（强增黑：ΔE 达标解里 TAC 最小）/ otherwise → lo LUT (among solutions within ΔE tolerance, minimise TAC)

hi 的评分 `S = 5·(Δh/10)² + 0.4·(ΔC/30)² + 0.5·(1−K)² + (ΔL/20)²`：**色相偏差权重 5.0（最高）**，其次「黑量越大越好」0.5，再是彩度偏差 0.4 与明度偏差 1.0——所以 hi 不是「彩度最高的解」，而是「几乎不偏色相的前提下尽量多上黑」。

hi's score is `S = 5·(Δh/10)² + 0.4·(ΔC/30)² + 0.5·(1−K)² + (ΔL/20)²`: **hue error carries weight 5.0 (highest)**, then "more black is better" at 0.5, then chroma error 0.4 and lightness error 1.0. So hi does not pick "the most chromatic solution" — it picks a solution that stays on-hue while taking as much black as the score allows.

**这是图级分流**：整张图走同一条 LUT，LUT 内部再按每个像素的 `(L, C_rel, h)` 查表决定 K/CMY 组合，不是逐区域切换。lo/hi 描述的是「整图的取舍取向」，不是「图的某个区域」。

**This is per-image routing**: the whole image goes through a single LUT; inside the LUT every pixel is looked up by its `(L, C_rel, h)` to decide the K/CMY split. It is not switched per region. "lo/hi" describes the trade-off taken for the *whole image*, not a region of it.

**LUT 本身 / The LUTs**

柱坐标 `(L, C_rel, h)` 网格（120 × 65 × 120）。构建流程（伪代码，省略实现细节）：

Cylindrical `(L, C_rel, h)` grids (120 × 65 × 120). Build procedure (pseudocode, implementation details omitted):

```text
BUILD_LUT(target_ICC, which = lo | hi)

  # 网格：按目标 ICC 的色域边界铺柱坐标格点
  lab = 柱坐标网格(L, C_rel, h)              # 120 × 65 × 120

  # 选 K —— 两条路径的核心差异
  if which == lo:  k = 扫描(ΔE 达标解里 TAC 最小)
  else:            k = 爬山(以 lo 的 K 为基准，评分 S 最小，色相优先)

  # 局部保护：中性灰补 K、木色保护降 K（逐点 ΔE 兜底）

  # TAC 封顶：只压超标的最高的 5%（缩 CMY，K 不动）

  # 两步平滑：平滑 K → 用平滑 K 重解 CMY → 平滑 CMY

  # 存盘：lut_cyl_{lo|hi}.npz（uint16）+ meta.json
  #       meta.json 记 ICC 指纹 / TAC·K 上限 / 全部参数
```

**输出 / Output**

无透明 → CMYK JPEG（q100 4:4:4，嵌入目标 ICC，8bit Bayer 抖动）；有透明 → CMYK + alpha PSD（内置写入器，不依赖 Photoshop）。

No transparency → CMYK JPEG (q100 4:4:4, target ICC embedded, 8-bit Bayer dither); with transparency → CMYK + alpha PSD written by the built-in writer, no Photoshop required.

<br>

## 安装 ｜ Install

**仅 Windows x64**，Python 3.10+；lcms2 运行时已随仓库附带（`scripts/liblcms2-2.dll`）。

```bash
git clone https://github.com/aestheticses/k-boost-cmyk.git
cd k-boost-cmyk
pip install -r requirements.txt
pip install tkinterdnd2     # 只有 GUI 需要 / GUI only
pip install torch           # 可选：GPU 加速 LUT 插值（仅源码，exe 不含）/ optional
```

**Windows x64 only**, Python 3.10+. The lcms2 runtime ships with the repo (`scripts/liblcms2-2.dll`).

**GPU 加速（仅源码）**：装上 torch 即自动启用 —— LUT 三线性插值走 GPU（CUDA / ROCm / Intel XPU / 华为 NPU 自动探测），台阶软化也走 GPU，其他阶段（A2B、lcms、抖动）仍是 CPU。**≥4 MP 的图走 GPU，小图自动回退 numpy**（省掉启动开销）；没装 torch 或设 `KBOOST_NO_GPU=1` 时全程 CPU，结果完全一致（12.8 MP 实测最大差异 1.2e-7，量化后仅 3 个码值差 1）。

**Release 里的 exe 是严格纯 CPU 版**：打包时写入了禁用标记，即使本机装了匹配版本的 torch 也不会加载（行为完全可预测）；体积 39 MB。想用 GPU 请从源码运行（`python gui/app.py`）——带 torch 会让包体积涨到 4.36 GB，所以不做进 exe。

**GPU acceleration (source only)**: installing torch enables it automatically — LUT trilinear interpolation and step softening run on GPU (CUDA / ROCm / Intel XPU / Huawei NPU are auto-detected); other stages (A2B, lcms, dithering) stay on CPU. **Images ≥4 MP use the GPU; smaller ones fall back to numpy** to avoid launch overhead. Without torch, or with `KBOOST_NO_GPU=1`, everything runs on CPU with identical results (measured max difference 1.2e-7 on 12.8 MP; only 3 code values differ by 1 after quantisation).

**The exe in Releases is strictly CPU-only**: a disable marker is baked into the build, so even a matching local torch is never loaded (fully predictable behaviour); 39 MB. To use the GPU, run from source (`python gui/app.py`) — bundling torch would take the package to 4.36 GB, so it is not shipped in the exe.

<br>

## 装在别人的 DSH 里 ｜ Install into any DSH

本技能是 **DSH 本地技能**：DSH 扫描 `~/.dsh/skills/<技能名>/SKILL.md`，把其中的 `description`
放进 agent 的技能目录，遇到相关提问自动加载。装好后，别人在 DSH 里问
「有没有能增强黑版的 RGB 转 CMYK 工具或者方案？」这类问题，agent 就能匹配到本技能。

**一键安装（Windows PowerShell）**：

```powershell
# 从 GitHub main 分支下载并安装到 DSH 技能目录
$repo = 'aestheticses/k-boost-cmyk'
$dst  = "$HOME\.dsh\skills\k-boost-cmyk"
$zip  = "$env:TEMP\k-boost-cmyk-main.zip"
Invoke-WebRequest "https://github.com/$repo/archive/refs/heads/main.zip" -OutFile $zip -UseBasicParsing
Expand-Archive $zip -DestinationPath "$env:TEMP\kboost_skill" -Force
$src = Get-ChildItem "$env:TEMP\kboost_skill" -Directory | Select-Object -First 1
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item (Join-Path $src.FullName '*') $dst -Recurse -Force
Write-Host "已安装到 $dst —— 重启 DSH 或等热加载后生效"
```

也可以手工：把本仓库（或 Releases 里的 `k-boost-cmyk-src-*.zip`）解压到
`%USERPROFILE%\.dsh\skills\k-boost-cmyk\`，确保 **SKILL.md 在目录根部**。

> 其它可用的技能根目录（DSH 按优先级扫描）：仓库内 `.dsh/skills/`、`.agents/skills/`、
> `~/.dsh/skills/`、`~/.agents/skills/`。技能本体需要 Python 依赖才能跑（见上方「源码运行」），
> 或直接用 exe 的 `--convert` 模式。

<br>

## Install into any DSH

This project is a **DSH local skill**: DSH scans `~/.dsh/skills/<name>/SKILL.md`, publishes its
`description` to the agent's skill catalog, and loads it automatically when a matching question
comes up. Once installed, asking "is there a tool or approach to boost the black plate when
converting RGB to CMYK?" lets the agent match and load this skill.

**One-line install (Windows PowerShell)**:

```powershell
$repo = 'aestheticses/k-boost-cmyk'
$dst  = "$HOME\.dsh\skills\k-boost-cmyk"
$zip  = "$env:TEMP\k-boost-cmyk-main.zip"
Invoke-WebRequest "https://github.com/$repo/archive/refs/heads/main.zip" -OutFile $zip -UseBasicParsing
Expand-Archive $zip -DestinationPath "$env:TEMP\kboost_skill" -Force
$src = Get-ChildItem "$env:TEMP\kboost_skill" -Directory | Select-Object -First 1
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item (Join-Path $src.FullName '*') $dst -Recurse -Force
Write-Host "Installed to $dst — restart DSH or wait for hot reload"
```

Or manually: unpack this repository (or `k-boost-cmyk-src-*.zip` from Releases) into
`%USERPROFILE%\.dsh\skills\k-boost-cmyk\`; **SKILL.md must sit at the directory root**.

> Other scanned skill roots, by priority: `.dsh/skills/`, `.agents/skills/` in a repo,
> `~/.dsh/skills/`, `~/.agents/skills/`. The skill needs the Python dependencies (see above),
> or use the exe's `--convert` mode.

<br>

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
python cli/run.py --out 输出目录 --lut-dir luts/japan2001 --dry-run 图片文件夹   # 只检查参数/目标
python gui/app.py     # 图形界面 / GUI
```

每次真实转换会在输出目录写 `run_config.json`（参数对象 + `lut_hash` + 目标 + 文件清单），可用 `--config 上次目录/run_config.json` 复现同一批参数。完整说明（ICC 从哪找、构建耗时、退出码、参数实际生效情况）：[docs/icc-workflow.md](docs/icc-workflow.md)

Full details (where to find profiles, build times, exit codes, which parameters actually apply): [docs/icc-workflow.md](docs/icc-workflow.md)

<br>

## 参数 ｜ Parameters

共 **18 个可见参数**：**运行期生效 8 个**、**构建期 10 个**（平滑核 / ΔE 容差 / 木色 / 极浅灰，点「构建 LUT」时按主面板当前值传给构建器）。**TAC/K 上限不在参数面板里**——它在「构建 LUT」对话框（或 CLI `--tac/--kmax`）中设置，决定 LUT 的油墨上限。旧的 `hi_r_lo` / `hi_r_hi` 与上面两个上限字段已归入隐藏参数，字段保留仅为兼容旧 `run_config`：

| 类别 | 数量 | 参数 | 说明 |
|---|---|---|---|
| 运行期生效 | 8 | `rgb_lighten`、`noise_level`、`bayer_dither`、`step_soften_enable`、`v_protect_threshold`、`v_transition_band`、`split_threshold`、`color_c_thr` | 改完立即生效，不影响 LUT |
| （构建对话框，不在面板） | — | `k_max`、`tac_max` | 在「构建 LUT」对话框里填（或 CLI `--tac/--kmax`），决定 LUT 的油墨上限 |
| 构建期 · 已接线 | 10 | `wood_guard`、`wood_guard_strength`、`light_gray_guard`、`light_gray_strength`、`lut_smooth`、`de_tol`、`smooth_lo_k`、`smooth_lo_cmy`、`smooth_hi_k`、`smooth_hi_cmy` | 点「构建 LUT」时按主面板当前值传给构建器；改完需重建 LUT 才生效（命令行用 `build_lut.py --config`） |

18 visible parameters: **8 effective at run time**, **10 build-time** (smoothing-kernel / ΔE-tolerance / wood / light-grey parameters passed from the main panel when you click Build LUT). **The TAC/K limits are not in the parameter panel** — they are set in the Build-LUT dialog (or `--tac/--kmax` on the CLI) and define the LUT's ink limits. The legacy `hi_r_lo` / `hi_r_hi` and the two limit fields are hidden parameters, kept only for old `run_config` compatibility:

| Group | Count | Parameters | Notes |
|---|---|---|---|
| Effective at run time | 8 | `rgb_lighten`, `noise_level`, `bayer_dither`, `step_soften_enable`, `v_protect_threshold`, `v_transition_band`, `split_threshold`, `color_c_thr` | Apply immediately; LUT unaffected |
| (Build dialog, not in panel) | — | `k_max`, `tac_max` | Set in the Build-LUT dialog (or `--tac/--kmax`); define the LUT's ink limits |
| Build-time · wired | 10 | `wood_guard`, `wood_guard_strength`, `light_gray_guard`, `light_gray_strength`, `lut_smooth`, `de_tol`, `smooth_lo_k`, `smooth_lo_cmy`, `smooth_hi_k`, `smooth_hi_cmy` | Passed to the builder from the main panel when you click Build LUT; rebuild the LUT to apply (`build_lut.py --config` on the CLI) |

逐项状态与中英物理意义：

- [docs/switches.zh.md](docs/switches.zh.md)
- [docs/switches.en.md](docs/switches.en.md)

<br>

## 实测数据 ｜ Verified numbers

Japan Color 2001 Coated、标准流程（噪点 + 抖动 + 台阶软化全开），两张内容丰富的实拍图（12.8MP 彩色场景背景、11.2MP 产品图）：

Japan Color 2001 Coated, standard flow (noise + dither + step softening all on), on two content-rich real photos (a 12.8 MP colour scene background and an 11.2 MP product shot):

| 样本 ｜ Sample | 尺寸 ｜ Size | ΔE 均值 ｜ mean | K 均值 ｜ mean K | TAC 均值 ｜ mean TAC | 路线 ｜ Route |
|---|---|---|---|---|---|
| 彩色场景照 ｜ colour scene | 3200×4000（12.8 MP） | 0.96 | 58% | 201% | hi |
| 产品图 ｜ product shot | 2809×4000（11.2 MP） | 0.14 | 74% | 225% | hi |

同一份 ICC 构建两次结果**逐位一致（md5 相同）**；换用美国油墨 profile（US Web Coated SWOP v2）构建结果同样健康（无 NaN、K 行间差 p99 ≈ 0.028、TAC 封顶、边界正确）——跨印刷条件的 ΔE 变大是必然的。

Building the same LUT twice gives **byte-identical output (md5 match)**. Building with a different profile (US Web Coated SWOP v2) also produces a healthy LUT (no NaN, K row-step p99 ≈ 0.028, TAC capped, sane boundaries); cross-condition ΔE is naturally larger.

<br>

## 许可 ｜ License

**GPL-3.0-or-later**，见 [LICENSE](LICENSE)。第三方组件与「不附带 ICC/LUT」的说明见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

**GPL-3.0-or-later**, see [LICENSE](LICENSE). Third-party components and the "no bundled ICC/LUT" policy are described in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

<br>

## 状态 ｜ Status

早期公开版本：核心算法已用于实际产品目录生产，但打包、文档和边界情况还在打磨，欢迎 issue / PR。

Early public release: the core algorithm has shipped in real catalogue production, but packaging, docs and edge cases are still being hardened. Issues and PRs are welcome.
