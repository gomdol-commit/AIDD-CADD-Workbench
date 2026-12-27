# AIDD工作台（AIDD/CADD 分子设计工作台）

> Windows 桌面端 AIDD / CADD 分子设计工作台（PySide6 单文件 exe）。
> **私密仓库（Private）**：仅供项目所有者及授权人员使用。

- 当前版本：**v0.12.0**（2026-12-27 GitHub 发布瘦身版）
- 主程序：`AIDD_CADD_Workbench.exe`（267.5 MB，SHA-256 `f241fc3b99bd47a8eecc1a15bbd6e638b35f9af690242c7166971359bd28ebb4`）
- 自检：**80 项全部 PASS**（`AIDD_CADD_Workbench.exe --selftest`）
- 仓库本体仅含源码 / 文档 / 脚本（约 1.2 MB）；exe 通过 **GitHub Release** 附件分发；运行环境包（约 2.7 GB）**不上传**。

---

## 一、功能概览（4 个页面）

| 页面 | 功能 |
|---|---|
| 🧬 生成药物分子模型 | MolGPT `.pt` 权重生成分子 → RDKit 3D 嵌入 → 写出 PDB；结果表含 MW / 类药性列，支持 CSV 导出 |
| 🔬 单分子对接 | 受体自动准备（去水/去杂/加氢/电荷/原子类型）→ 自动定位口袋 → Vina 对接 → PLIP 相互作用 → 3D 交互视图 + PyMOL 渲染出图；新增 MW / 类药性列、Excel「配体性质」表、「📤 导出复合物与接触清单」（`_complex.pdb` / `_ligand_pose.sdf` / `_contacts.csv`） |
| 📦 批量对接 | 单蛋白×多配体 或 单配体×多蛋白；总表新增 MW / cLogP / TPSA / QED / 类药性列；汇总 Excel、汇总柱状图 |
| ⚛ 分子动力学 | OpenMM 全原子 MD：OpenFF Sage 配体 + AMBER ff14SB 蛋白 + TIP3P 水 + 0.15 M NaCl；最小化 → NVT/NPT 平衡 → 生产；模拟时长 `1/2/5/10/20/50/100/200/500/1000 ns` 并支持手输任意 `0.1–10000 ns`，存帧间隔按时长自动分档（总帧数 ≤1000）；轨迹分析（RMSD / RMSF / 氢键 / 接触残基 / Rg 等）、4 张图、`md_results.xlsx` |

通用特性：
- 类药性 / 理化性质：MW、cLogP、TPSA、HBD/HBA、可旋转键、芳香环、QED、Lipinski 违规数 / 是否通过、分子式（RDKit 描述符）。
- 表格体验：点表头排序（数值感知、空值置底、可取消）、Ctrl+C / 右键复制（所选 / 整行 / 全部 TSV）、右键导出 CSV。
- 错误信息友好化：中文一句话摘要 + 建议 + 可展开原始详情，日志保留原文。
- 界面记忆：窗口大小 / 位置、上次浏览目录。
- 🎨 换肤：深海军蓝 / 洁白浅色双皮肤；顶部白色标题栏 + 左侧边栏导航 + 卡片式布局。
- 单分子对接页「🧪 发送到分子动力学」一键衔接。

---

## 二、目录结构

```
GitHub版本/
├── README.md                  # 本文件
├── 使用说明.md                # 详细使用说明（安装、页面操作、常见问题）
├── 推送与发布.md              # 首次推送私有仓库 & 上传 Release 的步骤
├── 打包说明.md                # 从源码重新打包 exe 的说明
├── LICENSE                    # 版权与第三方许可证说明
├── SHA256SUMS.txt             # exe 校验值（含 payload 三个环境包的原校验值）
├── 一键安装.bat               # 有环境包时的一键安装入口
├── 启动_兼容模式.bat          # 软件 OpenGL 兼容模式启动（老显卡 / 远程桌面）
├── 校验附件.bat               # 双击校验 exe（及可选环境包）哈希是否完整
├── AIDD_CADD_Workbench.exe    # 瘦身主程序（.gitignore 忽略，不入库；Release 附件）
├── payload/
│   └── install.ps1            # 安装脚本（复制 exe、解压环境、80 项自检、建快捷方式）
├── scripts/
│   ├── build_exe.ps1          # 从源码重新打包（等价第 39 轮打包配方）
│   └── check_assets.ps1       # 校验附件哈希（由 校验附件.bat 调用）
└── desktop_app/               # 源码（不含 _vendor、data 测试残留、config.json）
    ├── main.py / app_config.py / theme.py / ...
    ├── widgets/               # 四个页面面板 + 导航壳
    ├── web/                   # 3Dmol 交互视图（viewer.html + 3Dmol-min.js）
    ├── data/gen/              # MolGPT 生成 worker（词表）
    ├── data/md/               # 分子动力学 worker（OpenMM）
    ├── tests/
    └── build.spec             # PyInstaller 配置（含瘦身规则）
```

> `.gitignore` 已忽略：`*.exe`、`payload/*.zip`、`desktop_app/_vendor/`、
> `desktop_app/data/{work,models,PDB,flame}/`、`desktop_app/config.json`、`dist/`、`build/`、`__pycache__/` 等。

---

## 三、快速开始

### 方式 A：本机已有环境（推荐，最快）

