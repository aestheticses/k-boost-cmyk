---
name: k-boost-cmyk
description: 提黑保色转 CMYK —— 按指定印刷条件（用户自备 ICC）重新分色：保持 Lab 色彩基本不变、降低总墨量 TAC、提高 K 占比；低饱和/灰白区改「单色黑为主 + 少量 CMY 修正」，高饱和区走彩度优先。用于产品目录、室内场景照上机前的分色优化。触发词：提黑保色、增黑、GCR、转 CMYK、Japan Color、降 TAC、省墨、图片去偏色、单色黑 + 少量 CMY、黑版生成。
---

# 提黑保色转 CMYK

## 0. 一句话

把图片按**目标 CMYK 印刷条件**重新分色：颜色（Lab）基本不变，CMY 大量换成 K —— 总墨量下降、省墨、干燥更快，灰白区不再靠 CMY 三色叠印（灰平衡更稳），暗部黑更扎实。

**不附带 ICC，也不附带 LUT。** 本技能第一步永远是「用用户自己的 ICC 构建 LUT」。

## 0.1 工具获取（第一次用之前）

**先确认你有没有工具**：

- 当前目录里能看到 `cli/`、`scripts/` → **已有工具，跳过本节**（git clone 的完整仓库就是这种）
- 只装了技能说明书（`~/.dsh/skills/k-boost-cmyk/` 下没有 `cli/`）→ **先下载工具**：

  - **免安装 GUI**：下载 Release 里的 `k-boost-cmyk-v1.3.8.exe`，双击使用（不需要 Python）
  - **源码树（命令行 / 自己跑）**：下载 Release 里的 `k-boost-cmyk-src-v1.3.8.zip`，解压后：
    ```bash
    pip install -r requirements.txt
    ```
    下文所有 `python cli/...`、`scripts/...` 命令都在**解压目录**里执行

Release 地址：https://github.com/aestheticses/k-boost-cmyk/releases

---

## 1. 首次准备（必须，一次性）

### 1.1 找到目标 ICC

必须是 **CMYK 打印机 profile（printer class，且带 B2A 表）**，代表实际印刷条件。按优先级：

1. 印厂/客户提供的 profile（最准确 —— 就是他们要印的条件）
2. Adobe 软件安装目录下的 `Color/Profiles`
3. CorelDRAW 安装目录 `...\CorelDRAW Graphics Suite 20xx\Color\`
4. 官方渠道（如 JPMA 的 Japan Color Reference Kit，付费）

常见对应：日本涂布 `JapanColor2001Coated.icc`；美国 SWOP/GRACoL `USWebCoatedSWOP.icc` / `GRACoL2006_Coated1v2.icc`；欧洲 `CoatedFOGRA39.icc` / `ISOcoated_v2_eci.icc`；非涂布 `UncoatedFOGRA29.icc`。

> ICC profile 有版权（Japan Color 2001 Coated 由 Adobe 打包，`Copyright 2002 Adobe`）。**不要随仓库、产物或交付物分发 ICC 文件**，只在本机使用。

### 1.2 校验 ICC

```bash
python scripts/icc_tools.py "C:/Profiles/JapanColor2001Coated.icc"
```

输出色彩空间、描述、md5，并检查是否有 B2A。只有 **CMYK + 有 B2A** 才能当目标 profile。

### 1.3 构建 LUT（约 12 分钟）

```bash
python cli/build_lut.py --icc "C:/Profiles/JapanColor2001Coated.icc" --out luts/japan2001
```

- 自动推荐 **TAC 上限 / K 上限**（按 ICC 描述名）：日本 330%/93%、FOGRA/ISO 涂布 330%/93%、美国 SWOP/GRACoL 300%/90%、非涂布 300%/88%、认不出 300%/90%
- 手动覆盖：`--tac 300 --kmax 90`。**不同印刷条件必须用不同上限**，拿日本的 330% 去印 SWOP 会超油墨
- 耗时：cmax 约 3 秒、lo 约 6~9 分钟、hi 约 3~5 分钟
- 产物：`cmax.npz`、`lut_cyl_lo.npz`、`lut_cyl_hi.npz`、`meta.json`（ICC 指纹 / TAC·K / 全部参数 / 文件 md5）

只建一条路时 `--which lo|hi`（hi 依赖 lo，必须已有 lo）。

---

## 2. 转换

### 2.1 命令行

```bash
python cli/run.py --out 输出目录 --lut-dir luts/japan2001 \
    [--prefix CMYK_] [--prefix-hi HI_] 图片文件或文件夹...
