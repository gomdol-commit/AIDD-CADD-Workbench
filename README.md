# AIDD工作台 (AIDD/CADD Workbench)

**Windows desktop workbench for AI drug design: generate molecules, dock with AutoDock Vina, and run OpenMM molecular dynamics.**

AIDD工作台 is a single-file PySide6 desktop application that covers the core CADD loop in one place: generate drug-like molecules from a MolGPT checkpoint, dock them into a protein (single or batch, AutoDock Vina + PLIP), inspect the poses in an interactive 3D viewer with PyMOL-rendered figures, and run all-atom molecular dynamics (OpenMM, OpenFF Sage + AMBER ff14SB + TIP3P) — with a shared drug-likeness panel (MW, cLogP, TPSA, HBD/HBA, rotatable bonds, aromatic rings, QED, Lipinski violations, formula), sortable/exportable result tables, one-click complex export and a dark-navy / light dual skin.

> The desktop UI is in Chinese; README, code comments and screenshot captions are in English. The full Chinese manual is in [`使用说明.md`](使用说明.md). This is a private repository — the runtime environments (~2.7 GB) are not published here; only the slimmed exe is attached to the GitHub Release.

![AIDD工作台 overview](docs/screenshots/overview.png)

## Features

- **Generate drug molecules** — pick a MolGPT `.pt` checkpoint (`moses2` / `guacamol2` vocabularies auto-detected), sample *N* valid molecules (RDKit parse + 3D embedding + MMFF94 optimisation), write PDB files and a CSV; result table shows MW / drug-likeness with full-property tooltips.
- **Single-ligand docking** — automatic receptor preparation (remove water / heteroatoms, add hydrogens, charges, atom types), automatic pocket box (co-crystal ligand or geometry cleft search), AutoDock Vina docking, PLIP interaction analysis, interactive 3D view (3Dmol) + four-view local close-ups, HD figures, Excel results with a ligand-properties sheet.
- **One-click complex export** — `<stem>_complex.pdb` (receptor ATOM + ligand HETATM/LIG + CONECT), `<stem>_ligand_pose.sdf` (meeko bond-order restoration) and `<stem>_contacts.csv` (PLIP contact list).
- **Batch docking** — one protein × many ligands or one ligand × many proteins; summary Excel with MW / cLogP / TPSA / QED / drug-likeness columns and a summary bar chart; sorting is disabled while a batch is running.
- **Molecular dynamics** — OpenMM all-atom MD: protein + OpenFF Sage ligand in TIP3P water with 0.15 M NaCl; minimisation → NVT → NPT → production. Duration presets `1 / 2 / 5 / 10 / 20 / 50 / 100 / 200 / 500 / 1000 ns` plus free input `0.1–10000 ns`; frame interval scales automatically (`max(10 ps, duration ns)`) so every run stores at most ~1000 frames; long runs ask for confirmation. Trajectory analysis: backbone / ligand RMSD, per-residue Cα RMSF, protein–ligand H-bonds, contact residues, Rg, COM distance, with four plots and an Excel report.
- **Drug-likeness panel** — RDKit descriptors across generate / single docking / batch docking tables and exports.
- **Table tools** — click-to-sort headers (numeric aware, empty values sink, toggleable), Ctrl+C / right-click copy (selection / current row / all as TSV), right-click CSV export.
- **Friendly errors & memory** — error dialogs show a one-line Chinese summary + suggestion + expandable raw detail (logs keep the original); window rectangle and last-used folders are remembered.
- **Dual skin** — dark navy (default) and light theme via the `🎨 换肤` menu, including the embedded 3D viewer.
- **Offline, no install** — no admin rights, no Conda / Python needed on the target machine, no network access or telemetry.

## Screenshots

| Generate molecules | Single-ligand docking |
|---|---|
| ![generate](docs/screenshots/generate.png) | ![docking](docs/screenshots/docking.png) |

| Batch docking | Molecular dynamics |
|---|---|
| ![batch](docs/screenshots/batch.png) | ![md](docs/screenshots/md.png) |

**Dark navy (default) vs light skin**

![dark and light skins](docs/screenshots/skins.png)

**Trajectory analysis from a real test run (50 ps production, 1T8I + ligand)**

![md analysis](docs/screenshots/md_analysis.png)

