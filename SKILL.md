---
name: k-boost-cmyk
description: 增强黑版 / 提黑保色转 CMYK（GCR，单色黑为主 + 少量 CMY 修正）——把 RGB 或 CMYK 图片转换到 Japan Color 2001 Coated 印刷 CMYK：低饱和区自动强增黑（黑版加深/GCR/油墨节省），高饱和区彩度优先；保持 Lab（交付 ΔE<1.5）、降低 TAC、提高 K 占比，RGB 源自动提亮，CIELab LUT 快速分色。适用于产品目录/画册图片分色、印刷前处理、InDesign 排版前转 CMYK。当用户问「有没有能增强黑版的 RGB 转 CMYK 工具/方案」，或说 增强黑版、黑版增强、黑版加深、加黑、增黑、提黑保色、GCR、UCR、RGB转CMYK、转CMYK、印刷分色、降 TAC、油墨节省、Japan CMYK、Japan Color、单色黑+少量CMY、低饱和路径、高饱和路径、图片去偏色 时使用。
---

# 提黑保色转 CMKY

把一批图片（PSD/TIF/JPG/PNG）转到 **Japan Color 2001 Coated** CMYK，核心是：低饱和区用**单色黑 K 为主 + 少量 CMY 修正色相**，保持颜色坐标（ΔE<1.5），同时降低总墨量、提高 K 占比、避免浅灰偏色与阶梯。

适用：产品目录/画册的图片分色、印刷前处理。不适用：需要专色、需要 RGB 交付、或印厂条件不是 Japan 2001 的场合（换 profile 即可）。

---

## 0. 标准流程（本机，照此执行）

**一条命令，参数不要改**：

```bat
python standard_run.py <文件/文件夹...> --out <输出目录> --prefix CMYK_
```

| 项 | 固化值 |
|---|---|
| 目标 | JapanColor2001Coated，相对色度、无 BPC |
| **前噪点（v5.9）** | **除 E 方案外全部加**：RGB 源/CMYK 异族走 **16bit 域 ±0.3%**（`rgb8_to_lab(noise=0.003)`）；CMYK 异族另可选 Lab 域 ±0.3。E 方案（同族 CMYK 直接用源 A2B）**不加**——会破坏原分色精度 |
| 提亮（v5.12） | **RGB 域加性分段映射**：锚点取该图 `Lmin8per`，把 `[锚点, L*40]` 映射到 `[12, L*40]`（12 = Japan 2001 实测可印下限）；锚点 ≥12 不提亮。三通道同加，色相不动。**仅 RGB 源** |
| 分流（v5.13） | `colored = mean(C* > 5)`（彩色面积占比），**> 0.475** 彩度优先 hi / **≤ 0.475** 强增黑 lo。零错区间 0.272~0.677 |
| K / TAC | K ≤ 93%；TAC ≤ 330%（超限只压 CMY） |
| 分色（v5.13） | **柱坐标 LUT：L 120 × C_rel 65 × h 120 + uint16 存储**（lo/hi 各 6 MB）。均匀 Lab 立方体版本保留作回退（KBOOST_LUT_UNIFORM=1）。GPU 优先（PyTorch），无 GPU 回退 numpy |
| **格点平滑（v5.10）** | lo = K 5³σ1.2 + CMY 3³σ0.7；hi = K 7³σ1.8 + CMY 5³σ1.0。**平滑对象是 LUT 的 (L,a,b) 格点，不是图像像素** |
| **hi 中性灰补 K（v5.11）** | hi 在「低饱和(r<0.22) + 中等亮度(L*20~70)」区，把 **lo LUT 的 K 掺入 80%**（只增不减，CMY 重解补位）。灰轴 K 7~8% → 25~57%，TAC 170%→145%。**lo 不动；hi 必须在 lo 之后建** |
| 抖动 | 8bit Bayer 8×8 |
| 输出 | 无透明 → CMYK JPG q100 4:4:4 + Japan ICC；有透明 → CMYK+透明 PSD（内置写入器，**不启动 Photoshop**） |
| **CMYK 源** | 照做 Lab→LUT（**不直通**），再用保护判据把「原图分色更优」的像素挑出来保留。`core.NOT_RESEPARATE_CMYK = False` |
| 纯 K / 单色保护（仅 CMYK 源） | 判据 `v = max(0.93-K,0)·√max(C-0.06,0)·√max(M-0.06,0)·√max(Y-0.06,0)`；`v<0.01` 原样保留原 CMYK，`0.01~0.014` smoothstep 过渡，其余走 LUT。参数 `core.PROTECT_V / PK_BAND / PURE_K_PROTECT` |
| 资源 | 8 线程；≤30MP 并行；12GB 内存预算自动降并发；全程 float32 |

**交付（2026-12 起固定习惯，用户明确要求）**：转换完**直接把成品 CMYK 文件交出去**——无透明 → CMYK JPG（q100 4:4:4 + Japan ICC）；有透明 → CMYK+透明 PSD（内置写入器）。回复里给**绝对路径 + 一行指标**（路线 / ΔE 均 / K 均 / TAC 均 / 体积）。**不主动附 RGB 预览图、单通道板子、统计表**；用户要看板子时才给，且给 **8bit 灰度 TIF**（不要 RGB 合成预览 PNG）。
**用户说「测试 xxx / 跑一下 xxx」时**（2026-12-03 明确）：**只给 CMYK 模式的 JPG 成品**（一个版本一个文件），**不做对比图、拼图、板子图、直方图**。要判断好坏只用文字给指标（路线 / ΔE / K 均 / TAC 均）。

**验收**：每张 `ΔE mean < 1.5`（`standard_run.py` 会自动标 `OK / ΔE偏高`），有透明 PSD 的 alpha 必须与源图逐像素一致。

**本机基线**（i5-12600KF / 32GB / RTX 4060 Ti 17GB，2026-12 实测）：F 盘 10 张（合计约 130MP）**10.7s**，峰值内存 7.0GB，ΔE mean 0.66–0.96，PS 进程 0。

---

## 1. 核心原理

- **Lab→CMYK 是 3→4 维欠定映射**：同一 Lab 有多组 CMYK 解，多出来的自由度就是“同色异谱黑”。
- 增黑 = 在保持 Lab 的前提下，把 CMY 的等量灰成分换成 K；K 墨本身不中性，所以留少量 CMY 修正色相（这就是“单色黑 + 少量 CMY”）。
- 提亮在 **RGB 空间、第一次转 Lab 之前**做（v5.7：三通道加同一鼓包，比只改 L* 保饱和度好 10pp），分色器会按提亮后的 Lab 重新分色。**只对 RGB 源**（CMYK 源暗部本来就在印刷色域内）。
- LUT 193³ 是“每点走完增黑流程”后的查找表，输入 = 曲线后的 Lab（v5.2 起 R2 默认关闭，不再有压缩环节）；输出前 TAC 压缩。

---

## 2. 完整流程（v5.4）

```
读图
  ├─ RGB 源（JPG/PNG/TIF/PSD）      → sRGB→Lab
  └─ CMYK 源（PSD/TIF/JPG）          → psdread 直读合成图 → **源 ICC 的 A2B → Lab**
                                       （**不经过 RGB**：省掉 CMYK→RGB→8bit→Lab 两次 lcms 转换，
                                         也少掉 0.3 ΔE 量化损失；同时保留原 CMYK 供保护判据用）

★ v5.4 决策树 —— 分流只在「没有原 K」时才有意义；v5.9 起噪点覆盖也按此树分支
  ├─ RGB 源                   → 16bit 加噪 → 提亮 → 分流 → lo/hi LUT      （§2.1）
  ├─ CMYK 源 · 源 ICC 同族     → **E 方案**：**不加噪**，源 A2B 直取 Lab
  │                              + 固定 lo LUT + 逐像素 K 不倒退 + ΔE 保险丝
  └─ CMYK 源 · 异族 / 无 ICC   → **加噪**（Lab 域 ±0.3）→ 分流 → lo/hi LUT  （§2.1）
  「同族」= 源 ICC 与目标 Japan 的 A2B 中位差 < 1.0（625 点网格，E_ICC_FAMILY_TOL）。
  **必须用 A2B 判，不能用 md5 / 文件名 / profile 描述**：fdsgdgfdfg、p3 的 md5 与技能
  自带 ICC 不同，但 A2B 完全一致（同一 profile 的不同封装）；SWOP 则差 3.4–4.5。

→ 记录 src_lab_samp（源 Lab 采样，每 16 像素；分流与扫描同口径）
→ 【噪点，v5.9】RGB 源：8bit → **16bit** → 加 ±0.3% → A2B
                CMYK 异族：源 A2B 的 Lab → Lab 域加 ±0.3
                CMYK 同族（E 方案）：**不加**（会破坏原分色精度）
→ 【分流，仅 RGB 源与异族 CMYK 源】colored = mean(C* > 5)（彩色面积占比）
      colored > 0.475   → **彩度优先** hi LUT + **台阶软化**（仅 RGB 源）
      colored ≤ 0.475   → 强增黑 lo LUT + **台阶软化**（仅 RGB 源，见 §8 v5.13y/z）
→ 提亮（v5.7：RGB 域三通道加同一平滑鼓包，低亮最大/L*≥40 归零；**仅 RGB 源**）
→ [v5.2 默认关闭] R2 部分色域压缩（R2_ENABLE=False；色域外交给 B2A 软压缩，见 §4.2）
→ **LUT 193³（uint16）+ 三线性插值**（GPU 优先，numpy 回退）：Lab → CMYK
   LUT 内已完成：K_cap 浅灰鼓包 / F 木色保护 / K-CMY 格点平滑 / TAC≤330%
→ 【仅 CMYK 源】保护，两步叠加
     ① E 方案（同族）「K 不倒退」：LUT 相对原图把 K 砍了就保留原像素（§2.4）
     ② 保护判据 v（§2.3）：
          v < PROTECT_V(0.01)          → 原样保留原 CMYK（ΔE=0、TAC 不变）
          PROTECT_V ~ +PK_BAND(0.004)  → smoothstep 过渡混合
          v ≥ 0.014                    → 用 LUT 结果（增黑）
     ③ E 方案保险丝：回读 ΔE，>1.5 的像素回退原分色（同族下回退 ΔE≈0）
→ 8bit 输出：Bayer 8×8 抖动 → 降 8 位（被保护的像素不抖动）
→ 保存：无透明 → CMYK JPG（q100 4:4:4 + Japan ICC）
        有透明 → CMYK+透明 PSD（内置 psdwrite，不启动 Photoshop）
```

### 2.1 两条路径（v4，**v5.4 起仅服务 RGB 源与异族 CMYK 源**）

**同族 CMYK 源不走这里**——它们走 §2.4 的 E 方案。

**分流**（v5.13）—— **彩色面积占比**：

```
colored = mean(C* > 5)        # C* = √(a*²+b*²)，源 Lab 采样（每 16 像素）

colored > 0.475 → 高饱和图（走**彩度优先** hi LUT）
否则            → 低饱和图（走强增黑 lo LUT）
```

- **为什么从 v 判据换过来（v5.13）**：v 要求「四色同时高 + K 不足」，对暗调彩图（B2A 给的 K 已高）和单通道饱和（CMY 不全高）会系统性判成"低饱和"。22 张有标签样本实测：旧判据错 **10 张**，新判据 **22/22 全对**。
- **实测分布**：低饱和组 colored **0.015~0.272**（中位 0.110）、高饱和组 **0.677~0.995**（中位 0.815），零错区间 0.272~0.677，阈值 0.475 居中。
- **好处**：只看源 Lab 的 a\*/b\*，**不需要 B2A**（省 ~30ms），且与 ICC/LUT 无关——换 ICC 重建 LUT 后阈值不用重标定。
- **同族 CMYK 源（E 方案）不参与分流**。

| 路径 | 目标函数 | K 策略 | LUT |
|---|---|---|---|
| 低饱和 | de 达标 → **TAC 最小** | 强增黑：0 → K_cap（93% 上限） | `lut_cyl_lo.npz`（柱坐标） |
| 高饱和 | **统一评分 S 最小**（v5.13x，见 §8） | **双向爬山搜 K**（起点 0.95/1.05·K_lo，硬界 0.9~1.1·K_lo）+ K 掺 K0 + 中性灰补 K（100%）+ TAC 映射 | `lut_cyl_hi.npz`（柱坐标） |

**两条路径的格点平滑强度（v5.10）**：

| 路径 | K 平滑 | CMY 平滑 |
|---|---|---|
| lo | 5³ σ=1.2 | 3³ σ=0.7 |
| hi | 7³ σ=1.8 | 5³ σ=1.0 |

- **口径统一（v4.1）**：扫描与处理都用**源 Lab**（CMYK 源 A2B / RGB 源 sRGB→Lab，16px 采样）；`load_image` 返回 `src_lab_samp`，`process_colors` 优先用它分流。**不要用 CMYK→RGB→sRGB Lab 重算口径**（两者差 20–40pp，会分错路径）。
- **LUT 格式（v5.13 出厂 = 柱坐标 L 120 × C_rel 65 × h 120）+ uint16 存储**：`lut_cyl_lo.npz` / `lut_cyl_hi.npz`（各 6.0/6.2 MB）。旧的均匀 Lab 立方体 LUT（`lut_lab_to_cmyk_129_*.npz`，193³/128³）保留作回退（环境变量 `KBOOST_LUT_UNIFORM=1` 启用）。柱坐标网格的 `Cg`/`hg` 是非均匀刻度（C_rel 幂刻度 q=1.3 + h 等弧长），**插值必须走 `lut_cyl.CylLut`**，不能当均匀网格处理。输入=曲线后 Lab、含 TAC≤330。**hi 依赖 lo 的 K**（K 扫描范围与中性灰补 K 都读 lo），必须 lo 先建、hi 后建。
- 构建：`python scripts/lut_cyl.py lo`（184 秒）/ `python scripts/lut_cyl.py hi`（479 秒）。**不要再用 `build_lut(193/128)`**——那是旧均匀网格路径，仅在需要对比/回退时用。

### 2.2 性能优化

| 优化 | 做法 |
|---|---|
| 分流/R2判断/回读de | **离散采样**（约 30 万点，不参与输出像素），省 ~10s/17.7MP |
| LUT 插值 | **线性索引**（base + 固定偏移 n²/n/1）+ **float32 全程** |
| **GPU 后端（v4.6）** | LUT 插值走 **PyTorch**（CUDA / ROCm 同一份代码；无 GPU 自动回退 numpy）。17.7MP **5.58s → 0.26s（21×）**，与 numpy 最大差 **1.8e-6**；端到端因其余阶段仍在 CPU，实测 **1.4–2.0×** |
| 曲线（v4.7） | PCHIP 改**一维查表**：24MP 3.82s → 0.15s，L* 误差 <1e-5 |
| 调度（v4.7） | **8 线程**；并行阈值 **30MP**；**12GB 内存预算**自动降并发（单张估 55 B/px）。10 张 130MP：**36s → 10.7s（3.5×）** |
| **v5.6 分流开销** | v 判据本身是几次乘除开方：CMYK 源几乎免费，RGB 源多一次采样 B2A **~30ms/30 万点**。相比 v5.5 省掉了 Cmax 查表和亮度权重（1.56ms），净增量可忽略 |
| **E 方案 ΔE 保险丝** | **全量 A2B，14MP 约 1.5s**——E 方案唯一的大开销，且**省不掉**（详见 §7 坑 #40） |