```

- `--lut-dir` 必给；`--icc` 可省 —— 程序会从该 LUT 的 `meta.json` 里找回目标 ICC
- 只给 `--icc` 不给 `--lut-dir` 时，自动在 `luts/*/meta.json` 里按 md5 找已建 LUT
- `--dry-run` 只打印目标与生效参数；`--quiet` 少打印
- 每次运行写 `run_config.json`（参数 + 目标 + 文件清单，可复现）

### 2.2 输出规则

| 源图 | 输出 |
|---|---|
| 8bit 无透明 | CMYK **JPEG q100 4:4:4**，嵌入目标 ICC，8bit Bayer 抖动 |
| 8bit 有透明 | **CMYK + alpha PSD**（内置写入器，不经 Photoshop） |
| **16bit 无透明**（TIFF / 16bit 灰度 PNG 等） | **16bit CMYK TIFF**（`photometric=separated`，嵌入 ICC；不降位） |
| **16bit 有透明** | **16bit CMYK + alpha PSD**（深度 16、raw；不降位） |

**16bit 源的处理**：全程 16bit，不降位、不加噪点、不做 8bit 台阶软化（原生 16bit 无台阶问题）；分色在 16bit Lab 域进行，输出 16bit CMYK。16bit 输入支持 TIFF 的无压缩 / LZW / Deflate / PackBits 四种压缩（自写解码，不依赖 imagecodecs），以及 **16bit PNG**（RGB / RGBA / 灰度 / 灰度+alpha；用 libspng（pyspng）C 解码，12MP 约 0.2s；RGB 的 tRNS 透明色会自动转成 alpha）。有透明区域输出 16bit PSD，无透明输出 16bit CMYK TIFF。

低饱和/高饱和的前缀分开设（`--prefix` / `--prefix-hi`），文件名按实际走的路线自动选前缀。

### 2.3 常用参数

全部 22 项（主要 11 + 高级 11）见 `docs/switches.zh.md`；命令行参数由 `config.PARAM_META` 自动生成，`--help` 可查。最常调的：

| 参数 | 默认 | 说明 |
|---|---|---|
| `--split-threshold` | 0.475 | `colored = mean(C*>5)` 超过它走 hi（保彩度），否则走 lo（强增黑） |
| `--noise-level` | 0.003 | 16bit 域噪点，打散 8bit 色带 |
| `--no-bayer-dither` | 开 | 关掉抖动会出台阶 |
| `--no-step-soften-enable` | 开 | 关掉台阶软化，RGB 源会看到 K 板台阶 |
| `--wood-guard-strength` | 0.60 | 木色区降 K 的强度（防止木色发脏） |
| `--k-max` / `--tac-max` | 0.93 / 3.30 | **构建期参数**，改了必须重建 LUT |
| `--config x.json` | — | 从 JSON 读全部参数 |

---

## 3. 算法要点（判断异常时用）

**三条路线**（按源文件类型）：

1. **RGB 源**：台阶软化（16bit，输出不降位）→ 加噪点（16bit 域 ±0.3%）→ 暗部提亮（16bit 域）→ A2B 转 Lab（16bit 输入，输入侧不做 8bit 量化）→ 图级分流 → LUT 查表 → 输出（8bit 源：Bayer 抖动 → 8bit）
2. **CMYK 源 · 同族**（源 ICC 与目标 ICC 的 A2B 中位差 < 1.0）：源 A2B 直接取 Lab（不加噪）→ **固定 lo LUT**（不做图级分流，原图已有真实 K）→ K 不倒退 → 回读 ΔE 熔断
3. **CMYK 源 · 异族/无 ICC**：源 A2B + Lab 域微扰 → 图级分流 → LUT 查表 → V 判据纯 K 保护

**图级分流**：整张图走同一条 LUT（不是逐区域切换），判据 `colored = mean(C* > 5)`：

- `colored > 0.475` → **hi LUT**（以 lo 的 K 为基准双向爬山，最小化 4 项加权评分 `S = 5·(Δh/10)² + 0.4·(ΔC/30)² + 0.5·(1−K)² + (ΔL/20)²`，色相权重最高）
- 否则 → **lo LUT**（ΔE 达标解里 TAC 最小）

**LUT**：柱坐标 `(L, C_rel, h)` 120 × 65 × 120；`C_rel = C*/Cmax(L,h)`。构建期做 K 求解（lo 扫描取 TAC 最小 / hi 双向爬山取评分最小）+ 中性灰补 K + 木色保护 + TAC 封顶（只压最高 5%）+ 两步平滑（平滑 K → 重解 CMY → 平滑 CMY）。

---

## 4. 什么时候必须重建 LUT

以下参数**写进 LUT**，改了必须重建（`lut_hash` 变化）：

- 平滑：`lut_smooth`、`smooth_lo_k`、`smooth_lo_cmy`、`smooth_hi_k`、`smooth_hi_cmy`
- 油墨：`k_max`、`tac_max`、`de_tol`、`hi_r_lo`、`hi_r_hi`、`oog_fallback`
- 保护：`wood_guard`、`wood_guard_strength`、`light_gray_guard`、`light_gray_strength`

**不用重建**（运行时生效）：`rgb_lighten`、`noise_level`、`bayer_dither`、`step_soften_enable`、`v_protect_threshold`、`v_transition_band`、`split_threshold`、`color_c_thr`。

**换 ICC 必须换 LUT** —— LUT 是按某个 ICC 算出来的分色表，不能跨 ICC 复用（meta.json 的 md5 可核对）。

---

## 5. 典型调用

**单张 / 小批**

```bash
python cli/run.py --out ./out --lut-dir luts/japan2001 --prefix CMYK_ --prefix-hi HI_ ./images
```

**换印刷条件（另建一套 LUT，不动旧的）**

```bash
python cli/build_lut.py --icc "C:/Profiles/USWebCoatedSWOP.icc" --out luts/swop --tac 300 --kmax 90
python cli/run.py --out ./out_swop --lut-dir luts/swop ./images
```

**从 JSON 复现某一批**

```bash
python cli/run.py --out ./out --lut-dir luts/japan2001 --config ./out/run_config.json ./images
```

**GUI**（给不熟命令行的人）：`python gui/app.py`，或下载 Release 里的 exe。

---

## 6. 常见坑

1. **拿 RGB profile 当目标** → 校验阶段就该失败；目标必须是 CMYK + 有 B2A。
2. **跨 ICC 复用 LUT** → 分色结果整体错位。按 `meta.json` 的 ICC md5 核对。
3. **TAC/K 用 Japan 的默认值印美国活** → 超油墨上限。用 `--tac/--kmax` 或让程序按 ICC 推荐。
4. **以为「分区」分色** → 实际是**图级**分流：整张图选一条 LUT，LUT 内部逐像素查表。一图两况（上半彩、下半灰）时只能取一个取向。
5. **CMYK 同族源走了分流** → 不会：同族源固定 lo LUT + 保原 K（图级统计对已有 K 的图是错的）。
6. **关掉抖动/台阶软化后说「有台阶」** → 这两个默认开；关掉后台阶是预期结果（尤其 LA 渐变背景板）。
7. **构建 hi 前没有 lo** → hi 依赖 lo 的 K，必须先建 lo。
8. **构建中断** → 直接重跑，输出目录里的 `cmax.npz` 可复用，省 3 秒；LUT 文件被覆盖重建。

---

## 7. 验收（怎么判断结果正常）

- 内容丰富实拍图（Japan Color 条件、RGB 源）实测 ΔE 均值 **0.1~1.0**（12.8MP 场景图 0.96、11.2MP 产品图 0.14）；刻意构造的极端样本可能到 4 左右
- **K 均值明显上升**（场景图 58%、产品图 74%），TAC 均值 200~225%、p99.5 封在 324% 附近
- 同一 ICC 构建两次：**输出逐位一致（md5 相同）**
- 黑版图：K 版在暗部/阴影明显变黑，青版同步变浅（提黑保色的直接证据）
- 若 ΔE 异常偏高：先查 ICC 是否选错、TAC/K 是否设过低、LUT 是否与 ICC 匹配

---

## 8. 文件说明

| 路径 | 作用 |
|---|---|
| `cli/run.py` | 转换入口（参数自动生成） |
| `cli/build_lut.py` | LUT 构建入口（转发 scripts/build_lut.py） |
| `scripts/lut_cyl.py` | 柱坐标 LUT 构建 + 插值 |
| `scripts/kboost.py` | KBooster：ICC 变换、K 策略、B2A/A2B |
| `scripts/pipeline.py` | RGB 提亮、色域压缩 |
| `scripts/icc_tools.py` | ICC 校验 / 指纹 / TAC·K 推荐 |
| `config.py` | 全部参数集中定义（中英双语物理意义） |
| `gui/app.py` | 图形界面 |
| `docs/` | 参数表、ICC 工作流、界面截图 |