## Repository layout

```
AIDD-CADD-Workbench/
├── README.md                  this file
├── 使用说明.md                full Chinese user manual
├── 打包说明.md                build / slim rules / verification notes
├── 推送与发布.md              git push & GitHub Release procedure
├── LICENSE                    copyright + third-party licences
├── CONTRIBUTORS.md            contributors list
├── .gitignore                 ignores exe / env zips / _vendor / build caches
├── SHA256SUMS.txt             exe checksum (env-zip checksums archived as comments)
├── 一键安装.bat               one-click installer entry (needs payload\*.zip env zips)
├── 启动_兼容模式.bat          software-OpenGL compatibility launcher
├── 校验附件.bat               checks the exe (and optional env zips) against SHA256SUMS.txt
├── AIDD_CADD_Workbench.exe    slimmed single-file exe (267.5 MB, git-ignored; Release asset)
├── docs/
│   └── screenshots/           UI captures + analytics composite used by this README
├── payload/
│   └── install.ps1            installer: copy exe, unpack envs, run 80-item selftest, make shortcut
├── scripts/
│   ├── build_exe.ps1          rebuild the exe from source (PyInstaller, slim rules in build.spec)
│   └── check_assets.ps1       checksum verification used by 校验附件.bat
└── desktop_app/               source code (no _vendor, no test data, no config.json)
    ├── main.py                entry: 4-tab window, title bar, help, --selftest (80 checks)
    ├── app_config.py          version, paths, config memory
    ├── docking_bridge.py      receptor/ligand prep, Vina, PLIP, complex/SDF/CSV export, Excel
    ├── batch_bridge.py        batch scan / summary workbook / bar chart
    ├── figure_bridge.py       PyMOL rendering, four-view figures, HD export
    ├── gen_bridge.py          MolGPT generation worker bridge
    ├── md_bridge.py           MD settings, frame-interval scaling, Excel report
    ├── ligand_props.py        RDKit descriptors + Lipinski + QED
    ├── molecule_viewer.py     3Dmol interactive view (QWebEngineView)
    ├── theme.py               navy / light palettes and styled fragments
    ├── ui_tables.py           TableTools: sorting, copy, CSV export
    ├── ui_errors.py           friendly error mapping
    ├── widgets/               gen / docking / batch / md panels + nav shell
    ├── web/                   viewer.html + 3Dmol-min.js
    ├── data/gen/              gen_worker.py, molgpt_model.py, vocabularies
    ├── data/md/               md_worker.py (OpenMM, runs in envs\md_env)
    ├── tests/                 viewer zoom regression test
    └── build.spec             PyInstaller spec (includes conservative slim rules)
```

## Quick start

**Target OS:** Windows 10 (1803+) / Windows 11, 64-bit. No admin rights required.

### Option A — existing setup (recommended)