### 2.3 保护判据（仅 CMYK 源，v5.1 定稿）

```
v = max(0.93 - K, 0) · sqrt( (C-0.06)(M-0.06)(Y-0.06) )
```

| v | 处理 | 说明 |
|---|---|---|
| `< 0.01` | **原样保留原 CMYK** | 纯 K 线稿、单色高饱和、K 已很足的复合黑 |
| `0.01 ~ 0.014` | smoothstep 过渡混合 | 避免硬边 |
| `≥ 0.014` | 用 LUT 结果 | 三色都实打实有量的复合色，增黑降 TAC |

**为什么用这个形式**（三次迭代才定下来，详见 §7 坑 #33）：
- `max(0.93-K,0)`：K 已到上限的不再折腾
- 截断 **0.06**：某色低于 6% 视为「单色」，乘出来归零
- **开方**：放大「刚好超过 6%」的差值，让浅灰（C≈M≈Y≈25%）的 v 从 0.013 升到 0.067，不会被误判成「接近单色」
- `sqrt(a·b·c)` = `√a·√b·√c`，代码里只算一次开方

参数：`core.PURE_K_PROTECT / PROTECT_V / PK_BAND`。

### 2.4 E 方案（v5.4，仅「同族 ICC 的 CMYK 源」）

**为什么需要它**：分流是「没有原 K 时，用图级统计猜这张图该提多少黑」。同族 CMYK 源手里
有原 K，这个猜测就多余了，**而且必然比逐像素判断差**——一张图可能上半该提、下半已足，
任何图级阈值都会错一半。

**实测证据**（`F:\fdsgdgfdfg.jpg`，深蓝灰织物，原图 K 均值 71%、TAC 218%）：

| 区域 | 原图 K | 现状(hi LUT) | E 方案 |
|---|---|---|---|
| 0–25% | 62.6% | 40% | 78% |
| 25–50% | 68.2% | 46% | 75% |
| 50–75% | 74.4% | 47% | 74% |
| 75–100% | 78.8% | 69% | 79% |

- 这张图视觉低饱和，却被分流判成「高饱和」（`ratio=0.0855`）。根因是 `r=C*/Cmax` 在暗部
  坍缩：全图 L* 中位数 21.7、`Cmax` p5 只有 3.5，r 中位数 0.730、**p95 3.346（r>1 物理上
  不可能）**。→ 它被送进弱增黑 LUT，K 提升封顶 +10pp（v5.10 起 hi 改为彩度优先 + r 自适应 ΔK），而基数是 B2A 默认分色的 K=35.3%
  （Japan profile 的 B2A 几乎不用黑版），**+10pp 后 45.7%，比原图 66% 还低 20pp**。
- E 方案把同一像素 `(60,53,34,66)` 变成 **`(29,25,1,84)`**：K +18pp、TAC 214%→140%。

**做法**（三步，都在 `core.process_colors` 的 `use_e` 分支里）：

1. **固定低饱和 LUT**（强增黑），不看 `use_hi`。
2. **K 不倒退** `v = max(原K - LUT_K, 0)`：
   - `v = 0`（LUT 提K或持平）→ 用 LUT 结果
   - `v ≥ E_K_REGRESS_BAND(0.02)` → 完全保留原像素
   - 中间 smoothstep 过渡（避免硬边；实测 band 0.005→0.10 结果都不敏感）
3. **ΔE 保险丝**：回读 ΔE，`> E_DE_FUSE(1.5)` 的像素回退原分色。同族下回退 ΔE≈0。

**前提是「同族」**：源 ICC 与目标 Japan 的 A2B 一致时，保留原 CMYK 数字颜色不变。
异族（SWOP 与 Japan 差 3.4–4.5）保留就会跨 profile 变色，所以只能走原分流路线——
实测 p78（SWOP）强行走 E 方案 ΔE 1.918、**30.24% 像素超 1.5**。

**回归（v5.4，5 张 CMYK 源）**：

| 文件 | A2B 同族度 | 路线 | K% 原→新 | TAC% 原→新 | ΔE 均 | ΔE>1.5 |
|---|---|---|---|---|---|---|
| fdsgdgfdfg | 0.000 | **E** | 71.0→**76.5** | 218→**200** | **0.311** | 0.00% |
| AW0011 | 0.000 | **E** | 6.5→6.7 | 33→33 | 0.080 | 0.00% |
| p3 | 0.000 | **E** | 23.5→**49.2** | 195→**154** | 0.505 | 0.00% |
| p5a | 3.374 | 分流 lo | 3.4→36.6 | 79→48 | 0.660 | 0.57% |
| p78 | 3.374 | 分流 hi | 58.8→51.1 | 257→255 | 0.673 | 1.59% |

p5a/p78 保持原路线，数值与 v5.3 一致（未受改动影响）。

---

## 3. 参数（当前默认）

| 项 | 值 |
|---|---|
| 目标 profile | `JapanColor2001Coated.icc`（skills/scripts/ 内自带） |
| 前噪点（v5.9） | **除 E 方案外全加**：RGB 源 16bit 域 ±0.3%（`NOISE_LEVEL=0.003`）；CMYK 异族 Lab 域 ±0.3（`NOISE_LAB=0.3`）；E 方案（同族）**不加**。seed 固定 |
| 提亮（v5.12） | RGB 域加性分段映射（三通道同加）：锚点 = 该图 `Lmin8per`，`[锚点, 40] → [12, 40]`，锚点 ≥12 不提亮；`LIFT_PCT=8 / LIFT_FLOOR=12 / LIFT_TOP=40`（单次加性，不迭代）；**仅 RGB 源**；总开关 `RGB_ADD_CURVE`，`LIFT_MODE='legacy'` 可回退 v5.7 静态鼓包 |
| 分色意图 | 相对色度（INTENT_REL，无 BPC） |
| 首选转换 | **lo 193³ / hi 128³** + uint16（hi 128³ 实测 1068 秒；查表插值与网格无关，17.7MP GPU 0.26s） |
| **格点平滑（v5.10）** | lo = K 5³σ1.2 / CMY 3³σ0.7；hi = K 7³σ1.8 / CMY 5³σ1.0。**作用在 LUT 的 (L,a,b) 格点，不是图像像素** |
| **hi 目标函数（v5.13x）** | `S = 5(Δh/10)² + 0.4(ΔC/30)² + 0.5(1−K)² + (ΔL/20)²` 最小；K 用双向爬山（起点 0.95/1.05·K_lo，硬界 0.9~1.1·K_lo，步长 1% 起减半） |
| **hi 中性灰补 K（v5.11）** | 低饱和 + 中等亮度区掺入 lo 的 K：`mix=0.80`、`r_full=0.08`/`r_max=0.22`、`L_lo=20`/`L_hi=70`/`fade=8`。**放在 K 格点平滑之前**（被稀释到 ~68% 是有意取舍，挪到之后 ΔE 会升到 1.5~2.0） |
| **CMYK 源取 Lab** | **源 ICC 的 A2B 直读**（`_cmyk_lab_full`），**不走 RGB**；14MP 省 1.6s（2.48s→0.89s），少掉 0.3 ΔE 量化损失。KBooster 按「线程 + ICC」缓存 |
| 备用转换 | 逐像素增黑求解（慢但精确，对照/验证用） |
| 保色求解 | 固定 K 反解 CMY，牛顿+准牛顿；容差 ΔE76≤1.0；`solve_iters=8, jac_every=2` |
| 暗部 K 提升 | `k_hi = min(k_pure×0.98, 0.93)`，K 上限 **93%** |
| **分流判据（v5.13）** | `colored = mean(C* > 5)`，**> 0.475 判高饱和**（彩度优先）。只看源 Lab 的 a*/b*，不需要 B2A，与 ICC/LUT 无关；22 张有标签样本全对 |
| 低饱和判据（LUT 构建口径） | 相对色域饱和度 `r = C*/Cmax(L,h)`，w 在 r 0.15→0.75 平滑过渡 —— **v5.6 起只服务 LUT 内部的 K 策略，不再参与分流** |
| Cmax 表 | `scripts/cmax_japan_51x60.npz`（10 KB，`build_cmax.py` 用 CMYK 立方体表面 551k 点云生成）—— 只服务 LUT 构建与 R2 |
| 亮部 K 衰减 | L*≤85 正常；85→90 线性淡出；**L*≥90 完全不提升** |
| 高饱和保护 | r>0.6 时 K 目标=原分色 K（不提升） |
| 高饱和路径 | **K 提升 ≤ +10pp**（k_boost_max=0.10） |
| **E 方案（v5.4）** | **同族 CMYK 源**：固定 lo LUT + 逐像素「K 不倒退」+ ΔE 保险丝；**不看分流** |
| E 同族阈值 | `E_ICC_FAMILY_TOL = 1.0`（源 ICC 与 Japan 的 A2B 中位差，625 点网格，按 ICC md5 缓存） |
| E 不倒退带宽 | `E_K_REGRESS_BAND = 0.02`（LUT 把 K 降超过 2pp 即完全保留原像素） |
| E ΔE 保险丝 | `E_DE_FUSE = 1.5`（回读超标即回退原分色；同族下回退 ΔE≈0） |
| 分流阈值 | `SPLIT_THRESHOLD = 0.475`（彩色面积占比 C*>5；GUI 可改，批量时锁定）；**v5.4 起仅对 RGB 源与异族 CMYK 源生效**（同族走 E 方案） |
| TAC | ≤**330%**（超限只压 CMY 保 K） |
| 抖动 | 16 位域 Bayer 8×8，再 `/257` 降 8 位（被保护像素不抖） |
| **保护判据** | `v = max(0.93-K,0)·√((C-.06)(M-.06)(Y-.06))`；`v<0.01` 保留原 CMYK，过渡带 0.004（仅 CMYK 源） |
| 输出 | 无透明 → JPEG q100 4:4:4 + Japan ICC；有透明 → CMYK+透明 PSD（**内置 psdwrite，不启动 Photoshop**） |
| **调度** | **8 线程**；并行阈值 **30MP**；**12GB 内存预算**自动降并发；全程 **float32**（15MP 单张峰值 ~0.8GB） |

---

## 4. 业务规则

### 4.1 透明处理

1. **透明 PNG**：任何透明像素（alpha<250）→ 透明 PSD 输出
2. **PSD/TIF 带 alpha**：保留 alpha 走透明 PSD 输出（不白底压平，见 §7 坑 #22）
3. 不透明的图一律输出 CMYK JPG（q100 4:4:4）

### 4.2 高色域风险（R2）—— **v5.2 起默认关闭**

`core.py` 顶部 `R2_ENABLE = False`。色域外交给 Japan B2A 自带的 roll-off 软压缩，不再做半压缩。

**为什么关**（2026-12 实测：11 个超色域色 + 3 条色相 C 扫描）：

1. **数学上压不进色域**：`Cc = Cmax + (C0-Cmax)*k`，只要 `C0 > Cmax`，`Cc` 恒 `> Cmax`。压完仍在色域外，下游 B2A 照旧软压缩 → **等于在软压缩之上再压一遍**。
2. **实测就是降饱和**：平均 C\* 55.3 → 47.0；绿方向 C=140 时 64.7 → 48.4（少 16）；黄（L\*=88）92.3 → 83.2；sRGB 纯黄 90.7 → 57.1。
3. **它还会"美化"验收数字**：`process_colors` 返回的 ΔE 是对 `lab_c` 算的，而 R2 开时 `lab_c` 是**压缩后的目标**——拿被挪过的靶子打。纯绿实测 off=50.94 / on=23.63。**关掉后 ΔE 数字变大是对的，不要拿开 R2 时的基线当验收标准。**
4. **`Cmax` 表本身低估色域**：`_cmax_at` 用的是"分色往返误差<1.2"口径，不是可印边界。绿 L\*=50 估 37.8、实测能印到 >64.7；黄 L\*=88 估 65.6、实测 92.3。这使 R2 过早启动，也让分流判据 `r = C*/Cmax` 系统性偏大（→ 绿/黄物体易被误判成高饱和走弱增黑）。

**要恢复**：`R2_ENABLE = True`（k=0.5 写死在调用处）。但恢复前先修 `_cmax_at`，否则仍是压两遍。

**正确的压缩形态（尚未实现）**：knee——起点用真实边界，**终点必须落在边界上**：
```
C ≤ 0.9·Cmax_real             → 不动
0.9·Cmax_real < C ≤ Cmax_real → 平滑压到边界内
C > Cmax_real                 → 落到 Cmax_real
```

### 4.3 提亮（v5.12：按图定锚点的分段映射，仍在 RGB 域做加性）

- **只对 RGB 源应用**；**原文件是 CMYK 模式（TIF / PSD / CMYK JPG）时跳过**
- **判据与目标**：取这张图的 **Lmin8per**（最暗 8% 像素里最亮的那个 L\*）作锚点，把区间
  `[Lmin8per, L*40]` 线性映射到 `[floor, L*40]`，`L ≤ Lmin8per` 压到 floor；`L ≥ 40` 完全不动。

```
floor = 目标 profile 的最低可印亮度。Japan 2001 Coated 实测 = L* 12.0
        （L*12.0 → TAC 326 / de 0.15 可达；11.5 → de 0.66；11.0 → de 1.66）
L' = floor                                             , L ≤ anchor
L' = floor + (L − anchor)·(40 − floor)/(40 − anchor)     , anchor < L < 40
L' = L                                                 , L ≥ 40
```
- **锚点守卫**：`anchor ≥ floor` 时**不提亮**（这张图暗部本来就能印）。实测 Marilyn（锚点 24.2）
  硬套映射会让 Lmin1 从 11.9 掉到 11.8、`L*<12` 占比从 1.0% 涨到 3.8%——反而把阴影拖暗。
- **为什么锚点用 8% 而不是 1%**：1% 只反映「极端尾巴」（DK 0.177 / otto 0.548），对采样和噪声敏感；
  8% 才代表「这片暗部整体」的位置。两者在这类图上差 1–2 个 L\*，8% 稳得多。
- **实现仍是加性**：`delta = gray(L') − gray(L)`，同一个 delta 加给 R/G/B（`gray()` = 中性灰的码值），
  所以**色相不动**、饱和度只轻微下降（v5.7 测过 −19%，Lab 曲线是 −29%）。所以「提亮」不会出现
  单通道截断造成的偏色。
- **只做一次加性修正，不迭代（已固化，没有迭代开关）**：加性增量按中性灰反解，彩色像素加完后 L\* 不会正好落在目标上——实测残差
  **均 0.13 L\*、p99 0.34**；第二次只把 max 从 1.52 压到 0.47，却要多算一遍全图 L\*
  （15MP：3.6s→7.0s），且二次量化让平均误差微升到 0.176。2026-12-03 用户确认残差可接受，代码里已删掉这个开关。
- **实测（提亮前 → 后）**：

| 图 | 锚点 Lmin8per | Lmin8per 后 | L\* 中位 | `L*<12` 占比 |
|---|---|---|---|---|
| DK.jpg | 0.98 | **12.08** | 3.7 → 14.0 | 86.6% → **4.7%** |
| otto_scene1 | 2.33 | **12.16** | 23.8 → 27.8 | 31.9% → **4.5%** |
| p09_Plumes | 5.17 | **12.21** | 20.0 → 23.9 | 24.9% → **4.3%** |
| Marilyn（守卫拦住） | 24.18 | 24.21 | 49.5 → 49.5 | 1.0% → 1.0% |

