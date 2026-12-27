# -*- coding: utf-8 -*-
"""Unified docking panel — one-stop workflow.

1. Pick a receptor PDB; the app auto-removes water/hetero residues, adds
   hydrogens, assigns charges and atom types.
2. Pick a ligand file (SMILES/SDF/MOL/MOL2/PDB/PDBQT) or type SMILES.
3. Click "开始分子对接" -> Vina docking -> two figures + result table + CSV.
   Every product (PDBQT, figures, CSV) is written to the directory chosen
   by the user; input directories are never touched.

Vina energy is an empirical ranking score, NOT measured affinity.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QThread, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import docking_bridge as docking
import figure_bridge as figures
import ligand_props
import molecule_viewer as molview
import theme
import ui_errors
import ui_tables
from app_config import browse_start, load_config, remember_dir, save_config


def colour_button_style(rgb) -> str:
    """Swatch button style with contrast text: black on bright, white on dark."""
    r, g, b = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    fg = "black" if lum >= 128 else "white"
    return f"background: rgb({r}, {g}, {b}); color: {fg};"


class DockingWorker(QThread):
    progress = Signal(str)
    stage = Signal(int, str)  # percent, stage label
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, params: dict):
        super().__init__()
        self._params = params

    def run(self):
        try:
            p = self._params
            emit = lambda msg: self.progress.emit(str(msg))
            stage = lambda pct, label: self.stage.emit(int(pct), str(label))
            stage(5, "准备受体")
            out_dir = Path(p["out_dir"])
            out_dir.mkdir(parents=True, exist_ok=True)

            # All products live in the directory the user picked — never next
            # to the input files (the old default that made output "跑偏").
            stem = Path(p["receptor"]).stem
            rec_pdbqt = out_dir / f"{stem}_receptor.pdbqt"
            lig_pdbqt = out_dir / (f"{Path(p['ligand_file']).stem}_ligand.pdbqt"
                                   if p["ligand_file"] else "ligand.pdbqt")

            # 1. receptor auto-preparation
            emit("准备受体：去水/去杂/加氢/电荷/原子类型...")
            rec = docking.prepare_receptor_auto(
                p["receptor"], str(rec_pdbqt), log=emit)

            # 2. ligand preparation
            stage(20, "准备配体")
            emit("准备配体...")
            if p["ligand_file"]:
                lig = docking.load_ligand_file(
                    p["ligand_file"], str(lig_pdbqt), seed=p["seed"], log=emit)
            else:
                lig = docking.prepare_ligand(p["smiles"], str(lig_pdbqt))
                emit("配体 PDBQT 已生成")

            # 3. auto-fit the box: cocrystal ligand when present, otherwise a
            # geometry-only cleft search (works on bare PDBs like 6Y3C).
            stage(35, "自动定位口袋")
            center, box_size = p["center"], p["box_size"]
            pocket = None
            if p.get("auto_box", True):
                emit("自动定位口袋盒子...")
                pocket = docking.receptor_pocket_box(p["receptor"])
                center, box_size = pocket["center"], pocket["size"]
                method = ("共晶配体 " + pocket["ligand_residue"]
                          if pocket.get("method") == "cocrystal"
                          else "几何裂隙（无共晶配体）")
                emit(f"盒子已自动适配：中心 {center}，尺寸 {box_size}（{method}）")

            # docking in the raw-PDB coordinate space
            stage(50, "Vina 对接中")
            emit("Vina 对接中...")
            dock = docking.run_docking(
                rec["pdbqt"], lig["pdbqt"], center, box_size,
                exhaustiveness=p["exhaustiveness"], n_poses=p["n_poses"],
                out_dir=str(out_dir / "poses"), seed=p["seed"],
            )
            if not dock["results"]:
                raise RuntimeError("Vina 未返回结果。")
            top = dock["results"][0]
            # Vina writes all modes into one multi-MODEL PDBQT. Extract the top
            # pose so 3Dmol, PLIP and PyMOL all see exactly one ligand pose.
            pose_pdbqt = docking.extract_first_pose(
                top["pose_file"], out_dir / "poses" / "top_pose.pdbqt")
            # Vina strips REMARK SMILES from the pose; copy them back from the
            # prepared ligand so downstream tools (MD) can rebuild bond orders.
            try:
                _lig_txt = Path(lig_pdbqt).read_text(encoding="utf-8", errors="replace")
                _rem = [ln for ln in _lig_txt.splitlines()
                        if ln.startswith("REMARK SMILES") or ln.startswith("REMARK H PARENT")]
                _pose_txt = pose_pdbqt.read_text(encoding="utf-8", errors="replace")
                if _rem and "REMARK SMILES" not in _pose_txt:
                    pose_pdbqt.write_text("\n".join(_rem) + "\n" + _pose_txt,
                                          encoding="utf-8")
            except OSError:
                pass

            # 4. PLIP contacts
            stage(65, "分析相互作用")
            emit("分析相互作用...")
            analysis = docking.analyse_contacts(
                rec["clean_pdb"] or p["receptor"], str(pose_pdbqt)
            )
            contacts = analysis.get("contacts", [])
            contact_note = analysis.get("unavailable") or ""
            if contact_note:
                emit(f"PLIP 提示：{contact_note}；局部视图将用几何最近残基兜底（标为 nearest）。")

            # 5. Interactive 3D view: pass structures + contacts to 3Dmol so
            # the user can drag to rotate freely. Final HD figures are rendered
            # on save using the camera the user chose.
            stage(75, "加载 3D 交互视图")
            emit("加载 3D 交互视图（可鼠标拖拽旋转）...")
            receptor_txt = Path(rec["clean_pdb"] or p["receptor"]).read_text(
                encoding="utf-8", errors="replace")
            ligand_txt = pose_pdbqt.read_text(encoding="utf-8", errors="replace")

            # 3Dmol viewer contacts: rank top-N; if PLIP returned nothing,
            # fall back to the geometrically nearest residue so the local views
            # still show a green residue + dashed line (Excel/table keep the
            # real PLIP count, unchanged).
            fig_contacts = figures._rank_contacts(
                contacts, int(p.get("contact_lines", 1)))
            if not fig_contacts:
                fallback = figures._geometric_nearest_contact(
                    Path(rec["clean_pdb"] or p["receptor"]), pose_pdbqt)
                if fallback:
                    fig_contacts = [fallback]
                    emit(f"PLIP 无接触，3D 视图用几何最近残基兜底：{fallback.get('residue')}（nearest）")

            # Inject HELIX/SHEET (computed by PyMOL DSSP) so 3Dmol can draw a
            # real cartoon; users' PDBs usually lack secondary-structure lines.
            emit("补算二级结构（供 3Dmol cartoon 渲染）...")
            receptor_view = figures.inject_secondary_structure(
                receptor_txt, log=emit)

            fig = {
                "receptor_txt": receptor_view,
                "ligand_txt": ligand_txt,
                "contacts": fig_contacts,
                "all_contacts": contacts,
                "center": center,
                "box_size": box_size,
                "clean_pdb": rec["clean_pdb"] or p["receptor"],
                "receptor_pdbqt": rec["pdbqt"],
                "pose_pdbqt": str(pose_pdbqt),
                "contact_note": contact_note,
            }

            # 5b. ligand properties (RDKit descriptors) for table + Excel sheet
            lig_smiles = lig.get("smiles") or ("" if p["ligand_file"] else p["smiles"])
            props = ligand_props.describe_smiles(lig_smiles) if lig_smiles else None
            if props is None:
                props, lig_smiles = ligand_props.describe_pdbqt(str(lig["pdbqt"]))
            if props:
                emit(f"配体性质：MW {props['mw']} · cLogP {props['logp']} · "
                     f"QED {props['qed']} · {ligand_props.summary_text(props)}")

            # 6. Excel results table (mode / energy / RMSD / LE / contacts)
            stage(92, "导出 Excel")
            emit("导出 Excel 结果表...")
            xlsx = docking.write_results_xlsx(
                out_dir / f"{stem}_docking_results.xlsx",
                dock["results"],
                heavy_atoms=lig.get("heavy_atoms"),
                contacts=len(contacts),
                center=center, box_size=box_size, seed=p["seed"],
                receptor=p["receptor"],
                ligand=p["ligand_file"] or "SMILES: " + p["smiles"],
                ligand_props=props, ligand_smiles=str(lig_smiles or ""),
                log=emit,
            )

            self.finished_ok.emit({
                "xlsx": xlsx,
                "affinity": top["affinity"],
                "rmsd_lb": top["rmsd_lb"], "rmsd_ub": top["rmsd_ub"],
                "heavy_atoms": lig.get("heavy_atoms"),
                "le": (docking.lead_efficiency(top["affinity"], lig["heavy_atoms"])
                       if lig.get("heavy_atoms") else None),
                "at_edge": dock.get("at_edge"),
                "contacts": len(contacts),
                "removed": rec["removed"],
                "center": center,
                "box_size": box_size,
                "pocket": pocket,
                "receptor_pdbqt": rec["pdbqt"],
                "ligand_pdbqt": lig["pdbqt"],
                "ligand_smiles": str(lig_smiles or ""),
                "ligand_props": props,
                "figures": fig,
            })
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class DockingPanel(QWidget):
    """One-stop docking panel with automatic receptor/ligand preparation."""

    send_to_md = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._skin_hooks: list = []
        self._worker: DockingWorker | None = None
        self._cfg = load_config()
        # Restore saved annotation / HD settings into the figure renderer.
        col = self._cfg.get("label_colour", [255, 255, 255])
        # Legacy green default from the pre-black-bg scheme -> migrate to white.
        if tuple(col) == (0, 180, 0):
            col = [255, 255, 255]
        figures.set_annotation_style(colour=tuple(col),
                                     size=int(self._cfg.get("label_size", 28)),
                                     bold=bool(self._cfg.get("label_bold", False)))
        figures.set_hd_mode(bool(self._cfg.get("hd_ray", True)))
        # Restore figure palette (dashed colour is the annotation colour).
        for key, default in (("cartoon", (0, 199, 209)), ("ligand", (255, 255, 0)),
                             ("residue", (51, 230, 64))):
            figures.set_palette_colour(key, self._cfg.get(f"colour_{key}", default))
        figures.set_line_width(int(self._cfg.get("line_width", 4)))
        # colour button swatches are created later in __init__; set here after
        # the group is built (deferred via a small helper call at build end).

        # ---- two-column workbench: settings left, results right ----
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---------- LEFT: settings column (scrollable) ----------
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        left = QWidget(); left.setMinimumWidth(430)
        self._scroll.setWidget(left)
        # Wide enough for the 430 px column + its vertical scrollbar under the
        # sidebar layout (content area is 1180 - 172 = 1008 px).
        self._scroll.setMinimumWidth(446)
        outer.addWidget(self._scroll, 38)
        root = QVBoxLayout(left)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # ---- 1) 出图颜色 ----
        col_box = QGroupBox("🎨  出图颜色（对接前设置）")
        col = QFormLayout(col_box)
        col.setLabelAlignment(Qt.AlignRight)
        col.setHorizontalSpacing(12); col.setVerticalSpacing(8)
        self.colour_buttons: dict[str, QPushButton] = {}
        for key, label in (("cartoon", "受体颜色"), ("ligand", "配体颜色"),
                           ("residue", "残基颜色"), ("dash", "虚线颜色")):
            btn = QPushButton(label)
            btn.setFixedWidth(120)
            btn.clicked.connect(lambda _=False, k=key: self._pick_figure_colour(k))
            self.colour_buttons[key] = btn
            col.addRow(label, btn)
        self.line_width_spin = QSpinBox(); self.line_width_spin.setRange(1, 12)
        self.line_width_spin.setValue(int(self._cfg.get("line_width", 4)))
        self.line_width_spin.setFixedWidth(120)
        self.line_width_spin.valueChanged.connect(self._on_style_changed)
        col.addRow("虚线粗细(px)", self.line_width_spin)
        root.addWidget(col_box)
        for key, rgb in (("cartoon", figures.PALETTE["cartoon"]),
                         ("ligand", figures.PALETTE["ligand"]),
                         ("residue", figures.PALETTE["residue"]),
                         ("dash", figures.ANNOTATION_STYLE["colour"])):
            self.colour_buttons[key].setStyleSheet(colour_button_style(rgb))

        # ---- 2) 受体设置 ----
        rec_box = QGroupBox("📦  受体设置 · PDB")
        rec = QFormLayout(rec_box)
        rec.setLabelAlignment(Qt.AlignRight)
        rec.setHorizontalSpacing(12); rec.setVerticalSpacing(8)
        self.receptor_edit = QLineEdit()
        self.receptor_edit.setPlaceholderText("请选择受体文件 (.pdb)")
        rec_btn = QPushButton("📁 选择受体文件"); rec_btn.setFixedWidth(130)
        rec_btn.clicked.connect(self._pick_receptor)
        row = QHBoxLayout(); row.setSpacing(8)
        row.addWidget(self.receptor_edit); row.addWidget(rec_btn)
        rec.addRow("受体文件", row)
        self.center_spins = []
        crow = QHBoxLayout(); crow.setSpacing(8)
        for _ in range(3):
            s = QDoubleSpinBox(); s.setRange(-1000.0, 1000.0); s.setDecimals(2)
            crow.addWidget(s); self.center_spins.append(s)
        rec.addRow("盒子中心 X/Y/Z (Å)", crow)
        self.size_spins = []
        srow = QHBoxLayout(); srow.setSpacing(8)
        for _ in range(3):
            s = QDoubleSpinBox(); s.setRange(1.0, 200.0); s.setDecimals(1); s.setValue(20.0)
            srow.addWidget(s); self.size_spins.append(s)
        rec.addRow("盒子尺寸 X/Y/Z (Å)", srow)
        self.auto_box_check = QCheckBox("自动适配盒子（以受体范围为准，无需手动设置）")
        self.auto_box_check.setChecked(True)
        self.auto_box_check.setToolTip(
            "受体含共晶配体时按配体范围定盒；裸 PDB（如 6Y3C）用 LIGSITE 几何扫描定位最大裂隙。")
        rec.addRow("", self.auto_box_check)
        root.addWidget(rec_box)

        # ---- 3) 配体设置 ----
        lig_box = QGroupBox("⚗  配体设置")
        lig = QFormLayout(lig_box)
        lig.setLabelAlignment(Qt.AlignRight)
        lig.setHorizontalSpacing(12); lig.setVerticalSpacing(8)
        self.ligand_edit = QLineEdit()
        self.ligand_edit.setPlaceholderText("请选择配体文件 (.mol2/.mol/.pdb/.pdbqt)")
        lig_btn = QPushButton("📁 选择配体文件"); lig_btn.setFixedWidth(130)
        lig_btn.clicked.connect(self._pick_ligand)
        lrow = QHBoxLayout(); lrow.setSpacing(8)
        lrow.addWidget(self.ligand_edit); lrow.addWidget(lig_btn)
        lig.addRow("配体文件", lrow)
        self.exhaust_spin = QSpinBox(); self.exhaust_spin.setRange(1, 64); self.exhaust_spin.setValue(32)
        self.poses_spin = QSpinBox(); self.poses_spin.setRange(1, 50); self.poses_spin.setValue(9)
        self.seed_spin = QSpinBox(); self.seed_spin.setRange(0, 999999); self.seed_spin.setValue(42)
        # One parameter per row: three "Chinese label + fixed 110px spin" in a
        # single horizontal row overflowed the 271px field column and clipped.
        for _label, _tip, _spin in (
                ("搜索强度", "Vina 搜索强度，越大越可靠但越慢。默认 32。", self.exhaust_spin),
                ("输出构象数", "保存前 N 个结合姿态。默认 9。", self.poses_spin),
                ("随机种子", "固定种子可复现结果。默认 42。", self.seed_spin)):
            _spin.setFixedWidth(110)
            _spin.setToolTip(_tip)
            _lbl = QLabel(_label)
            _lbl.setToolTip(_tip)
            prow = QHBoxLayout(); prow.setSpacing(8)
            prow.addWidget(_spin); prow.addStretch(1)
            lig.addRow(_lbl, prow)
        root.addWidget(lig_box)

        # ---- 4) 输出与运行 ----
        out_box = QGroupBox("▶  输出与运行")
        out = QFormLayout(out_box)
        out.setLabelAlignment(Qt.AlignRight)
        out.setHorizontalSpacing(12); out.setVerticalSpacing(8)
        self.outdir_edit = QLineEdit(self._cfg.get("dock_out_dir", ""))
        self.outdir_edit.setPlaceholderText("请选择保存路径")
        obtn = QPushButton("📁 浏览"); obtn.setFixedWidth(88)
        obtn.clicked.connect(self._pick_outdir)
        orow = QHBoxLayout(); orow.setSpacing(8)
        orow.addWidget(self.outdir_edit); orow.addWidget(obtn)
        out.addRow("保存位置", orow)
        self.run_btn = QPushButton("▶  开始分子对接")
        self.run_btn.setObjectName("primary"); self.run_btn.setFixedWidth(210)
        self.run_btn.clicked.connect(self._run)
        run_row = QHBoxLayout(); run_row.setSpacing(10)
        run_row.addWidget(self.run_btn)
        self.progress_bar = QProgressBar(); self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0); self.progress_bar.setFormat("就绪")
        self.progress_bar.setFixedHeight(26)
        run_row.addWidget(self.progress_bar, 1)
        out.addRow("", run_row)
        # compact style controls
        style_row = QHBoxLayout(); style_row.setSpacing(8)
        self.size_spin = QSpinBox(); self.size_spin.setRange(10, 48)
        self.size_spin.setValue(int(self._cfg.get("label_size", 28)))
        self.size_spin.setFixedWidth(64)
        self.size_spin.valueChanged.connect(self._on_style_changed)
        self.bold_btn = QPushButton("字体加粗"); self.bold_btn.setCheckable(True)
        self.bold_btn.setChecked(bool(self._cfg.get("label_bold", False)))
        self.bold_btn.setFixedWidth(100)
        self.bold_btn.setToolTip("切换 Arial 粗体，只影响局部图标注。")
        self.bold_btn.toggled.connect(self._on_style_changed)
        style_row.addWidget(QLabel("字号")); style_row.addWidget(self.size_spin)
        style_row.addWidget(self.bold_btn); style_row.addStretch(1)
        out.addRow("标注样式", style_row)
        self.hd_check = QCheckBox("高清渲染（Tachyon → PNG + BMP）")
        self.hd_check.setChecked(bool(self._cfg.get("hd_ray", True)))
        self.hd_check.stateChanged.connect(self._on_style_changed)
        out.addRow("", self.hd_check)
        self.contact_combo = QComboBox()
        self.contact_combo.addItem("1 条（最标准，推荐）", 1)
        self.contact_combo.addItem("3 条（按重要程度/距离）", 3)
        saved_lines = int(self._cfg.get("contact_lines", 1))
        self.contact_combo.setCurrentIndex(0 if saved_lines == 1 else 1)
        self.contact_combo.setFixedWidth(210)
        self.contact_combo.setToolTip("局部图画几条真实原子连线。对接前设置，开始对接时生效。")
        self.contact_combo.currentIndexChanged.connect(lambda _: self._save())
        out.addRow("接触连线", self.contact_combo)
        self.save_angle_btn = QPushButton("💾 用当前视角出图（保存高清图）")
        self.save_angle_btn.setFixedWidth(210); self.save_angle_btn.setEnabled(False)
        self.save_angle_btn.clicked.connect(self._save_angle)
        out.addRow("", self.save_angle_btn)
        self.send_md_btn = QPushButton("🧪 发送到分子动力学")
        self.send_md_btn.setFixedWidth(210); self.send_md_btn.setEnabled(False)
        self.send_md_btn.setToolTip("把本次对接的受体与最佳 pose 带入「分子动力学」页")
        self.send_md_btn.clicked.connect(self._send_to_md)
        out.addRow("", self.send_md_btn)
        self.export_btn = QPushButton("📤 导出复合物与接触清单")
        self.export_btn.setFixedWidth(210); self.export_btn.setEnabled(False)
        self.export_btn.setToolTip(
            "导出 3 个文件到保存目录：\n"
            "· <名称>_complex.pdb（受体 + 配体 LIG）\n"
            "· <名称>_ligand_pose.sdf（带键级的配体构象）\n"
            "· <名称>_contacts.csv（PLIP 相互作用清单）")
        self.export_btn.clicked.connect(self._export_artifacts)
        out.addRow("", self.export_btn)
        self.status_label = QLabel("就绪"); self.status_label.setWordWrap(True)
        theme.style_widget(self._skin_hooks, self.status_label, theme.dim_label_plain_style)
        out.addRow("状态", self.status_label)
        root.addWidget(out_box)
        root.addStretch(1)

        # ---------- RIGHT: results column ----------
        right = QWidget(); right.setMinimumWidth(560)
        outer.addWidget(right, 62)
        rr = QVBoxLayout(right)
        rr.setContentsMargins(12, 12, 12, 12); rr.setSpacing(10)

        # metric bar
        metric = QHBoxLayout(); metric.setSpacing(14)
        metric.addWidget(QLabel("📊  对接结果"))
        self.metric_affinity = QLabel("结合能: -")
        self.metric_poses = QLabel("构象数: -")
        self.metric_rmsd = QLabel("最高RMSD: -")
        for m in (self.metric_affinity, self.metric_poses, self.metric_rmsd):
            theme.style_widget(self._skin_hooks, m, theme.metric_style); metric.addWidget(m)
        metric.addStretch(1)
        rr.addLayout(metric)

        # big preview area
        img_frame = QFrame()
        theme.style_widget(self._skin_hooks, img_frame, theme.preview_frame_style)
        im = QVBoxLayout(img_frame); im.setContentsMargins(6, 6, 6, 6); im.setSpacing(4)
        tool_row = QHBoxLayout(); tool_row.setSpacing(6)
        tool_row.addStretch(1)
        self.tool_buttons: dict[str, QPushButton] = {}
        for key, txt, tip in (("cube", "⬡", "视图"), ("zoom_in", "＋", "放大"),
                              ("zoom_out", "－", "缩小"), ("refresh", "⟳", "刷新"),
                              ("full", "⛶", "全屏")):
            b = QPushButton(txt); b.setFixedSize(30, 28); b.setToolTip(tip)
            theme.style_widget(self._skin_hooks, b, theme.tool_button_style)
            self.tool_buttons[key] = b; tool_row.addWidget(b)
        im.addLayout(tool_row)
        # Interactive 3Dmol viewer: mouse-drag rotates the complex 360°.
        self.viewer = molview.MoleculeViewer()
        self.viewer.setMinimumHeight(360)
        self.viewer.setStyleSheet("background:#000;")
        im.addWidget(self.viewer, 1)
        axis = QLabel('<span style="color:#F0524B">X</span> '
                      '<span style="color:#4FD07A">Y</span> '
                      '<span style="color:#3D9BFF">Z</span>')
        axis.setStyleSheet("QLabel { font-size: 11px; }")
        im.addWidget(axis)
        rr.addWidget(img_frame, 1)

        # Interactive rotation hint (replaces the old fixed-angle presets)
        ang = QHBoxLayout(); ang.setSpacing(8)
        hint = QLabel("🖱 大图区按住鼠标左键拖拽可 360° 自由旋转，滚轮缩放；每个视图各自记视角，仅「局部·标注」与「局部·无标注」共享视角。")
        theme.style_widget(self._skin_hooks, hint, theme.dim_label_style)
        hint.setWordWrap(True)
        ang.addWidget(hint, 1)
        rr.addLayout(ang)

        # result table
        self.result_table = QTableWidget(0, 8)
        self.result_table.setHorizontalHeaderLabels(
            ["结合能", "LE", "重原子", "MW", "类药性",
             "RMSD l.b.", "RMSD u.b.", "接触数"])
        self.result_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.result_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.result_table.setMaximumHeight(130)
        self.table_tools = ui_tables.install_table_tools(
            self.result_table, sortable=True, csv_name="对接结果.csv")
        rr.addWidget(self.result_table)

        # bottom view tabs (act as view selector for the big preview)
        self.preview = QTabWidget()
        for key in figures.VIEW_KEYS:
            self.preview.addTab(QWidget(), figures.VIEW_LABELS[key])
        self.preview.currentChanged.connect(self._refresh_preview)
        rr.addWidget(self.preview)

        self._result = None
        self.tool_buttons["zoom_in"].clicked.connect(self.viewer.zoom_in)
        self.tool_buttons["zoom_out"].clicked.connect(self.viewer.zoom_out)
        self.tool_buttons["refresh"].clicked.connect(self._refresh_preview)
        self.tool_buttons["full"].clicked.connect(self._fullscreen_preview)
        self.tool_buttons["cube"].clicked.connect(self.viewer.reset_view)

    # -- interactive viewer helpers -------------------------------------
    def _current_view_key(self) -> str:
        idx = self.preview.currentIndex()
        return figures.VIEW_KEYS[idx] if 0 <= idx < len(figures.VIEW_KEYS) else "overview_wire"

    def _refresh_preview(self):
        """Switch the 3Dmol view style WITHOUT resetting the camera."""
        if self._result is None:
            return
        self.viewer.apply_view(self._current_view_key())

    def _reset_zoom(self):
        self.viewer.reset_view()

    def _zoom_preview_in(self):
        self.viewer.zoom_in()

    def _zoom_preview_out(self):
        self.viewer.zoom_out()

    def _fullscreen_preview(self):
        if self._result is None:
            return
        dlg = QMessageBox(self)
        dlg.setWindowTitle("3D 视图")
        dlg.setText("在下方大图区按住鼠标左键拖拽即可 360° 旋转；滚轮缩放。")
        dlg.setStandardButtons(QMessageBox.Ok)
        dlg.exec()

    # -- slots ----------------------------------------------------------
    def _pick_receptor(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择受体 PDB", browse_start(self.receptor_edit.text()),
            "PDB (*.pdb);;所有文件 (*)")
        if path:
            remember_dir(path)
            self.receptor_edit.setText(path); self._save()

    def _pick_ligand(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择配体文件", browse_start(self.ligand_edit.text()),
            "分子文件 (*.sdf *.mol *.mol2 *.pdb *.pdbqt *.smi *.txt);;所有文件 (*)")
        if path:
            remember_dir(path)
            self.ligand_edit.setText(path); self._save()

    def _pick_outdir(self):
        start = browse_start(self.outdir_edit.text())
        path = QFileDialog.getExistingDirectory(self, "选择保存位置", start)
        if path:
            remember_dir(path)
            self.outdir_edit.setText(path); self._save()

    def _save(self):
        # Patch only this panel's own keys: saving the whole cached config
        # would write stale batch_* values back and clobber the batch page.
        patch = {
            "dock_out_dir": self.outdir_edit.text().strip(),
            "label_colour": list(figures.ANNOTATION_STYLE["colour"]),
            "label_size": self.size_spin.value(),
            "hd_ray": self.hd_check.isChecked(),
            "contact_lines": self.contact_combo.currentData(),
            "label_bold": self.bold_btn.isChecked(),
            "line_width": self.line_width_spin.value(),
        }
        for key in ("cartoon", "ligand", "residue"):
            patch[f"colour_{key}"] = list(figures.PALETTE[key])
        self._cfg.update(patch)
        save_config(patch)

    def _pick_figure_colour(self, key: str):
        """Pick a figure colour. 'dash' also drives annotation text colour."""
        if key == "dash":
            current = QColor(*figures.ANNOTATION_STYLE["colour"])
        else:
            current = QColor(*figures.PALETTE[key])
        chosen = QColorDialog.getColor(current, self, f"选择{key}颜色")
        if not chosen.isValid():
            return
        rgb = (chosen.red(), chosen.green(), chosen.blue())
        if key == "dash":
            figures.set_annotation_style(colour=rgb)
        else:
            figures.set_palette_colour(key, rgb)
        self.colour_buttons[key].setStyleSheet(colour_button_style(rgb))
        self._save()

    def _on_style_changed(self):
        figures.set_annotation_style(size=self.size_spin.value(),
                                     bold=self.bold_btn.isChecked())
        figures.set_line_width(self.line_width_spin.value())
        figures.set_hd_mode(self.hd_check.isChecked())
        self._save()

    def _params(self) -> dict:
        return {
            "receptor": self.receptor_edit.text().strip(),
            "ligand_file": self.ligand_edit.text().strip(),
            "smiles": "",
            "out_dir": self.outdir_edit.text().strip(),
            "center": tuple(s.value() for s in self.center_spins),
            "box_size": tuple(s.value() for s in self.size_spins),
            "auto_box": self.auto_box_check.isChecked(),
            "exhaustiveness": self.exhaust_spin.value(),
            "n_poses": self.poses_spin.value(),
            "seed": self.seed_spin.value(),
            "contact_lines": self.contact_combo.currentData(),
        }

    def _run(self):
        if self._worker is not None and self._worker.isRunning():
            return
        p = self._params()
        if not p["receptor"]:
            QMessageBox.warning(self, "输入缺失", "请选择受体 PDB 文件。"); return
        if not Path(p["receptor"]).is_file():
            QMessageBox.warning(self, "文件不存在", f"受体文件不存在：{p['receptor']}"); return
        if not p["ligand_file"]:
            QMessageBox.warning(self, "输入缺失", "请选择配体文件。"); return
        if not p["out_dir"]:
            QMessageBox.warning(self, "输入缺失", "请选择保存位置。"); return
        self._save()

        missing = [k for k, ok in figures.prerequisites().items() if not ok]
        if missing:
            QMessageBox.warning(self, "缺少依赖",
                                "对接/出图依赖未就绪：" + ", ".join(missing)); return

        self.run_btn.setEnabled(False)
        self.send_md_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.status_label.setText("正在对接...")
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("准备中...")
        self._worker = DockingWorker(p)
        self._worker.progress.connect(self._on_progress)
        self._worker.stage.connect(self._on_stage)
        self._worker.finished_ok.connect(self._on_done)
        self._worker.failed.connect(self._on_fail)
        self._worker.start()

    def _on_stage(self, percent: int, label: str):
        self.progress_bar.setValue(percent)
        self.progress_bar.setFormat(f"{label}  {percent}%")

    def _on_progress(self, msg: str):
        self.status_label.setText(msg)

    def _on_done(self, result: dict):
        self.run_btn.setEnabled(True)
        self.progress_bar.setValue(100)
        self.progress_bar.setFormat("完成 100%")
        self._result = result
        self.metric_affinity.setText(f"结合能: {result['affinity']:.1f} kcal/mol")
        self.metric_poses.setText(f"构象数: {result.get('n_poses', '-')}")
        self.metric_rmsd.setText(f"最高RMSD: {result['rmsd_ub']:.1f} Å")
        pocket = result.get("pocket")
        if pocket and pocket.get("method") == "cocrystal":
            box_note = f"盒子自动适配（共晶配体 {pocket['ligand_residue']}）"
        elif pocket:
            box_note = f"盒子自动适配（几何裂隙，{pocket['pocket_cells']} 网格点）"
        else:
            box_note = "盒子手填"
        self.status_label.setText(
            f"完成：结合能 {result['affinity']:.2f} kcal/mol，接触 {result['contacts']} 处，"
            f"去水 {result['removed']['water']} / 去杂 {result['removed']['hetero']}，{box_note}。"
            "在大图区按住鼠标拖拽 360° 旋转，找到合适角度后点「用当前视角出图」。")
        self.table_tools.reset_sort_state()
        self.result_table.setRowCount(1)
        props = result.get("ligand_props") or None
        lig_smiles = str(result.get("ligand_smiles") or "")
        mw_txt = (f"{props['mw']:.2f}"
                  if props and props.get("mw") is not None else "-")
        drug_txt = ligand_props.summary_text(props)
        tip = ligand_props.tooltip_text(props, lig_smiles)
        vals = [
            f"{result['affinity']:.2f}",
            f"{result['le']:.3f}" if result["le"] else "-",
            str(result["heavy_atoms"] or "-"),
            mw_txt,
            drug_txt,
            f"{result['rmsd_lb']:.2f}" if result["rmsd_lb"] is not None else "-",
            f"{result['rmsd_ub']:.2f}" if result["rmsd_ub"] is not None else "-",
            str(result["contacts"]),
        ]
        for c, v in enumerate(vals):
            item = QTableWidgetItem(v)
            item.setBackground(QColor("#0388FC"))
            item.setForeground(QColor("#FFFFFF"))
            if c in (3, 4):
                item.setToolTip(tip)
            self.result_table.setItem(0, c, item)
        fig = result["figures"]
        if fig.get("contact_note"):
            self.status_label.setText(
                self.status_label.text() + f" 注意：PLIP {fig['contact_note']}")
        xlsx = result.get("xlsx")
        if xlsx:
            self.status_label.setText(
                self.status_label.text() + f" Excel：{Path(xlsx).name}")
        # Load the docked complex into the interactive 3D viewer.
        palette = self._viewer_palette()
        self.viewer.load(
            fig["receptor_txt"], fig["ligand_txt"], fig["contacts"],
            self._current_view_key(), palette,
            {"center": fig["center"], "size": fig["box_size"]},
        )
        self.save_angle_btn.setEnabled(True)
        self.send_md_btn.setEnabled(True)
        clean_pdb = str(fig.get("clean_pdb") or "")
        pose_pdbqt = str(fig.get("pose_pdbqt") or "")
        self.export_btn.setEnabled(
            bool(clean_pdb and pose_pdbqt
                 and Path(clean_pdb).is_file() and Path(pose_pdbqt).is_file()))

    def apply_skin(self):
        """Re-apply inline styles after the global skin changed."""
        theme.apply_hooks(self._skin_hooks)

    def _send_to_md(self):
        """Hand the receptor PDB + best pose PDBQT to the MD page."""
        if self._result is None:
            QMessageBox.information(self, "分子动力学", "请先完成对接。")
            return
        fig = self._result.get("figures") or {}
        payload = {
            "receptor": str(fig.get("clean_pdb") or self._cfg.get("dock_receptor", "")),
            "ligand": str(fig.get("pose_pdbqt") or ""),
            "ligand_template": str(self._result.get("ligand_pdbqt") or ""),
            "out_dir": (str(Path(self._result["xlsx"]).parent)
                        if self._result.get("xlsx") else ""),
        }
        self.send_to_md.emit(payload)

    def _export_artifacts(self):
        """Write <stem>_complex.pdb / _ligand_pose.sdf / _contacts.csv."""
        if self._result is None:
            QMessageBox.information(self, "导出", "请先完成对接。")
            return
        fig = self._result.get("figures") or {}
        clean_pdb = str(fig.get("clean_pdb") or "")
        pose_pdbqt = str(fig.get("pose_pdbqt") or "")
        if not (clean_pdb and pose_pdbqt):
            ui_errors.show_error(
                self, "导出失败", "缺少对接复合物文件（需要先完成一次真实对接）。")
            return
        xlsx = str(self._result.get("xlsx") or "")
        out_dir = (Path(xlsx).parent if xlsx
                   else Path(self.outdir_edit.text().strip()))
        stem = (Path(self.receptor_edit.text().strip()).stem
                or Path(clean_pdb).stem)
        contacts = fig.get("all_contacts")
        if contacts is None:
            contacts = fig.get("contacts", [])
        try:
            res = docking.export_docking_artifacts(
                clean_pdb, pose_pdbqt, contacts, out_dir, stem,
                ligand_smiles=str(self._result.get("ligand_smiles") or ""))
        except Exception as exc:  # noqa: BLE001
            ui_errors.show_error(self, "导出失败", str(exc))
            return
        names = "、".join(
            Path(res[k]).name for k in ("complex_pdb", "ligand_sdf", "contacts_csv")
            if res.get(k))
        note = "；".join(res.get("notes") or [])
        msg = f"已导出：{names} → {out_dir}"
        if note:
            msg += f"（{note}）"
        self.status_label.setText(msg)

    def _viewer_palette(self) -> dict:
        """Read the current 出图颜色 config into 3Dmol palette ints."""
        def as_int(c):
            return (int(c[0]) << 16) | (int(c[1]) << 8) | int(c[2])
        p = figures.PALETTE
        col = self._cfg.get("label_colour", [255, 255, 255])
        return {
            "cartoon": as_int(p["cartoon"]),
            "ligand": as_int(p["ligand"]),
            "residue": as_int(p["residue"]),
            "wire": as_int(p["wire"]),
            "dash": as_int(col),
        }

    def _save_angle(self):
        """Render the four HD figures, each at its own chosen 3Dmol camera."""
        if self._result is None:
            QMessageBox.information(self, "保存", "请先完成对接。")
            return
        self.save_angle_btn.setEnabled(False)
        self.status_label.setText("正在按各图视角渲染高清图...")
        self.viewer.get_all_cameras(self._on_cameras_for_save)

    def _on_cameras_for_save(self, cams):
        """cams = {camWire, camCartoon, camInteraction}; render each figure at its own."""
        center = self._result["figures"]["center"]
        view_map = {}
        if cams:
            # wire / cartoon independent; interaction shared by the two local views
            for key, cam_key in (("overview_wire", "camWire"),
                                 ("overview_cartoon", "camCartoon"),
                                 ("interaction", "camInteraction"),
                                 ("interaction_clean", "camInteraction")):
                entry = cams.get(cam_key)
                view_map[key] = (molview.threedmol_to_pymol_camera(
                    entry, center=center) if entry else None)
        else:
            view_map = None  # offscreen / WebGL unavailable -> default framing
        fig = self._result["figures"]
        try:
            figures.render_figures_at_view(
                Path(fig["clean_pdb"]), Path(fig["receptor_pdbqt"]),
                Path(fig["pose_pdbqt"]),
                fig.get("all_contacts", fig["contacts"]),
                fig["center"], fig["box_size"],
                Path(self.outdir_edit.text().strip()),
                Path(self.receptor_edit.text().strip()).stem,
                view_map,
                max_contacts=self._cfg.get("contact_lines", 1),
                log=self._on_progress,
            )
        except Exception as exc:  # noqa: BLE001
            self.save_angle_btn.setEnabled(True)
            ui_errors.show_error(self, "保存失败", str(exc))
            self.status_label.setText("保存失败")
            return
        self.save_angle_btn.setEnabled(True)
        out_dir = Path(self.outdir_edit.text().strip())
        self.status_label.setText(f"已按各图视角保存 4 种高清图 + 接触表到 {out_dir}。")

    def _on_fail(self, msg: str):
        self.run_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("失败")
        self.status_label.setText("对接失败")
        ui_errors.show_error(self, "对接失败", msg)

    @staticmethod
    def _show_preview(path: str, label: QLabel):
        pm = QPixmap(path)
        if pm.isNull():
            label.setText("预览失败（文件已生成）"); return
        # Fit the whole image inside the label: never scale by 2x, which
        # cropped the picture to a meaningless close-up of cyan cartoon.
        size = label.size()
        if size.width() < 10 or size.height() < 10:
            size = QSize(480, 300)
        label.setPixmap(pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
