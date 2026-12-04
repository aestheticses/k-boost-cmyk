# k-boost-cmyk ｜ 提黑保色转 CMYK

把图片按**指定的 CMYK 印刷条件**重新分色：保持 Lab 颜色基本不变，同时把大量 CMY 换成黑版（K），
从而**降低总墨量（TAC）**、减少油墨、缩短干燥时间，并让大面积灰白区以「单色黑为主 + 少量 CMY 修正」
的方式分色，避免灰部发脏。

![界面](docs/images/gui.png)

## 适用场景

- 产品目录 / 室内场景照要上 CMYK 印刷机，印厂要求更低的总墨量
- 客户要求「颜色别变」，但想省墨、想黑更扎实
- 灰白背景多的图（白墙、浅灰底板）——最容易被高 GCR 搞得发脏、跳阶，本工具重点处理这块
- 高饱和图（红木、灯光、彩色场景）走另一条「彩度优先」路径，避免被增黑洗掉彩度

## 它不是什么

- **不是**通用色彩管理替代品：只做一件事——按你提供的目标 ICC 做保色增黑分色
- **不附带 ICC，也不附带 LUT**（原因见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)）。
  LUT 用你自己的 ICC 现场构建一次（约 12 分钟），之后一直复用
- 不承诺「绝对正确」的 GCR：双路径参数是针对产品/场景摄影调的，不适合艺术画稿、专色作业

## 原理（简版）

```
图片 ──▶ Lab ──▶ [按彩色面积占比分流] ──┬─▶ lo LUT（强增黑：灰白区单色黑为主）
                                        └─▶ hi LUT（彩度优先：饱和区保彩度）
                                                  └─▶ CMYK（JPEG q100 4:4:4 / 透明 PSD）
```

- LUT 是**柱坐标** `(L, C_rel, h)` 网格（120 × 65 × 120），由目标 ICC 的 B2A 表 + K 选择求解器
  构建，再做两步平滑消除 K 台阶
- 分流判据是**彩色面积占比**（`mean(C* > 5)`），不是旧的 v 判据
- 可选处理：RGB 暗部提亮、16bit 噪点、8bit Bayer 抖动、台阶软化（8bit 高低频分频软阈值）、
  V 判据纯 K 保护、木色保护、极浅灰掺 CMY
- 每次运行写 `run_config.json`，任何一批结果都可复现

## 安装

```bash
git clone https://github.com/<you>/k-boost-cmyk.git
cd k-boost-cmyk
pip install numpy Pillow psd-tools tifffile
pip install tkinterdnd2     # 只有图形界面需要
pip install torch           # 可选：LUT 插值的 GPU 加速
```

Python 3.10+。Windows 下 lcms2 运行时已附带（`scripts/liblcms2-2.dll`）。

## 三步上手

**1. 准备一个你有权使用的 CMYK 打印机 profile**（Adobe/Corel 安装目录里通常有，
或直接问印厂要他们实际印刷条件的 profile）。必须是 CMYK 且带 B2A 表。

**2. 构建 LUT（一次性，约 12 分钟）**

```bash
python cli/build_lut.py --icc "C:/Profiles/JapanColor2001Coated.icc" --out luts/japan2001
```

TAC 上限 / K 上限会按 profile 名自动推荐（日本 330%/93%、美国 SWOP 300%/90%、非涂布 300%/88%），
也可以用 `--tac 300 --kmax 90` 手动指定——**不同印刷条件必须用不同上限**。

**3. 转换**

命令行：

```bash
python cli/run.py --out 输出目录 --lut-dir luts/japan2001 --prefix CMYK_ --prefix-hi HI_ 图片文件夹
```

图形界面：

```bash
python gui/app.py
```

详细说明（ICC 从哪找、构建耗时、什么时候必须重建）：**[docs/icc-workflow.md](docs/icc-workflow.md)**

## 参数

共 22 个可调参数（主要设置 11 + 高级设置 11），每个都带中英双语物理意义：

- [docs/switches.zh.md](docs/switches.zh.md)
- [docs/switches.en.md](docs/switches.en.md)

其中 `tac_max` / `k_max` 是**构建期参数**（写进 LUT），改了必须重建。

## 实测数据（Japan Color 2001 Coated，标准流程）

| 样本 | ΔE 均值 | 路线 |
|---|---|---|
| 1.jpg（高饱和） | 3.71 | hi |
| 3.jpg（高饱和） | 4.26 | hi |
| 18_key-west.jpg（低饱和） | 0.25 | lo |
| 11_plumes.jpg（低饱和） | 0.24 | lo |

同一份 ICC 构建两次：**逐位一致（md5 相同）**。换用美国油墨 profile（US Web Coated SWOP v2）
构建结果同样健康（无 NaN、K 行间差 p99 ≈ 0.028、TAC 封顶、边界正确）——跨印刷条件的 ΔE 变大是必然的。

## 许可

**GPL-3.0-only**，见 [LICENSE](LICENSE)。第三方组件与「不附带 ICC/LUT」的说明见
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。

## 状态

早期公开版本。核心算法已用于实际产品目录生产，但打包、文档和边界情况还在打磨。
欢迎 issue / PR。
