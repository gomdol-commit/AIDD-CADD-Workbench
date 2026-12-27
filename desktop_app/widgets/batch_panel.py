# -*- coding: utf-8 -*-
"""Batch docking page (second tab).

Two modes sharing one layout:
  * 单蛋白 × 多配体 — pick one protein PDB + a root dir whose subfolders each
    hold one ligand file;
  * 单配体 × 多蛋白 — pick one ligand file + a root dir whose subfolders each
    hold one protein PDB.

Everything is written under the user-chosen output directory in a timestamped
batch folder; input directories are never touched. Output is either
figures + Excel or Excel only. A failed pair never aborts the batch.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import batch_bridge as batch
import docking_bridge as docking
import figure_bridge as figures
import ligand_props
import theme
import ui_errors
import ui_tables
from app_config import browse_start, load_config, remember_dir, save_config


def _fmt_dur(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class BatchWorker(QThread):
    progress = Signal(str)
    stage = Signal(int, str)      # percent, stage label
    pair_done = Signal(int, dict)  # input index, row dict
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, params: dict):
        super().__init__()
        self._params = params

    def run(self):
        try:
            self._run()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))

    # -- pipeline --------------------------------------------------------
    def _run(self):
        p = self._params
        emit = lambda msg: self.progress.emit(str(msg))
        stage = lambda pct, label: self.stage.emit(int(pct), str(label))
        items = list(p["items"])
        n = len(items)
        started = time.monotonic()

        batch_dir = batch.make_batch_dir(p["out_dir"], Path(p["single_file"]).stem)
        pairs_dir = batch_dir / "pairs"
        pairs_dir.mkdir(parents=True, exist_ok=True)
        emit(f"批次输出目录：{batch_dir}")

        # ---- the single side is prepared once for the whole batch ----
        single: dict = {}
        if p["mode"] == batch.MODE_MULTI_LIGAND:
            stage(2, "准备受体（整批一次）")
            emit("准备受体（整批只准备一次）...")
            rec_pdbqt = batch_dir / f"{Path(p['single_file']).stem}_receptor.pdbqt"
            rec = docking.prepare_receptor_auto(
                p["single_file"], str(rec_pdbqt), log=emit)
            emit("自动定位口袋盒子...")
            pocket = docking.receptor_pocket_box(p["single_file"])
            single = {"rec": rec, "pocket": pocket}
            emit(f"盒子已自动适配：中心 {pocket['center']}，尺寸 {pocket['size']}")
        else:
            stage(2, "准备配体（整批一次）")
            emit("准备配体（整批只准备一次）...")
            lig_pdbqt = batch_dir / f"{Path(p['single_file']).stem}_ligand.pdbqt"
            single = {"lig": docking.load_ligand_file(
                p["single_file"], str(lig_pdbqt), seed=p["seed"], log=emit)}

        rows: list[dict] = []
        for i, item in enumerate(items):
            name = item["name"]
            base = 5 + int(90 * i / n)
            stage(base, f"对接 {i + 1}/{n}：{name}")
            emit(f"[{i + 1}/{n}] {name} —— 开始")
            pair_started = time.monotonic()
            row = {"name": name, "file": item["file"], "ok": False,
                   "status": "", "affinity": None, "le": None,
                   "heavy_atoms": None, "rmsd_lb": None, "rmsd_ub": None,
                   "contacts": 0, "modes": [], "figure": "",
                   "figure_rel": "", "figure_error": ""}
            try:
                row.update(self._dock_one(item, single, p, pairs_dir, emit))
                row["ok"] = True
                row["status"] = ("完成（出图失败）" if row.get("figure_error")
                                 else "完成")
            except Exception as exc:  # noqa: BLE001
                msg = str(exc).strip().replace("\n", " ")[:200]
                row["status"] = f"失败：{msg}"
                emit(f"[{i + 1}/{n}] {name} —— 失败：{msg}")
            row["elapsed"] = round(time.monotonic() - pair_started, 1)
            if row.get("figure"):
                try:
                    row["figure_rel"] = Path(row["figure"]).relative_to(
                        batch_dir).as_posix()
                except ValueError:
                    row["figure_rel"] = str(row["figure"])
            rows.append(row)
            self.pair_done.emit(i, row)
            stage(5 + int(90 * (i + 1) / n), f"完成 {i + 1}/{n}")

        # Successful rows by affinity ascending, failures last.
        rows.sort(key=lambda r: (
            0 if r.get("ok") else 1,
            r["affinity"] if r.get("affinity") is not None else 0.0,
            r["name"].lower()))
        for idx, r in enumerate(rows, start=1):
            r["rank"] = idx if r.get("ok") else None

        stage(96, "导出 Excel")
        emit("导出 Excel 汇总表...")
        xlsx = batch.write_batch_xlsx(
            batch_dir / f"{Path(p['single_file']).stem}_batch_results.xlsx",
            mode=p["mode"], single_file=p["single_file"],
            root_dir=p["root_dir"], batch_dir=str(batch_dir),
            rows=rows, params=p,
            single_name=Path(p["single_file"]).stem, log=emit,
        )

        chart = None
        if p["do_figures"]:
            ok_rows = [r for r in rows if r.get("ok")
                       and r.get("affinity") is not None]
            if ok_rows:
                stage(98, "绘制结合能柱状图")
                emit("绘制结合能柱状图...")
                subtitle = (f"{batch.MODE_LABELS.get(p['mode'], p['mode'])}"
                            f"　|　{time.strftime('%Y-%m-%d %H:%M')}")
                chart = batch.render_summary_chart(
                    batch_dir / "结合能柱状图.png",
                    [r["name"] for r in ok_rows],
                    [r["affinity"] for r in ok_rows],
                    subtitle=subtitle, log=emit,
                )

        elapsed = round(time.monotonic() - started, 1)
        n_ok = sum(1 for r in rows if r.get("ok"))
        stage(100, "完成")
        self.finished_ok.emit({
            "batch_dir": str(batch_dir),
            "xlsx": xlsx,
            "chart": chart,
            "rows": rows,
            "n_total": n,
            "n_ok": n_ok,
            "n_fail": n - n_ok,
            "elapsed": elapsed,
            "mode": p["mode"],
        })

    def _dock_one(self, item: dict, single: dict, p: dict,
                  pairs_dir: Path, emit) -> dict:
        """Dock one pair; raises on any failure so the caller records it."""
        mode = p["mode"]
        name = item["name"]
        pair_dir = pairs_dir / batch.safe_name(name)
        pair_dir.mkdir(parents=True, exist_ok=True)

        if mode == batch.MODE_MULTI_LIGAND:
            rec = single["rec"]
            pocket = single["pocket"]
            receptor_file = p["single_file"]
            emit("  准备配体...")
            lig = docking.load_ligand_file(
                item["file"],
                str(pair_dir / f"{Path(item['file']).stem}_ligand.pdbqt"),
                seed=p["seed"], log=emit)
        else:
            emit("  准备受体...")
            rec = docking.prepare_receptor_auto(
                item["file"],
                str(pair_dir / f"{Path(item['file']).stem}_receptor.pdbqt"),
                log=emit)
            emit("  自动定位口袋盒子...")
            pocket = docking.receptor_pocket_box(item["file"])
            lig = single["lig"]
            receptor_file = item["file"]

        center, box_size = pocket["center"], pocket["size"]
        emit(f"  Vina 对接中（盒子中心 {center}，尺寸 {box_size}）...")
        dock = docking.run_docking(
            rec["pdbqt"], lig["pdbqt"], center, box_size,
            exhaustiveness=p["exhaustiveness"], n_poses=p["n_poses"],
            out_dir=str(pair_dir / "poses"), seed=p["seed"],
        )
        if not dock["results"]:
            raise RuntimeError("Vina 未返回结果。")
        top = dock["results"][0]
        pose_pdbqt = docking.extract_first_pose(
            top["pose_file"], pair_dir / "poses" / "top_pose.pdbqt")

        emit("  PLIP 接触分析...")
        analysis = docking.analyse_contacts(
            rec.get("clean_pdb") or receptor_file, str(pose_pdbqt))
        contacts = analysis.get("contacts", [])
        contact_note = analysis.get("unavailable") or ""
        if contact_note:
            emit(f"  PLIP 提示：{contact_note}")

        heavy = lig.get("heavy_atoms")
        le = (docking.lead_efficiency(top["affinity"], heavy)
              if heavy else None)
        lig_smiles = lig.get("smiles") or ""
        props = ligand_props.describe_smiles(lig_smiles) if lig_smiles else None
        if props is None:
            props, lig_smiles = ligand_props.describe_pdbqt(str(lig["pdbqt"]))
        modes = []
        for r in dock["results"]:
            m_le = (docking.lead_efficiency(r["affinity"], heavy)
                    if heavy else None)
            modes.append({
                "rank": r.get("rank"),
                "affinity": r.get("affinity"),
                "rmsd_lb": r.get("rmsd_lb"),
                "rmsd_ub": r.get("rmsd_ub"),
                "le": m_le,
            })

        row = {
            "affinity": top["affinity"],
            "le": le,
            "heavy_atoms": heavy,
            "props": props,
            "smiles": str(lig_smiles or ""),
            "rmsd_lb": top.get("rmsd_lb"),
            "rmsd_ub": top.get("rmsd_ub"),
            "contacts": len(contacts),
            "contact_note": contact_note,
            "center": center,
            "box_size": box_size,
            "pocket_method": pocket.get("method", ""),
            "modes": modes,
            "figure": "",
            "figure_error": "",
        }

        if p["do_figures"]:
            emit("  渲染相互作用图（局部·标注）...")
            try:
                rendered = figures.render_interaction_only(
                    Path(rec.get("clean_pdb") or receptor_file),
                    pose_pdbqt, contacts, pair_dir, name,
                    max_contacts=int(p.get("contact_lines", 1)),
                    log=emit,
                )
                row["figure"] = rendered["interaction_png"]
            except Exception as exc:  # noqa: BLE001
                msg = str(exc).strip().replace("\n", " ")[:200]
                row["figure_error"] = msg
                emit(f"  出图失败（不影响 Excel）：{msg}")
        return row


class BatchPanel(QWidget):
    """Batch docking panel: one protein × many ligands, or vice versa."""

    TABLE_HEADERS = ["序号", "配对", "对象", "最佳结合能", "LE", "重原子",
                     "类药性", "接触数", "状态"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker: BatchWorker | None = None
        self._skin_hooks: list = []
        self._row_states: dict = {}
        self._cfg = load_config()
        self._items: list[dict] = []
        self._skipped: list[dict] = []
        self._ignored: list[str] = []
        self._last_result: dict | None = None
        self._run_started: float | None = None
        self._done_count = 0
        self._ok_count = 0
        self._fail_count = 0
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # ---------- LEFT: settings (scrollable) ----------
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        left = QWidget()
        left.setMinimumWidth(430)
        self._scroll.setWidget(left)
        # Wide enough for the 430 px column + its vertical scrollbar under the
        # sidebar layout (content area is 1180 - 172 = 1008 px).
        self._scroll.setMinimumWidth(446)
        outer.addWidget(self._scroll, 38)
        root = QVBoxLayout(left)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # ---- 1) mode ----
        mode_box = QGroupBox("🔀  批量模式")
        mv = QVBoxLayout(mode_box)
        mv.setSpacing(6)
        self.mode_multi_ligand = QRadioButton(
            "单蛋白 × 多配体（1 个蛋白，筛多个药物）")
        self.mode_multi_protein = QRadioButton(
            "单配体 × 多蛋白（1 个药物，试多个蛋白）")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.mode_multi_ligand)
        self.mode_group.addButton(self.mode_multi_protein)
        if self._cfg.get("batch_mode", batch.MODE_MULTI_LIGAND) == batch.MODE_MULTI_PROTEIN:
            self.mode_multi_protein.setChecked(True)
        else:
            self.mode_multi_ligand.setChecked(True)
        for rb in (self.mode_multi_ligand, self.mode_multi_protein):
            mv.addWidget(rb)
            rb.toggled.connect(self._on_mode_changed)
        root.addWidget(mode_box)

        # ---- 2) inputs ----
        in_box = QGroupBox("📦  输入（单对象 + 根目录）")
        inf = QFormLayout(in_box)
        inf.setLabelAlignment(Qt.AlignRight)
        inf.setHorizontalSpacing(12)
        inf.setVerticalSpacing(8)
        self.single_label = QLabel("单个蛋白")
        self.single_edit = QLineEdit(self._cfg.get("batch_single_file", ""))
        self.single_edit.editingFinished.connect(self._on_single_changed)
        self.single_btn = QPushButton("📁 选择蛋白文件")
        self.single_btn.setFixedWidth(130)
        self.single_btn.clicked.connect(self._pick_single)
        srow = QHBoxLayout()
        srow.setSpacing(8)
        srow.addWidget(self.single_edit)
        srow.addWidget(self.single_btn)
        inf.addRow(self.single_label, srow)

        self.root_edit = QLineEdit(self._cfg.get("batch_root_dir", ""))
        self.root_btn = QPushButton("📁 选择根目录")
        self.root_btn.setFixedWidth(130)
        self.root_btn.clicked.connect(self._pick_root)
        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        rrow.addWidget(self.root_edit)
        rrow.addWidget(self.root_btn)
        inf.addRow("输入根目录", rrow)

        self.scan_label = QLabel("尚未扫描")
        self.scan_label.setWordWrap(True)
        theme.style_widget(self._skin_hooks, self.scan_label, theme.dim_label_plain_style)
        inf.addRow("扫描结果", self.scan_label)

        self.item_list = QListWidget()
        self.item_list.setMinimumHeight(110)
        self.item_list.setMaximumHeight(170)
        self.item_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.item_list.setTextElideMode(Qt.ElideMiddle)
        theme.style_widget(self._skin_hooks, self.item_list, theme.item_list_style)
        self.item_list.setToolTip("每个子文件夹 = 1 个对象；显示「文件夹名 ← 实际选中的文件」。")
        inf.addRow("对象列表", self.item_list)
        lrow = QHBoxLayout()
        lrow.setSpacing(8)
        self.remove_btn = QPushButton("🗑 移除所选")
        self.remove_btn.setFixedWidth(120)
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("清空列表")
        self.clear_btn.setFixedWidth(100)
        self.clear_btn.clicked.connect(self._clear_items)
        lrow.addWidget(self.remove_btn)
        lrow.addWidget(self.clear_btn)
        lrow.addStretch(1)
        inf.addRow("", lrow)
        root.addWidget(in_box)

        # ---- 3) parameters ----
        par_box = QGroupBox("⚙  对接参数")
        pf = QFormLayout(par_box)
        pf.setLabelAlignment(Qt.AlignRight)
        pf.setHorizontalSpacing(12)
        pf.setVerticalSpacing(8)
        self.exhaust_spin = QSpinBox()
        self.exhaust_spin.setRange(1, 64)
        self.exhaust_spin.setValue(int(self._cfg.get("batch_exhaustiveness", 32)))
        self.exhaust_spin.setToolTip("Vina 搜索强度，越大越可靠但越慢。默认 32（与第一页一致）。")
        self.poses_spin = QSpinBox()
        self.poses_spin.setRange(1, 50)
        self.poses_spin.setValue(int(self._cfg.get("batch_n_poses", 9)))
        self.poses_spin.setToolTip("每个对象保存前 N 个结合姿态。默认 9。")
        self.seed_spin = QSpinBox()
        self.seed_spin.setRange(0, 999999)
        self.seed_spin.setValue(int(self._cfg.get("batch_seed", 42)))
        self.seed_spin.setToolTip("固定种子可复现结果。默认 42。")
        # One parameter per row: three "Chinese label + fixed 110px spin" in a
        # single horizontal row overflowed the field column and clipped.
        for label, spin in (("搜索强度", self.exhaust_spin),
                            ("输出构象数", self.poses_spin),
                            ("随机种子", self.seed_spin)):
            spin.setFixedWidth(110)
            spin.valueChanged.connect(lambda _v: self._save())
            lbl = QLabel(label)
            lbl.setToolTip(spin.toolTip())
            prow = QHBoxLayout()
            prow.setSpacing(8)
            prow.addWidget(spin)
            prow.addStretch(1)
            pf.addRow(lbl, prow)
        par_note = QLabel(
            "盒子一律自动适配：单蛋白模式整批只算一次；多蛋白模式每个蛋白各自定位口袋"
            "（有共晶配体按配体范围，裸 PDB 用几何裂隙）。对象多时可调低搜索强度。")
        par_note.setWordWrap(True)
        theme.style_widget(self._skin_hooks, par_note, theme.dim_label_style)
        pf.addRow("", par_note)
        root.addWidget(par_box)

        # ---- 4) output & run ----
        out_box = QGroupBox("▶  输出与运行")
        of = QFormLayout(out_box)
        of.setLabelAlignment(Qt.AlignRight)
        of.setHorizontalSpacing(12)
        of.setVerticalSpacing(8)
        self.output_combo = QComboBox()
        self.output_combo.addItem("图 + Excel（每对 1 张相互作用图 + 结合能柱状图）", True)
        self.output_combo.addItem("仅 Excel（不出图，最快）", False)
        self.output_combo.setCurrentIndex(
            0 if bool(self._cfg.get("batch_do_figures", True)) else 1)
        self.output_combo.setToolTip("批量页的图 = 每对 1 张「局部·标注」默认机位 PNG + 1 张结合能排序柱状图。")
        self.output_combo.currentIndexChanged.connect(lambda _i: self._save())
        of.addRow("输出内容", self.output_combo)

        self.outdir_edit = QLineEdit(self._cfg.get("batch_out_dir", ""))
        self.outdir_edit.setPlaceholderText("请选择保存位置")
        self.outdir_edit.editingFinished.connect(self._save)
        obtn = QPushButton("📁 浏览")
        obtn.setFixedWidth(88)
        obtn.clicked.connect(self._pick_outdir)
        orow = QHBoxLayout()
        orow.setSpacing(8)
        orow.addWidget(self.outdir_edit)
        orow.addWidget(obtn)
        of.addRow("保存位置", orow)

        self.run_btn = QPushButton("▶  开始批量对接")
        self.run_btn.setObjectName("primary")
        self.run_btn.setFixedWidth(210)
        self.run_btn.clicked.connect(self._run)
        run_row = QHBoxLayout()
        run_row.setSpacing(10)
        run_row.addWidget(self.run_btn)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("就绪")
        self.progress_bar.setFixedHeight(26)
        run_row.addWidget(self.progress_bar, 1)
        of.addRow("", run_row)

        self.open_dir_btn = QPushButton("📂 打开输出文件夹")
        self.open_dir_btn.setFixedWidth(210)
        self.open_dir_btn.setEnabled(False)
        self.open_dir_btn.clicked.connect(self._open_outdir)
        of.addRow("", self.open_dir_btn)

        self.status_label = QLabel("就绪")
        self.status_label.setWordWrap(True)
        theme.style_widget(self._skin_hooks, self.status_label, theme.dim_label_plain_style)
        of.addRow("状态", self.status_label)

        out_note = QLabel(
            "输出写入 <保存位置>\\批量对接_<单对象名>_<时间戳>\\；单对失败不中断，"
            "Excel 里记录失败原因；保存位置不能等于或位于输入根目录内。")
        out_note.setWordWrap(True)
        theme.style_widget(self._skin_hooks, out_note, theme.dim_label_style)
        of.addRow("", out_note)
        root.addWidget(out_box)
        root.addStretch(1)

        # ---------- RIGHT: results ----------
        right = QWidget()
        right.setMinimumWidth(560)
        outer.addWidget(right, 62)
        rr = QVBoxLayout(right)
        rr.setContentsMargins(12, 12, 12, 12)
        rr.setSpacing(10)

        metric = QHBoxLayout()
        metric.setSpacing(14)
        metric.addWidget(QLabel("📊  批量结果"))
        self.metric_total = QLabel("对象: -")
        self.metric_ok = QLabel("成功: -")
        self.metric_fail = QLabel("失败: -")
        self.metric_elapsed = QLabel("用时: -")
        for m in (self.metric_total, self.metric_ok, self.metric_fail,
                  self.metric_elapsed):
            theme.style_widget(self._skin_hooks, m, theme.metric_style)
            metric.addWidget(m)
        metric.addStretch(1)
        rr.addLayout(metric)

        self.result_table = QTableWidget(0, len(self.TABLE_HEADERS))
        self.result_table.setHorizontalHeaderLabels(self.TABLE_HEADERS)
        self.result_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.result_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.result_table.setAlternatingRowColors(True)
        header = self.result_table.horizontalHeader()
        header.setStretchLastSection(True)
        for col in range(len(self.TABLE_HEADERS) - 1):
            header.setSectionResizeMode(col, header.ResizeMode.ResizeToContents)
        self.table_tools = ui_tables.install_table_tools(
            self.result_table, sortable=True, csv_name="批量对接结果.csv")
        rr.addWidget(self.result_table, 1)

        self.detail_label = QLabel(
            "运行中逐行填入，当前行高亮；结束后按最佳结合能升序重排（失败行置底标红）。"
            "要细看某一对的 3D 结构与自由调角度出图，请用「单分子对接」页，"
            "或直接打开输出文件夹里的图。")
        self.detail_label.setWordWrap(True)
        theme.style_widget(self._skin_hooks, self.detail_label, theme.dim_label_style)
        rr.addWidget(self.detail_label)

        self._apply_mode_texts()
        if self.root_edit.text().strip():
            self._scan_root(silent=True)

    # -- helpers ---------------------------------------------------------
    def _mode(self) -> str:
        return (batch.MODE_MULTI_LIGAND if self.mode_multi_ligand.isChecked()
                else batch.MODE_MULTI_PROTEIN)

    def _apply_mode_texts(self):
        if self._mode() == batch.MODE_MULTI_LIGAND:
            self.single_label.setText("单个蛋白")
            self.single_edit.setPlaceholderText("请选择受体文件 (.pdb)")
            self.single_btn.setText("📁 选择蛋白文件")
            self.root_edit.setPlaceholderText(
                "请选择根目录（其下每个子文件夹 = 1 个配体）")
        else:
            self.single_label.setText("单个配体")
            self.single_edit.setPlaceholderText(
                "请选择配体文件 (.sdf/.mol/.mol2/.pdb/.pdbqt)")
            self.single_btn.setText("📁 选择配体文件")
            self.root_edit.setPlaceholderText(
                "请选择根目录（其下每个子文件夹 = 1 个蛋白）")

    def _single_name(self) -> str:
        """Stem of the single-object file (e.g. '1T8I' or 'Betulinic_acid')."""
        text = self.single_edit.text().strip()
        return Path(text).stem if text else ""

    def _pair_label(self, obj_name: str) -> str:
        """Show the real pairing: '<单对象名> × <对象名>'."""
        single = self._single_name()
        return f"{single} × {obj_name}" if single else str(obj_name)

    def _refresh_items_display(self):
        """Re-render list texts (pair prefix) when the single object changes."""
        warnings = {it.get("name"): it.get("warning", "") for it in self._items}
        for i in range(self.item_list.count()):
            li = self.item_list.item(i)
            data = li.data(Qt.UserRole) or {}
            if not data:
                continue
            text = f"{self._pair_label(data['name'])}   ←   {Path(data['file']).name}"
            warning = warnings.get(data.get("name"), "")
            if warning:
                text += f"   ⚠ {warning}"
            li.setText(text)
        self._update_scan_label()

    def _on_single_changed(self):
        self._refresh_items_display()
        self._save()

    def _on_mode_changed(self, checked=None):
        if not checked:
            return
        self._apply_mode_texts()
        self._reset_results()
        if self.root_edit.text().strip():
            self._scan_root(silent=True)
        else:
            self._set_items([], [], [])
        self._save()

    def _save(self):
        patch = {
            "batch_mode": self._mode(),
            "batch_single_file": self.single_edit.text().strip(),
            "batch_root_dir": self.root_edit.text().strip(),
            "batch_out_dir": self.outdir_edit.text().strip(),
            "batch_exhaustiveness": self.exhaust_spin.value(),
            "batch_n_poses": self.poses_spin.value(),
            "batch_seed": self.seed_spin.value(),
            "batch_do_figures": bool(self.output_combo.currentData()),
        }
        self._cfg.update(patch)
        save_config(patch)

    # -- input slots -----------------------------------------------------
    def _pick_single(self):
        if self._mode() == batch.MODE_MULTI_LIGAND:
            title, flt = "选择单个蛋白 PDB", "PDB (*.pdb);;所有文件 (*)"
        else:
            title = "选择单个配体文件"
            flt = "分子文件 (*.sdf *.mol *.mol2 *.pdb *.pdbqt);;所有文件 (*)"
        path, _ = QFileDialog.getOpenFileName(
            self, title, browse_start(self.single_edit.text()), flt)
        if path:
            remember_dir(path)
            self.single_edit.setText(path)
            self._refresh_items_display()
            self._save()

    def _pick_root(self):
        start = browse_start(self.root_edit.text())
        path = QFileDialog.getExistingDirectory(self, "选择输入根目录", start)
        if path:
            remember_dir(path)
            self.root_edit.setText(path)
            self._scan_root()
            self._save()

    def _pick_outdir(self):
        start = browse_start(self.outdir_edit.text())
        path = QFileDialog.getExistingDirectory(self, "选择保存位置", start)
        if path:
            remember_dir(path)
            self.outdir_edit.setText(path)
            self._save()

    def _scan_root(self, silent: bool = False):
        root = self.root_edit.text().strip()
        if not root:
            self._set_items([], [], [])
            return
        if not Path(root).is_dir():
            if not silent:
                QMessageBox.warning(self, "根目录无效", f"根目录不存在：{root}")
            self._set_items([], [], [])
            return
        try:
            res = batch.scan_root(root, self._mode())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "扫描失败", str(exc))
            self._set_items([], [], [])
            return
        self._set_items(res["items"], res["skipped"], res["ignored_root_files"])

    def _set_items(self, items: list[dict], skipped: list[dict],
                   ignored: list[str]):
        self._items = list(items)
        self._skipped = list(skipped)
        self._ignored = list(ignored)
        self.item_list.clear()
        for it in items:
            text = f"{self._pair_label(it['name'])}   ←   {Path(it['file']).name}"
            if it.get("warning"):
                text += f"   ⚠ {it['warning']}"
            li = QListWidgetItem(text)
            li.setData(Qt.UserRole, {"name": it["name"], "file": it["file"]})
            if it.get("warning"):
                li.setForeground(QColor(theme.c("warn_text")))
                li.setToolTip(it["warning"])
            self.item_list.addItem(li)
        self._update_scan_label()

    def _update_scan_label(self):
        n = self.item_list.count()
        multi_noun = "配体" if self._mode() == batch.MODE_MULTI_LIGAND else "蛋白"
        single_noun = "单个蛋白" if self._mode() == batch.MODE_MULTI_LIGAND else "单个配体"
        single = self._single_name()
        if n:
            head = f"已选 {n} 个{multi_noun}"
            if single:
                head += f"（均与{single_noun} {single} 对接）"
        else:
            head = "已选 0 个对象"
        parts = [head]
        if self._skipped:
            detail = "；".join(f"{s['name']}（{s['reason']}）"
                               for s in self._skipped)
            parts.append(f"跳过 {len(self._skipped)} 个文件夹：{detail}")
        if self._ignored:
            parts.append(f"忽略根目录散落文件 {len(self._ignored)} 个")
        self.scan_label.setText("；".join(parts))
        colour = theme.scan_colour(bool(self._skipped), n)
        self.scan_label.setStyleSheet(f"QLabel {{ color: {colour}; }}")
        tips = []
        if self._skipped:
            tips.append("跳过的文件夹：\n" + "\n".join(
                f"  {s['name']} —— {s['reason']}" for s in self._skipped))
        if self._ignored:
            tips.append("根目录散落文件（不参与批量）：\n  "
                        + "、".join(self._ignored))
        self.scan_label.setToolTip("\n".join(tips))

    def _remove_selected(self):
        rows = sorted((self.item_list.row(it)
                       for it in self.item_list.selectedItems()), reverse=True)
        for row in rows:
            self.item_list.takeItem(row)
        self._update_scan_label()

    def _clear_items(self):
        self.item_list.clear()
        self._update_scan_label()

    # -- run -------------------------------------------------------------
    def _params(self) -> dict:
        items = []
        for i in range(self.item_list.count()):
            data = self.item_list.item(i).data(Qt.UserRole)
            if data:
                items.append(data)
        return {
            "mode": self._mode(),
            "single_file": self.single_edit.text().strip(),
            "root_dir": self.root_edit.text().strip(),
            "out_dir": self.outdir_edit.text().strip(),
            "items": items,
            "exhaustiveness": self.exhaust_spin.value(),
            "n_poses": self.poses_spin.value(),
            "seed": self.seed_spin.value(),
            "do_figures": bool(self.output_combo.currentData()),
            "contact_lines": int(self._cfg.get("contact_lines", 1)),
        }

    def _run(self):
        if self._worker is not None and self._worker.isRunning():
            return
        p = self._params()
        single_name = "单个蛋白" if p["mode"] == batch.MODE_MULTI_LIGAND else "单个配体"
        if not p["single_file"]:
            QMessageBox.warning(self, "输入缺失", f"请选择{single_name}文件。")
            return
        if not Path(p["single_file"]).is_file():
            QMessageBox.warning(self, "文件不存在", f"文件不存在：{p['single_file']}")
            return
        if not p["root_dir"]:
            QMessageBox.warning(self, "输入缺失", "请选择输入根目录。")
            return
        if not Path(p["root_dir"]).is_dir():
            QMessageBox.warning(self, "根目录无效", f"根目录不存在：{p['root_dir']}")
            return
        if not p["items"]:
            QMessageBox.warning(
                self, "没有对象",
                "根目录下没有识别到任何对象：每个子文件夹里需要有一个匹配文件。")
            return
        if not p["out_dir"]:
            QMessageBox.warning(self, "输入缺失", "请选择保存位置。")
            return
        if batch.is_same_or_inside(p["out_dir"], p["root_dir"]):
            QMessageBox.warning(
                self, "保存位置不合法",
                "保存位置不能等于或位于输入根目录内（会污染输入目录），请另选一个目录。")
            return
        self._save()

        pre = figures.prerequisites()
        required = ["vina", "receptor_cli", "plip"]
        if p["do_figures"]:
            required.append("pymol")
        missing = [k for k in required if not pre.get(k)]
        if missing:
            QMessageBox.warning(self, "缺少依赖",
                                "批量对接依赖未就绪：" + ", ".join(missing))
            return

        self.run_btn.setEnabled(False)
        self.open_dir_btn.setEnabled(False)
        self._last_result = None
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("准备中...")
        self.status_label.setText("批量对接启动...")
        self.table_tools.set_sorting_enabled(False)
        self._reset_table(p["items"])
        self._done_count = self._ok_count = self._fail_count = 0
        self._run_started = time.monotonic()
        self._timer.start()
        self.metric_total.setText(f"对象: {len(p['items'])}")
        self.metric_ok.setText("成功: 0")
        self.metric_fail.setText("失败: 0")
        self.metric_elapsed.setText("用时: 00:00")

        self._worker = BatchWorker(p)
        self._worker.progress.connect(self._on_progress)
        self._worker.stage.connect(self._on_stage)
        self._worker.pair_done.connect(self._on_pair_done)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_fail)
        self._worker.start()

    def _reset_table(self, items: list[dict]):
        self._row_states = {}
        self.result_table.setRowCount(len(items))
        for i, it in enumerate(items):
            self._set_row(i, [str(i + 1), self._pair_label(it["name"]),
                              it["name"], "-", "-", "-", "-", "-", "等待中"],
                          "waiting")

    def _set_row(self, row: int, values: list, state: str,
                 tooltips: dict | None = None):
        self._row_states[row] = state
        bg_hex, fg_hex = theme.row_palette(state)
        bg = QColor(bg_hex) if bg_hex else None
        fg = QColor(fg_hex) if fg_hex else None
        for col, val in enumerate(values):
            item = QTableWidgetItem(str(val))
            if bg is not None:
                item.setBackground(bg)
            if fg is not None:
                item.setForeground(fg)
            if tooltips and col in tooltips:
                item.setToolTip(tooltips[col])
            self.result_table.setItem(row, col, item)

    def apply_skin(self):
        """Re-apply inline styles and table row colours after a skin switch."""
        theme.apply_hooks(self._skin_hooks)
        self._update_scan_label()
        for row, state in list(self._row_states.items()):
            if row >= self.result_table.rowCount():
                continue
            bg_hex, fg_hex = theme.row_palette(state)
            for col in range(self.result_table.columnCount()):
                item = self.result_table.item(row, col)
                if item is None:
                    continue
                item.setData(Qt.BackgroundRole, QColor(bg_hex) if bg_hex else None)
                item.setData(Qt.ForegroundRole, QColor(fg_hex) if fg_hex else None)
        for i in range(self.item_list.count()):
            li = self.item_list.item(i)
            data = li.data(Qt.UserRole) if li is not None else None
            if li is not None and isinstance(data, dict) and data.get("warning"):
                li.setForeground(QColor(theme.c("warn_text")))

    def _row_values(self, row: dict) -> list:
        ok = bool(row.get("ok"))
        props = row.get("props") if ok else None
        return [
            str(row.get("rank")) if ok and row.get("rank") else "—",
            self._pair_label(row.get("name", "")),
            row.get("name", ""),
            (f"{row['affinity']:.2f}"
             if ok and row.get("affinity") is not None else "-"),
            (f"{row['le']:.3f}"
             if ok and row.get("le") is not None else "-"),
            (str(row["heavy_atoms"])
             if ok and row.get("heavy_atoms") is not None else "-"),
            ligand_props.summary_text(props) if ok else "-",
            str(row.get("contacts", "-")) if ok else "-",
            row.get("status", ""),
        ]

    def _row_tooltips(self, row: dict) -> dict:
        if not row.get("ok"):
            return {}
        return {6: ligand_props.tooltip_text(row.get("props"),
                                             str(row.get("smiles") or ""))}

    # -- worker slots ----------------------------------------------------
    def _on_stage(self, percent: int, label: str):
        self.progress_bar.setValue(percent)
        self.progress_bar.setFormat(f"{label}  {percent}%")

    def _on_progress(self, msg: str):
        self.status_label.setText(msg)

    def _on_pair_done(self, index: int, row: dict):
        self._done_count += 1
        if row.get("ok"):
            self._ok_count += 1
        else:
            self._fail_count += 1
        self.metric_ok.setText(f"成功: {self._ok_count}")
        self.metric_fail.setText(f"失败: {self._fail_count}")
        values = [str(index + 1), self._pair_label(row.get("name", "")),
                  row.get("name", ""),
                  (f"{row['affinity']:.2f}"
                   if row.get("ok") and row.get("affinity") is not None else "-"),
                  (f"{row['le']:.3f}"
                   if row.get("ok") and row.get("le") is not None else "-"),
                  (str(row["heavy_atoms"])
                   if row.get("ok") and row.get("heavy_atoms") is not None else "-"),
                  (ligand_props.summary_text(row.get("props"))
                   if row.get("ok") else "-"),
                  str(row.get("contacts", "-")) if row.get("ok") else "-",
                  row.get("status", "")]
        if not row.get("ok"):
            state = "failed"
        elif str(row.get("status", "")).startswith("完成（出图失败"):
            state = "warn"
        else:
            state = "done"
        self._set_row(index, values, state, self._row_tooltips(row))

    def _tick(self):
        if self._run_started is None:
            return
        elapsed = time.monotonic() - self._run_started
        text = f"用时: {_fmt_dur(elapsed)}"
        if self._done_count:
            text += f" · 均 {elapsed / self._done_count:.1f} s/对"
        self.metric_elapsed.setText(text)

    def _on_finished(self, result: dict):
        self._timer.stop()
        self.run_btn.setEnabled(True)
        self._last_result = result
        self.progress_bar.setValue(100)
        self.progress_bar.setFormat("完成 100%")
        self.table_tools.set_sorting_enabled(True)
        self.table_tools.reset_sort_state()
        rows = result.get("rows", [])
        self.result_table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            if not row.get("ok"):
                state = "failed"
            elif str(row.get("status", "")).startswith("完成（出图失败"):
                state = "warn"
            else:
                state = "done"
            self._set_row(i, self._row_values(row), state,
                          self._row_tooltips(row))
        self.metric_total.setText(f"对象: {result.get('n_total', len(rows))}")
        self.metric_ok.setText(f"成功: {result.get('n_ok', 0)}")
        self.metric_fail.setText(f"失败: {result.get('n_fail', 0)}")
        self.metric_elapsed.setText(f"用时: {_fmt_dur(result.get('elapsed', 0))}")
        msg = (f"完成：成功 {result.get('n_ok', 0)} / 失败 {result.get('n_fail', 0)}。"
               f"Excel：{Path(result['xlsx']).name}")
        if result.get("chart"):
            msg += f"；柱状图：{Path(result['chart']).name}"
        msg += f"。输出目录：{result['batch_dir']}"
        self.status_label.setText(msg)
        self.open_dir_btn.setEnabled(True)

    def _on_fail(self, msg: str):
        self._timer.stop()
        self.run_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("失败")
        self.status_label.setText("批量对接失败")
        self.table_tools.set_sorting_enabled(True)
        self.table_tools.reset_sort_state()
        ui_errors.show_error(self, "批量对接失败", msg)

    def _reset_results(self):
        self._last_result = None
        self.table_tools.set_sorting_enabled(True)
        self.table_tools.reset_sort_state()
        self.result_table.setRowCount(0)
        self.metric_total.setText("对象: -")
        self.metric_ok.setText("成功: -")
        self.metric_fail.setText("失败: -")
        self.metric_elapsed.setText("用时: -")
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("就绪")
        self.open_dir_btn.setEnabled(False)
        self.status_label.setText("就绪")

    def _open_outdir(self):
        if not self._last_result:
            return
        target = str(self._last_result.get("batch_dir", ""))
        if not target or not Path(target).is_dir():
            QMessageBox.information(self, "输出文件夹", "输出目录不存在。")
            return
        try:
            os.startfile(target)  # noqa: S606 - Windows shell open
        except Exception:  # noqa: BLE001
            QDesktopServices.openUrl(QUrl.fromLocalFile(target))