本机原来装过 AIDD工作台（`%LOCALAPPDATA%\AIDD_CADD\envs\` 已存在），或手头有旧便携包：

1. 从 GitHub **Releases** 页面下载 `AIDD_CADD_Workbench.exe`；
2. 直接双击运行；或覆盖 `%LOCALAPPDATA%\AIDD_CADD\AIDD_CADD_Workbench.exe` / 便携包根目录同名 exe 即可使用全部功能。

### 方式 B：全新电脑（环境包不随仓库分发，需自行准备）

运行环境共 3 个（约 2.7 GB，原便携包 `payload\` 中）：
`aidd_cadd_env.zip`（受体准备 / 生成，meeko + torch）、`pymol_render_env.zip`（PyMOL 出图渲染）、`md_env.zip`（OpenMM 分子动力学）。

1. **手动放置环境**：将三个环境目录放到 `%LOCALAPPDATA%\AIDD_CADD\envs\`，目录名分别为
   `aidd_cadd`、`pymol_render`、`md_env`，并把 `AIDD_CADD_Workbench.exe`、`使用说明.md`、`启动_兼容模式.bat` 放到 `%LOCALAPPDATA%\AIDD_CADD\`；
2. **或使用一键安装**：把三个环境 zip 放入 `payload\`，且 `AIDD_CADD_Workbench.exe` 位于仓库根目录，然后双击 `一键安装.bat`——
   自动解压到 `%LOCALAPPDATA%\AIDD_CADD`、运行 80 项自检、创建桌面快捷方式「AIDD工作台」。
3. 校验：双击 `校验附件.bat` 核对 exe 哈希与附件情况；或运行 `AIDD_CADD_Workbench.exe --selftest`，
   报告写入 `%APPDATA%\AIDD_CADD_Workbench\selftest.txt`，末行应为 `EXE SELFTEST OK` 且无 `[FAIL]`。

> 用户配置与输出：`%APPDATA%\AIDD_CADD_Workbench\`（`config.json`、`outputs\`、`selftest.txt`）；
> 安装/工作目录：`%LOCALAPPDATA%\AIDD_CADD\`（含 `envs\`）。不需要管理员权限、不需要联网、不需要安装 Python/Conda。

---

## 四、克隆仓库（私密）

```powershell
# 需要已登录有权限的 GitHub 账号（首次会弹出登录或要求 Personal Access Token）
git clone https://github.com/<你的GitHub用户名>/AIDD-CADD-Workbench.git
```

首次把本目录推到 GitHub 见 [`推送与发布.md`](推送与发布.md)。

---

## 五、exe 瘦身说明

| | 瘦身前 | 瘦身后 |
|---|---|---|
| 文件 | `AIDD_CADD_Workbench.exe`（v0.12.0 原版） | `AIDD_CADD_Workbench.exe`（GitHub 发布版） |
| 大小 | 382,073,214 B（364.4 MB） | **280,450,458 B（267.5 MB）** |
| 变化 | — | **-101,622,756 B（约 -26.6%）** |
| SHA-256 | `9e927fcd4e3d135a308ede26bc8e1fd290618bbc5a9148e86b1716cee9a57d86` | `f241fc3b99bd47a8eecc1a15bbd6e638b35f9af690242c7166971359bd28ebb4` |

瘦身手段（功能完全不变，80 项自检全过）：
1. **MKL 精简**：conda 的 NumPy 依赖的 MKL 被 PyInstaller 整包收集 24 个 DLL（压缩后 147 MB），实际运行时只需要
   `mkl_rt / mkl_core / mkl_intel_thread / mkl_avx2 / mkl_def` 与 `libcblas / liblapack / libblas / libiomp5md`；
   剔除 18 个不会加载的内核/工具库（avx512、mc3、tbb、sequential、vml_*、scalapack、blacs、cdft）。
   已在环境中以“仅保留该子集”的方式实测 `det / svd / eig / fft / matmul` 全部正常。
2. **Qt / WebEngine 翻译**：仅保留 `zh_CN/zh_TW` 翻译与 `zh-CN / zh-TW / en-US` 三个 WebEngine 语言包。
3. **WebEngine DevTools 资源包**：`qtwebengine_devtools_resources.pak`（9.3 MB）不参与界面运行，剔除。

保留项：`opengl32sw.dll`（`启动_兼容模式.bat` 软件渲染）、WebEngine 3D 交互视图（3Dmol）、全部功能模块。

---

## 六、从源码重新打包

需要：Windows 10/11 x64 + `envs\aidd_cadd`（Python 3.11 + PyInstaller）+ `desktop_app\_vendor`（PySide6 6.8.1 + `bin\vina.exe`，不随仓库分发）。
详见 [`打包说明.md`](打包说明.md)，命令：

```powershell
scripts\build_exe.ps1
```

产物：`desktop_app\dist\AIDD_CADD_Workbench.exe`；打包后按「快速开始」步骤验证 `--selftest` 80/80。

---

## 七、版本要点

- **v0.12.0**（2026-12-23 功能 + 2026-12-27 瘦身发布版）：分子动力学模拟时长扩展（10 档预设 + 任意输入 `0.1–10000 ns`、存帧间隔自动分档、>10 ns 确认提示）。
- v0.11.2：显示名统一为「AIDD工作台」（桌面快捷方式 / 标题栏 / 帮助 / 安装器）。
- v0.11.1：对接页「出图颜色」4 个按钮按底色自动选黑/白字。
- v0.11.0：类药性/理化性质面板（贯穿生成 / 单分子 / 批量对接表与导出）；对接复合物一键导出；结果表排序 / 复制 / 导出 CSV；错误弹窗中文友好化；窗口与目录记忆。
- v0.10.0：换肤（深海军蓝 / 洁白浅色）。
- v0.9.0：分子动力学页（OpenMM 全原子 MD）。
- 更早：分子生成、单分子对接、批量对接、PLIP 修复、高清出图等。

详细使用见 [`使用说明.md`](使用说明.md)。

---

## 八、License

私密项目，保留所有权利；第三方组件遵循各自开源许可证（PLIP / OpenBabel 为 GPL-2.0，对外分发需履行 GPL 义务），详见 [`LICENSE`](LICENSE)。
