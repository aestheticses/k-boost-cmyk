# 测试流程 ｜ Testing

## 一、一键自检（推荐，约 15 秒）

**源码**：

```bash
python scripts/selftest.py
```

**EXE**（双击不行，需在命令行/快捷方式里加参数）：

```bat
k-boost-cmyk.exe --selftest
```

结果同时打印并写入 `%TEMP%\kboost_selftest_report.txt`；退出码 **0 = 全部 PASS**，**1 = 有 FAIL**。

### 自检项（10 项）

| 项 | 检查内容 | 判定 |
|---|---|---|
| `env_import` | numpy / PIL / lcms16 / kboost / pipeline / lut_cyl / lut_cmyk / config / psdread / psdwrite / build_lut 可导入 | 无 ImportError |
| `env_lcms_dll` | `LCMS()` 实例化 | lcms2 DLL 可加载 |
| `env_srgb` | sRGB profile 存在 | 路径有效 |
| `entry_smoke` | 公开入口：cli/run.py --help、cli/build_lut.py --help、headless 导入、gui.app 导入 | 全部退出码 0（exe 内 SKIP） |
| `lut_build_small` | 用 ICC 构建 32×16 小网格 lo+hi | npz 可加载、dtype uint16、维度正确（约 9 s） |
| `convert_rgb` | 合成 RGB 图 → CMYK JPEG | 尺寸不变、mode=CMYK、带 ICC、ΔE < 5 |
| `convert_cmyk_samefam` | CMYK 同族源 → E 方案 | 走 E 路线、报告不得标 hi、ΔE < 2 |
| `convert_formats` | RGB TIF / 16bit 灰度 TIF / CMYK 无 ICC JPG | 8bit 源 → CMYK JPG；**16bit 源 → 16bit CMYK TIFF**（不降位） |
| `convert_transparent_psd` | RGBA → CMYK+透明 PSD | 合成图 5 通道、layer_count=-1、图层通道 [-1,0,1,2,3]（与 Photoshop 同构） |
| `gui_smoke` | 建窗口、参数控件、控件不越界（exe 下记录「GUI 代码已加载」） | 窗口 ≥1100×600、控件 ≥30、越界 0 |

### ICC 定位顺序

1. `--icc <path>` 参数
2. 环境变量 `KBOOST_SELFTEST_ICC`
3. exe/仓库同级 `luts/*/meta.json` 里记录的 ICC
4. 技能自带的测试 ICC（只有源码树里有）

找不到 ICC 时，`lut_build_small` / `convert_*` 三项标 **SKIP**（不算失败），其余照常。

## 二、GUI 手工验收（约 10 分钟）

1. **启动**：窗口默认 1180×900，左/中/右三栏（输入+ICC ／ 主要设置+说明 ／ 输出+高级设置）
2. **输入**：连续两次拖入不同文件夹 → 文件**累加**（不覆盖）、列表可滚动、重复文件自动去重
3. **构建 LUT**：选 ICC → 点「构建…」→ 填 TAC/K → 开始构建
   - 日志框持续滚动（`[1/3] Cmax 表…`、`lo 粗扫 1/21 …`）
   - 底部进度条 **0% → 100% 真实推进**，状态栏显示阶段和百分比
   - 约 6 分钟完成，弹出「完成」框；`luts/<名>/` 下出现 `cmax.npz`、`lut_cyl_lo.npz`、`lut_cyl_hi.npz`、`meta.json`
4. **转换**：拖图 → 输出目录 → 开始转换 → 进度条按「已完成/总数」推进，输出 JPEG 为 CMYK
5. **透明图**：拖入带透明通道的 PNG → 输出 `*_trans.psd`，Photoshop 打开透明保留
6. **参数**：改运行期参数立即生效；改构建期参数需重建 LUT；「恢复默认」刷新界面
7. **关闭**：转换/构建进行中点关闭应被拒绝并提示

## 三、自动化回归（开发用）

| 脚本 | 用途 |
|---|---|
| `_review/verify_gui_build.py` | 用小网格替身验证 GUI「构建」按钮整条路径：线程、日志重定向、进度回调、完成回调、弹框 |
| `_review/gui_3col_v2_check.py` | 三栏布局 / 输入累加 / 控件越界与文字裁切自检 |
| `_review/verify_progress.py` | 构建进度回调单调性与阶段序列 |
| `_review/gui_layout_check.py` | 单栏布局越界检查（旧脚本，保留参考） |

## 四、发布前检查（gate，必跑）

**一键检查**（发布包结构 + 公开入口冒烟 + selftest + exe + 装包，约 1 分钟）：

```bash
# 本机全量（有 ICC/LUT 时用环境变量指定）
set KBOOST_ICC=D:\...\JapanColor2001Coated.icc
set KBOOST_LUT=D:\...\luts\Japan_Color_2001_Coated
python tools/release_check.py

# 只做结构 + 入口冒烟（pre-push / CI 用，约 5 秒）
python tools/release_check.py --quick
```

检查项：发布包结构（根 `package.json`、`dsh-bundle` 四件套、`cordis.patch.yml` 包名、`SKILL.md` 副本与发布源一致、无本机敏感路径）、公开入口冒烟、selftest、exe（`--selftest` + 透明图转换 + PSD 结构）、DSH 临时 profile 装包识别为 bundle。

**pre-push 钩子**：`hooks/install.ps1` 安装后，`git push` 前自动跑 `--quick`，失败会阻止推送（确需绕过用 `git push --no-verify`）。

**CI**：`.github/workflows/release-check.yml` 在 GitHub Actions（Windows）上跑同样的结构 + 入口 + selftest（CI 无 ICC，LUT 相关项 SKIP）。

## 五、发版前检查清单

- [ ] `python tools/release_check.py` → 全 PASS（WARN 需人工确认）
- [ ] GUI 手工验收 §二 全过
- [ ] 发布版 exe 启动日志 `%TEMP%\kboost_gpu_probe.txt` 含 `gpu_probe=disabled(release build)`
- [ ] 自用 GPU 版启动日志含 `device=cuda`
- [ ] README / docs/switches 与参数面板一致（18 个可见参数）
- [ ] `tools/assemble_release.py` 生成的 zip 含 `scripts/selftest.py` 与根 `package.json`