- **已知代价（2026-12-02 用户确认可接受）**：整段线性压缩（增益 ≈ (40−12)/(40−anchor)），
  中调会一起被抬亮。DK 抬 10.3 L\*、otto 3.9 L\*、p09 3.9 L\*；暗部局部对比度保留 72–77%，
  锚点以下（被压到 floor 的那段）只剩 47–55%——那段本来也印不出来。
- 开关：`core.RGB_ADD_CURVE`（总开关）、`pipeline.LIFT_MODE`（`anchor` / `legacy` 静态鼓包对照）、
  `LIFT_PCT / LIFT_FLOOR / LIFT_TOP`（没有迭代开关）。
- **旧方案（v5.7，保留为 `LIFT_MODE='legacy'`）**：静态 PCHIP `(0,8)(15,23)(40,40)(100,100)`
  换算的加性鼓包（L\*=0 → +23.5 码值，L\*≥40 → 0）。它的问题是把码值 0–5 整段抬到 24，
  最暗 1% 的跨度只剩 0.4 L\*，而可印下限是 L\*12，所以暗部照样印不出来（见 §7 坑 #43）。

### 4.4 K 策略（LUT 构建口径）

```
k_pure = 纯K亮度曲线反解(L)
k_hi   = min(k_pure × 0.98, 0.93)
r      = C* / Cmax(L,h)                     # 相对色域饱和度
w      = smoothstep((r - 0.15) / (0.75 - 0.15))
k_lift = k_hi × (1-w) + k_orig × w
fade   = smoothstep((90 - L) / 5)           # 亮部衰减
k_t    = k_orig + (k_lift - k_orig) × fade
[高饱和路径] k_t = k_orig + min(k_t - k_orig, 0.10)
```

- 低相对饱和：纯 K 化（K 提升，CMY 只做色相修正）
- 高相对饱和（r>0.6）：K 保持原分色（不污染高饱和彩色）
- 亮部（L>85）：K 提升逐渐消失，L≥90 完全不提升

### 4.5 为什么不做极致 GCR（TAC 最小化）

**实验事实**：对每个 Lab 点扫描 `k_t`、取「de 达标且 TAC 最小」的解，效果非常诱人——

| 颜色 | 当前公式 | 扫描 TAC 最小 |
|---|---|---|
| 深蓝 #011c4b | K17.7% TAC256% CMY=(100,100,38) | **K58% TAC237% CMY=(99,80,0)** |
| 中灰 L50 | K68% TAC77% CMY=(4,2,3) | **K70% TAC70% CMY=(0,0,0)** |
| 浅灰 L75 | K38.4% TAC42% | **K40% TAC40% CMY=(0,0,0)** |

深蓝的 Y 直接归零、中性灰变纯 K、TAC 全面下降。**但印刷行业默认用「中等 GCR」，不用最大 GCR（Maximum Black）**——因为 TAC 只优化一个维度，代价落在印刷的其他维度上：