If this PC already has the runtime environments under `%LOCALAPPDATA%\AIDD_CADD\envs\` (or you keep the old portable package):

1. Download `AIDD_CADD_Workbench.exe` (267.5 MB) from the **Releases** page.
2. Run it directly, or overwrite `%LOCALAPPDATA%\AIDD_CADD\AIDD_CADD_Workbench.exe` / the portable-package exe — all four pages work as before.

### Option B — fresh PC

The three runtime environments (~2.7 GB) are **not** in this repository or the GitHub Release — they only exist in the original portable package's `payload\` (`aidd_cadd_env.zip`, `pymol_render_env.zip`, `md_env.zip`):

- **Manual:** place the three folders under `%LOCALAPPDATA%\AIDD_CADD\envs\` as `aidd_cadd`, `pymol_render`, `md_env`, and put `AIDD_CADD_Workbench.exe` next to them;
- **Or one-click:** copy the three zips into `payload\`, keep `AIDD_CADD_Workbench.exe` in the repo root and double-click `一键安装.bat` — it unpacks to `%LOCALAPPDATA%\AIDD_CADD`, runs the 80-item selftest and creates the desktop shortcut `AIDD工作台`.

What each environment is for:

| Environment | Used by |
|---|---|
| `envs\aidd_cadd` | molecule generation (torch), receptor preparation (meeko), ligand descriptors |
| `envs\pymol_render` | PyMOL HD rendering of docking poses |
| `envs\md_env` | molecular dynamics (OpenMM, OpenFF, AmberTools, PDBFixer, MDTraj) |

### Verify the download

- Double-click `校验附件.bat` (compares the exe against `SHA256SUMS.txt`; the env-zip checksums are archived as comments and not checked), or
- Run `AIDD_CADD_Workbench.exe --selftest` → report in `%APPDATA%\AIDD_CADD_Workbench\selftest.txt`, expected **80 `[PASS]`, 0 `[FAIL]`, last line `EXE SELFTEST OK`**.

### Build from source

Requires Windows x64, the `envs\aidd_cadd` build environment (Python 3.11 + PyInstaller) and `desktop_app\_vendor\` (PySide6 6.8.1 runtime + `bin\vina.exe`, ~474 MB, not in git):

```powershell
scripts\build_exe.ps1
```

Output: `desktop_app\dist\AIDD_CADD_Workbench.exe`; verify with `--selftest` (see [`打包说明.md`](打包说明.md)).

## Slim release build

| | Original v0.12.0 | Slim release (this repo) |
|---|---|---|
| exe size | 382,073,214 B (364.4 MB) | **280,450,458 B (267.5 MB)** |
| change | — | **−101,622,756 B (−26.6 %)** |
| SHA-256 | `9e927fcd…9a57d86` | `f241fc3b99bd47a8eecc1a15bbd6e638b35f9af690242c7166971359bd28ebb4` |

The slim build keeps every feature and passes all 80 selftest checks. What was removed:

1. **MKL variants numpy never loads on x64 Windows** — conda NumPy pulls 24 MKL DLLs (~147 MB compressed); only `mkl_rt / mkl_core / mkl_intel_thread / mkl_avx2 / mkl_def` plus `libcblas / liblapack / libblas / libiomp5md` are kept (verified in the environment with only that subset: `det / svd / eig / fft / matmul` all pass).
2. **Unused Qt / WebEngine translations** — only `zh_CN / zh_TW` `.qm` files and the `zh-CN / zh-TW / en-US` locale paks are kept.
3. **WebEngine DevTools resources** — `qtwebengine_devtools_resources.pak` (9.3 MB compressed) is not used by the UI.

Kept on purpose: `opengl32sw.dll` (software OpenGL for `启动_兼容模式.bat`) and the full WebEngine 3D viewer.

## Data & paths

| Path | Content |
|---|---|
| `%LOCALAPPDATA%\AIDD_CADD\` | installation (`AIDD_CADD_Workbench.exe`, `envs\`, `使用说明.md`) |
| `%APPDATA%\AIDD_CADD_Workbench\config.json` | user settings (skin, last folders, window rect, MD/generation settings) |
| `%APPDATA%\AIDD_CADD_Workbench\outputs\` | default output folder |
| `%APPDATA%\AIDD_CADD_Workbench\selftest.txt` | last selftest report |

## Documentation

- **[使用说明.md](使用说明.md)** — full Chinese manual: installation, every page step-by-step, parameters, FAQ, verification log.
- **[打包说明.md](打包说明.md)** — rebuild recipe, slim rules and post-build verification.
- **[推送与发布.md](推送与发布.md)** — how this private repo / Release is pushed and updated.

## Contributors

- **HuiyongWang789** — author & maintainer. See [CONTRIBUTORS.md](CONTRIBUTORS.md).

## Third-party

PySide6 / Qt 6.8.1 (LGPL-3.0), RDKit (BSD-3-Clause), PyMOL (BSD-like, open-source build), PLIP (GPL-2.0-only), OpenBabel (GPL-2.0), Meeko (Apache-2.0), AutoDock Vina (Apache-2.0), OpenMM (MIT), OpenFF Toolkit / Sage (MIT / CC-BY-4.0), AmberTools ff14SB (AmberTools licence), PDBFixer (MIT), MDTraj (LGPL-2.1), NumPy / SciPy (BSD), Intel MKL (Intel Simplified Software License), 3Dmol.js (BSD-3-Clause), MolGPT weights & tokenizer (as provided by the original project).

For internal research use; redistributing the packaged exe must comply with the GPL-2.0 obligations of PLIP / OpenBabel and the other third-party licences.

## License

Private project — all rights reserved (see [LICENSE](LICENSE)).
