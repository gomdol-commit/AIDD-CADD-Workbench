# -*- coding: utf-8 -*-
"""AIDD/CADD Molecular Design Workbench — entry point.

Three tabs: molecule generation (MolGPT .pt → SMILES → 3D PDB, executed in the
portable env python), single docking (Vina) and batch docking. The exe itself
still ships no torch / FLAME dependency — generation runs as a subprocess in
the external env python.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# WebEngine/Chromium: allow software WebGL fallback so the 3D viewer works on
# machines without a GPU. Users can force it with AIDD_SOFTWARE_GL=1.
if os.environ.get("AIDD_SOFTWARE_GL", "0") == "1":
    _flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (
        _flags + " --use-gl=angle --use-angle=swiftshader "
        "--enable-unsafe-swiftshader --ignore-gpu-blocklist").strip()

APP_DIR = Path(__file__).resolve().parent
VENDOR_DIR = APP_DIR / "_vendor"

# Frozen exe: point OpenBabel at the bundled data/plugin descriptors. PLIP
# relies on OpenBabel to perceive ligand bonds/atom types; without BABEL_DATADIR
# contact analysis failed at runtime and silently reported 0 contacts.
if getattr(sys, "frozen", False):
    _bundle = Path(getattr(sys, "_MEIPASS", APP_DIR))
    _ob_bin = _bundle / "openbabel" / "bin"
    if (_ob_bin / "data").is_dir():
        os.environ.setdefault("BABEL_DATADIR", str(_ob_bin / "data"))
        os.environ.setdefault("BABEL_LIBDIR", str(_ob_bin))

for _path in (str(APP_DIR), str(VENDOR_DIR)):
    if _path in sys.path:
        sys.path.remove(_path)
    sys.path.insert(0, _path)

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QFrame, QMainWindow, QMessageBox, QVBoxLayout,
)
import theme  # noqa: E402
from app_config import APP_TITLE, APP_VERSION, DATA_DIR, load_config, save_config  # noqa: E402
from widgets.docking_panel import DockingPanel  # noqa: E402
from widgets.batch_panel import BatchPanel  # noqa: E402
from widgets.gen_panel import GenPanel  # noqa: E402
from widgets.md_panel import MdPanel  # noqa: E402
from widgets.nav_shell import BannerArt, NavTabs, ResizeFrame, WindowTitleBar  # noqa: E402
import gen_bridge  # noqa: E402
import md_bridge  # noqa: E402


def _app_icon_path() -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        return Path(bundle) / "app_icon.ico"
    return APP_DIR / "app_icon.ico"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        # Apply the saved skin before any panel is built (panels read theme
        # colours at construction time).
        self._cfg = load_config()
        theme.set_skin(str(self._cfg.get("ui_skin", "navy")))
        self.setWindowTitle(APP_TITLE)
        icon_path = _app_icon_path()
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1180, 820)
        # Docking page uses a scroll area for its controls, so a smaller
        # window scrolls instead of overlapping buttons.
        self.setMinimumSize(960, 700)
        self._restore_window_rect()

        # Frameless window with a self-drawn WHITE title bar: app icon + title
        # + version on the left, 帮助 + min/max/close on the right. The 5 px
        # outer margin of ResizeFrame provides edge/corner resizing.
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.frame_box = ResizeFrame()
        self.setCentralWidget(self.frame_box)
        body_layout = QVBoxLayout(self.frame_box.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        self.titlebar = WindowTitleBar(APP_TITLE, APP_VERSION, icon_path)
        self.titlebar.skin_selected.connect(self._apply_skin)
        self.titlebar.set_skin_checked(theme.current_skin())
        self.titlebar.help_clicked.connect(self._show_help)
        self.titlebar.minimize_clicked.connect(self.showMinimized)
        self.titlebar.maximize_clicked.connect(self._toggle_maximize)
        self.titlebar.close_clicked.connect(self.close)
        body_layout.addWidget(self.titlebar)

        # Sidebar navigation + stacked pages (QTabWidget-style API kept on
        # self.tabs so existing code / selftest keep working).
        self.tabs = NavTabs()
        body_layout.addWidget(self.tabs, 1)
        self.gen_panel = GenPanel()
        self.tabs.addTab(self.gen_panel, "生成药物分子模型", "🧬")
        self.docking_panel = DockingPanel()
        self.tabs.addTab(self.docking_panel, "单分子对接", "🔬")
        self.batch_panel = BatchPanel()
        self.tabs.addTab(self.batch_panel, "批量对接", "📦")
        self.md_panel = MdPanel()
        self.tabs.addTab(self.md_panel, "分子动力学", "⚛")
        self.docking_panel.send_to_md.connect(self._on_send_to_md)

    def _restore_window_rect(self):
        """Restore the last window size/position, clamped to the screen."""
        rect = self._cfg.get("win_rect") or []
        if not (isinstance(rect, (list, tuple)) and len(rect) == 4):
            return
        try:
            x, y, w, h = (int(v) for v in rect)
        except (TypeError, ValueError):
            return
        w, h = max(w, 960), max(h, 700)
        screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        if area is not None:
            w = min(w, area.width())
            h = min(h, area.height())
            # Off-screen (e.g. a removed second monitor) -> center it.
            if not (area.left() - w + 120 <= x <= area.right() - 120
                    and area.top() <= y <= area.bottom() - 80):
                x = area.center().x() - w // 2
                y = area.center().y() - h // 2
            x = max(area.left(), min(x, area.right() - w + 1))
            y = max(area.top(), min(y, area.bottom() - h + 1))
        self.resize(w, h)
        self.move(x, y)

    def _on_send_to_md(self, payload: dict):
        self.md_panel.set_from_docking(payload)
        self.tabs.setCurrentIndex(3)

    def _apply_skin(self, name: str):
        """Switch the interface skin live and remember it in config.json."""
        name = theme.set_skin(name)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme.app_stylesheet())
        for panel in (self.gen_panel, self.docking_panel, self.batch_panel,
                      self.md_panel):
            panel.apply_skin()
        for art in self.findChildren(BannerArt):
            art.update()
        self.titlebar.set_skin_checked(name)
        save_config({"ui_skin": name})

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, event):
        if event.type() == QEvent.Type.WindowStateChange:
            maximized = self.isMaximized() or self.isFullScreen()
            self.titlebar.set_maximized(self.isMaximized())
            self.frame_box.set_border(not maximized)
        super().changeEvent(event)

    def _show_help(self):
        QMessageBox.information(
            self, "使用说明",
            "AIDD工作台\n\n"
            "【生成药物分子模型】\n"
            "1. 选生成模型文件（MolGPT .pt 权重）与保存位置，设生成数量（默认 10）。\n"
            "2. 点「开始生成」：外部环境跑模型采样 SMILES → RDKit 3D 转换 → 每个分子一个同名"
            "子文件夹写 PDB（mol_001\\mol_001.pdb），根目录写 generated_molecules.csv。\n"
            "3. 保存位置可直接作为「批量对接」的输入根目录，或在「单分子对接」里直接选 PDB。\n\n"
            "【单分子对接】\n"
            "1. 左侧设置出图颜色、受体 PDB、配体文件与保存位置。\n"
            "2. 点「开始分子对接」：自动准备受体/配体 → Vina 对接 → "
            "PLIP 接触分析 → 四种图 + Excel。\n"
            "3. 右侧选角度/视角查看大图；点「用此角度出图」才把图与 CSV 写入保存目录。\n"
            "4. 结果表显示结合能、LE、重原子、MW、类药性（Lipinski 五规则）、RMSD 与接触数；"
            "点「📤 导出复合物与接触清单」可导出 <名称>_complex.pdb、<名称>_ligand_pose.sdf、"
            "<名称>_contacts.csv 三个文件。\n\n"
            "【批量对接】\n"
            "1. 选模式：单蛋白 × 多配体，或单配体 × 多蛋白。\n"
            "2. 选「单个」对象文件，再选输入根目录：根目录下每个一级子文件夹 = 1 个对象，"
            "文件夹名即对象名（子文件夹里放对应的配体/蛋白文件）。\n"
            "3. 选输出内容（图 + Excel 或仅 Excel）与保存位置，点「开始批量对接」。\n"
            "4. 输出写入 <保存位置>\\批量对接_<单对象名>_<时间戳>\\："
            "Excel 汇总表（汇总/明细/说明）、可选的结合能柱状图与每对相互作用图。\n\n"
            "【分子动力学】\n"
            "1. 选受体 PDB 与配体 pose（.pdbqt/.sdf/.mol/.pdb），或先在「单分子对接」完成后点"
            "「🧪 发送到分子动力学」自动带入受体与最佳 pose。\n"
            "2. 选模拟时长（下拉 1/2/5/10/20/50/100/200/500/1000 ns 档位，或直接输入任意 "
            "0.1–10000 ns 数值；默认 5）与保存位置，点「开始模拟」："
            "自动溶剂化（TIP3P + 0.15 M NaCl）→ 最小化 → NVT 100 ps → NPT 500 ps → 生产模拟。"
            "存帧间隔按时长自动分档（1–10 ns 每 10 ps，100 ns 每 100 ps，1000 ns 每 1 ns，"
            "总帧数 ≤1000）；选择 >10 ns 时开始前会弹出确认提示。\n"
            "3. 输出写入 <保存位置>\\md_<复合物名>_<时间戳>\\：complex.pdb、system.pdb、"
            "trajectory.dcd、4 张分析图 PNG、md_results.xlsx、md.log。\n"
            "4. 运行中可点「⏹ 停止模拟」，会在当前 50 ps 块结束后停止并保留已有轨迹。\n\n"
            "【表格操作】\n"
            "各结果表：点击表头排序（再点一次反向，空值置底；右键可取消排序恢复原顺序）、"
            "Ctrl+C 或右键复制所选/整行/全部（制表符分隔，可直接粘贴进 Excel）、"
            "右键「导出为 CSV…」。窗口大小与位置、上次浏览目录会自动记住。\n\n"
            "【界面皮肤】\n"
            "标题栏右侧「🎨 换肤」可在「深海军蓝（默认）」与「洁白浅色」之间切换，"
            "立即生效并记住选择；3D 分子视图与高清出图仍为黑底（保证分子配色对比度）。",
        )

    def closeEvent(self, event):
        try:
            geo = (self.normalGeometry()
                   if (self.isMaximized() or self.isFullScreen())
                   else self.geometry())
            if geo.width() >= 200 and geo.height() >= 200:
                save_config({"win_rect": [int(geo.x()), int(geo.y()),
                                          int(geo.width()), int(geo.height())]})
        except Exception:  # noqa: BLE001
            pass
        for panel_name in ("docking_panel", "batch_panel", "gen_panel", "md_panel"):
            panel = getattr(self, panel_name, None)
            worker = getattr(panel, "_worker", None) if panel else None
            if worker is not None and worker.isRunning():
                stop = getattr(worker, "request_stop", None)
                if callable(stop):
                    stop()
                worker.wait(2500)
        super().closeEvent(event)


def _selftest() -> int:
    """Headless verification for the packaged exe: exe --selftest."""
    lines, results = [], []

    def record(label, ok, detail=""):
        results.append(bool(ok))
        lines.append(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))

    app = QApplication(sys.argv)
    window = MainWindow()
    try:
        tabs = [window.tabs.tabText(i) for i in range(window.tabs.count())]
        record("four tabs (generate + single + batch + md)",
               tabs == ["生成药物分子模型", "单分子对接", "批量对接", "分子动力学"], str(tabs))
        record("docking enabled", window.tabs.isTabEnabled(1))
        record("batch tab enabled", window.tabs.isTabEnabled(2))
        record("md tab enabled", window.tabs.isTabEnabled(3))
        mp = window.md_panel
        record("md panel widgets (inputs/ns/seed/table/log/buttons)",
               getattr(window, "md_panel", None) is not None
               and hasattr(mp, "receptor_edit") and hasattr(mp, "ligand_edit")
               and hasattr(mp, "outdir_edit") and hasattr(mp, "ns_combo")
               and hasattr(mp, "seed_spin") and hasattr(mp, "save_traj_check")
               and hasattr(mp, "log_edit") and hasattr(mp, "result_table")
               and hasattr(mp, "run_btn") and hasattr(mp, "reset_btn")
               and hasattr(mp, "progress_bar") and hasattr(mp, "open_dir_btn"))
        record("docking -> MD handoff button",
               hasattr(window.docking_panel, "send_md_btn")
               and hasattr(window.docking_panel, "send_to_md"))
        _mmiss = md_bridge.missing_requirements()
        record("md worker files ready", not _mmiss, "、".join(_mmiss))
        record("sidebar nav shell (titlebar + 4 nav items)",
               hasattr(window, "titlebar")
               and getattr(window.tabs, "sidebar", None) is not None
               and window.tabs.sidebar.count() == 4
               and window.titlebar.version_label.text() == f"v{APP_VERSION}",
               window.titlebar.version_label.text())
        record("frameless window + white titlebar buttons",
               bool(window.windowFlags() & Qt.FramelessWindowHint)
               and hasattr(window, "frame_box")
               and all(hasattr(window.titlebar, n)
                       for n in ("help_btn", "min_btn", "max_btn", "close_btn"))
               and window.titlebar.height() == 36)
        _gp_shell = window.gen_panel
        record("gen page banner + cards + action bar",
               _gp_shell.findChild(QFrame, "banner") is not None
               and len(_gp_shell.findChildren(QFrame, "card")) >= 4
               and _gp_shell.findChild(QFrame, "actionbar") is not None
               and hasattr(_gp_shell, "status_dot"))
        gp = window.gen_panel
        record("gen panel widgets (model/out/count/table/buttons)",
               getattr(window, "gen_panel", None) is not None
               and hasattr(gp, "model_edit") and hasattr(gp, "outdir_edit")
               and hasattr(gp, "count_spin") and hasattr(gp, "result_table")
               and hasattr(gp, "run_btn") and hasattr(gp, "reset_btn")
               and hasattr(gp, "open_dir_btn") and hasattr(gp, "progress_bar"))
        record("gen table headers",
               gp.TABLE_HEADERS == ["序号", "SMILES", "MW", "类药性",
                                    "PDB 文件", "状态"],
               str(gp.TABLE_HEADERS))
        _gmiss = gen_bridge.missing_requirements()
        record("gen worker files ready", not _gmiss, "、".join(_gmiss))
        record("batch panel attached", getattr(window, "batch_panel", None) is not None)
        bp = window.batch_panel
        record("batch widgets (mode/root/list/table/output)",
               hasattr(bp, "mode_multi_ligand") and hasattr(bp, "mode_multi_protein")
               and hasattr(bp, "item_list") and hasattr(bp, "root_edit")
               and hasattr(bp, "single_edit") and hasattr(bp, "result_table")
               and hasattr(bp, "open_dir_btn") and hasattr(bp, "output_combo"))
        record("batch mode radios exclusive",
               bp.mode_multi_ligand.isChecked() != bp.mode_multi_protein.isChecked())
        record("batch two output choices",
               bp.output_combo.count() == 2
               and bp.output_combo.itemData(0) is True
               and bp.output_combo.itemData(1) is False)
        record("batch pair column in table",
               "配对" in bp.TABLE_HEADERS
               and callable(getattr(bp, "_pair_label", None)))
        record("one-stop docking panel", getattr(window, "docking_panel", None) is not None)
        record("ligand file selector", hasattr(window.docking_panel, "ligand_edit"))
        record("receptor file selector", hasattr(window.docking_panel, "receptor_edit"))
        record("window icon set", not window.windowIcon().isNull())
        record("title has no legacy tag", "界面改造版" not in window.windowTitle(),
               window.windowTitle())
        record("no version in title",
               APP_VERSION not in window.windowTitle(), window.windowTitle())
        record("no FLAME tabs", not any("性质" in t or "筛选" in t for t in tabs))
        record("no builtin dataset combo",
               not hasattr(window.docking_panel, "dataset_combo"))
        record("auto box checkbox",
               hasattr(window.docking_panel, "auto_box_check"))
        record("interactive 3D viewer",
               hasattr(window.docking_panel, "viewer")
               and hasattr(window.docking_panel.viewer, "get_camera"))
        record("figure colour controls",
               hasattr(window.docking_panel, "colour_buttons")
               and len(window.docking_panel.colour_buttons) == 4
               and hasattr(window.docking_panel, "line_width_spin"))
        record("HD ray checkbox",
               hasattr(window.docking_panel, "hd_check"))
        record("contact line selector",
               hasattr(window.docking_panel, "contact_combo"))
        record("bold annotation button",
               hasattr(window.docking_panel, "bold_btn")
               and window.docking_panel.bold_btn.isCheckable())
        record("four figure tabs",
               window.docking_panel.preview.count() == 4)
        record("two-column big preview",
               hasattr(window.docking_panel, "viewer")
               and hasattr(window.docking_panel, "tool_buttons"))
        record("no fixed angle presets (free 3D rotation)",
               not hasattr(window.docking_panel, "angle_preset_buttons")
               and not hasattr(window.docking_panel, "angle_slider"))
        record("help action",
               hasattr(window, "titlebar")
               and "帮助" in window.titlebar.help_btn.text())
        record("progress bar",
               hasattr(window.docking_panel, "progress_bar")
               and window.docking_panel.progress_bar.maximum() == 100)
        record("camera conversion 3Dmol->PyMOL",
               callable(getattr(__import__('molecule_viewer'),
                                'threedmol_to_pymol_view', None)))
        record("secondary structure injection",
               callable(getattr(__import__('figure_bridge'),
                                'inject_secondary_structure', None)))
        record("geometric contact fallback",
               callable(getattr(__import__('figure_bridge'),
                                '_geometric_nearest_contact', None)))
        # 3Dmol viewer: guarded camera slots + independent cameras + local fit
        try:
            import molecule_viewer as _mv
            _html = (_mv._WEB_DIR / "viewer.html").read_text(encoding="utf-8")
            record("3Dmol guarded cameras + local fit",
                   ("fitCameraFor" in _html
                    and "STATE.restoring" in _html
                    and "viewer.zoom(0.5)" not in _html
                    and "viewer.zoom(1.25)" in _html
                    and "onViewChanged" in _html
                    and "getAllCameras" in _html
                    and "addLabel(txt" in _html
                    and "removeAllLabels()" in _html
                    and "camInteraction" in _html
                    and "camWire" in _html and "camCartoon" in _html))
            record("3Dmol thick dashed cylinder",
                   ("addCylinder({" in _html and "dashed: true" in _html
                    and "radius: 0.15" in _html))
            _v18 = _mv.threedmol_to_pymol_view(
                [-1.0, -2.0, -3.0, 50.0, 0.0, 0.0, 0.0, 1.0],
                center=(99.0, 99.0, 99.0))
            _fov_y = _mv.pymol_vertical_fov(1.5, 20.0)
            record("camera mapping target/distance/fov",
                   abs(_v18[11] + 100.0) < 1e-6
                   and all(abs(_v18[12 + i] - (i + 1)) < 1e-6 for i in range(3))
                   and abs(_v18[0] - 1.0) < 1e-6
                   and 26.0 < _fov_y < 28.0,
                   f"fov_y={_fov_y:.2f}")
        except Exception as _exc:  # noqa: BLE001
            record("3Dmol guarded cameras + local fit", False, str(_exc)[:200])
        record("view switch keeps camera (apply_view)",
               hasattr(window.docking_panel, "_refresh_preview")
               and hasattr(window.docking_panel.viewer, "apply_view"))
        record("save renders at current camera",
               hasattr(window.docking_panel, "_save_angle")
               and hasattr(window.docking_panel, "_on_cameras_for_save")
               and hasattr(window.docking_panel.viewer, "get_all_cameras"))
        try:
            _mini = {
                "affinity": -1.0, "le": -0.1, "heavy_atoms": 1,
                "rmsd_lb": 0.0, "rmsd_ub": 0.0, "contacts": 0,
                "removed": {"water": 0, "hetero": 0}, "pocket": None,
                "xlsx": "",
                "figures": {
                    "receptor_txt": "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C\nEND\n",
                    "ligand_txt": "ATOM      1  C1  LIG L   1       3.000   0.000   0.000  1.00  0.00   0.000 C \nEND\n",
                    "contacts": [], "center": (0.0, 0.0, 0.0),
                    "box_size": (10.0, 10.0, 10.0), "clean_pdb": "",
                    "receptor_pdbqt": "", "pose_pdbqt": "", "contact_note": "",
                },
            }
            window.docking_panel._on_done(_mini)
            record("on_done result populates viewer",
                   window.docking_panel._result is _mini
                   and window.docking_panel.save_angle_btn.isEnabled())
        except Exception as _exc:  # noqa: BLE001
            record("on_done result populates viewer", False, str(_exc)[:300])
        record("no SMILES input",
               not hasattr(window.docking_panel, "smiles_edit"))
        record("docking page scroll area",
               hasattr(window.docking_panel, "_scroll"))
        record("run button fixed width",
               window.docking_panel.run_btn.minimumWidth() ==
               window.docking_panel.run_btn.maximumWidth() == 210)
        import docking_bridge as _db
        # Offline geometry pocket fallback: a hollow 16 A cube of carbon atoms
        # has no HETATM ligand, so the cocrystal path cannot be used.
        try:
            import tempfile as _tf
            import numpy as _np
            _box = Path(_tf.gettempdir()) / "aidd_selftest_cavity.pdb"
            _lines, _n = [], 0
            for _axis in range(3):
                for _sign in (-1, 1):
                    for _a in _np.arange(-8, 8.1, 1.5):
                        for _b in _np.arange(-8, 8.1, 1.5):
                            _q = [0.0, 0.0, 0.0]
                            _q[_axis] = float(_sign * 8)
                            _q[(_axis + 1) % 3] = float(_a)
                            _q[(_axis + 2) % 3] = float(_b)
                            _n += 1
                            _lines.append(
                                "ATOM  %5d  C   ALA A   1    "
                                "%8.3f%8.3f%8.3f  1.00  0.00           C"
                                % (_n, _q[0], _q[1], _q[2]))
            _box.write_text("\n".join(_lines) + "\nEND\n", encoding="utf-8")
            _pocket = _db.receptor_pocket_box(str(_box))
            record("geometry pocket fallback",
                   _pocket.get("method") == "geometry"
                   and max(abs(v) for v in _pocket["center"]) < 5,
                   str(_pocket))
        except Exception as _exc:  # noqa: BLE001
            record("geometry pocket fallback", False, str(_exc)[:300])
        record("vina backend ready", _db.vina_backend() != "none",
               _db.vina_backend())
        from app_config import portable_env_root as _per
        _rec_cmd = _db.receptor_cli_command()
        _portable_py = _per() / "aidd_cadd" / "python.exe"
        _rec_ok = bool(
            _rec_cmd and len(_rec_cmd) >= 3
            and _rec_cmd[1:3] == ["-m", "meeko.cli.mk_prepare_receptor"]
            and (not _portable_py.is_file()
                 or Path(_rec_cmd[0]).resolve() == _portable_py.resolve())
        )
        record("receptor CLI ready (portable python -m meeko)",
               _rec_ok, " ".join(_rec_cmd or []))
        record("portable env root defined",
               _per().name == "envs", str(_per()))
        try:
            import meeko  # noqa: F401
            record("meeko import", True)
        except Exception as _exc:  # noqa: BLE001
            import traceback as _tb
            record("meeko import", False,
                   (str(_exc) + " | " + _tb.format_exc())[-500:])
        try:
            from openbabel import pybel as _pybel
            _mol = _pybel.readstring(
                "pdb",
                "HETATM    1  C1  LIG L   1       0.000   0.000   0.000"
                "  1.00  0.00           C\nEND\n")
            record("openbabel bundled data (PDB read)",
                   len(_mol.atoms) == 1, f"atoms={len(_mol.atoms)}")
        except Exception as _exc:  # noqa: BLE001
            import traceback as _tb
            record("openbabel bundled data (PDB read)", False,
                   (str(_exc) + " | " + _tb.format_exc())[-500:])
        try:
            import tempfile as _tf
            _probe = Path(_tf.gettempdir()) / "aidd_selftest_ligand.pdbqt"
            _db.prepare_ligand("CCO", str(_probe))
            record("ligand PDBQT generation", _probe.is_file() and _probe.stat().st_size > 100)
        except Exception as _exc:  # noqa: BLE001
            record("ligand PDBQT generation", False, str(_exc)[:300])
        try:
            import figure_bridge as _fb
            _ranked = _fb._rank_contacts([
                {"key": "hydrophobic", "distance": 2.5,
                 "ligand_xyz": (0, 0, 0), "protein_xyz": (1, 1, 1)},
                {"key": "hbond", "distance": 3.1,
                 "ligand_xyz": (0, 0, 0), "protein_xyz": (2, 2, 2)},
            ], 1)
            record("contact ranking hbond first",
                   len(_ranked) == 1 and _ranked[0]["key"] == "hbond")
        except Exception as _exc:  # noqa: BLE001
            record("contact ranking hbond first", False, str(_exc)[:300])
        try:
            import figure_bridge as _fb
            _probe_rec = Path(_tf.gettempdir()) / "aidd_selftest_rec.pdb"
            _probe_lig = Path(_tf.gettempdir()) / "aidd_selftest_lig.pdbqt"
            _probe_rec.write_text(
                "ATOM      1  CA  ALA A   1       0.000   0.000   0.000  1.00  0.00           C\n"
                "ATOM      2  CB  ALA A   1       1.000   0.000   0.000  1.00  0.00           C\nEND\n",
                encoding="utf-8")
            _probe_lig.write_text(
                "ATOM      1  C   LIG L   1       3.000   0.000   0.000  1.00  0.00  0.000 C\nEND\n",
                encoding="utf-8")
            _geo = _fb._geometric_nearest_contact(_probe_rec, _probe_lig)
            record("geometric contact fallback",
                   bool(_geo) and _geo["residue"] == "ALA1"
                   and _geo["distance"] == 2.0, str(_geo))
        except Exception as _exc:  # noqa: BLE001
            record("geometric contact fallback", False, str(_exc)[:300])
        try:
            import tempfile as _tf
            _xlsx = Path(_tf.gettempdir()) / "aidd_selftest_results.xlsx"
            _db.write_results_xlsx(
                _xlsx, [{"rank": 1, "affinity": -7.8, "rmsd_lb": 0.0, "rmsd_ub": 0.0}],
                heavy_atoms=33, contacts=9, center=(0, 0, 0), box_size=(30, 30, 30),
                seed=42, receptor="test.pdb", ligand="test.pdb")
            import zipfile as _zf
            with _zf.ZipFile(_xlsx) as _archive:
                _names = _archive.namelist()
            record("Excel xlsx generation",
                   "xl/worksheets/sheet1.xml" in _names and _xlsx.stat().st_size > 1000)
        except Exception as _exc:  # noqa: BLE001
            record("Excel xlsx generation", False, str(_exc)[:300])
        try:
            import tempfile as _tf
            import batch_bridge as _bb
            _root = Path(_tf.mkdtemp(prefix="aidd_batch_selftest_"))
            (_root / "lig_a").mkdir()
            (_root / "lig_b").mkdir()
            (_root / "empty").mkdir()
            (_root / "lig_a" / "lig_a.sdf").write_text("x", encoding="utf-8")
            (_root / "lig_b" / "other.mol2").write_text("x", encoding="utf-8")
            (_root / "lig_b" / "lig_b.pdb").write_text("x", encoding="utf-8")
            (_root / "loose.pdb").write_text("x", encoding="utf-8")
            _scan = _bb.scan_root(_root, _bb.MODE_MULTI_LIGAND)
            record("batch root scan rules",
                   len(_scan["items"]) == 2
                   and _scan["items"][1]["file"].endswith("lig_b.pdb")
                   and bool(_scan["items"][1]["warning"])
                   and len(_scan["skipped"]) == 1
                   and _scan["ignored_root_files"] == ["loose.pdb"],
                   str([(i["name"], Path(i["file"]).name) for i in _scan["items"]]))
            record("batch out-dir guard",
                   _bb.is_same_or_inside(_root / "sub", _root)
                   and _bb.is_same_or_inside(_root, _root)
                   and not _bb.is_same_or_inside(_root.parent / "elsewhere", _root))
            _bxlsx = Path(_tf.gettempdir()) / "aidd_selftest_batch.xlsx"
            _bb.write_batch_xlsx(
                _bxlsx, mode=_bb.MODE_MULTI_LIGAND, single_file="rec.pdb",
                root_dir=str(_root), batch_dir=str(_root),
                log=lambda *_a: None,
                rows=[
                    {"rank": 1, "name": "lig_b", "ok": True, "status": "完成",
                     "affinity": -8.2, "le": -0.27, "heavy_atoms": 30,
                     "rmsd_lb": 0.0, "rmsd_ub": 0.0, "contacts": 5,
                     "modes": [{"rank": 1, "affinity": -8.2, "rmsd_lb": 0.0,
                                "rmsd_ub": 0.0, "le": -0.27}],
                     "figure_rel": "pairs/lig_b/lig_b_interaction.png"},
                    {"rank": None, "name": "lig_a", "ok": False,
                     "status": "失败：坏文件"},
                ],
                params={"exhaustiveness": 32, "n_poses": 9, "seed": 42,
                        "do_figures": True},
            )
            import zipfile as _zf
            with _zf.ZipFile(_bxlsx) as _archive:
                _names = _archive.namelist()
                _s1 = _archive.read("xl/worksheets/sheet1.xml").decode("utf-8")
                _s2 = _archive.read("xl/worksheets/sheet2.xml").decode("utf-8")
            record("batch Excel 3 sheets + styles",
                   all(k in _names for k in (
                       "xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml",
                       "xl/worksheets/sheet3.xml", "xl/styles.xml")))
            record("batch Excel pair column",
                   "配对" in _s1 and "配对" in _s2 and "rec × lig_b" in _s1,
                   "rec × lig_b")
            _chart = Path(_tf.gettempdir()) / "aidd_selftest_batch_chart.png"
            _bb.render_summary_chart(_chart, ["lig_a", "lig_b"], [-6.5, -8.2],
                                     log=lambda *_a: None)
            record("batch bar chart PNG",
                   _chart.is_file() and _chart.stat().st_size > 5000
                   and _chart.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n")
        except Exception as _exc:  # noqa: BLE001
            record("batch helpers", False, str(_exc)[:300])
        try:
            import figure_bridge as _fb
            record("batch interaction-only renderer",
                   callable(getattr(_fb, "render_interaction_only", None)))
        except Exception as _exc:  # noqa: BLE001
            record("batch interaction-only renderer", False, str(_exc)[:200])
        # ---- molecule generation worker (runs in the portable env python) ----
        try:
            import subprocess as _sp
            import tempfile as _tf
            _gen_py = str(gen_bridge.env_python())
            _gen_dir = str(gen_bridge.gen_dir())
            _gtmp = Path(_tf.mkdtemp(prefix="aidd_gen_selftest_"))
            _gcreate = (getattr(_sp, "CREATE_NO_WINDOW", 0)
                        if sys.platform == "win32" else 0)
            _genv = dict(os.environ)
            _genv["PYTHONIOENCODING"] = "utf-8"
            _genv["PYTHONUTF8"] = "1"
            _gpdb = _gtmp / "ethanol.pdb"
            _gcode = (
                "import sys; sys.path.insert(0, r'" + _gen_dir + "'); "
                "import gen_worker; print(gen_worker.smiles_to_pdb('CCO', r'"
                + str(_gpdb) + "'))")
            _gr = _sp.run([_gen_py, "-c", _gcode], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120,
                          env=_genv, creationflags=_gcreate)
            record("gen SMILES->PDB conversion (RDKit)",
                   _gr.returncode == 0 and _gpdb.is_file()
                   and _gpdb.stat().st_size > 200,
                   ((_gr.stdout or _gr.stderr or "").strip()[:120]))
            _gckpt = _gtmp / "tiny_molgpt.pt"
            _gmk = (
                "import sys, torch; sys.path.insert(0, r'" + _gen_dir + "'); "
                "from molgpt_model import GPT, GPTConfig; torch.manual_seed(0); "
                "cfg = GPTConfig(26, 12, num_props=0, n_layer=1, n_head=2, n_embd=16, "
                "scaffold=False, scaffold_maxlen=0, lstm=False, lstm_layers=2); "
                "torch.save(GPT(cfg).state_dict(), r'" + str(_gckpt) + "')")
            _gr2 = _sp.run([_gen_py, "-c", _gmk], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180,
                           env=_genv, creationflags=_gcreate)
            if _gr2.returncode != 0 or not _gckpt.is_file():
                raise RuntimeError((_gr2.stderr or _gr2.stdout or "ckpt build failed")[:200])
            _gdone = gen_bridge.run_generation(
                str(_gckpt), str(_gtmp / "out"), 2, seed=1)
            record("gen worker smoke (random MolGPT weights)",
                   isinstance(_gdone, dict) and "n_ok" in _gdone,
                   f"n_ok={_gdone.get('n_ok')} attempts={_gdone.get('attempts')}")
        except Exception as _exc:  # noqa: BLE001
            record("gen worker smoke (random MolGPT weights)", False, str(_exc)[:300])
        # ---- MD environment (separate conda env envs\md_env) ----
        try:
            import subprocess as _sp2
            _md_py = str(md_bridge.env_python())
            _mcreate = (getattr(_sp2, "CREATE_NO_WINDOW", 0)
                        if sys.platform == "win32" else 0)
            _menv = dict(os.environ)
            _menv["PYTHONIOENCODING"] = "utf-8"
            _menv["PYTHONUTF8"] = "1"
            _mcode = (
                "import openmm, openff.toolkit, pdbfixer, mdtraj, parmed; "
                "from openmm import Platform; "
                "names=[Platform.getPlatform(i).getName() for i in range(Platform.getNumPlatforms())]; "
                "print('openmm', openmm.__version__, 'platforms', ','.join(names))")
            _mr = _sp2.run([_md_py, "-c", _mcode], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=180,
                           env=_menv, creationflags=_mcreate)
            _mtail = ((_mr.stdout or _mr.stderr or "").strip().splitlines() or [""])[-1]
            record("md env packages import (openmm/openff/pdbfixer/mdtraj)",
                   _mr.returncode == 0, _mtail[:160])
        except Exception as _exc:  # noqa: BLE001
            record("md env packages import (openmm/openff/pdbfixer/mdtraj)",
                   False, str(_exc)[:300])
        # ---- skin switcher (navy / light) ----
        _orig_skin = str(load_config().get("ui_skin", "navy"))
        try:
            tb = window.titlebar
            acts = tb.skin_menu.actions() if hasattr(tb, "skin_menu") else []
            names = [str(a.data()) for a in acts]
            _cur = theme.current_skin()
            record("skin button + menu (navy/light)",
                   hasattr(tb, "skin_btn") and names == ["navy", "light"]
                   and _cur in names
                   and any(a.data() == _cur and "✓" in a.text() for a in acts),
                   "、".join(a.text().strip() for a in acts))
            theme.set_skin("light")
            _qss_light = theme.app_stylesheet()
            theme.set_skin("navy")
            _qss_navy = theme.app_stylesheet()
            theme.set_skin(_cur)
            record("two skins stylesheets (navy/light)",
                   _qss_light != _qss_navy
                   and "#F2F5FA" in _qss_light and "#070D1A" in _qss_navy
                   and "#1B2433" in _qss_light and "#E8EEF8" in _qss_navy,
                   f"navy={len(_qss_navy)}B light={len(_qss_light)}B")
            window._apply_skin("light")
            _ok_light = (theme.current_skin() == "light"
                         and app.styleSheet() == theme.app_stylesheet()
                         and "#F2F5FA" in app.styleSheet()
                         and "✓" in tb._skin_actions["light"].text()
                         and "✓" not in tb._skin_actions["navy"].text()
                         and load_config().get("ui_skin") == "light")
            window._apply_skin("navy")
            _ok_navy = (theme.current_skin() == "navy"
                        and app.styleSheet() == theme.app_stylesheet()
                        and "#070D1A" in app.styleSheet()
                        and "✓" in tb._skin_actions["navy"].text()
                        and "✓" not in tb._skin_actions["light"].text()
                        and load_config().get("ui_skin") == "navy")
            window._apply_skin(_cur)
            save_config({"ui_skin": _orig_skin})
            record("skin switch live + persisted", _ok_light and _ok_navy,
                   f"light ok={_ok_light} navy ok={_ok_navy}")
        except Exception as _exc:  # noqa: BLE001
            try:
                theme.set_skin(_orig_skin)
                save_config({"ui_skin": _orig_skin})
            except Exception:  # noqa: BLE001
                pass
            record("skin switch live + persisted", False, str(_exc)[:300])
        # ---- v0.11.0: ligand properties / table tools / export / errors / memory ----
        try:
            import ligand_props as _lp
            _p = _lp.describe_smiles("CCO")
            _big = _lp.describe_smiles("C" * 36)
            record("ligand properties (MW/QED/Lipinski)",
                   _p is not None and abs(_p["mw"] - 46.07) < 0.05
                   and _p["lipinski_ok"] and 0.0 <= _p["qed"] <= 1.0
                   and _p["formula"] == "C2H6O"
                   and _big is not None and not _big["lipinski_ok"]
                   and _big["lipinski_violations"] >= 2
                   and _lp.summary_text(_p) == "✔ 类药"
                   and _lp.summary_text(_big).startswith("✗"),
                   f"CCO MW={_p['mw']} QED={_p['qed']} · C36 违规={_big['lipinski_violations']}")
        except Exception as _exc:  # noqa: BLE001
            record("ligand properties (MW/QED/Lipinski)", False, str(_exc)[:300])
        try:
            import ui_tables as _ut
            from PySide6.QtWidgets import QTableWidget as _QTW, QTableWidgetItem as _QTWI
            _ttab = _QTW(3, 2)
            _ttab.setHorizontalHeaderLabels(["数值", "名称"])
            for _r, (_v, _n) in enumerate([("10", "b"), ("2", "a"), ("-", "c")]):
                _ttab.setItem(_r, 0, _QTWI(_v))
                _ttab.setItem(_r, 1, _QTWI(_n))
            _tt = _ut.install_table_tools(_ttab, sortable=True, csv_name="t.csv")
            _tt._on_header_clicked(0)
            _asc = [_ttab.item(_r, 0).text() for _r in range(3)]
            _tt._on_header_clicked(0)
            _desc = [_ttab.item(_r, 0).text() for _r in range(3)]
            _tt.copy_all()
            _clip = QApplication.clipboard().text()
            _panels_ok = all(
                hasattr(_tb, "_aidd_tools")
                for _tb in (window.gen_panel.result_table,
                            window.docking_panel.result_table,
                            window.batch_panel.result_table,
                            window.md_panel.result_table))
            record("table tools (sort asc/desc + copy + panels)",
                   _asc == ["2", "10", "-"] and _desc == ["10", "2", "-"]
                   and _clip.splitlines()[0] == "数值\t名称" and "2\ta" in _clip
                   and callable(getattr(_tt, "export_csv", None)) and _panels_ok,
                   f"asc={_asc} desc={_desc} panels={_panels_ok}")
        except Exception as _exc:  # noqa: BLE001
            record("table tools (sort asc/desc + copy + panels)", False, str(_exc)[:300])
        try:
            import tempfile as _tf
            _etmp = Path(_tf.mkdtemp(prefix="aidd_export_selftest_"))
            _erec = _etmp / "rec.pdb"
            _erec.write_text(
                "ATOM      1  CA  ALA A   1       0.000   0.000   0.000"
                "  1.00  0.00           C\nEND\n", encoding="utf-8")
            _epose = _etmp / "pose.pdbqt"
            _db.prepare_ligand("CCO", str(_epose))
            _eout = _db.export_docking_artifacts(
                str(_erec), str(_epose),
                [{"type": "Hydrogen Bond", "residue": "ALA1", "chain": "A",
                  "distance": 2.85, "ligand_xyz": (1.0, 2.0, 3.0),
                  "protein_xyz": (1.5, 2.5, 3.5)}],
                _etmp / "out", "selftest", ligand_smiles="CCO")
            _cpdb = Path(_eout["complex_pdb"]).read_text(encoding="utf-8")
            _sdf = Path(_eout["ligand_sdf"]).read_text(encoding="utf-8")
            _ccsv = Path(_eout["contacts_csv"]).read_text(encoding="utf-8-sig")
            record("docking export (complex PDB / pose SDF / contacts CSV)",
                   Path(_eout["complex_pdb"]).is_file()
                   and "ATOM  " in _cpdb and "HETATM" in _cpdb
                   and " LIG " in _cpdb and "CONECT" in _cpdb
                   and _cpdb.rstrip().endswith("END")
                   and Path(_eout["ligand_sdf"]).is_file()
                   and "V2000" in _sdf and "$$$$" in _sdf
                   and "Hydrogen Bond" in _ccsv and "ALA1" in _ccsv
                   and "2.85" in _ccsv,
                   f"complex={len(_cpdb)}B sdf={len(_sdf)}B")
        except Exception as _exc:  # noqa: BLE001
            record("docking export (complex PDB / pose SDF / contacts CSV)",
                   False, str(_exc)[:300])
        try:
            import ui_errors as _ue
            _s1, _h1 = _ue.friendly_message(
                "ModuleNotFoundError: No module named 'meeko'")
            _s2, _h2 = _ue.friendly_message(
                "FileNotFoundError: [Errno 2] No such file or directory: 'x.pdb'")
            record("friendly error messages (summary + hint)",
                   "环境" in _s1 and bool(_h1) and "文件" in _s2 and bool(_h2)
                   and _s1 != _s2)
        except Exception as _exc:  # noqa: BLE001
            record("friendly error messages (summary + hint)", False, str(_exc)[:300])
        try:
            import tempfile as _tf
            from app_config import (browse_start as _bs, last_dir as _ld,
                                    remember_dir as _rd, save_config as _sc)
            _orig_last = str(load_config().get("last_dir", "") or "")
            _mtmp = Path(_tf.mkdtemp(prefix="aidd_mem_selftest_"))
            _mfile = _mtmp / "a.pdb"
            _mfile.write_text("END\n", encoding="utf-8")
            try:
                _rd(str(_mfile))
                _mem_ok = (_ld() == str(_mtmp) and _bs("") == str(_mtmp)
                           and _bs(str(_mfile)) == str(_mtmp))
            finally:
                _sc({"last_dir": _orig_last})
            _keys = set(load_config().keys())
            record("config memory (last_dir / win_rect)",
                   _mem_ok and {"last_dir", "win_rect"} <= _keys
                   and isinstance(load_config().get("win_rect"), list),
                   _ld() or "（已还原）")
        except Exception as _exc:  # noqa: BLE001
            record("config memory (last_dir / win_rect)", False, str(_exc)[:300])
        try:
            from widgets.docking_panel import colour_button_style as _cbs
            _cb_ok = all(
                "color: black" in _b.styleSheet()
                for _b in window.docking_panel.colour_buttons.values())
            record("colour buttons contrast text (black/white)",
                   _cb_ok
                   and "color: black" in _cbs((255, 255, 255))
                   and "color: black" in _cbs((0, 199, 209))
                   and "color: white" in _cbs((10, 20, 40)),
                   window.docking_panel.colour_buttons["cartoon"].styleSheet())
        except Exception as _exc:  # noqa: BLE001
            record("colour buttons contrast text (black/white)", False, str(_exc)[:300])
        try:
            record("app name AIDD工作台 (window + titlebar)",
                   APP_TITLE == "AIDD工作台"
                   and window.windowTitle() == "AIDD工作台"
                   and window.titlebar.title_label.text() == "AIDD工作台",
                   f"{window.windowTitle()} | {window.titlebar.title_label.text()}")
        except Exception as _exc:  # noqa: BLE001
            record("app name AIDD工作台 (window + titlebar)", False, str(_exc)[:300])
        try:
            from widgets.md_panel import (NS_CHOICES as _NS_CH,
                                          parse_ns_text as _pns)
            _orig_ns = load_config().get("md_ns", 5.0)
            _labels = [lb for lb, _v in _NS_CH]
            _ok_choices = ("100 ns" in _labels and "500 ns" in _labels
                           and "1000 ns" in _labels and len(_NS_CH) == 10)
            _ok_parse = (_pns("30") == 30.0 and _pns("0.5 ns") == 0.5
                         and _pns("100ns") == 100.0 and _pns("abc") is None
                         and _pns("99999") is None and _pns("0.01") is None
                         and _pns("") is None)
            try:
                mp.ns_combo.setEditText("30")
                _typed = (mp._ns_value() == 30.0
                          and mp._params()["ns"] == 30.0)
                mp.ns_combo.setCurrentIndex(_labels.index("100 ns"))
                _preset = mp._ns_value() == 100.0
            finally:
                mp.ns_combo.setCurrentIndex(_labels.index("5 ns"))
                save_config({"md_ns": _orig_ns})
            record("md duration choices + custom input (0.1-10000 ns)",
                   _ok_choices and _ok_parse and mp.ns_combo.isEditable()
                   and _typed and _preset,
                   f"choices={len(_NS_CH)} typed30={_typed} preset100={_preset}")
        except Exception as _exc:  # noqa: BLE001
            record("md duration choices + custom input (0.1-10000 ns)",
                   False, str(_exc)[:300])
        try:
            import md_bridge as _mdb
            from widgets.md_panel import long_run_message as _lrm
            _msg100 = _lrm(100)
            record("md frame interval scaling + long-run confirm",
                   _mdb.frame_interval_ps(5) == 10.0
                   and _mdb.frame_interval_ps(100) == 100.0
                   and _mdb.frame_interval_ps(1000) == 1000.0
                   and _mdb.frame_count_estimate(5) == 500
                   and _mdb.frame_count_estimate(100) == 1000
                   and _mdb.frame_count_estimate(1000) == 1000
                   and _lrm(5) == ""
                   and "100 ns" in _msg100 and "100 ps" in _msg100
                   and "1000 帧" in _msg100 and "停止" in _msg100,
                   f"5ns={_mdb.frame_count_estimate(5)}帧 "
                   f"1000ns={_mdb.frame_count_estimate(1000)}帧")
        except Exception as _exc:  # noqa: BLE001
            record("md frame interval scaling + long-run confirm",
                   False, str(_exc)[:300])
        lines.append("EXE SELFTEST " + ("OK" if all(results) else "FAILED"))
    except Exception as exc:  # noqa: BLE001
        lines.append(f"[FAIL] exception: {exc}")
        lines.append("EXE SELFTEST FAILED")
    base = Path(os.environ.get("APPDATA", str(Path.home()))) / "AIDD_CADD_Workbench"
    base.mkdir(parents=True, exist_ok=True)
    (base / "selftest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


def main():
    if "--selftest" in sys.argv:
        sys.exit(_selftest())
    app = QApplication(sys.argv)
    theme.set_skin(str(load_config().get("ui_skin", "navy")))
    app.setStyleSheet(theme.app_stylesheet())
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
