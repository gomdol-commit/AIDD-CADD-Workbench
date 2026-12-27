# -*- coding: utf-8 -*-
"""Molecular dynamics page (fourth tab, navy card UI).

Layout mirrors the generation page:
  hero banner (gradient + title + subtitle + molecule art)
  ├─ left scroll : ① 输入结构 / ② 模拟设置 / ③ 输出位置 / ⚙ 模拟说明
  └─ right       : metrics + progress + log + results table + open folder
  bottom action bar : ● 状态 | ↺ 重置 | ▶ 开始模拟（运行中 ⏹ 停止模拟）

MD runs in envs\\md_env (OpenMM + OpenFF + PDBFixer + mdtraj) via
md_bridge.run_md(); the worker streams JSON-line events and the finished
metrics are written to <out>\\md_results.xlsx (reusing batch_bridge's xlsx
writer) alongside the PNG charts produced by the worker.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QDoubleValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import batch_bridge as batch
import md_bridge as mdrun
import theme
import ui_errors
import ui_tables
from app_config import browse_start, load_config, remember_dir, save_config
from widgets.nav_shell import BannerArt

NS_CHOICES = [("1 ns", 1.0), ("2 ns", 2.0), ("5 ns", 5.0), ("10 ns", 10.0),
              ("20 ns", 20.0), ("50 ns", 50.0), ("100 ns", 100.0),
              ("200 ns", 200.0), ("500 ns", 500.0), ("1000 ns", 1000.0)]
NS_MIN = 0.1
NS_MAX = 10000.0
NS_DEFAULT = 5.0


def parse_ns_text(text: str) -> float | None:
    """Parse a duration from the editable combo ('30', '30 ns', '0.5').

    Returns None when the text is empty, not a number, or out of range.
    """
    t = str(text or "").strip().lower().replace("ns", "").strip()
    if not t:
        return None
    try:
        val = float(t)
    except ValueError:
        return None
    if val != val or not (NS_MIN <= val <= NS_MAX):  # NaN or out of range
        return None
    return val


def long_run_message(ns: float) -> str:
    """Confirmation text shown before runs >10 ns ('' = no confirmation)."""
    ns = float(ns)
    if ns <= 10.0 + 1e-9:
        return ""
    frame_ps = mdrun.frame_interval_ps(ns)
    frames = mdrun.frame_count_estimate(ns)
    steps = int(round(ns * 1_000_000.0 / 2.0))
    return (
        f"即将开始 {ns:g} ns 生产模拟：\n"
        f"· 生产步数约 {steps:,} 步（2 fs/步）\n"
        f"· 存帧间隔 {frame_ps:g} ps，预计 {frames} 帧轨迹\n"
        f"· 参考速度：1T8I 大体系在 RTX 2050 约 2.5 ns/day、"
        f"RTX A5000 预计 10–20 ns/day；小体系约 100 ns/day，"
        f"实际以运行日志中的速度为准\n"
        f"· 长时长可能需要数小时至数天；运行中可随时点「停止模拟」，"
        f"会在当前 50 ps 块结束后停止并保留已有轨迹（不支持断点续跑）。\n\n"
        f"确定要开始吗？"
    )


def _fmt_dur(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 3600:02d}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"


class MdWorker(QThread):
    log = Signal(str)
    stage = Signal(str, int, str)
    progress = Signal(dict)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, params: dict):
        super().__init__()
        self._params = params
        self._stop = False

    def request_stop(self):
        self._stop = True

    def _on_event(self, evt: dict):
        kind = evt.get("event")
        if kind == "log":
            self.log.emit(str(evt.get("msg", "")))
        elif kind == "stage":
            self.stage.emit(str(evt.get("stage", "")), int(evt.get("pct", 0)),
                            str(evt.get("msg", "")))
        elif kind == "progress":
            self.progress.emit(dict(evt))

    def run(self):
        p = self._params
        try:
            done = mdrun.run_md(
                p["receptor"], p["ligand"], p["out_dir"], p["ns"],
                seed=p["seed"], save_trajectory=p["save_trajectory"],
                ligand_template=p.get("ligand_template", ""),
                on_event=self._on_event, should_stop=lambda: self._stop)
            self.finished_ok.emit(done)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class MdPanel(QWidget):
    """All-atom MD from a docking complex: setup → simulate → analyse."""

    TABLE_HEADERS = ["指标", "均值 / 统计", "末值 / 备注"]
    XLSX_NAME = "md_results.xlsx"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._skin_hooks: list = []
        self._dot_kind = "ok"
        self._worker: MdWorker | None = None
        self._cfg = load_config()
        self._last_result: dict | None = None
        self._ligand_template: str = ""
        self._run_started: float | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(10)

        # ---------- hero banner ----------
        banner = QFrame()
        banner.setObjectName("banner")
        banner.setFixedHeight(96)
        theme.style_widget(self._skin_hooks, banner, theme.banner_style)
        bl = QHBoxLayout(banner)
        bl.setContentsMargins(22, 12, 16, 12)
        bl.setSpacing(14)
        cap = QLabel("⚛")
        cap.setFixedSize(46, 46)
        cap.setAlignment(Qt.AlignCenter)
        theme.style_widget(self._skin_hooks, cap, theme.banner_icon_style)
        bl.addWidget(cap)
        tv = QVBoxLayout()
        tv.setSpacing(4)
        tv.addStretch(1)
        title = QLabel("分子动力学模拟")
        theme.style_widget(self._skin_hooks, title, theme.banner_title_style)
        subtitle = QLabel("基于对接复合物的全原子 MD：溶剂化 → 能量最小化 → NVT/NPT 平衡 → 生产模拟 → 轨迹分析")
        theme.style_widget(self._skin_hooks, subtitle, theme.banner_subtitle_style)
        subtitle.setWordWrap(True)
        tv.addWidget(title)
        tv.addWidget(subtitle)
        tv.addStretch(1)
        bl.addLayout(tv, 1)
        bl.addWidget(BannerArt())
        outer.addWidget(banner)

        # ---------- middle ----------
        mid = QHBoxLayout()
        mid.setSpacing(10)
        outer.addLayout(mid, 1)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        left = QWidget()
        left.setMinimumWidth(420)
        self._scroll.setWidget(left)
        self._scroll.setMinimumWidth(448)
        mid.addWidget(self._scroll, 45)
        root = QVBoxLayout(left)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(10)

        # ---- card 1: input structures ----
        card1, c1 = self._make_card()
        c1.addLayout(self._card_header("1", "输入结构"))
        self.receptor_edit = self._file_row(
            c1, "📦", "受体文件 (.pdb):", self._cfg.get("md_receptor", ""),
            "请选择受体蛋白 PDB（自动去水/去杂原子并补氢）", self._pick_receptor)
        self.ligand_edit = self._file_row(
            c1, "🧪", "配体文件:", self._cfg.get("md_ligand", ""),
            "请选择配体 pose（.pdbqt / .sdf / .mol / .pdb；可用「单分子对接」的 top pose）",
            self._pick_ligand)
        root.addWidget(card1)

        # ---- card 2: settings ----
        card2, c2 = self._make_card()
        c2.addLayout(self._card_header("2", "模拟设置"))
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        ic = QLabel("⏱")
        ic.setFixedWidth(16)
        ic.setAlignment(Qt.AlignCenter)
        ic.setStyleSheet("font-size: 15px;")
        lb = QLabel("模拟时长:")
        lb.setFixedWidth(118)
        theme.style_widget(self._skin_hooks, lb, theme.field_label_style)
        self.ns_combo = QComboBox()
        for label, val in NS_CHOICES:
            self.ns_combo.addItem(label, val)
        # Editable: preset choices from the drop-down OR any typed value in
        # [0.1, 10000] ns (e.g. "30" / "0.5 ns").
        self.ns_combo.setEditable(True)
        self.ns_combo.setInsertPolicy(QComboBox.NoInsert)
        self.ns_combo.lineEdit().setValidator(
            QDoubleValidator(NS_MIN, NS_MAX, 2, self.ns_combo))
        self.ns_combo.lineEdit().setPlaceholderText("或输入 ns 数值")
        saved_ns = float(self._cfg.get("md_ns", NS_DEFAULT))
        if not (NS_MIN <= saved_ns <= NS_MAX):
            saved_ns = NS_DEFAULT
        idx = -1
        for i, (_l, v) in enumerate(NS_CHOICES):
            if abs(v - saved_ns) < 1e-6:
                idx = i
        if idx >= 0:
            self.ns_combo.setCurrentIndex(idx)
        else:
            self.ns_combo.setCurrentIndex(-1)
            self.ns_combo.setEditText(f"{saved_ns:g} ns")
        self.ns_combo.setFixedWidth(110)
        self.ns_combo.currentIndexChanged.connect(lambda _i: self._save())
        self.ns_combo.editTextChanged.connect(lambda _t: self._save())
        r2.addWidget(ic)
        r2.addWidget(lb)
        r2.addWidget(self.ns_combo)
        r2.addStretch(1)
        c2.addLayout(r2)

        r2b = QHBoxLayout()
        r2b.setSpacing(8)
        ic2 = QLabel("🎲")
        ic2.setFixedWidth(16)
        ic2.setAlignment(Qt.AlignCenter)
        ic2.setStyleSheet("font-size: 15px;")
        lb2 = QLabel("随机种子:")
        lb2.setFixedWidth(118)
        theme.style_widget(self._skin_hooks, lb2, theme.field_label_style)
        self.seed_spin = QSpinBox()
        self.seed_spin.setRange(0, 999999)
        self.seed_spin.setValue(int(self._cfg.get("md_seed", 42)))
        self.seed_spin.setFixedWidth(110)
        self.seed_spin.valueChanged.connect(lambda _v: self._save())
        r2b.addWidget(ic2)
        r2b.addWidget(lb2)
        r2b.addWidget(self.seed_spin)
        r2b.addStretch(1)
        c2.addLayout(r2b)

        self.save_traj_check = QCheckBox("保留轨迹文件 trajectory.dcd")
        self.save_traj_check.setChecked(bool(self._cfg.get("md_save_traj", True)))
        theme.style_widget(self._skin_hooks, self.save_traj_check, theme.checkbox_style)
        self.save_traj_check.stateChanged.connect(lambda _s: self._save())
        c2.addWidget(self.save_traj_check)
        c2.addLayout(self._hint_row(
            "蛋白 AMBER ff14SB · 配体 OpenFF Sage · 水 TIP3P · 0.15 M NaCl · 盒子 padding 1.0 nm；"
            "2 fs 步长；存帧间隔按时长自动分档（1–10 ns 每 10 ps，100 ns 每 100 ps，"
            "1000 ns 每 1 ns，总帧数 ≤1000）；模拟时长可下拉选择或直接输入任意 "
            "0.1–10000 ns；运行中可在 50 ps 块边界停止；"
            "取消勾选则在分析后删除 trajectory.dcd 以省磁盘"))
        root.addWidget(card2)

        # ---- card 3: output ----
        card3, c3 = self._make_card()
        c3.addLayout(self._card_header("3", "输出位置"))
        r3 = QHBoxLayout()
        r3.setSpacing(8)
        ic3 = QLabel("💾")
        ic3.setFixedWidth(16)
        ic3.setAlignment(Qt.AlignCenter)
        ic3.setStyleSheet("font-size: 15px;")
        lb3 = QLabel("保存位置:")
        lb3.setFixedWidth(118)
        theme.style_widget(self._skin_hooks, lb3, theme.field_label_style)
        self.outdir_edit = QLineEdit(self._cfg.get("md_out_dir", ""))
        self.outdir_edit.setPlaceholderText("请选择保存目录，用于存放 MD 轨迹与分析结果")
        self.outdir_edit.editingFinished.connect(self._save)
        self.outdir_btn = QPushButton("📁 浏览")
        self.outdir_btn.setFixedWidth(82)
        self.outdir_btn.clicked.connect(self._pick_outdir)
        r3.addWidget(ic3)
        r3.addWidget(lb3)
        r3.addWidget(self.outdir_edit, 1)
        r3.addWidget(self.outdir_btn)
        c3.addLayout(r3)
        c3.addLayout(self._hint_row(
            "输出写入 <保存位置>\\md_<复合物名>_<时间戳>\\：complex.pdb / system.pdb / trajectory.dcd / "
            "4 张分析图 PNG / md_results.xlsx / md.log"))
        root.addWidget(card3)

        # ---- card 4: notes ----
        card4, c4 = self._make_card()
        c4.addLayout(self._card_header("⚙", "模拟说明"))
        for line in ("全原子溶剂化体系（TIP3P 水 + 0.15 M NaCl），AMBER ff14SB + OpenFF Sage 力场",
                     "最小化 → NVT 100 ps（重原子约束）→ NPT 500 ps（重原子约束）→ 生产模拟（300 K / 1 bar）",
                     "分析：蛋白骨架 RMSD、配体 RMSD、RMSF、氢键数、接触残基数、Rg、配体漂移"):
            row = QHBoxLayout()
            row.setSpacing(6)
            tick = QLabel("✔")
            theme.style_widget(self._skin_hooks, tick, theme.check_tick_style)
            txt = QLabel(line)
            txt.setWordWrap(True)
            theme.style_widget(self._skin_hooks, txt, theme.check_style)
            row.addWidget(tick)
            row.addWidget(txt, 1)
            c4.addLayout(row)
        flow = QHBoxLayout()
        flow.setSpacing(6)
        for text, is_icon in (("pdb+pdbqt", False), ("▶", True), ("溶剂化+MD", False),
                              ("▶", True), ("轨迹+图表", False)):
            lbl = QLabel(text)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setFixedHeight(34)
            theme.style_widget(self._skin_hooks, lbl,
                               theme.flow_arrow_style if is_icon
                               else (lambda: theme.flow_box_style(compact=True)))
            flow.addWidget(lbl)
        c4.addLayout(flow)
        for line in ("GPU（CUDA）优先，无 GPU 自动回退 CPU（较慢）",
                     "结果仅为计算模拟参考，不替代实验。"):
            note = QLabel(line)
            theme.style_widget(self._skin_hooks, note, theme.muted_note_style)
            c4.addWidget(note)
        root.addWidget(card4)
        root.addStretch(1)

        # ---- right: progress + log + results ----
        right = QWidget()
        right.setMinimumWidth(500)
        mid.addWidget(right, 55)
        rr = QVBoxLayout(right)
        rr.setContentsMargins(0, 0, 0, 0)
        rr.setSpacing(8)

        metric = QHBoxLayout()
        metric.setSpacing(12)
        self.metric_stage = QLabel("阶段: -")
        self.metric_ns = QLabel("进度: -")
        self.metric_speed = QLabel("速度: -")
        self.metric_elapsed = QLabel("用时: -")
        for m in (self.metric_stage, self.metric_ns, self.metric_speed,
                  self.metric_elapsed):
            theme.style_widget(self._skin_hooks, m, theme.metric_style)
            metric.addWidget(m)
        metric.addStretch(1)
        rr.addLayout(metric)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("就绪")
        self.progress_bar.setFixedHeight(26)
        rr.addWidget(self.progress_bar)

        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setPlaceholderText("运行日志将在这里显示...")
        theme.style_widget(self._skin_hooks, self.log_edit, theme.log_style)
        rr.addWidget(self.log_edit, 1)

        self.result_table = QTableWidget(0, len(self.TABLE_HEADERS))
        self.result_table.setHorizontalHeaderLabels(self.TABLE_HEADERS)
        self.result_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.result_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.result_table.setAlternatingRowColors(True)
        header = self.result_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.result_table.setMinimumHeight(150)
        self.table_tools = ui_tables.install_table_tools(
            self.result_table, sortable=False, csv_name="MD指标.csv")
        rr.addWidget(self.result_table, 1)

        rbottom = QHBoxLayout()
        rbottom.setSpacing(10)
        self.open_dir_btn = QPushButton("📂 打开输出文件夹")
        self.open_dir_btn.setFixedWidth(190)
        self.open_dir_btn.setEnabled(False)
        self.open_dir_btn.clicked.connect(self._open_outdir)
        rbottom.addWidget(self.open_dir_btn)
        rbottom.addStretch(1)
        rr.addLayout(rbottom)

        # ---------- bottom action bar ----------
        bar = QFrame()
        bar.setObjectName("actionbar")
        bar.setMinimumHeight(56)
        theme.style_widget(self._skin_hooks, bar, theme.actionbar_style)
        bl2 = QHBoxLayout(bar)
        bl2.setContentsMargins(16, 8, 12, 8)
        bl2.setSpacing(10)
        self.status_dot = QLabel("●")
        self.status_dot.setFixedWidth(14)
        theme.style_widget(self._skin_hooks, self.status_dot, theme.dot_style, "ok")
        self.status_label = QLabel("就绪")
        self.status_label.setWordWrap(True)
        theme.style_widget(self._skin_hooks, self.status_label, theme.status_text_style)
        bl2.addWidget(self.status_dot)
        bl2.addWidget(self.status_label, 1)
        self.reset_btn = QPushButton("↺  重置")
        self.reset_btn.setFixedWidth(104)
        self.reset_btn.clicked.connect(self._reset)
        self.run_btn = QPushButton("▶  开始模拟")
        self.run_btn.setObjectName("primary")
        self.run_btn.setFixedWidth(190)
        self.run_btn.setMinimumHeight(34)
        self.run_btn.clicked.connect(self._run)
        bl2.addWidget(self.reset_btn)
        bl2.addWidget(self.run_btn)
        outer.addWidget(bar)

    # -- layout helpers --------------------------------------------------
    def _make_card(self):
        card = QFrame()
        card.setObjectName("card")
        theme.style_widget(self._skin_hooks, card, theme.card_style)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        return card, lay

    def _card_header(self, badge: str, title: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        b = QLabel(badge)
        b.setAlignment(Qt.AlignCenter)
        b.setFixedSize(24, 24)
        theme.style_widget(self._skin_hooks, b, theme.badge_style)
        t = QLabel(title)
        theme.style_widget(self._skin_hooks, t, theme.card_heading_style)
        row.addWidget(b)
        row.addWidget(t)
        row.addStretch(1)
        return row

    def _hint_row(self, text: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addSpacing(28)
        lbl = QLabel("ⓘ  " + text)
        lbl.setWordWrap(True)
        theme.style_widget(self._skin_hooks, lbl, theme.hint_style)
        row.addWidget(lbl, 1)
        return row

    def _file_row(self, card_layout, icon: str, label: str, value: str,
                  hint: str, picker):
        row = QHBoxLayout()
        row.setSpacing(8)
        ic = QLabel(icon)
        ic.setFixedWidth(16)
        ic.setAlignment(Qt.AlignCenter)
        ic.setStyleSheet("font-size: 15px;")
        lb = QLabel(label)
        lb.setFixedWidth(118)
        theme.style_widget(self._skin_hooks, lb, theme.field_label_style)
        edit = QLineEdit(value)
        edit.editingFinished.connect(self._save)
        btn = QPushButton("📁 浏览")
        btn.setFixedWidth(82)
        btn.clicked.connect(picker)
        row.addWidget(ic)
        row.addWidget(lb)
        row.addWidget(edit, 1)
        row.addWidget(btn)
        card_layout.addLayout(row)
        card_layout.addLayout(self._hint_row(hint))
        return edit

    def _set_dot(self, kind: str):
        """Status dot colour by semantic kind: ok / warn / busy / err."""
        self._dot_kind = kind
        self.status_dot.setStyleSheet(theme.dot_style(kind))

    def apply_skin(self):
        """Re-apply inline styles after the global skin changed."""
        theme.apply_hooks(self._skin_hooks)
        self._set_dot(getattr(self, "_dot_kind", "ok"))
        for row in range(self.result_table.rowCount()):
            for col in range(self.result_table.columnCount()):
                item = self.result_table.item(row, col)
                if item is not None:
                    item.setForeground(QColor(theme.c("text_primary")))

    def _append_log(self, text: str):
        self.log_edit.appendPlainText(text)

    # -- helpers ---------------------------------------------------------
    def _ns_value(self) -> float | None:
        """Duration in ns from the editable combo (None = invalid text)."""
        return parse_ns_text(self.ns_combo.currentText())

    def _params(self) -> dict:
        ns_val = self._ns_value()
        return {
            "receptor": self.receptor_edit.text().strip(),
            "ligand": self.ligand_edit.text().strip(),
            "ligand_template": self._ligand_template,
            "out_dir": self.outdir_edit.text().strip(),
            "ns": float(ns_val if ns_val is not None else NS_DEFAULT),
            "seed": int(self.seed_spin.value()),
            "save_trajectory": bool(self.save_traj_check.isChecked()),
        }

    def _save(self):
        ns_val = self._ns_value()
        save_config({
            "md_receptor": self.receptor_edit.text().strip(),
            "md_ligand": self.ligand_edit.text().strip(),
            "md_out_dir": self.outdir_edit.text().strip(),
            "md_ns": float(ns_val if ns_val is not None else NS_DEFAULT),
            "md_seed": int(self.seed_spin.value()),
            "md_save_traj": bool(self.save_traj_check.isChecked()),
        })

    def _pick_receptor(self):
        start = browse_start(self.receptor_edit.text())
        path, _ = QFileDialog.getOpenFileName(
            self, "选择受体文件 (.pdb)", start, "PDB 文件 (*.pdb);;所有文件 (*)")
        if path:
            remember_dir(path)
            self.receptor_edit.setText(path)
            self._save()

    def _pick_ligand(self):
        start = browse_start(self.ligand_edit.text())
        path, _ = QFileDialog.getOpenFileName(
            self, "选择配体文件", start,
            "配体文件 (*.pdbqt *.sdf *.mol *.mol2 *.pdb);;所有文件 (*)")
        if path:
            remember_dir(path)
            self.ligand_edit.setText(path)
            self._ligand_template = ""
            self._save()

    def _pick_outdir(self):
        start = browse_start(self.outdir_edit.text())
        path = QFileDialog.getExistingDirectory(self, "选择保存位置", start)
        if path:
            remember_dir(path)
            self.outdir_edit.setText(path)
            self._save()

    def set_from_docking(self, payload: dict):
        """Prefill receptor + best pose from the single docking result."""
        receptor = str(payload.get("receptor", "") or "")
        ligand = str(payload.get("ligand", "") or "")
        if receptor:
            self.receptor_edit.setText(receptor)
        if ligand:
            self.ligand_edit.setText(ligand)
        self._ligand_template = str(payload.get("ligand_template", "") or "")
        self._save()
        self.status_label.setText("已从单分子对接带入受体与最佳 pose，请选择保存位置后点「开始模拟」")
        self._set_dot("busy")

    def _reset(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self.receptor_edit.clear()
        self.ligand_edit.clear()
        self._ligand_template = ""
        self.outdir_edit.clear()
        self.ns_combo.setCurrentIndex(2)  # 5 ns preset
        self.ns_combo.setEditText("5 ns")
        self.seed_spin.setValue(42)
        self.save_traj_check.setChecked(True)
        self._last_result = None
        self.result_table.setRowCount(0)
        self.log_edit.clear()
        self.metric_stage.setText("阶段: -")
        self.metric_ns.setText("进度: -")
        self.metric_speed.setText("速度: -")
        self.metric_elapsed.setText("用时: -")
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("就绪")
        self.open_dir_btn.setEnabled(False)
        self.status_label.setText("就绪")
        self._set_dot("ok")
        self._save()

    # -- run -------------------------------------------------------------
    def _run(self):
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_stop()
            self.status_label.setText("正在停止模拟（等待当前 50 ps 块结束）...")
            self._set_dot("warn")
            self.run_btn.setEnabled(False)
            return
        ns_val = self._ns_value()
        if ns_val is None:
            QMessageBox.warning(
                self, "模拟时长无效",
                f"请输入 {NS_MIN:g}–{NS_MAX:g} 之间的数值（单位 ns），"
                "例如 30 或 0.5；也可以直接从下拉框选择预设档位。")
            return
        p = self._params()
        if not p["receptor"]:
            QMessageBox.warning(self, "输入缺失", "请选择受体文件（.pdb）。")
            return
        if not Path(p["receptor"]).is_file():
            QMessageBox.warning(self, "文件不存在", f"受体文件不存在：{p['receptor']}")
            return
        if not p["ligand"]:
            QMessageBox.warning(self, "输入缺失", "请选择配体文件（对接 pose 或 3D 配体）。")
            return
        if not Path(p["ligand"]).is_file():
            QMessageBox.warning(self, "文件不存在", f"配体文件不存在：{p['ligand']}")
            return
        if not p["out_dir"]:
            QMessageBox.warning(self, "输入缺失", "请选择保存位置。")
            return
        try:
            Path(p["out_dir"]).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "保存位置无效", f"无法创建保存目录：{exc}")
            return
        missing = mdrun.missing_requirements()
        if missing:
            QMessageBox.warning(
                self, "缺少依赖",
                "MD 功能依赖未就绪：\n  " + "\n  ".join(missing)
                + "\n\n请确认使用桌面快捷方式（已安装副本）启动，或重新运行「一键安装.bat」。")
            return
        confirm = long_run_message(p["ns"])
        if confirm:
            ret = QMessageBox.question(
                self, "确认长时长模拟", confirm,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ret != QMessageBox.Yes:
                return
        self._save()
        # timestamped run folder: <保存位置>\md_<复合物名>_<YYYYMMDD_HHMMSS>\
        p["out_dir"] = str(Path(p["out_dir"]) /
                           f"md_{Path(p['receptor']).stem}_{time.strftime('%Y%m%d_%H%M%S')}")

        self._last_result = None
        self._run_started = time.monotonic()
        self.result_table.setRowCount(0)
        self.log_edit.clear()
        self.metric_stage.setText("阶段: 准备中")
        self.metric_ns.setText(f"进度: 0 / {p['ns']:g} ns")
        self.metric_speed.setText("速度: -")
        self.metric_elapsed.setText("用时: 00:00:00")
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("启动 MD 环境...")
        self.open_dir_btn.setEnabled(False)
        self.status_label.setText("启动 MD 环境（首次导入 OpenMM 需数秒）...")
        self._set_dot("busy")
        self.reset_btn.setEnabled(False)
        self.run_btn.setText("⏹  停止模拟")
        self._timer.start()

        self._worker = MdWorker(p)
        self._worker.log.connect(self._on_log)
        self._worker.stage.connect(self._on_stage)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_fail)
        self._worker.start()

    # -- worker slots ----------------------------------------------------
    def _on_log(self, msg: str):
        self._append_log(msg)
        self.status_label.setText(msg)

    def _on_stage(self, name: str, pct: int, msg: str):
        self.metric_stage.setText(f"阶段: {name}")
        self.progress_bar.setValue(max(0, min(100, pct)))
        self.progress_bar.setFormat(f"{name}  {pct}%")
        if msg:
            self.status_label.setText(msg)

    def _on_progress(self, evt: dict):
        ns = float(evt.get("ns", 0.0))
        total = float(evt.get("total_ns", 0.0)) or 1.0
        speed = float(evt.get("speed_ns_day", 0.0))
        pct = int(evt.get("pct", 0))
        self.metric_ns.setText(f"进度: {ns:.2f} / {total:g} ns")
        self.metric_speed.setText(f"速度: {speed:.1f} ns/day")
        self.progress_bar.setValue(pct)
        self.progress_bar.setFormat(f"生产模拟 {ns:.2f}/{total:g} ns  {pct}%")

    def _tick(self):
        if self._run_started is None:
            return
        self.metric_elapsed.setText(
            f"用时: {_fmt_dur(time.monotonic() - self._run_started)}")

    def _metric_rows(self, m: dict) -> list[list]:
        frame_ps = float(m.get("frame_ps", 10) or 10)
        rows = [["分析帧数", f"{m.get('frames', '-')} 帧",
                 f"每 {frame_ps:g} ps 一帧，覆盖 {m.get('analyzed_ns', '-')} ns"],
                ["蛋白骨架 RMSD (Å)", m.get("rmsd_protein_mean_A", "-"),
                 f"末值 {m.get('rmsd_protein_last_A', '-')}"],
                ["配体 RMSD (Å)", m.get("rmsd_ligand_mean_A", "-"),
                 f"末值 {m.get('rmsd_ligand_last_A', '-')}（按蛋白骨架对齐）"],
                ["Cα RMSF (Å)", f"均值 {m.get('rmsf_mean_A', '-')}",
                 f"最大 {m.get('rmsf_max_A', '-')}"],
                ["蛋白-配体氢键数", m.get("hbonds_mean", "-"),
                 f"末值 {m.get('hbonds_last', '-')}（d≤0.35 nm, 角≥135°）"],
                ["接触残基数", m.get("contacts_mean", "-"),
                 f"末值 {m.get('contacts_last', '-')}（重原子 ≤0.45 nm）"],
                ["蛋白 Rg (Å)", m.get("rg_mean_A", "-"),
                 f"末值 {m.get('rg_last_A', '-')}"],
                ["配体-蛋白质心距离 (Å)", m.get("lig_com_dist_mean_A", "-"),
                 f"末值 {m.get('lig_com_dist_last_A', '-')}"],
                ["配体-蛋白最小距离 (Å)", m.get("lig_min_dist_mean_A", "-"),
                 f"末值 {m.get('lig_min_dist_last_A', '-')}，最大 {m.get('lig_min_dist_max_A', '-')}"]]
        top = m.get("rmsf_top10") or []
        if top:
            rows.append(["最柔性残基 Top10", "",
                         "、".join(f"{t['residue']}({t['rmsf_A']})" for t in top)])
        return rows

    def _write_xlsx(self, result: dict) -> str:
        out_dir = Path(result.get("out_dir", ""))
        path = out_dir / self.XLSX_NAME
        m = result.get("metrics") or {}
        p = result.get("params") or {}
        header_style = {0: 1}
        metric_rows = [self.TABLE_HEADERS] + self._metric_rows(m)
        notes = [
            ["项目", "内容"],
            ["生成时间", time.strftime("%Y-%m-%d %H:%M:%S")],
            ["受体文件", p.get("receptor", "")],
            ["配体文件", p.get("ligand", "")],
            ["目标时长 (ns)", p.get("total_ns", "")],
            ["实际模拟 (ns)", result.get("simulated_ns", "")],
            ["随机种子", p.get("seed", "")],
            ["计算平台", p.get("platform", "")],
            ["配体力场", p.get("forcefield_ligand", "")],
            ["体系原子数", p.get("atoms", "")],
            ["约束重原子数", p.get("restrained_heavy_atoms", "")],
            ["力场/流程", "蛋白 AMBER ff14SB；配体 OpenFF Sage；水 TIP3P；0.15 M NaCl；"
                         "padding 1.0 nm；最小化 → NVT 100 ps → NPT 500 ps → 生产模拟"],
            ["帧间隔", f"{float(p.get('frame_ps', 10) or 10):g} ps"],
            ["是否保留轨迹", "是" if p.get("save_trajectory") else "否（分析后删除）"],
            ["说明", "分子动力学结果仅为计算模拟参考，不替代实验；"
                     "配体 RMSD 按蛋白骨架对齐后计算；氢键判据 d(D-A)≤0.35 nm 且角(D-H…A)≥135°；"
                     "接触为配体与蛋白重原子距离 ≤0.45 nm 的蛋白残基数。"],
        ]
        if result.get("notes"):
            notes.append(["备注", "；".join(str(x) for x in result["notes"])])
        batch._write_workbook(path, [
            {"name": "指标", "rows": metric_rows, "cols": [24, 22, 60],
             "header_style": header_style, "freeze_header": True},
            {"name": "参数与说明", "rows": notes, "cols": [24, 90],
             "header_style": header_style},
        ])
        return str(path)

    def _on_finished(self, result: dict):
        self._timer.stop()
        self.run_btn.setEnabled(True)
        self.run_btn.setText("▶  开始模拟")
        self.reset_btn.setEnabled(True)
        out_dir = Path(result.get("out_dir", ""))
        cancelled = bool(result.get("cancelled"))
        metrics = result.get("metrics") or {}
        rows = self._metric_rows(metrics) if metrics else []
        self.result_table.setRowCount(len(rows))
        for r, vals in enumerate(rows):
            for c, val in enumerate(vals):
                item = QTableWidgetItem(str(val))
                item.setForeground(QColor(theme.c("text_primary")))
                self.result_table.setItem(r, c, item)
        xlsx = ""
        if out_dir.is_dir():
            try:
                xlsx = self._write_xlsx(result)
            except Exception as exc:  # noqa: BLE001
                self._append_log(f"Excel 写出失败：{exc}")
        if cancelled:
            self.progress_bar.setFormat(f"已停止（已模拟 {result.get('simulated_ns', 0)} ns）")
            self.status_label.setText(
                f"已停止：模拟 {result.get('simulated_ns', 0)} ns，文件保留在 {out_dir}")
            self._set_dot("warn")
        else:
            self.progress_bar.setValue(100)
            self.progress_bar.setFormat("完成 100%")
            self.metric_stage.setText("阶段: 完成")
            msg = (f"完成：模拟 {result.get('simulated_ns', 0)} ns，用时 "
                   f"{_fmt_dur(result.get('elapsed', 0))}")
            if xlsx:
                msg += f"；Excel：{self.XLSX_NAME}"
            msg += f"；输出目录：{out_dir}"
            if result.get("notes"):
                msg += f"（{'；'.join(str(x) for x in result['notes'])}）"
            self.status_label.setText(msg)
            self._set_dot("ok" if metrics else "warn")
        self._append_log(self.status_label.text())
        self._last_result = result
        self.open_dir_btn.setEnabled(out_dir.is_dir())

    def _on_fail(self, msg: str):
        self._timer.stop()
        self.run_btn.setEnabled(True)
        self.run_btn.setText("▶  开始模拟")
        self.reset_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("失败")
        self.status_label.setText("模拟失败")
        self._set_dot("err")
        self._append_log("错误：" + msg)
        ui_errors.show_error(self, "分子动力学模拟失败", msg)

    def _open_outdir(self):
        if not self._last_result:
            return
        target = str(self._last_result.get("out_dir", ""))
        if not target or not Path(target).is_dir():
            QMessageBox.information(self, "输出文件夹", "输出目录不存在。")
            return
        try:
            os.startfile(target)  # noqa: S606 - Windows shell open
        except Exception:  # noqa: BLE001
            QDesktopServices.openUrl(QUrl.fromLocalFile(target))
