# ICC 准备与 LUT 构建

本工具**不附带 ICC，也不附带 LUT**。要转换，需要：

```
你的目标 ICC  ──(build_lut.py，约 12 分钟)──▶  LUT（2 个 npz）
                                              │
图片 --(run.py / GUI，用 LUT 分色)──▶ CMYK JPG / 透明 PSD
```

LUT 只需构建一次，之后一直复用；换 ICC 或改「影响 LUT 的参数」才需要重建。

## 1. 准备目标 ICC

需要一个 **CMYK 打印机（printer class）profile**，代表你的实际印刷条件：

| 印刷条件 | 常见 profile |
|---|---|
| 日本涂布纸 | `JapanColor2001Coated.icc` |
| 美国卷筒涂布（SWOP） | `USWebCoatedSWOP.icc`、`SWOP2006_Coated3v2.icc` |
| 欧洲涂布 | `CoatedFOGRA39.icc`、`ISOcoated_v2_eci.icc` |
| 非涂布 | `UncoatedFOGRA29.icc`、`USWebUncoated.icc` |

**从哪里找**（按优先级）：

1. Adobe 软件安装目录：`...\Adobe\Acrobat\...\Color\Profiles\`、InDesign/Photoshop 的
   `Presets` 或 `Resources\Color\` 子目录
2. CorelDRAW：`...\CorelDRAW Graphics Suite 20xx\Color\`（本机就有一整套）
3. 打印机/印厂提供的 profile（最准确——就是他们要印的条件）
4. 官方渠道：JPMA 的 Japan Color 2001 Reference Kit（付费 CD-ROM）

> 本仓库不随附 ICC：`JapanColor2001Coated.icc` 的版权归 Adobe/JPMA，分发有许可约束。

**校验**：

```bat
python scripts/icc_tools.py "C:\Profiles\JapanColor2001Coated.icc"
```

会打印色彩空间、描述、md5，并检查它是否具备 B2A（Lab→CMYK）表、能否当目标 profile。
只有 **CMYK** 且 **有 B2A** 的 profile 才能用于构建。

## 2. 构建 LUT

```bat
python cli/build_lut.py --icc "C:\Profiles\JapanColor2001Coated.icc" --out luts/japan2001
```

或者：`python scripts/build_lut.py --icc ... --out ...`（同一实现）。

**耗时**（CPU，8~16 线程）：cmax 约 3 秒、lo 约 6~9 分钟、hi 约 3~5 分钟，合计 **约 12 分钟**。

**TAC 上限 / K 上限**：构建时按 ICC 描述自动推荐，可用 `--tac/--kmax` 覆盖：

| ICC 描述含 | TAC | K |
|---|---|---|
| japan | 330% | 93% |
| fogra / iso / pso / coated / eci | 330% | 93% |
| swop / us web / gracol | 300% | 90% |
| uncoated / newsprint / snap / paper | 300% | 88% |
| 认不出 | 300% | 90%（保守） |

```bat
:: 手动覆盖（比如印厂要求 TAC 小于 290%）
python cli/build_lut.py --icc "...\USWebCoatedSWOP.icc" --out luts/swop --tac 290 --kmax 88
```

不同印刷条件必须用不同 TAC/K——照 Japan 的 330% 印美国 SWOP 会超油墨上限。

**产物**（输出目录下）：

| 文件 | 内容 |
|---|---|
| `cmax.npz` | 该 ICC 的色域边界表 Cmax(L,h)（点云法生成或复用出厂表） |
| `lut_cyl_lo.npz` | 低饱和路径 LUT（强增黑，约 6 MB） |
| `lut_cyl_hi.npz` | 高饱和路径 LUT（彩度优先，约 6 MB） |
| `meta.json` | ICC 指纹、全部构建参数、文件 md5、耗时、TAC/K——运行时用它校验与展示 |

## 3. 转换

**命令行**：

```bat
python cli/run.py --out 输出目录 --lut-dir luts/japan2001 --prefix CMYK_ --prefix-hi HI_ 图片文件夹
```

给 `--icc` 而不给 `--lut-dir` 时，程序会在 `luts/*/meta.json` 里按 ICC 的 md5 自动找已经构建好的 LUT。

**图形界面**：

```bat
python gui/app.py
```

② 里选 ICC → 点「构建…」（或选已构建过的 ICC 会自动识别）→ ① 拖入图片 → ④ 设输出目录 → 开始转换。

## 4. 什么时候需要重建 LUT

`run_config.json` / `meta.json` 里记录了「参数指纹（lut_hash）」。以下参数**影响 LUT 内容**，
改任意一个都要重建：

- 平滑：`lut_smooth`、`smooth_lo_k`、`smooth_lo_cmy`、`smooth_hi_k`、`smooth_hi_cmy`
- 油墨：`k_max`、`tac_max`、`de_tol`、`hi_r_lo`、`hi_r_hi`、`oog_fallback`
- 保护：`wood_guard`、`wood_guard_strength`、`light_gray_guard`、`light_gray_strength`
- 网格：`lut_grid`（v5.13 起固定柱坐标，一般不动）

**不影响 LUT**（改了立即生效，不用重建）：`rgb_lighten`、`noise_level`、`bayer_dither`、
`step_soften_enable`、`v_protect_threshold`、`v_transition_band`、`split_threshold`、`color_c_thr`。

## 5. 常见问题

**Q：构建到一半报内存错误？**
A：柱坐标构建约 936,000 点，峰值内存约 4~6 GB。关掉其他程序，或调小 `--which lo` 分批建
（先 lo 再 `--which hi`，hi 会读同目录的 lo）。

**Q：只构建 hi 行不行？**
A：不行。hi 路径要知道 lo 的 K（K 掺 K0、中性灰补 K 都读 lo），所以必须先有 lo。
`--which hi` 时输出目录里必须有 `lut_cyl_lo.npz`。

**Q：为什么 LUT 不能直接下载？**
A：LUT 是「用某个 ICC 算出的分色数据」，随仓库分发会等于变相分发那个 ICC。用你自己的 ICC
现场构建，既干净又贴合你的实际印刷条件。

**Q：构建出来的 ΔE 应该多少？**
A：标准样本（Japan Color 条件、RGB 源）实测 ΔE 均值 0.2~4.3，p95 通常 < 1。若明显偏高，
先检查 ICC 是否选错（比如把 RGB profile 当目标），或 TAC/K 设得过低。
