# ICC 准备与 LUT 构建

本工具**不附带 ICC，也不附带 LUT**。要转换，需要：

```
你的目标 ICC  ──(build_lut.py，约 12 分钟)──▶  LUT（2 个 npz）
                                              │
图片 --(run.py / GUI，用 LUT 分色)──▶ CMYK JPG / 透明 PSD
```

LUT 只需构建一次，之后一直复用；换 ICC、改 TAC/K 上限才需要重建。

> **平台：仅 Windows x64。** `scripts/liblcms2-2.dll` 是 Windows 二进制，源码里
> `lcms16.py` 只查找 Windows DLL，sRGB 工作空间也回退到 Windows 系统色彩目录，
> 因此 macOS / Linux 目前**不能**直接运行（exe 与源码都仅 Windows）。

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
| `meta.json` | ICC 指纹、构建参数快照、文件 md5、耗时、TAC/K——运行时用它校验与展示 |

## 3. 转换

**命令行**：

```bat
python cli/run.py --out 输出目录 --lut-dir luts/japan2001 --prefix CMYK_ --prefix-hi HI_ 图片文件夹
```

- 给 `--icc` 而不给 `--lut-dir` 时，程序会在 `luts/*/meta.json` 里按 ICC 的 md5 自动找已构建好的 LUT。
- 只给 `--lut-dir` 时，会从该 LUT 的 `meta.json` 里找回目标 ICC；**--icc 与 --lut-dir 同时给**
  时会校验两者 md5 是否一致，不一致直接报错（防止跨 ICC 误用 LUT）。
- `--dry-run`：只打印生效参数与目标——**不转换、不创建输出目录、不写任何文件**。
- `--config`：从 JSON 读参数，命令行优先；**也可以直接传 `run_config.json`**（见下）。

**run_config.json（可复现）**：每次真实转换会在输出目录写 `run_config.json`：

```json
{
  "schema": "k-boost-cmyk/run_config@2",
  "config": { "split_threshold": 0.475, "...": "全部 29 个参数（对象）" },
  "lut_hash": "参数指纹",
  "target": { "icc": "...", "md5": "...", "lut_dir": "...", "ink_limits": { "tac_pct": 330, "k_max_pct": 93 } },
  "files": ["a.jpg", "b.png"],
  "prefix": "CMYK_", "prefix_hi": "HI_"
}
```

复现某一批的参数：`python cli/run.py --out 新目录 --lut-dir <同一LUT> --config 上次输出目录/run_config.json 图片...`。
`config` 是**对象**（不是字符串），`lut_hash` 与本次生效参数一一对应；旧版双层编码的
run_config.json 也能读（自动解开一层）。

**退出码**：

| 码 | 含义 |
|---|---|
| 0 | 全部成功 |
| 1 | 有文件失败（部分成功） |
| 2 | 参数错误（JSON 类型/未知参数名/校验不通过） |
| 3 | 目标 ICC / LUT 错误（缺失、缺文件、md5 不匹配） |
| 4 | 没有可处理的文件 |

**图形界面**：

```bat
python gui/app.py
```

② 里选 ICC → 点「构建…」（或选已构建过的 ICC 会自动识别）→ ① 拖入图片 → ④ 设输出目录 → 开始转换。
GUI 说明：构建期参数（平滑核 / ΔE 容差 / 木色 / 极浅灰）在点「构建 LUT」时按主面板当前值生效，
改完需重建 LUT；「恢复默认」会刷新界面显示；开始转换后参数与目标控件会锁定；转换/LUT 构建
进行中关窗会被拒绝（避免留下不完整文件）。

## 4. 哪些参数影响 LUT（构建期参数已接线）

分两类：

- **运行期参数**（8 个）：改完立即生效，不需要重建 LUT。
- **构建期参数**（10 个）：点「构建 LUT」时按主面板当前值传给构建器，**改完必须重建 LUT**
  才生效。TAC/K 上限不在参数面板里，只在「构建 LUT」对话框或 CLI `--tac/--kmax` 中设置。

18 个可见参数（`docs/switches.zh.md` 有逐项状态列）：

- **运行期生效（8 个）**：`rgb_lighten`、`noise_level`、`bayer_dither`、`step_soften_enable`、
  `v_protect_threshold`、`v_transition_band`、`split_threshold`、`color_c_thr`。
- **构建期 · 已接线（10 个）**：`wood_guard`、`wood_guard_strength`、`light_gray_guard`、
  `light_gray_strength`、`lut_smooth`、`de_tol`、`smooth_lo_k`、`smooth_lo_cmy`、
  `smooth_hi_k`、`smooth_hi_cmy`——点「构建 LUT」时按主面板当前值传入构建器；
  命令行用 `build_lut.py --config 参数.json`。默认值与原先硬编码常量逐位相同，
  所以不调参时构建结果不受影响。

> TAC/K 上限（`k_max` / `tac_max`）已从参数面板下架：它们只在「构建 LUT」对话框
> （或 CLI `--tac/--kmax`）里设置。旧 `hi_r_lo` / `hi_r_hi`（v5.13 之前 hi 算法的
> r=C*/Cmax 门控）也已归入隐藏参数——当前 hi 改用双向爬山 + 加权评分，不再有 r 门控；
> 这些字段保留仅为兼容旧 `run_config` 正常加载。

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

**Q：改了「木色保护 / LUT 平滑 / ΔE 容差」怎么没变化？**
A：这些是构建期参数：改完要点「构建 LUT」**重建 LUT** 才会生效（单张转换不受影响）。
如果还没重建，旧 LUT 仍按旧参数分色。命令行构建时用 `build_lut.py --config 参数.json` 传入。

**Q：构建出来的 ΔE 应该多少？**
A：标准样本（Japan Color 条件、RGB 源）实测 ΔE 均值 0.2~4.3，p95 通常 < 1。若明显偏高，
先检查 ICC 是否选错（比如把 RGB profile 当目标），或 TAC/K 设得过低。