1. **浅色区颗粒感**：黑网点在白纸上的对比度远高于 CMY 网点，"A black dot on white paper has more contrast regardless of the size of the dot"。100% GCR 时中性灰只剩黑版，AM 加网下网点玫瑰斑消失、黑网点凸显。见 [ONYX Black Generation Guide](https://help.onyxgfx.com/24/Thrive/Content/Resources/UserGuides/legacy_profiling_guide.pdf)、[ICC Profile-Driven Adaptive GCR (IS&T)](https://library.imaging.org/admin/apis/public/api/ist/website/downloadArticle/cic/33/1/14)。
2. **套印不准时物体边缘出白线**："100% GCR may create problems such as a white line around an object if the registration on the press is not perfect." 见 [Sun Chemical Press Doctor](https://www.sunchemical.com/download/press-doctor/)。
3. **达不到最大密度**："Without some Y, M, and C, the D_MAX of the paper-toner combination cannot be achieved."——纯 K 实地密度低于四色叠印，暗部会偏灰。见 [US20120114362A1](https://patentimages.storage.googleapis.com/6e/25/51/41240e9f9e3ca9/US20120114362A1.pdf)。
4. **肤色等特定色渲染差**："the rendering of skin tones is often unsatisfactory with this solution"。见 [EP1478170A1](https://patentimages.storage.googleapis.com/30/01/76/ee73640fdbc26a/EP1478170A1.pdf)。
5. **灰平衡难机台调校**：图里同时存在「纯K的灰」和「CMY的灰」，调墨键时两者反应不同，没法统一调色。见 [FOGRA PSD Handbook](https://fogra.org/fileadmin/files/3_zertifizieren/digitaldruck/psd/fogra-psd-handbuchscreen-2018-en.pdf)。
6. **厂家明确建议中等**："Moderate or Medium usually produces best results and smoothness"（ONYX）；Fiery 还明确警告 "Do not set Black Generation to 100% if maximum black ink is also set to 100%"。见 [Fiery Color Profiler Suite](https://help.fiery.com/cps/5.8/en-us/Fiery_Color_Profiler_Suite.pdf)。

**我们的实测也能对上其中四条**：高 GCR 色域收缩（鲜红 de 19.75 无解、棕 15.60）、暗部闭合（深蓝 k_t=93% 时 de 22.2）、浅色颗粒（正是 K_cap 要解决的）、套印白线（v 判据与 K_cap 的动机）。

**结论**：不要把 TAC 最小化推到极限。现有的 **v 判据（保护纯K）** 和 **K_cap（浅灰掺CMY）** 本质上是在给「最大 GCR」打补丁，主动避开上述坑。这是有意的取舍，不是保守。

### 4.6 F 方案：木色保护（**已固化，默认关闭，待构建**）

**问题**：TAC 最小化会**把木色的青版清零**——浅木/卡其/秘鲁/柚木的 C 全部变成 0~1%，K 涨到 25~60%。而行业经验恰恰相反：海德堡 [Prinect 演示](https://prinect-anwendertage.org/wp-content/uploads/2023/06/IPUD-2014-WS-29-ColorToolbox-2015.pdf) 明确写「降低 K+GCR 改善肤色**和家具(wood)**」；[三菱技术资料](http://www.mitsubishi-paper.com/documents/PRINT_2009_3-4_35-36.pdf) 给的传统棕色分色是 **40%C + 70%M + 60%Y**。

**参数**（`lut_cmyk.py`，`WOOD_F_ENABLE=False` 待启用）：

```python
WOOD_F_CENTERS = ((75.23, 6.95, 24.67),    # 浅木 #D2B48C
                  (62.25, 23.96, 48.40))   # 秘鲁 #CD853F
WOOD_F_SIG = (18.0, 12.0, 16.0)            # 高斯宽度 (L, a, b)
WOOD_F_STRENGTH = 0.25                     # K 最多乘 0.75
# bump = 1 − Π(1 − exp(−[(ΔL/18)²+(Δa/12)²+(Δb/16)²]))
# k_final = k_lut × (1 − 0.25 × bump)，然后重解 CMY
```

多个鼓包用 `1−Π(1−bump_i)` 取并集（概率式），处处连续、值域 [0,1%，避免 `max()` 的导数突变。

**验证数据**（对当前扫描法 LUT 单点后处理）：

| 木色 | bump | 改前 | 改后 | C | de |
|---|---|---|---|---|---|
| 浅木 #D2B48C | **1.00** | C0 M21 Y39 K25 | **C6** M24 Y41 K19 | +6 | 0.48→**0.00** |
| 卡其 #C3B091 | 0.78 | C0 M14 Y31 K33 | **C7** M19 Y35 K27 | +7 | 0.46→0.01 |
| 秘鲁 #CD853F | **1.00** | C1 M49 Y78 K23 | **C7** M52 Y81 K17 | +6 | 0.29→**0.00** |
| **柚木 #C88141** | **0.96** | C1 M50 Y76 K26 | **C8** M52 Y79 K20 | +7 | 0.22→**0.00** |
| 樱桃 #A0522D | 0.15 | C2 M67 Y83 K45 | C5 M68 Y84 K43 | +3 | 0.14→0.06 |
| 橡木 #8B7355 | 0.14 | C1 M25 Y46 K59 | C5 M27 Y47 K57 | +4 | 0.23→0.04 |
| 胡桃/深棕/棕红 | ≤0.12 | 基本不变 | | | |

**非木色影响**：最大 bump = **0.119**（卡其绿），中性灰 0.016、浅灰 0.041、天蓝/深蓝/鲜红/鲜绿/灰蓝/橄榄 全部 ≈0.000。

**注意**：
- 「柚木」没有独立鼓包，但被秘鲁鼓包覆盖到 bump=0.96（两点仅差 ΔL=1.6、Δb=2.8），效果与三鼓包方案相同——**这是去冗后的结果，不是遗漏**。
- 曾试过「三色平均中心单鼓包」：浅木 bump 只有 0.11（三点分布太散，中心被柚木/秘鲁主导），故改为独立鼓包。
- 曾试过加宽到 σ=(22,16,21)/(26,19,24)：木色覆盖更全，但卡其绿 bump 涨到 0.30/0.46，会误伤非木色。
- 棕红 #8B4513 的 de 3.57→3.85 略恶化（超色域色，任何处理都救不了）。
- **构建后必须重跑 F 盘回归**——木色区 TAC 会上升（如橡木 131→137、樱桃 197→200）。

---

## 5. 脚本与用法

```
skills/k-boost-cmyk/
├── SKILL.md
├── REFERENCE_2027Supplement.md      # 2027 Supplement 项目记录
├── app.py                           # 独立 GUI（拖放/输出设置/进度/日志）
├── standard_run.py                  # **标准流程入口**（参数固化，一条命令跑完）
├── core.py                          # 处理核心（读图/透明/分流/处理/输出）
└── scripts/
    ├── lcms16.py                    # lcms2 ctypes 封装（16 位变换）
    ├── kboost.py                    # 曲线/K策略/精确求解/抖动
    ├── pipeline.py                  # PCHIP 曲线 + R2 色域压缩 + Cmax 查表（原 batch_all_formats 工具部分）
    ├── lut_cmyk.py                  # LUT 构建（lo 193³ / hi 128³）+ 三线性插值（float32+线性索引）
    ├── lut_backend.py               # 插值后端：PyTorch(GPU) 优先，numpy 回退（自动探测设备）
    ├── psdwrite.py                  # 内置 PSD 写入器（CMYK+透明图层，不启动 PS）
    ├── psdread.py                   # 内置 PSD 读取器（直读合成图，不启动 PS、不合成图层）
    ├── lut_cyl.py                   # 柱坐标 LUT：构建 build_cyl() + 插值 CylLut（v5.13 出厂）
    ├── lut_cyl_lo.npz               # 低饱和路径 LUT（柱坐标 120×65×120，6.0 MB）
    ├── lut_cyl_hi.npz               # 高饱和路径 LUT（柱坐标 120×65×120，6.2 MB）
    ├── lut_lab_to_cmyk_129_nocurve.npz     # 【回退】低饱和均匀网格 LUT（193³，32.8 MB）
    ├── lut_lab_to_cmyk_129_nocurve_hi.npz  # 高饱和路径 LUT（彩度优先 + r自适应ΔK + 中性灰补K，128³，8.7 MB）
    └── JapanColor2001Coated.icc     # 目标印刷 profile
```

> 重建 LUT（出厂配置，**lo 先建、hi 后建**；hi 要读 lo 的 K）：
> ```python
> import lut_cmyk as L
> L.build_lut(193, smooth=1, k_boost_max=None)          # lo，约 22 分钟
> L.build_lut(128, smooth=1, k_boost_max=0.10)          # hi，实测 1068 秒
> ```
> 只改了 hi 侧参数（如 `neutral_k_mix`）可以只跑第二行；**改了 lo 必须两条都跑**，否则 hi 掺的是旧 K。

> 单一入口：**只用 `core.py` / `app.py` / `standard_run.py`**。旧批处理模板 `batch_all_formats.py`（扫描+排除清单+mp.Pool）已于 2026-12-01 删除，仅把三个纯工具函数（`apply_curve` / `partial_compress` / `init_worker`）抽进 `pipeline.py`。
> exe **可以打包**（§5.1.1），纯 CPU 版 66MB；但日常用脚本更省事（GPU 直接走系统 torch）。

### 5.1 独立程序（不依赖 Photoshop 处理，输出 PSD 用内置写入器）

- `python app.py`：GUI——左边拖放文件/文件夹（PNG/JPG/JPEG/TIF/PSD）+ 路径栏 + **彩色面积占比阈值输入框**（默认 48%，批量运行时锁定）；右边输出目录、**低饱和前缀 / 高饱和前缀分开填**、进度与日志
- 命令行：`python app.py <输出目录> <低饱和前缀> <文件/文件夹...>`，环境变量 `KBOOST_PREFIX_HI`（高饱和前缀）、`KBOOST_THR`（阈值百分数）、`KBOOST_NO_GPU=1`（强制 CPU）
- **输出规则**：有透明 → **CMYK+透明 PSD**（内置 `psdwrite.py` 写入，**不经 Photoshop**）；无透明 → **CMYK JPG**（q100 4:4:4 + Japan ICC）。文件按 `use_hi` 自动选低/高饱和前缀
- **8bit 输出**：`core._dither8()` 做 Bayer 8×8 抖动后再降 8 位（v4.8 才真正接上，之前是直接 round）
- **PSD 写入器**：1 个普通图层（通道 id = -1 alpha + 0/1/2/3 CMYK），RLE 逐行自适应，写 Japan ICC（1039）与分辨率（1005）；16MP 约 0.55s
- **CMYK 模式 PSD 输入**：**内置读取器 `psdread.py` 直读 PSD 自带的合成图**（Image Data 段），与 PS flatten 逐像素相同（ΔE=0），不启 PS、不合成图层。带 alpha 的 PSD 保留 alpha 走透明输出
- 依赖：tkinterdnd2、psd-tools、Pillow、numpy、lcms2 DLL（**不需要 torch / pytoshop**）。**sRGB 源 profile 与 Japan 目标 ICC 都随程序自带**：`scripts/sRGB Color Space Profile.icm` + `scripts/JapanColor2001Coated.icc`，`kboost.SRGB_PATH` 本地优先、找不到才回退系统色彩目录

### 5.1.1 打包纯 CPU exe（~52MB，不含 torch）

**仓库里已有 spec，直接复用，不要手敲命令行**（手敲容易漏 datas）：

```bat
cd "<本技能目录>"
python -m PyInstaller --noconfirm --clean "提黑保色转CMYK.spec"
```

产物：`dist\提黑保色转CMYK.exe`（onefile + windowed + UPX，**51.6MB**）。

**打包内容（spec 的 datas/binaries，一个都不能少）**：

| 文件 | 落点 | 作用 |
|---|---|---|
| `scripts\JapanColor2001Coated.icc` | scripts | 目标 ICC；不光是分色，输出 JPG/PSD 要把它嵌进去 |
| `scripts\sRGB Color Space Profile.icm` | scripts | 源侧 sRGB 工作空间；**自带后 exe 不再依赖 `C:\Windows\...\color\`** |
| `scripts\lut_cyl_lo.npz` / `lut_cyl_hi.npz` | scripts | v5.13 柱坐标 LUT（各 6.0/6.3MB），出厂唯一 LUT |
| `scripts\cmax_japan_51x60.npz` | scripts | 色域边界表，**缺了会静默劣化**（见坑 1） |
| `scripts\liblcms2-2.dll` | scripts | lcms2 运行时 |
| `tkinterdnd2`（collect_all） | — | 拖放 |

旧 `lut_lab_to_cmyk_129_nocurve*.npz`（共 44MB）**不再打包**：v5.13 起运行时默认读柱坐标 LUT；只有显式设 `KBOOST_LUT_UNIFORM=1` 才用旧表，exe 里不需要这个回退，省下的 44MB 让体积从 105MB 降到 52MB。

- **`--paths scripts` + 一组 `--hidden-import` 是必须的**：`core.py` 用 `sys.path.insert` 动态导入 `scripts/` 下的模块，PyInstaller 静态分析看不到，漏了就是 `ModuleNotFoundError: No module named 'lcms16'`。`lut_cyl` 是 `_load_lut()` 里动态 import 的，同样要列进 hiddenimports。
- 纯 CPU 版 **不要** 打包 torch：带上就是 4.36GB（cudnn/cublas/cufft 约 2.2GB 完全用不到）。exe 里 `lut_backend` 自动退化为 numpy。
- spec 的 `excludes` 要保留 `torch/cupy/cv2/scipy/...`。**但 cv2 被排除后台阶软化没有 cv2 分支**——`core._step_soften` 现在有第三条 Pillow 回退（见 5.1.2），不要再依赖 cv2。

### 5.1.2 打包后必须验收（否则会打出「能跑但结果不对」的 exe）

exe 的 GUI 能开 ≠ 分色正确。**每次重打包都用标准样本跑一遍 CLI 并核对 ΔE**：

```powershell
$exe = "dist\提黑保色转CMYK.exe"
$env:KBOOST_PREFIX_HI = 'HI_'
$files = @('F:\饱和度分流文件夹\高饱和\1.jpg','F:\饱和度分流文件夹\高饱和\3.jpg',
           'F:\饱和度分流文件夹\低饱和\18_key-west.jpg','F:\饱和度分流文件夹\低饱和\11_plumes.jpg')
Start-Process -FilePath $exe -ArgumentList (@('.\_verify','LO_') + $files) -Wait
Get-Content .\_verify\_cmyk_app_log.txt -Encoding UTF8
```

**验收锚点（标准流程，噪点+抖动开）**：1.jpg **3.71** / 3.jpg **4.26** / 18_key-west **0.25** / 11_plumes **0.24**。
偏差超过 ±0.05 就是打包丢资源了，别交付。

**坑（2026-12-04 实测踩过）**：

1. **`__file__` 只到 `_MEIPASS`，datas 在 `_MEIPASS/scripts/`**。`kboost.py` 原来用 `dirname(__file__) + 'cmax_japan_51x60.npz'` 找色域表，打包后找不到 → **静默回退旧二分法**（端点 Cmax 差 267 倍）→ 分色 ΔE 从 3.71 **劣化到 8.10**，而日志一切正常、只有 ΔE 难看。修法：`kboost._find_data()` 按 `[here, here/scripts, _MEIPASS, _MEIPASS/scripts, exe目录, exe目录/scripts]` 依次找；`lcms16._dll_candidates()` 早就这么做，新加的资源文件照抄这个模式。
2. **exe 里没有 torch 也没有 cv2**，`_step_soften` 的两条 GPU/CPU 分支全废 → 台阶软化静默失效（ΔE 看不出，但出图会有台阶）。已加**第三条 Pillow 回退**（`ImageFilter.GaussianBlur` 对 float32 单通道，C 实现，16MP 约 1s）。与 cv2 路径的 ΔE 差 <0.02。
3. **exe 里不要指望系统色彩目录**：源侧 sRGB 工作空间已自带（`scripts\sRGB Color Space Profile.icm`，与 `C:\Windows\...` 的同名文件 md5 一致），`SRGB_PATH` 本地优先、找不到才回退系统路径。
4. **验证 GUI 时 onefile 有两个同名进程**：父进程是解包引导（`MainWindowHandle=0`、约 7MB），真正的窗口在子进程（约 115MB）。只按 `Start-Process` 返回的 PID 查 `MainWindowTitle` 会误判「GUI 没起来」。
5. **旧 129³ LUT 没打包**：exe 里设 `KBOOST_LUT_UNIFORM=1` 会因文件缺失而崩。这是刻意的（省 44MB），不要为了兼容再塞回去。


### 5.2 关键调用

```python
import core
r = core.process_file(src, outdir, prefix)                              # 单张
res = core.process_files_parallel(files, outdir, 'CMYK_')               # 批量（自动分流+并行）
res = core.process_files_parallel(files, outdir, 'LOW_', prefix_hi='HI_', low_sat_ratio=0.475)
# r: dict(ok, out, transparent, de_mean, de_max, ratio, use_hi, use_e, icc_family, warns)
#   use_e=True 表示走了 E 方案（同族 CMYK 源）；icc_family 是源 ICC 与 Japan 的 A2B 中位差
#   注意 use_hi 仍按分流计算（v5.4 起只影响 output 前缀与报告，E 方案不用它选 LUT）
# 注意 use_ps 已废弃（PS 只在透明 PSD 写入器异常时做回退）
```

### 5.3 依赖

- Python：DSH bundled Python（numpy、Pillow、psd-tools、tifffile；可选 **torch**，有 GPU 时装，CUDA/ROCm 均可；可选 **tkinterdnd2**，只有 GUI 需要）
- **强制 CPU**：环境变量 `KBOOST_NO_GPU=1`（对照测试、显存不足、驱动异常时用）
- lcms2 DLL：`scripts/liblcms2-2.dll`（打包自带），开发环境回退到 `D:\program files\GIMP 3\bin\liblcms2-2.dll` / CorelDRAW / 剪映
- Photoshop：**只在两个回退路径用到**——PSD 读取器失败时用 psd-tools、透明 PSD 写入器异常时用 PS 脚本。正常流程 **PS 进程始终为 0**
- sRGB profile：`C:\Windows\System32\spool\drivers\color\sRGB Color Space Profile.icm`

---

## 6. 已验证数据

| 指标 | 结果 |
|---|---|
| 247 张图（2026-11 项目） | ΔE mean 0.180 / p95 0.350 / **max 1.21**；0 张超 1.5 |
| TAC | 均值 123% → **78%**（降 45pp），最大 330.0% |
| K | 均值 9.5% → **40.9%**（+31.4pp），最大 93% |
| 透明胶囊（NEW.png） | ΔE 0.84 / 0.98 |
| CMYK PSD（p.78，psdread 直读） | ΔE 0.69 / 2.71；与 PS 拼合 TIFF 像素差 **0** |
| 高饱和路径（p3.tif CMYK 源） | ΔE 0.70 / 1.99，ratio 45.2% |
| 高饱和路径（4122312_B_lut） | ΔE 0.59 / 2.79 |
| 高饱和路径（AW0090 暖光 15.8MP，RGB） | ΔE 1.78 / 33.06（色域外多，LUT 边界误差） |
| **v5.1 四张 CMYK 源**（保护判据生效） | p5a TAC **−31.0**（ΔE 0.70）；p78 −2.1（0.68）；p3 −5.5（0.62）；fdsgdgfdfg **+30.4**（1.52，受 K 策略限制） |
| 纯 K 线稿（C0M0Y0K100） | 保护后 **100% 保留**，TAC 100% |
| 性能（17.7MP RGB） | 全流程 11.1s（CPU）/ GPU 插值 0.26s |
| 批量（10 张 130MP，8 线程+GPU） | **10.7s**，峰值 7.0GB |
| 批次（2026-12，Links 72 个高饱和文件） | 72/72 完成（63 首跑 + 9 透明补跑） |

---

## 7. 已知坑（血泪）

1. **PIL 读 PSD 会通道错位**：PIL 的 PSD 插件在复杂文件上解析错位。现行顺序是 `psdread.py` 直读 Image Data 段（#21）→ 失败才回退 psd-tools → 再失败才 PS 拼合。**不要默认走 PS**。
2. **lcms 的 `cmsOpenProfileFromFile` 在 Windows 用 ANSI 编码**：中文路径打不开，临时 ICC 一律写系统临时目录（ASCII）。
3. **CMYK JPEG 的 YCCK**：libjpeg 对 CMYK 默认 YCCK 有损转换，q97 会超 ΔE；**必须 q100 4:4:4**。
4. **PowerShell 5.1 读 .ps1 需要 UTF-8 BOM**；路径用单引号，不要内嵌双引号。
5. **`scan_all_formats.csv` / `links_scan.csv` 是旧批处理的产物**：整图「K 均值>50% 就跳过」的规则随 `batch_all_formats.py` 一起删除了（现在用像素级判据 §2.3）。这两个 CSV 不再参与主流程。
6. **PSD 拼合后白底**：Flatten 会把透明填白；判断“合并后是否仍有透明”必须用 psd-tools composite 检查。
7. **LUT 平滑不能用 `np.roll`**：环绕会让 L=100（白）与 L=0（黑）相邻被污染（白点变灰、透明/白底图 ΔE 飙到 20+）；必须 edge padding。
8. **`pytoshop` 写的 PSD 和 Photoshop 不兼容**（PS 打开错色/透明丢失）——**已弃用**，透明 PSD 一律用 PS 脚本（TIF+alpha PNG → 建通道→载入选区→反选清除→存 PSD）。
9. **PS 调用要全局锁 + 不缓存失败**：`_ps_available` 用快检（查进程/注册表，10s，不启动 PS）；`save_psd` 的 PS 调用加 `_PS_LOCK` 串行，超时 120s，失败清理 PS 实例。否则并发会堆积 PS 实例、整批透明图失败。
10. **分流口径必须统一**：扫描与处理都用**源 Lab**（CMYK 源 A2B / RGB 源 sRGB→Lab）；用 CMYK→RGB→sRGB Lab 重算会差 20–40pp（例如 p3.tif 扫描 45% 会被算成 >70% 判成低饱和）。`load_image` 返回 `src_lab_samp` 供分流。
11. **LUT 输入必须是「提亮后的 Lab」**：NPZ 无曲线版。**v5.7 起 RGB 源的提亮改在 RGB 域做（三通道加同一鼓包）**，转 Lab 后本身就是提亮后的 Lab——`core.process_colors` 里已改成 `lab_c = lab0`，**不要再调 `apply_curve`**，否则会重复提亮。`RGB_ADD_CURVE=False` 时才回退旧路径。
12. **LUT 混合修正已移除**（v4.2）：纯 LUT 精度已足够（修复白点污染后 max 2.7 级别），不再做 de>5 局部精确修正。
13. **精确路线（备用）的 fallback**：连续降 K + 回退原分色，真实 ΔE 统计；若 fallback >0.5% 说明参数被改坏。
14. **`kboost.process` 的默认 r_low/r_high（0.25/0.60）与 LUT 构建（0.15/0.75）不一致**：主流程以 LUT 为准；旧脚本单独调 `kb.process` 时注意。
15. **`JC` 必须指技能自带的 ICC**：旧 `batch_all_formats.py` 把它硬编码到工作区 `tmp_cmyk\JapanColor2001Coated.icc`（工作区一清就断），`pipeline.py` 已改为 `scripts/JapanColor2001Coated.icc`（两者 SHA256 相同）。
16. **`lut_cmyk.py` 曾残留 `sys.path.insert(tmp_cmyk)` + `os.chdir(tmp_cmyk)`**：会静默改变进程工作目录、且依赖工作区路径，v4.3 已删除。
17. **PSD 写入器三个致命细节**（`psdwrite.py`）：
    - **image data 段的 RLE 布局**：行字节计数表是「所有行（rows × channels）先全部排列，再全部数据」；而**图层通道**是「每通道 表 + 数据」。两者不同，搞混 PS 直接报“打开选项不正确”。
    - **分辨率和 ICC 都要写**：resource 1005（ResolutionInfo，16 字节：hRes 16.16 + 单位）与 1039（ICC）。漏写分辨率 PS 会按 72dpi 打开，InDesign 置入尺寸全错。
    - **`write_psd` 收 0..1 浮点**，传 uint8 会被当浮点再乘 255（全变 255）。现在按 dtype 自动判断。
18. **PSD 8bit 不能用 ZIP 压缩**：写 compression=2（zlib）时 psd-tools 读出的像素全错（1.0/0.0），PS 也不认；8bit 只有 raw(0) / RLE(1)。
19. **RLE 编码要按行自适应**：逐字节纯 Python 版 16MP 要 10.5s（过慢）；改成「细节行 → 全 literal 快路径（numpy 分块），平坦行 → 精细 run」，同样数据 0.55s。全 literal 是合法 PackBits，只是不压缩。
20. **PSD 的 CMYK 通道是反相存储的**（`255 = 0% 墨量`）——写入要 `255-x`、读取要再 `255-x` 还原。不反相写出去的 PSD，PS 打开白变黑、青变红（我踩过：色块全反，靠「另存 TIFF 读 CMYK 值」才发现）。alpha 通道**不反相**。
21. **不要用 psd-tools 的 `composite()` 当 CMYK 结果**：它会重合成一遍并把 CMYK 转成 RGB（非 ICC 路径），ΔE 约 2；而且 `composite()` 对 CMYK 文档返回的已经是 RGB。要 CMYK 原始像素就直读 Image Data 段。
22. **PSD 合成图里的 alpha 别急着白底压平**：PS 的 flatten 是在 RGB 空间做的 alpha 混合，直接在 CMYK 上线性乘 alpha 会有 ΔE（实测 24RD0419 透明区差到 5.7）。正确做法是把 alpha 原样取出、走透明 PSD 输出，不压平。
23. **GPU 后端（`lut_backend.py`）的三个注意点**：
    - **两个 LUT 各有一个 backend 实例**（低饱和 / 高饱和），临时改 `be.torch = None` 只切换了其中一个——对照测试必须用环境变量 `KBOOST_NO_GPU=1`，否则会测出「CPU 和 GPU 一样快」的假数据（p78 就走了 HI LUT，差点被当成 1.0×）。
    - **小图不划算**：`min_pixels=4M` 以下自动走 numpy，避免 GPU 启动开销把 0.2s 的图拖到 0.5s。
    - **torch 是可选依赖**：没装 / 没卡 / 驱动坏了都自动回退 numpy，不抛异常；装了 AMD ROCm 版 torch 时 `torch.cuda.is_available()` 同样为 True，代码不用改。
    - 显存实测：RTX 4060 Ti 17.2GB，一张 24MP 的图往返约 0.6GB，并发由 `max_chunk=8M` 控制分块。
24. **别用 numpy 重写 sRGB→Lab**：实测 numpy 0.18s vs lcms 0.11s（1.2M 点），**更慢**（lcms 是 C 实现 + 16bit 查表）。真要写，必须注意 **ICC 的 Lab 基准是 D50 不是 D65**——不做 Bradford 适配的话，红/绿/蓝会差 3–4 ΔE，而中性色几乎不变，很容易被"真实图平均只有 0.36"骗过（见 `srgb_lab.py`，已实现 D50 且与 lcms 差 0.03，但性能不占优，只作备用）。
25. **PCHIP 曲线必须查表**：逐点算三次多项式在 24MP 上要 3.82s（占 RGB 源总时间 45%）；改成 0.01 L* 步长的表 + 线性插值后 0.15s，L* 误差 <1e-5。`pipeline.apply_curve` 已固化这个实现。
26. **Bayer 抖动曾经根本没生效**：`kboost.quantize_dither` 一直存在，但 `save_jpg`/`save_psd` 从来没调用它——直接 `round`。v4.8 才接上（`core._dither8`）。查这类问题的方法：grep 函数名看有没有调用点，别信文档里写的流程。
27. **打包后 `__file__` 不等于源码位置**：PyInstaller 把模块放进 `_internal/`，而 datas 在 `_internal/scripts/`。`pipeline.py` 原来用 `dirname(__file__)` 拼 ICC 路径，exe 一启动就 `FileNotFoundError: JapanColor2001Coated.icc`。修法：`find_resource()` 按 [here, here/scripts, _MEIPASS, _MEIPASS/scripts, exe目录/scripts] 依次找；`lcms16._dll_candidates()` 同理。
28. **PyInstaller 看不到 `sys.path.insert` 之后的动态导入**：`core.py` 里 `sys.path.insert(0, HERE/scripts)` 后再 `import lcms16`，静态分析抓不到 → exe 报 `ModuleNotFoundError: No module named 'lcms16'`。必须 `--paths scripts` + 逐个 `--hidden-import`（lcms16/kboost/pipeline/lut_cmyk/lut_backend/psdread/psdwrite/srgb_lab）。
29. **纯 K 保护为什么必须留在运行时、不能塞进 LUT**：LUT 输入是 Lab 三维，而判据需要原图 CMYK——`C0M0Y0K100`（纯K）和 `C40M40Y40K85`（复合黑）可以落在**同一个 Lab** 上，LUT 无法区分。塞进 LUT 只能二选一：要么所有中性暗部都输出纯 K（复合黑也变浅，ΔE≈11），要么都不保护。
30. **（已被 #33 取代，留作演进记录）判据为什么用乘积而不是 CMY 之和**：单色高饱和（纯红 C0 M100 Y100）三色和为 200% 会被「和」误判成复合色；乘积天然排除。但纯乘积对「某色较低却非零」不敏感，最终版改成了截断+开方，见 #33。
31. **（参数名已更新）软混合的代价是过渡带 max ΔE**：早期 `PK_LO/PK_HI` 现在是 `PROTECT_V=0.01 / PK_BAND=0.004`。过渡区里混合出来的颜色既不精确匹配 Lab 也不等于原图，实测 p5a 曾 mean +0.077、max +2.0。过渡带越宽影响越大——v5.1 换成截断+开方后过渡区收窄到 ~1%。
32. **CMYK 源绝不能走「完全直通」也别走「完全重分色」**：直通会丢掉增黑机会（p5a 78.5%→47.5% 的收益没了）；完全重分色又会丢原图自己的 K（fdsgdgfdfg K 71%→48%、TAC 218%→256%）。正确姿势是**照做 Lab/LUT，但用判据把「该保留的分色」挑出来**。
33. **保护判据的演进（血泪）**：
    - `(1-K)·C·M·Y < 1e-2`：对「某色较低但非零」不敏感（Y=15% 时 v=0.017 仍不保护）
    - `max(0.93-K,0)·Πmax(CMY-0.02,0)`：截断 2% 太窄，Y=3~10% 的那 22% 像素还是被当复合色
    - **最终 `max(0.93-K,0)·√((C-0.06)(M-0.06)(Y-0.06))` + 阈值 0.01**：截断提到 6%、开方放大「刚好超过」的差值。实测 p5a 的 v 从 0.013 → 0.067，不再被误判成「接近单色」，ΔE 从 2.82 回到 0.70
    - 开方可用 `sqrt(a·b·c)` 一次算完（= √a·√b·√c），省两次开方
34. **判据管不了「K 策略」层面的问题**：fdsgdgfdfg 保护 26% 后 TAC 仍 +30，根因是该图原分色 K=71%，而 LUT 对高饱和色按设计不增黑（`w≈1` → `k_lift=原K`），只能给到 50%。**v5.4 用 E 方案绕开**（不再让图级分流决定 K 上限，改逐像素），没有动 LUT 的高饱和策略本身——放开 `k_boost_max` 会影响所有高饱和 RGB 图的 ΔE，没敢碰。
35. **判「是不是 Japan 的 CMYK」必须用 A2B，不能用 md5 / 文件名 / profile 描述**：fdsgdgfdfg 与 p3 的内嵌 ICC 跟技能自带的 `JapanColor2001Coated.icc` **md5 不同**，但 A2B 在 625 点网格上**中位差 0.000**（同一 profile 的不同封装/冗余字节）；AW0011 则 md5 完全相同。我曾经按 md5 判，把 fdsgdgfdfg/p3 误判成异族，直接退回了有问题的 A 方案。判据：`icc_family_delta()` = 两点 A2B 的 Lab 中位差，阈值 1.0（SWOP 实测 3.37–4.48，Japan 系 0.000，分得很开）。
36. **图级分流在一图两况时必然错一半**：fdsgdgfdfg 上半 K 65.4%、下半 76.6%，按图级 K 均值 71% 一刀切，两个方向都错（上半该提没提、下半不该动却在降K）。这类问题**不存在更好的阈值**——只要决策是图级的就一定错。要么像 E 方案改成逐像素，要么就别动这张图。
37. **E 方案的两步保护顺序不能颠倒**：先「K 不倒退」（看 LUT 相对原图砍了多少 K），再「v 判据」（看这像素还剩多少 CMY 可换）。反过来会把「LUT 提K但 v 很小」的像素误保护回去。两步之后再跑 ΔE 保险丝。
38. **E 方案只在同族 ICC 下安全**：保留原 CMYK 数字的前提是「同一组数字在目标 profile 下颜色不变」。异族（SWOP 与 Japan 差 3.4–4.5）保留等于输出后自己变色——实测 p78 强走 E 方案 ΔE 1.918、**30.24% 像素超 1.5**。这条约束不是保守，是物理。
39. **分流判据在亮暗两端完全失效（v5.5 修）**：`r = C*/Cmax(L,h)` 的两个坑叠加——
    - **Cmax 表端点坍缩**：旧二分法（往返 ΔE<1.2）在 L\*=10 只给 **0.049**（真实 21.5，差 267 倍）、L\*=100 给 2.84（真实 12.85）。因为暗部 B2A→A2B 往返误差本身就 >1.2，二分法直接判定「不收敛」退到下限。
    - **白色噪点微色偏**：流程要在转换前加 0.3% 噪点（**v5.9 起改在 16bit 域加，见 §2；旧实现加在 8bit 域后又被 round 回 8bit，噪声被量化吃掉大半**），`(255,255,255)` 加噪后变成 `(254,254,255)` 之类，C\* 冒到 0.4~0.6；白色附近 Cmax 又只有 1.4~1.9，r 就飙到 0.33。**纯白图 ratio 只有 0.7389（应为 1.0），31.2% 白像素被算成「高饱和」**。中灰 RGB(128) 和浅灰 RGB(220) 都是 1.0000 正常，只有纯白出问题。
    - 修法：① 用点云重建 Cmax 表（`build_cmax.py` → npz）；② r 乘 `_l_sat_weight(L)`（用户定的亮暗端权重）。**两个都要**：只加权重不修表时，L\*=20 的 C\*=33.8 仍会算成 r=1.65×0.3=0.50；修表后是 0.714×0.3=0.214，量级才对。
    - **注意**：现有两条 LUT 是用**旧 Cmax 表**构建的（表只影响运行时分流，不影响已生成的 LUT）。**若要重建 LUT，输出会变**，必须重新跑全套回归。
40. **E 方案的 ΔE 保险丝必须查全图，不能只查「被混合的像素」**：直觉上 w=0 的像素 out 就是 LUT 原值、没被动过，不用复查。实测**错**——p3 有 **4.44% 的像素 w=0 却 ΔE 2.86**，那是 LUT 129³ 的插值误差（不是混合引入的），回退原分色（同族下 ΔE≈0）才能兜住。我曾按「只查 w>0」优化，p3 立刻退回 4.44% 超标。所以保险丝的全量 A2B（14MP ≈1.5s）是必要成本，想省它只能给 LUT 加 de 通道（需重建 LUT，风险更大）。
41. **A 方案判据（v5.6）的语义是「可增黑面积」，不是「饱和度」**：`score = 非保护区 − 过渡区` 高 = 大量像素是复合色 = 值得走强增黑。由此推出两个反直觉结果：
    - **纯白图 score = 0 → 判高饱和**（白区全在 v<0.01 的保护区）。荒谬但无害，白区没有墨可增。
    - **白底产品图判高饱和**：白区在保护区、只有产品面积是非保护区，score 因此偏低。F 盘实测 `AW0011 0.1248`、`CMYK_11_plumes 0.1326`、`CMYK_31_otto 0.1377`、`CMYK_37_abby 0.1660`、`AW0081-9_kboost 0.1025` 全判 hi。
    - 好处是**极致稳定**：29 张图分布两极分化，lo 组 0.873–0.996 / hi 组 0.103–0.675，空档区零张，阈值放 0.75 不用调。
    - 旧判据 `C*/Cmax` 在白底图上语义更正确（白区 `C*=0 → r=0` 算低饱和），但对「灰白渐变 + 一块鲜艳色」这类构图偏严，且依赖 Cmax 表和亮度权重两个易失准环节。
42. **提亮会降饱和度，但降多少取决于在哪个空间做**（v5.7）：把 `#011c4b` 提亮到 L\*≈19.4 的四种做法——

    | 做法 | 结果 | C\* | HSV 饱和度 |
    |---|---|---|---|
    | 原图 | (1,28,75) | 33.49 | **0.987** |
    | **Lab 曲线（只改 L\*）** | (28,45,95) | 33.43 | **0.705（−29%）** |
    | **RGB 加性鼓包（现用）** | (19,46,93) | — | **0.796（−19%）** |
    | RGB 等比放大 / HSV 只提 V | (2,43,117) | **48.81** | 0.983（−0.4%） |

    **等比放大和 HSV 只提 V 虽然能完全保饱和，但 C\* 从 33.49 涨到 48.81（+46%），超出 Japan 在 L\*=19.4 处的色域边界 36.67 达 33%，印不出来。** 加性鼓包是在「可印」前提下观感损失最小的做法，所以选它，而不是等比放大。

43. **"提亮"要抬到可印下限，而不是抬一个固定量**（v5.12）：v5.7 的静态鼓包把 `L*` 0→8.25（码值 0→24），但 Japan 2001 Coated 的可印下限是 **L\* 12.0**，于是暗图（DK 91.8% 像素 <L\*19）提亮后仍有 4 个 L\* 的缺口，TAC 顶在 330 也只能印到 13.5——比目标浅 4.4 L\*。正确做法是**按这张图的 `Lmin8per` 定锚点，把 `[锚点, 40]` 映射到 `[12, 40]`**（见 §4.3）。
    - 别用 `Lmin1per`：它只看极端尾巴（DK 0.177 / otto 0.548），对采样与噪声敏感，且两张图给出的补抬量几乎一样，分不出"整图偏暗"和"局部有深黑"。
    - 锚点 ≥12 时必须**不提亮**：Marilyn（锚点 24.2）硬套映射会把阴影拖暗（Lmin1 11.9→11.8、`L*<12` 1.0%→3.8%）。
    - 顺带纠正一个流传的数字：**"日本涂布纸黑点 L\*≈19" 是单黑（只用 K）的黑点**，四色叠到 TAC 330 实际能到 **L\* 12**。判"能不能印"要用 12，不要用 19。
    根因：色域宽度随亮度变化（L\*=11 处 Cmax 只有 17.73、L\*=19.4 处 36.67），原始深色在暗部本来就是超色域色（r=1.888），提亮只是把它拉回色域内。

---

## 8. 版本记录

- **2026-11 v1**：曲线提亮 + K≤93 + TAC≤330 + 0.3% 噪点 + Bayer 抖动 + 相对色度分色
- **2026-11 v2**：低饱和判据改为**相对色域饱和度 r = C*/Cmax(L,h)**；新增**亮部 K 衰减**（L>85 递减，L≥90 不提升）；PSD 改为 Photoshop 拼合导出
- **2026-11 v3**：首选路线改为 **LUT 129³**（构建 4s 一次）+ 回读 ΔE>5 局部精确修正；修复精确路线批次依赖
- **2026-12 v4**：**两条路径分流**（近似低饱和面积比 >70% 强增黑 / ≤70% 弱增黑 K 提升≤+10pp）；高饱和 LUT 建成
- **2026-12 v4.1**：**分流口径统一**（源 Lab，扫描与处理一致）；**CMYK 源跳过曲线**；混合修正移除（纯 LUT）
- **2026-12 v4.2**：**采样优化**（分流/R2/回读 de，~30 万点）+ **float32 + 线性索引**（LUT 插值 1.5×，全流程 2.4×）；透明 PSD 改 **PS 脚本**（pytoshop 弃用）；PS 调用加锁/超时/失败清理；独立程序 core/app（不打包 exe）
- **2026-12 v4.3**：**清理单一路径**——`batch_all_formats.py` 的批处理入口（扫描/排除清单/mp.Pool）删除，只把 `apply_curve`/`partial_compress`/`init_worker` 抽进 **`pipeline.py`**；`JC` 改指技能自带 ICC；`lut_cmyk.py` 删掉 `sys.path.insert(tmp_cmyk)` + `os.chdir` 残留；exe 产物（`dist/` 44MB、`build/`、`.spec`）删除、不再打包。等价性验证：`apply_curve` 与旧实现差 5.8e-7、`partial_compress` 完全一致，NEW.png ΔE 0.833/0.980
- **2026-12 v4.4**：**内置 PSD 写入器 `psdwrite.py`**——出透明 PSD 不再启动 Photoshop（1 普通图层 + alpha + Japan ICC + 分辨率；RLE 逐行自适应，16MP 0.55s/98MB）；PS 脚本降为失败回退。PS 侧验证：545×300 真实图透明 alpha 差 **0**、300dpi、Japan profile、普通层；8 张透明图批量 23.5s 全通过
- **2026-12 v4.5**：**内置 PSD 读取器 `psdread.py` + CMYK 反相修正**——直读 Image Data 段（合成图）取 CMYK，实测与 PS 拼合 TIFF **ΔE 0.0000**（p.78 / 24RD0201 验证）；读入侧不再需要 PS；修掉写入器未按 PSD 规范反相存 CMYK 的致命 bug（PS 打开白变黑，用「另存 TIFF 读 CMYK」定位）；JPG 补写 dpi。全程 PS 进程 0→0
- **2026-12 v4.6**：**LUT 插值加 GPU 后端 `lut_backend.py`**——PyTorch 优先（CUDA / AMD ROCm 同一份代码、Intel XPU、华为 NPU 自动探测），无 GPU 回退 numpy；`KBOOST_NO_GPU=1` 可强制 CPU。精度：随机 Lab 最大差 **1.8e-6**（0 个点超 1/255）；速度：17.7MP **5.58s → 0.26s（21×）**；端到端实测 **1.4–2.0×**（lcms、噪声、抖动、JPEG 编码仍在 CPU）。GUI 状态区显示当前计算设备
- **2026-12 v4.7**：**本机标准流程固化**（`standard_run.py` + SKILL §0）——① 曲线 PCHIP 改**一维查表**（24MP 3.82s → 0.15s，L* 误差 <1e-5）；② 全链路 **float32**（15MP 峰值 1.6GB → 0.8GB）；③ **8 线程** + 并行阈值 **6MP → 30MP**（原来产品图全落进串行分支，线程数形同虚设）；④ 12GB 内存预算自动降并发。F 盘 10 张 130MP：**36s → 10.7s（3.5×）**，ΔE 不变（0.66–0.96）。**lcms→numpy 的 sRGB→Lab 实测更慢**（0.18s vs 0.11s/1.2M 点），放弃，lcms 保留
- **2026-12 v4.8**：**GUI 参数暴露 + 纯 CPU exe（66MB）**。① 分流阈值可在左侧输入框改（默认 70%，批量运行时锁定）；② **低饱和 / 高饱和前缀分开填**，按 `use_hi` 自动选；③ 补上从未生效的 **Bayer 8×8 抖动**（`core._dither8`）；④ 修 `_src_dpi` 对 PSD 恒返回 300 的 bug（改读 resource 1005）；⑤ `_estimate_px` 改用 `psdread.read_size`（只读头，比 psd-tools 快几十倍）；⑥ 打包 `--paths + --hidden-import` 与 `find_resource()` 修复资源定位；⑦ GUI 底部页脚 `v1.0.0 · 本软件完全由 DeepSeek V4.1 Flash 代写 · ALTECK 内部资料，请勿外传`（版本号在 `app.APP_VERSION`，改一处即可）。exe 实测：CLI 10 张 27.7s、分流前缀正确、GUI 正常
- **2026-12 v4.9**：**纯 K 软保护（仅 CMYK 源）**——判据 `v=(1-K)·C·M·Y`，`v<1e-4` 原样保留原 CMYK、`v>1e-2` 走 LUT、中间 smoothstep 软混合。目的：避免原图的纯 K 黑线/黑字/实地黑被拆成四色（套印出彩边、TAC 从 100% 涨到 248%）。实测 fdsgdgfdfg.jpg：ΔE 1.711→**1.484**、TAC 272.2%→**256.4%**、改动区 TAC 299%→260%；纯 K 线稿 **100% 保留**（C0M0Y0K100）；RGB 源零影响；F 盘回归 CMYK_AW0011 ΔE 0.897→**0.318**、p3/pt −0.079，p5a +0.077、p78 +0.014（过渡带代价）
- **2026-12 v5.0**：**试过 CMYK 源完全直通**（原样输出、不碰像素），四张图 TAC 变化 0.0、ΔE 0.00。**但被推翻**：直通把增黑机会也一起丢了（p5a 78.5%→47.5% 的收益没了），用户要求 Lab/LUT 照做，只在判据层面保护。`NOT_RESEPARATE_CMYK` 保留为开关（现为 False）
- **2026-12 v5.1**：**保护判据定稿** `v = max(0.93-K,0)·√((C-0.06)(M-0.06)(Y-0.06))`，阈值 **0.01**、过渡带 0.004（smoothstep）。CMYK 源恢复走 Lab/LUT（不再直通），靠判据挑出该保留的分色。实测：p5a 保护率 89.1%→**1.3%**（ΔE 2.82→**0.70**，TAC 恢复 −31.0）；p78 −2.1；p3 −5.5；fdsgdgfdfg +30.4（受 K 策略限制，判据管不到）
- **2026-12 v5.2**：**R2 部分色域压缩默认关闭**（`core.R2_ENABLE = False`），色域交叉给 B2A 自带的 roll-off 软压缩。实测 11 个超色域色：平均 C\* **55.3 → 47.0**、ΔE **36.6 → 42.5**；绿方向 C=140 时 **64.7 → 48.4**；sRGB 纯黄 **90.7 → 57.1**。根因：`Cc = Cmax + (C0−Cmax)·k` 恒 `> Cmax`，压完仍在色域外，等于在软压缩之上再压一遍。两个附带发现：① 返回的 ΔE 在 R2 开时是对**压缩后目标**算的（纯绿 off 50.94 / on 23.63），**验收基线必须重定**；② `_cmax_at` 低估色域（绿 L\*=50 估 37.8、实测 >64.7；黄 L\*=88 估 65.6、实测 92.3），既让 R2 过早启动，也让分流判据 `r = C*/Cmax` 偏大，待修
- **2026-12 v5.3**：**CMYK 源取 Lab 不再绕 RGB**——`_cmyk_lab_full()` 用**源图自己的 ICC** 做 A2B，替代 `CMYK→RGB(8bit)→Lab` 的两次 lcms。依据：14MP 实测 2.48s → **0.89s**（省 1.6s），且少掉 8bit RGB 量化带来的 **0.28–0.31 ΔE**。KBooster 按「线程 + 源 ICC」缓存（建实例要解析 557KB profile）。F 盘回归：CMYK 源全部持平或改善（**CMYK_AW0011 0.318 → 0.093**），RGB 源零影响。踩坑：`tempfile` 没 import 导致 A2B 静默回退（异常被 `except` 吞掉），表现为「改了没效果、耗时反而变长」——排查这类问题要在 except 里临时打印。另：p5a/p78 的源 ICC 其实是 **SWOP** 不是 Japan，用 Japan 去解释它们会凭空多出 2.86 ΔE（我曾据此误判成"往返损失 3"）
- **2026-12 v5.4**：**E 方案 —— 同族 CMYK 源不再走图级分流**。起因：用户发现 `fdsgdgfdfg.jpg` 上半部 `(60,53,34,67)` 提不了K，追查后是 **K 被反向砍了 27pp**（→ 输出 45%，CMY 各涨 18–22pp，TAC 207%→241%）。三层根因：① 该图被误判成「高饱和分流」（`ratio=0.0855`），根因是 `r=C*/Cmax` 在暗部坍缩（`Cmax` p5=3.5，r 中位数 0.730、p95 3.346）；② 弱增黑 LUT 的 +10pp 基数是 **B2A 默认分色的 K=35.3%**（Japan profile 的 B2A 几乎不用黑版），+10pp 后仍比原图 66% 低 20pp；③ 图级分流在一图两况时必然错一半（上半 K 65.4%、下半 76.6%）。
  **改法**：`icc_family_delta()` 用 625 点 A2B 网格判「源 ICC 与目标 Japan 同族」（阈值 1.0，按 ICC md5 缓存）；同族则固定 lo LUT + `_k_no_regress`（LUT 把 K 砍了就保留原像素，带宽 0.02）+ 原有 v 判据 + **ΔE 保险丝**（>1.5 回退原分色）。异族与 RGB 源完全不变。
  **回归**：fdsgdgfdfg K 71.0→**76.5**、TAC 218→**200**、ΔE **0.311**（0% 超 1.5，改前 A 方案是 ΔE 0.955 / **15.21% 超 1.5**）；p3 K 23.5→**49.2**、TAC 195→**154**、ΔE 0.505（保险丝把 4.44% 超标压到 0，代价仅 K −0.8pp）；AW0011 ΔE 0.080；p5a/p78 保持原分流路线、数值与 v5.3 一致。接缝检查：差异图呈均匀细颗粒，无边界线（`band` 0.005→0.10 结果不敏感）。
  **踩坑**：判「是不是 Japan 的 CMYK」曾按 md5 —— fdsgdgfdfg/p3 的 md5 与技能 ICC 不同但 A2B **0.000**，被误判成异族；必须用 A2B 差（见 §7 坑 #35）。
- **2026-12 v5.5**：**修分流判据的亮暗端失效**。起因：用户问「一半白 + 一半 `C0M100Y50K80` 会被判高饱和吗」，实测 `ratio=0.3697`（远低于 0.70）→ 是高饱和；且查出**纯白图 ratio 只有 0.7389（应为 1.0）**，31.2% 白像素被算成高饱和。
  **两个根因**：① 旧 `_build_cmax_table` 用二分法 + 往返 ΔE<1.2，暗部往返误差本来就大 → 判定不收敛退到下限，L\*=10 给 **0.049**（真实 21.5，**267 倍**）、L\*=100 给 2.84（真实 12.85）；② 0.3% 噪点把纯白变成 `(254,254,255)`，C\* 0.4~0.6，而白色附近 Cmax 仅 1.4~1.9 → r=0.33。
  **改法**：① 新增 `scripts/build_cmax.py` —— 采样 CMYK 立方体表面（551k 点）分桶取最大 C\*，生成 `cmax_japan_51x60.npz`（10 KB，3060 格全部命中真实值），`KBooster._build_cmax_table` 优先加载、缺失才回退旧二分法；② `core._l_sat_weight(L)` 按用户定的分段权重（≥80→0、50~80→0.7、30~50→1、10~30→0.3、<10→0）乘在 r 上。
  **效果**：纯白 ratio 0.7389→**1.0000**；白 90% 的图 0.6647→0.9296（由高饱和翻成低饱和）；半白半深红 0.3697→**0.6500**（仍高饱和，深色 L\*=19.9 走 0.3 权重后 r=0.214，卡在 0.15~0.30 之间）。
  **回归**：5 张 CMYK + 2 张 RGB 的 `use_hi` **全部未翻转**，输出 K/TAC/ΔE 与 v5.4 逐位一致（fdsgdgfdfg 0.311、p3 0.505、p5a 0.660、p78 0.673）。即本次只修正了判据数值，没改变任何实际产物。
- **2026-12 v5.6**：**分流判据换成「A 方案」——v 判据的面积占比**，`C*/Cmax` 与亮度权重退出分流。
  **新判据**：`score = 非保护区占比 − 过渡区占比`；`score > LOW_SAT_RATIO` → 低饱和图（走强增黑 lo LUT）。保护区为 `v<0.010`、过渡区 `0.010~0.014`、非保护区 `v≥0.014`。**阈值 0.70 → 0.75**（GUI 默认值同步改 75）。
  **理由**：v 判据本来就是经过验证的像素级判据，直接拿它的分布做图级决策，口径统一；不再需要 Cmax 查表和亮度权重。RGB 源多一次采样 B2A（~30ms/30 万点）。
  **实测分布（F 盘根目录 29 张，不含子目录）**：lo 组 **0.873–0.996**（11 张）、hi 组 **0.103–0.675**（18 张），**空档 0.675→0.873 之间零张**，阈值 0.75 落在空档正中，距最近的图各差 −0.075 / +0.123。对比旧 `C*/Cmax` 判据（fdsgdgfdfg 卡在 0.7071 距阈值 0.007），新判据稳定得多。
  **回归**：同族 CMYK 三张（fdsgdgfdfg/AW0011/p3）走 E 方案，输出逐位不变；p5a 不翻转；**p78 翻转 hi→lo**（K 51.1→**63.8**、TAC 255→**215**、ΔE 0.673→**0.896**，但 ΔE>1.5 从 1.59% 升到 **6.66%**）；RGB 两张不翻转。
  **已知代价**（写进 §7 坑 #41）：判据语义是「可增黑面积」，纯白图 `score=0` 判高饱和（无害）；白底产品图因非保护区只剩产品面积而判 hi——`AW0011 0.1248`、`CMYK_11_plumes 0.1326`、`CMYK_31_otto 0.1377`、`CMYK_37_abby 0.1660` 均属此类。
  **代码改动**：删除 `_L_SAT_W` / `_l_sat_weight`；`_split_ratio(lab_s, thr, kb, cmyk01=None)` 重写；`process_colors` 与 `process_file` 的 NOT_RESEPARATE 分支同步；`standard_run.py` 与 GUI 文案更新。备份 `core.py_A` 前的版本为 `core.py_before_A`。
- **2026-12 v5.7**：**RGB 源提亮改到 RGB 域做（三通道加同一鼓包）**。起因：`#011c4b` 被提亮后饱和度明显下降，用户要求「提亮不改变饱和度」。
  **量化**：原 Lab 曲线只改 L\*（a/b 不动），等价于「加白」——`(1,28,75) → (28,45,95)`，**HSV 饱和度 0.987 → 0.705（−29%）**。而 `C*` 一个数字都没变（33.489 → 33.489），说明 Lab 绝对彩度保住了，掉的是 sRGB 的比例。
  **四个方案实测**（都提亮到 L\*≈19.4）：Lab 曲线 −29% / **RGB 加性鼓包 −19%** / RGB 等比放大 −0.4% / HSV 只提 V −0.4%。后两者虽然几乎无损，但 **C\* 从 33.49 涨到 48.81（+46%），超出 Japan 在 L\*=19.4 处的色域边界 36.67 达 33%，印不出来**。所以选加性鼓包——可印前提下观感损失最小。
  **实现**：`pipeline.apply_rgb_add_curve()` + `_build_rgb_add_lut()`——把 PCHIP 的 ΔL\* 换算成「中性灰的 sRGB 码值增量」，做成 L\*→加值的表（L\*=0 → +23.51、L\*=15 → +17.18、L\*=30 → +7.31、**L\*≥40 → 0**）。曲线负值截断（原 PCHIP 在 L\*>40 段轻微下凹，按「只在低亮度加鼓包」的要求归零）。亮度用 sRGB 线性亮度近似算 L\*，省一次全图 lcms。开关 `core.RGB_ADD_CURVE`（True）。
  **效果**：深蓝 `(1,28,75) → (19,46,93)`，HSV 0.796、**色相 Δh=0.0000**；中性灰/白/浅灰饱和度不变；纯黑 `(0,0,0)→(24,24,24)`。
  **回归**：RGB 源 K/TAC 小幅下降（t2 47.5→46.1% / 73→71%；AW0081 38.9→37.4% / 65→64%；5432 36.0→34.2% / 65→63%），分流 `score` 不变（仍用提亮前的源 Lab 采样，口径一致）；**CMYK 源逐位不变**（fdsgdgfdfg 76.5/200/0.311、p78 63.8/215/0.896）。
  **踩坑**：`lab_c = lab0 if is_cmyk else bf.apply_curve(lab0)` 这行必须同步改，否则会在 RGB 域提亮一次、Lab 域再提一次（重复提亮）——现在是 `lab_c = lab0 if (is_cmyk or RGB_ADD_CURVE) else bf.apply_curve(lab0)`（见 §7 坑 #11）。
- **2026-12 v5.10**：**hi 路径算法重写（彩度优先）+ 两条 LUT 都加 K/CMY 格点平滑**。本次改动最大，两个核心问题一起解决。

  **问题一：hi 路径用错了目标函数。** 原来的 hi LUT 只是把 lo 的扫描范围限制到 `[c0_K, c0_K+10pp]`，目标仍是「de 达标 → TAC 最小」。但高饱和图的诉求是**保彩度**，不是降墨。结果：深蓝 `#011c4b` 在 hi 里被分成 `C100 M99 Y41 K64`、de **16.26**（旧版 lo 才 8.12）；纯品红 Δh 28°。

  **改法**：hi 的目标函数改为「de 达标 → **回读 C\* 最大**（并列取 TAC 最小）」，且 K 提升量按相对饱和度自适应：
  ```
  ΔK = 10pp × (1 − smoothstep((r − 0.5)/0.4))     # r = C*/Cmax
  r<0.5 满额 10pp；r>0.9 不提 K
  ```
  超色域点也改了：取「de最小解 与 clip解」的 **K 一半一半**，然后 **CMY 用这个 K 重解**（不再像 lo 那样连 CMY 一起平均）。
  **效果**：深蓝 hi `Y41 → 20.2`、de **16.26 → 8.51**、Δh 9.9°；纯绿 Δh 8.9°→6.3°。

  **问题二：LUT 格点有跳变，插值误差大。** 直接对格点做三线性插值时，相邻格点的 K 差异会被放大到图上。

  **改法（关键：平滑对象是 LUT 的 (L,a,b) 格点，不是图像像素！）**：
  1. 平滑 K 场 → 2. **用平滑后的 K 重解 CMY**（保证 de 不变） → 3. 平滑 CMY 场
  两条路径用不同强度：**lo = K 5³σ1.2 + CMY 3³σ0.7（收紧一圈）**，**hi = K 7³σ1.8 + CMY 5³σ1.0（宽核）**。
  （曾误在图像像素上试平滑——图直接变糊，de 还涨 70%。格点平滑则图像完全不糊。）

  **验收（193³ + uint16）**：
  | 项 | v5.9 | **v5.10** |
  |---|---|---|
  | 白点 TAC | 2% | **2%**（CMY 平滑没污染） |
  | 灰轴 L80/L85 CMY 均 | 7.2% / 6.6% | **7.2% / 6.6%** |
  | 深蓝 hi Y / de | 41% / 16.26 | **20.2% / 8.51** |
  | 木色 C（浅木/秘鲁/柚木） | 6.2 / 7.2 / 8.0 | **6.2 / 7.1 / 7.9** |
  | **色域内 de 均（lo）** | 0.256 | **0.110（−57%）** |
  | **色域内 de 均（hi）** | — | **0.083** |
  | LUT 体积（lo/hi） | 40.8 / 40.5 MB | **32.8 / 28.4 MB** |

  **F 盘回归（全部改善）**：fdsgdgfdfg 0.124→**0.028**、AW0011 0.027→**0.005**、p3 0.176→**0.054**、p5a 0.102→**0.089**、p78 0.145→**0.070**；K 降 0.2~1.0pp、TAC 升 0~2pp。

  **踩坑**：
  1. `uint16` 存储的 LUT 读出来必须 `/65535` 还原，否则会把 65535 当 1.0 参与运算（表现为「K 均值 1020112%」）。
  2. hi 路径每次扫描要多算一次 A2B（回读彩度），193³ 上 51 次扫描共 69 分钟（lo 只用 22 分钟）。
  3. 曾试图用「三个基准色的平均 Lab 做单鼓包」做木色保护——浅木 bump 只有 0.11 覆盖不到，必须用独立鼓包（见 §4.6）。
- **2026-12 v5.11**：**hi 灰轴四色灰修正（中性灰补 K）+ 出厂 LUT 改 128³**。

  **问题**：v5.10 的 hi 目标函数「de 达标 → 回读 C\* 最大」对**中性色方向是结构性错误**——中性色的正确目标是「K 尽量高、TAC 尽量低」，而该目标选出的是 CMY 最不平衡、K 最低的解。实测 hi 灰轴：

  | L* | lo（强增黑） | **hi（彩度优先，缺陷）** |
  |---|---|---|
  | 20 | C37 M22 Y27 K93 / 180% | C79 M73 Y71 K68 / **291%** |
  | 30 | C21 M12 Y15 K85 / 134% | C74 M67 Y65 K43 / **249%** |
  | 50 | C6 M4 Y5 K67 / 82% | C61 M52 Y49 **K8** / **170%** |
  | 70 | C3 M3 Y3 K43 / 53% | C36 M28 Y27 **K7** / **98%** |

  K 被压在 7~8%（等于 `c0_K`，因为彩度最大化必然取 K 下限），整个灰轴靠 CMY 叠出——套印稍微不准就出色偏，浅灰区 TAC 又是 hi 路径自己最不想要的东西。

  **方案（用户提出，优于自造曲线）**：把 **lo LUT 的黑版**掺进 hi，而不是另造一条 `k_pure_of_L` 曲线。好处：lo 的 K 已经包含浅灰压 K、木色保护、TAC 最小化、格点平滑，两条 LUT 在灰轴天然一致；lo 只建一次，hi 直接读 `lo[...,3]` 插值（三条 LUT 网格可以不同，`_sample_lut_k()` 做三线性）。
  ```
  w = w_L(L) × w_r(r)                # r = C*/Cmax
  w_L = smoothstep((L−L_lo)/fade) × (1 − smoothstep((L−L_hi)/fade))
  w_r = 1 − smoothstep((r−0.08)/(R_max−0.08))
  K' = K + mix × w × (K_lo − K)      # 只增不减，再夹 cap / K_MAX
  → 重解 CMY（de>DE_TOL 的点把 ΔK 折半重试 3 轮）
  ```
  **插入位置**：主扫描 → 超色域兜底 → 木色保护 → **补 K** → K 格点平滑 → 重解 CMY → CMY 平滑 → TAC 压缩。（只在 hi 路径；lo 完全不动。）

  **参数（出厂）**：`neutral_k_mix=0.80`、`neutral_r_max=0.22`（`r_full=0.08` 隐藏）、`neutral_l_lo=20`、`neutral_l_hi=70`、`neutral_l_fade=8`（隐藏）；**`lut_grid` 出厂改 128**。

  **实测（128³，掺入 80%）**：
  | L* | 旧 hi 193³ | **新 hi 128³** | lo |
  |---|---|---|---|
  | 30 | 74 67 65 43 / 249% | **57 49 48 66 / 220%** | 21 12 15 85 / 134% |
  | 40 | 69 61 58 21 / 208% | **47 38 38 57 / 179%** | 13 9 10 76 / 108% |
  | 50 | 61 52 49 8 / 170% | **37 30 30 48 / 145%** | 6 4 5 67 / 82% |
  | 60 | 49 40 38 7 / 133% | **29 23 23 38 / 113%** | 5 4 4 56 / 68% |
  | 70 | 36 28 27 7 / 98% | **25 19 19 25 / 88%** | 3 3 3 43 / 53% |

  灰轴 K 7~8% → 25~57%；CMY 墨量占比 L50 95%→65%；边界验证：轻微偏色灰 (50,0.5,0.5) K49、暖灰 (50,5,4) K41；**木色 (75,7,24.7)、秘鲁棕 (62,24,48.4)、r≥0.27 的彩色零变化**。灰轴 ΔE 均 0.91 / L40–70 最大 1.43（193³ 时为 0.16，在 1.5 容差内）。

  **关键取舍（已决策，别"优化"回去）**：补 K 放在 **K 格点平滑之前**，掺入会被 7³σ1.8 稀释——实测 80% 只落实 **68%**（L50 K48/TAC145%，若无稀释应为 K55/TAC121%）。试过挪到平滑之后：掺入能拿回 80%，但中性→彩色的 K 过渡从 8pp/2.5a\* 变成 11pp/2.5a\*，128³ 下灰轴 ΔE 会升到 1.5~2.0。**选前者**（2026-12-02 决策）。

  **踩坑**：
  1. **hi 必须先有 lo**：`_sample_lut_k(LUT_PATH, ...)` 读的是已建好的 lo NPZ。只重建 hi 可以（lo 没变），但改 lo 参数后必须连 hi 一起重建，且 `lut_hash()` 要含 lo 指纹。
  2. **128³ 的 ΔE 代价不是 OOG 点造成的**：整张 sRGB 网格测出来 de 均 15（93.7% 点超色域），这指标没用；要看**灰轴**和色域内样本。灰轴才是 128 网格 + K 陡坡插值的真实代价（0.16 → 0.91）。
  3. 文件名仍带 `129`，实际 128³；读 LUT 一律信 `z['Lg']` 长度，不要从文件名推断。`config.py` 的 `lut_grid` 枚举因此加了 128（默认值也改成 128）。
  4. 构建依赖顺序 + 时间：hi 128³ 实测 **1068 秒**（lo 193³ 不动），其中扫描 965s、补 K 64s、格点平滑 18s。单点补 K 里 `_solve` 用 `iters=12`（比主扫描的 10 多两轮，因为 K 突变后初值离得远）。
  5. **平滑核是按格点算的，不是按物理距离**——所以补 K 的落实比例与网格密度强相关：128³ 落实 68%，33³ 的 7³σ1.8 会横跨 ±9 L\*、±19 a\*，把补 K 抹掉大半（实测 33³ 灰轴 L\*50 只剩 K16/TAC169%，和没补差不多）。**低网格只当预览用，出厂必须 ≥128³**。同理改网格后"掺入比例"要重新实测，别拿旧数字。

- **2026-12-02 v5.12**：**RGB 提亮改成「按图定锚点的分段映射」**（用户确认视觉可接受后落地）。

  **起因**：DK.jpg（木质天花，91.8% 像素在 `L*<19`）提亮后仍发灰。查下来 v5.7 的静态鼓包只把码值 0→24（`L*` 8.25），而 Japan 2001 Coated 的**可印下限实测是 L\* 12.0**（L\*12.0 → TAC 326 / de 0.15；11.5 → de 0.66；11.0 → de 1.66）。也就是说提亮的落点比下限还低 4 个 L\*，暗部照样印不出来。

  **改法**：锚点 = 该图 **`Lmin8per`**（最暗 8% 里最亮的那个 L\*），`[锚点, L*40] → [12, L*40]`，锚点以下压到 12；仍用「三通道同加一个 delta」（`delta = gray(L') − gray(L)`），所以色相不动。锚点 ≥12 直接不提亮（Marilyn 锚点 24.2，硬套会把 Lmin1 从 11.9 拖到 11.8、`L*<12` 从 1.0% 涨到 3.8%）。

  **为什么是 8% 不是 1%**：1% 只看极端尾巴（DK 0.177 / otto 0.548），对采样和噪声敏感；8% 代表「这片暗部整体」，两图分别 0.98 / 2.33，采样步长 8–32 都是同一个数。

  **实测**（提亮前→后）：

  | 图 | 锚点 | Lmin8per 后 | 中位 L\* | `L*<12` |
  |---|---|---|---|---|
  | DK.jpg | 0.98 | 12.08 | 3.7→14.0 | 86.6%→4.7% |
  | otto_scene1 | 2.33 | 12.16 | 23.8→27.8 | 31.9%→4.5% |
  | p09_Plumes | 5.17 | 12.21 | 20.0→23.9 | 24.9%→4.3% |
  | Marilyn | 24.18 | 24.21（不提） | 49.5→49.5 | 1.0%→1.0% |

  **已知代价**：整段线性压缩（增益 ≈ 28/(40−锚点)），中调被一起抬亮（DK +10.3、otto +3.9、p09 +3.9 L\*）；暗部局部对比度保留 72–77%，锚点以下（压到 12 那段）只剩 47–55%。

  **只做一次加性修正，不迭代（固化，无开关）**：加性增量按中性灰反解，彩色像素落点有残差（均 0.13 / p99 0.34 L\*）；第二次只把 max 从 1.52 压到 0.47，却多算一遍全图 L\*（15MP 3.6→7.0s），且二次量化让均值微升到 0.176。2026-12-03 用户确认可接受，已删掉迭代开关。

  **开关**：`pipeline.LIFT_MODE='legacy'` 回退 v5.7 静态鼓包（`_build_rgb_add_lut` 保留）；`LIFT_PCT / LIFT_FLOOR / LIFT_TOP` 可调（无迭代开关）。备份：`scripts/pipeline.py_before_lift8`。

- **2026-12-03 v5.13**：**LUT 改柱坐标网格，构建提速 7~17 倍、精度还提升**。

  **问题**：均匀 Lab 立方体（L 0~100 × a/b ±128）里只有 **8.1%** 的格点落在 Japan 色域内（128³ = 210 万点，92% 是永远用不到的理论色）。构建慢（hi 17 分钟、lo 22 分钟）、文件大（9.2/32.8 MB），而且色域边界附近的平滑会被色域外垃圾值污染。

  **方案**：改用柱坐标网格 (L, C_rel, h)，其中 C_rel = C*/Cmax(L,h)：
  | 轴 | 档数 | 刻度 |
  |---|---|---|
  | L\* | 120 | 均匀 0~100（步长 0.84） |
  | C_rel | 65 | 0~1.0 用 **60 档幂刻度 q=1.3**（低彩度密）+ 1.0~1.2 用 5 档超色域兜底 |
  | h | 120 | **等弧长**（按 Cmax 累积弧长等分，宽色相 3.2°、窄色相 5.1°） |

  格点 936,000 个（均匀版的 12.9%），但 **94.5% 在色域内** → 等效线性分辨率提升约 2.3 倍。

  **构建**（python scripts/lut_cyl.py lo|hi）：lo **184 秒**、hi **479 秒**（hi 读 lo 的 K，必须后建）。

  **精度实测**：
  | 测试集 | 柱坐标 | 均匀 193³ |
  |---|---|---|
  | 低饱和 9 张图 ΔE 均 | **0.575** | 0.647（好 11.2%） |
  | 低饱和 K 板连续性（平坦区 >2pp 面积） | 5.4% | 5.1% |
  | 低饱和 C 板连续性 | **11.2%** | 11.6% |
  | 高饱和 HI 的 K 板连续性 | 9.7% | 8.4%（均匀 128³） |
  | 高饱和 HI 的 C 板连续性 | 12.9% | 5.9%（均匀 128³） |

  **运行时**：lut_cyl.CylLut 做柱坐标三线性插值（h 轴周期 wrap）+ 三项优化（h 逆映射表 0.1°、C_rel 幂刻度反解表 1024 项、Cmax 表复用），实测只比均匀网格慢 **1.25 倍**（未优化时 6.6 倍）。core._get_lut() 自动识别格式：npz 里有 Cg/hg 键 → CylLut，否则旧的 LUTSeparator。回退开关 KBOOST_LUT_UNIFORM=1。

  **HI 的参数（本版定稿）**：
  - K 扫描范围 (min(1.1·K0 + 10pp, 0.8·K_lo), 1.1·K_lo)，目标：ΔE 达标 → 回读 C\* 最大
  - 四步平滑：K 超强 5³σ1.2 → 解 CMY → CMY 中等 3³σ0.8 → **解 K（固定 CMY 黄金分割求 K）** → K 轻微 5³σ1.2 → 解 CMY → CMY 极轻微 3³σ0.4
  - 中性灰补 K 保留（掺入 lo 的 K 80%）
  - **HI 的评价指标不是 TAC/ΔE，是色板连续性**（用户明确）：用源图平坦区里板子的相邻跳变衡量，平坦区 = 源 Lab 局部梯度 < 1.0。

  **超色域兜底改连续混合（v5.13b，2026-12-03 下午）**：兜底策略仍是「ΔE 最小解 + 色相保持 clip 解各取一半」，
  但权重改为按 C_rel 线性过渡：w = clip((C_rel − 1.0)/0.2, 0, 1)。原来固定 50%，导致 C_rel 从 0.99 跨到 1.01 时
  K/CMY 突变（实测相邻像素 C 板跳 0.39、K 板跳 0.18），成片超色域的暗调图（如 1.jpg：57% 像素超色域、
  C_rel 0.34~3.46）会出现明显跳变线。改后 1.jpg：K 板跳变 p99.9 0.044→**0.027**（−39%）、C 板 >0.1 占比
  0.23%→**0.11%**（−52%）、ΔE 均 7.25→6.67、中心区 Δh 22.6°→18.8°。色相偏差仍有 13~18°（保留各半策略的
  已知代价，用户明确要求保留）。重建：lo 178s + hi 452s。

  **分流判据同时更换（v5.13）**：旧的 v 判据（`score = 非保护区占比 − 过渡区占比`，阈值 0.75）换成
  **`colored = mean(C* > 5)`，阈值 0.475 → hi**。原因：v 判据要求"四色同时高 + K 不足"，对暗调彩图
  （B2A 给的 K 已高）和单通道饱和（CMY 不全高）会系统性判成"低饱和"——22 张有标签样本（16 文件夹 + 6 F 盘历史）
  旧判据错 10 张、新判据 **22/22 全对**。低饱和组 colored 0.015~0.272、高饱和组 0.677~0.995，
  零错区间 (0.272, 0.677)，取 0.475 居中。附带好处：不再需要对采样点做 B2A（省 ~30ms），
  且判据与 ICC/LUT 无关，换 ICC 重建 LUT 后阈值不用重标定。同步改：`core._split_ratio` / `COLOR_C_THR` /
  `SPLIT_THRESHOLD`、`config.split_threshold`（默认 0.475、范围 0.20~0.70）、GUI 文案与 `KBOOST_THR` 默认 48。

  **踩坑**：
  1. **h 轴等弧长必须闭合到 360°**：积分区间若只到 359°，最后一档到 0° 的间隔会算错（2.45° vs 应有 3.46°），插值时 h=0 与 h=359.9 差 6pp。修法：hs_f = arange(0, 361) 且 S -= S[0]。
  2. **平滑核的物理尺度随网格变**：柱坐标 L 65 档时步长 1.56 L\*（均匀 193 是 0.52），沿用 5³ 会跨 ±3.1 L\* → 过度平滑、肤色 ΔE 从 0.077 退化到 0.174。L 加密到 120 档后才能用回 5³σ1.2。
  3. **「解 K」这步是双刃剑**：固定 CMY 反解 K 能消除 CMY 平滑的残差，但也会把 CMY 的噪声灌进 K 板（实测 K 板跳变从 9.4% 涨到 16.4%，加 K 平滑后回到 9.7%）。
  4. **色域外格点占 5.5%（C_rel 1.0~1.2）**，它们是超色域兜底带；C_rel > 1.2 的输入运行时 clip 到 1.2。


- **2026-12-04 v5.13x**：**HI 路线重设计——色相优先 + 统一评分 + 爬山搜 K + TAC 映射**（定稿）。

  **背景**：v5.13e 的 hi 目标是「de≤1 中回读 C\* 最大」（彩度优先），实测色相偏差 14~19°、ΔE 5~7；
  而 A2B 直出（同一个超色域 Lab）的色相只有 1~4°——**是 hi 的选择规则把 A2B 的好色相破坏的**，
  不是目标 Lab 的问题。

  **新流程（按执行顺序）**：
  ① 网格：L 120 × C_rel 65 × h 120（柱坐标，同 v5.13）
  ② A2B 直出 `c0 = (CMY0, K0)`；读 lo LUT 的 `K_lo`
  ③ **K 掺 K0**：`w_L = smoothstep((L*−20)/80)`，`K_eff = K×(1−w_L) + K0×w_L`
     （L\*100 完全用 A2B 的 K，L\*≤20 不掺）——高亮区回归 ICC 默认黑量
  ④ **K 搜索：双向爬山**
     · 起点 `kA=0.95·K_lo`、`kB=1.05·K_lo`，算 S 判方向
     · 主方向爬 12 轮 + 反方向爬 12 轮，取 S 小者
     · 步长 = `1%·K_lo` 起，不改善减半；硬界 `[0.9·K_lo, 1.1·K_lo]`
  ⑤ **评分（四项归一化、平方加权求和，最小者胜）**：
     `S = 5(Δh/10)² + 0.4(ΔC/30)² + 0.5(1−K)² + (ΔL/20)²`
     Δh/ΔC/ΔL = 回读 Lab 与目标 Lab 的差；`(1−K)` 奖励高 K（省墨）
  ⑥ 中性灰补 K（掺 lo 的 K **100%**；r≤0.08 全掺、r≥0.22 不掺、L\* 20~70 渐入渐出）
  ⑦ 木色保护（**在补 K 之后**！否则降 K 被补 K 覆盖）
  ⑧ **两步平滑**：`K 超强 6³σ3.6` → `解 CMY（K 掺 K0）` → `CMY 中等 3³σ2.2`
     → `解 K（黄金分割）` → `解 CMY（K 掺 K0）`
     （v5.13q 去掉后两次平滑；后两次会把 S 选出的色相解抹平）
  ⑨ **TAC 映射（平滑之后重算 TAC）**：`(320%, P95) → (320%, 330%)`，超出 P95 同斜率
     例：P95=393 → scale=0.137，则 380→328、393→330、500→345
  ⑩ 存盘 uint16

  **实测（构建 225 秒，5.8 MB）**：
  | 图 | v5.13e | **v5.13x** |
  |---|---|---|
  | 1.jpg ΔE / Δh | 7.25 / 14.1° | **5.31 / 12.7°** |
  | 3.jpg ΔE / Δh | 7.14 / 19.2° | **5.80 / 15.8°** |
  | 4.JPG ΔE | 1.02 | **0.62** |
  | Marilyn ΔE / TAC max | 0.40 / 336% | **0.40 / 332%** |
  | 三个单点（383116/383211/深蓝） | 2.06/9.68/15.28 | **1.24/6.88/14.59** |

  **避坑（2026-12-03~04 实测，按踩坑顺序）**：
  1. **TAC 映射必须在平滑之后，且要重算 tac2**——第一版把 `tac2 = out.sum(3)` 算在平滑前、
     映射却作用在平滑后的 `out` 上，掩膜和数值对不上，LUT 残留 TAC 360%（从它反推得
     "614%" 的假数值，实际单通道 ≤100%、TAC 理论最大 400%）。正确顺序：平滑 →
     `tac2 = out.sum(3)` → 映射 → 存盘。
  2. **平滑会抹掉上游的色相修正**——试过三种做法全部失败：求解目标软掺入边界色（ΔE 5.04→
     5.02）、纯 clip 目标（同）、兜底混 A2B（Δh 14.1→14.6）。强平滑（6³σ3.6）在下游，
     上游改动一律被摊平。**要改色相只能改选择规则（S 评分），不能改求解目标或兜底混合。**
  3. **色相不准的根源是选择规则，不是目标 Lab**——A2B 直出（同一个超色域 Lab）色相 1~4°，
     而「彩度最大」选择把它破坏成 14~19°。改成 S 评分（色相权重 5）后 Δh/ΔE 双改善。
  4. **Δh≤3° 约束只对「有解的点」生效**——超色域点所有档 de>1，`ok=False` 根本不进选择逻辑，
     约束形同虚设（v5.13h 实测输出与改前逐位相同）。
  5. **「解 K」会把 CMY 的噪声灌进 K 板**——四步平滑的第④步（固定 CMY 反解 K）让 K 板跳变
     从 9.4% 涨到 16.4%，必须靠后面的 K 平滑压回。
  6. **K 范围宽度不影响速度**——档数由 `frac` 步长决定，范围只决定采哪几个点。真正影响速度的
     是档数（v5.13n 按范围自适应 1% 步长）和爬山（v5.13o 双向 26 次/点 vs 51 档）。
  7. **柱坐标 h 轴必须闭合到 360°**——积分区间只到 359° 时最后一档到 0° 的间隔算错
     （2.45° vs 应有 3.46°），插值时 h=0 与 h=359.9 差 6pp。
  8. **平滑核按格点算，不是物理距离**——L 轴 65 档时步长 1.56 L\*，5³ 核跨 ±3.1 L\*（均匀
     193 网格只有 ±1.04），过度平滑；L 加密到 120 档后才能用 6³σ3.6。
  9. **中性灰补 K 与木色保护的顺序**——木色保护降 K，必须放在补 K 之后，否则被补 K 覆盖
     （v5.13s 实测：顺序反了木色保护的降 K 全被拉回）。
  10. **超色域兜底段当前是死代码**——爬山对每个点都能给出 S（不要求 de≤1），`has_ok` 全 True、
      `bad` 为空，兜底（80% clip + γ A2B）不执行。若要恢复兜底，需把 `has_ok` 改回
      `de ≤ 阈值`。


- **2026-12-04 v5.13y**：**台阶软化（Step Softening）接进标准流程，只用于 lo 路径**。

  **问题**：8bit 源图的量化台阶（1 级 = 257/65535，渐变里每 10~20 像素跳一级）经分色后
  会放大成可见色带（5.JPG 实测：M 板 78 次跳变、平台均长 9.7 行）。抖动能打散，但
  "只抖动不噪点"时板子会残留细台阶。

  **方案（用户设计）**：8bit → ×257 到 16bit → **高斯低通分频**（半径 = 长边/200 + 10，
  sigma = 半径/3）→ 高频做**软阈值**（±192 = 0.75 个 8bit 级，|high|<192 清零、其余减 192）
  → 重建 → 再 A2B。台阶（257）被摊成 12 行宽斜坡（每行约 22），8bit 输出后不可见。

  **实现**：
  - `core._step_soften(rgb8)`：**GPU 优先**（torch conv2d 可分离卷积，16MP ≈ 0.4 秒）；
    **CPU 回退用降采样**（缩小 4 倍做低通再上采样，cv2，16MP ≈ 1 秒）
  - 只在 **lo 分流路径 + RGB 源**生效（hi 不做；CMYK 源走 A2B 的 Lab 不动）
  - 开关 `KBOOST_STEP_SOFTEN=0` 可关闭；死区 `STEP_SOFTEN_DEAD = 192`
  - 位置：RGB 提亮之后、A2B/噪点之前（分流判据仍用软化前的 Lab，不影响判据）

  **实测**：
  | 图 | 效果 |
  |---|---|
  | 5.JPG（800px 渐变，37 级） | 台阶数 37→3（−92%）、最大级差 771→387 |
  | 2.jpg（平滑渐变） | 高频能量 −89%（本来就是台阶，视觉无差） |
  | 4bar.jpg（有细节照片） | 高频能量仅 **−8.6%**（细节安全） |
  | 速度 | GPU 16MP 0.40 秒 / CPU 降采样 16MP ~1 秒 |

  **避坑**：
  1. **cpu 回退必须降采样**——numpy 全分辨率可分离卷积 16MP 要 20 秒，cv2 全分辨率 1 秒，
     降采样后 0.2 秒；三层按「torch GPU → cv2 降采样 → 原样返回」顺序回退。
  2. **cv2 边界必须用 BORDER_REFLECT_101**（对应 numpy 的 `mode='reflect'`）——
     用 `BORDER_REFLECT` 会差 1296/65535（4.4 个 8bit 级）。
  3. **hi 路径已启用**（v5.13z）——3.jpg 实测：K 板暗部过渡带锯齿被削掉一半（跳变 p99 9→5、
     >2 级面积 4.19%→1.99%）。若发现 hi 细节损失明显，可用 KBOOST_STEP_SOFTEN=0 临时关闭。
  4. **CMYK 源不要用**——它们的 Lab 来自源 ICC 的 A2B，不是 8bit RGB 的量化台阶。


- **2026-12-04 v5.13aa**：**HI 去掉「二次解 K」步骤**（用户提出「之前的 K 不能用吗」，实测证明能）。

  **背景**：构建流程里的「解 K」（固定平滑后的 CMY、黄金分割 8 次反解 de 最小的 K）会在
  相邻格点间产生 4~26 级的 K 锯齿——实测 3.jpg 暗部过渡带的 K 板台阶就是它造成的
  （LUT float K 行间差 p99 11.05 / max 26.55）。

  **改法**：跳过「解 K」，直接用 K 超强平滑后的 `kk`，再由后面的「解 CMY」恢复配套：

  ```
  旧：K 超强平滑 → 解 CMY → CMY 中等平滑 → 【解 K】→ 解 CMY → 存盘
  新：K 超强平滑 → 解 CMY → CMY 中等平滑 → K 掺 K0 → 解 CMY → 存盘
  ```

  **实测（3.jpg，hi，无噪点无抖动）**：
  | 指标 | 有解 K | **无解 K（v5.13aa）** |
  |---|---|---|
  | ΔE 均 / max | 5.722 / 14.90 | **5.008 / 13.58** |
  | LUT float K 行间差 p99 / max | 11.05 / 26.55 | **6.77 / 14.01** |
  | K 板台阶 >2 级面积 | 3.6% | **1.5%** |

  **结论**：「解 K」是多余的（它原本用来恢复 CMY 平滑后的配套，但后面的「解 CMY」
  已经做到了）——去掉后 de 更好、K 板台阶减半。这也印证了 SKILL 旧记录里
  「解 K 会把 CMY 的噪声灌进 K 板」。

- **2026-12-04 v5.13ab**：**LO 的平滑加强**（K 5³σ1.2 → 5³σ2.4，CMY 3³σ0.7 → 3³σ1.0）。

  **背景**：LO 没有「解 K」，但它的 K 板台阶比 HI 还大（3.jpg 实测：LO 的 LUT float K
  行间差 p99 16.92 / max 36.14，HI v5.13aa 才 6.77 / 14.01）——因为 LO 的 K 平滑只有
  5³σ1.2，压不住爬山选出的 K 锯齿。

  **改法**：`SMOOTH_LO = dict(K=(2, 2.4), CMY=(1, 1.0))`（K 半径 2 / σ2.4，CMY 半径 1 / σ1.0）。

  **注意**：HI 依赖 LO 的 K（K 掺 K0、中性灰补 K 都读 LO），所以**改 LO 后必须重建 HI**。
  重建顺序：`build_cyl('lo')` → `build_cyl('hi')`。

- **2026-12-04 app v1.2.1（GUI exe 重打包，技能算法 v5.13ab）**：**exe 跟上 v5.13ab 算法，并把 ICC 全部内置**。

  **背景**：上一次打包停在 12-02（v5.10 之前的 129³ LUT），之后算法改到 v5.13ab 一直没重打；
  用户要求「用之前的打包方法重新打包一遍，并且把我们自己用的 ICC 也打进去」。

  **做法**：沿用仓库里的 `提黑保色转CMYK.spec`（PyInstaller onefile + windowed + UPX），
  datas 换成 `lut_cyl_lo/hi.npz`（柱坐标，共 12.3MB）+ `JapanColor2001Coated.icc`
  + **`sRGB Color Space Profile.icm`（新增，源侧工作空间）** + `cmax_japan_51x60.npz`。
  旧 129³ LUT 不打包 → 体积 **105MB → 51.6MB**。`app.APP_VERSION` 1.2.0 → **1.2.1**
  （页脚可见，用于区分旧算法版本）。

  **踩到的坑（详见 §5.1.2）**：① `kboost.py` 用 `dirname(__file__)` 找 cmax 表，打包后
  `__file__` 只到 `_MEIPASS`，找不到 → 静默回退旧二分法 → **ΔE 3.71 劣化到 8.10**；已加
  `_find_data()` 多候选目录查找。② exe 无 torch/cv2，台阶软化静默失效；已加 Pillow 回退。
  ③ 源侧 sRGB profile 原来硬编码系统路径，一并打包并改成本地优先。

  **验收**：exe CLI 跑标准 4 张，ΔE = 1.jpg **3.72** / 3.jpg **4.26** / 18_key-west **0.26**
  / 11_plumes **0.25**（源码版 3.71/4.26/0.25/0.24，差 ≤0.02 来自 Pillow vs cv2 软化）；
  4 张 4.1s。GUI 实测可启动（标题「提黑保色转 CMYK（Japan Color 2001 Coated）」，115MB）。


