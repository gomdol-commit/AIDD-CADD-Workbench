# -*- coding: utf-8 -*-
"""Drug molecule generation page (first tab, navy card UI).

Layout (2026-12-22 rework, mirrors the reference mockup):
  hero banner (gradient + title + subtitle + molecule art)
  ├─ left scroll : ① 模型文件设置 / ② 输出位置设置 / ③ 生成设置 / ⚙ 生成说明
  └─ right       : metrics + progress + result table + open-folder button
  bottom action bar : ● 状态 | ↺ 重置 | ▶ 开始生成

Input: a MolGPT ``.pt`` weight file + a save directory + how many molecules.
The bundled MolGPT worker runs inside the portable env python (torch lives
there; the exe ships no torch) and writes one subfolder per molecule:

    <保存位置>/mol_001/mol_001.pdb ...
    <保存位置>/generated_molecules.csv
"""
from __future__ import annotations

import csv
import os
import time
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import gen_bridge as gen
import ligand_props
import theme
import ui_errors
import ui_tables
from app_config import browse_start, load_config, remember_dir, save_config
from widgets.nav_shell import BannerArt


def _fmt_dur(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class GenWorker(QThread):
    log = Signal(str)
    row_ready = Signal(dict)
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, params: dict):
        super().__init__()
        self._params = params
        self._stop = False
        self.n_ok = 0

    def request_stop(self):
        self._stop = True

    def _on_event(self, evt: dict):
        kind = evt.get("event")
        if kind == "progress":
            row = evt.get("row") or {}
            if row:
                self.n_ok += 1
                self.row_ready.emit(row)
        elif kind == "log":
            self.log.emit(str(evt.get("msg", "")))

    def run(self):
        p = self._params
        try:
            done = gen.run_generation(
                p["model_path"], p["out_dir"], p["count"], seed=p["seed"],
                on_event=self._on_event, should_stop=lambda: self._stop)
            done = dict(done)
            done["cancelled"] = False
            self.finished_ok.emit(done)
        except gen.GenerationCancelled:
            self.finished_ok.emit({"cancelled": True, "n_ok": self.n_ok,
                                   "attempts": 0, "invalid": 0,
                                   "note": "已取消"})
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


class GenPanel(QWidget):
    """Generate drug molecules from a MolGPT .pt and convert them to PDB."""

    TABLE_HEADERS = ["序号", "SMILES", "MW", "类药性", "PDB 文件", "状态"]
    CSV_NAME = "generated_molecules.csv"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._skin_hooks: list = []
        self._worker: GenWorker | None = None
        self._cfg = load_config()
        self._rows: list[dict] = []
        self._last_result: dict | None = None
        self._run_started: float | None = None
        self._total = 0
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
        cap = QLabel("💊")
        cap.setFixedSize(46, 46)
        cap.setAlignment(Qt.AlignCenter)
        theme.style_widget(self._skin_hooks, cap, theme.banner_icon_style)
        bl.addWidget(cap)
        tv = QVBoxLayout()
        tv.setSpacing(4)
        tv.addStretch(1)
        title = QLabel("生成药物分子模型")
        theme.style_widget(self._skin_hooks, title, theme.banner_title_style)
        subtitle = QLabel("基于预训练模型，快速生成具有药物活性的分子结构，并自动转换为 PDB 格式")
        theme.style_widget(self._skin_hooks, subtitle, theme.banner_subtitle_style)
        subtitle.setWordWrap(True)
        tv.addWidget(title)
        tv.addWidget(subtitle)
        tv.addStretch(1)
        bl.addLayout(tv, 1)
        bl.addWidget(BannerArt())
        outer.addWidget(banner)

        # ---------- middle: left cards | right results ----------
        mid = QHBoxLayout()
        mid.setSpacing(10)
        outer.addLayout(mid, 1)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        left = QWidget()
        left.setMinimumWidth(420)
        self._scroll.setWidget(left)
        # Keep the scroll area wide enough for the cards + its own vertical
        # scrollbar, otherwise a horizontal scrollbar appears at 1180 px.
        self._scroll.setMinimumWidth(448)
        mid.addWidget(self._scroll, 45)
        root = QVBoxLayout(left)
        root.setContentsMargins(0, 0, 4, 0)
        root.setSpacing(10)

        # ---- card 1: model file ----
        card1, c1 = self._make_card()
        c1.addLayout(self._card_header("1", "模型文件设置"))
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        ic1 = QLabel("📦")
        ic1.setFixedWidth(16)
        ic1.setAlignment(Qt.AlignCenter)
        ic1.setStyleSheet("font-size: 15px;")
        lb1 = QLabel("生成模型文件 (.pt):")
        lb1.setFixedWidth(118)
        theme.style_widget(self._skin_hooks, lb1, theme.field_label_style)
        self.model_edit = QLineEdit(self._cfg.get("gen_model_path", ""))
        self.model_edit.setPlaceholderText("请选择或输入 .pt 文件路径")
        self.model_edit.editingFinished.connect(self._save)
        self.model_btn = QPushButton("📁 浏览")
        self.model_btn.setFixedWidth(82)
        self.model_btn.clicked.connect(self._pick_model)
        r1.addWidget(ic1)
        r1.addWidget(lb1)
        r1.addWidget(self.model_edit, 1)
        r1.addWidget(self.model_btn)
        c1.addLayout(r1)
        c1.addLayout(self._hint_row(
            "请提供您的分子生成模型文件（MolGPT .pt 格式；moses2 / guacamol2 词表自动识别）"))
        root.addWidget(card1)

        # ---- card 2: output location ----
        card2, c2 = self._make_card()
        c2.addLayout(self._card_header("2", "输出位置设置"))
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        ic2 = QLabel("💾")
        ic2.setFixedWidth(16)
        ic2.setAlignment(Qt.AlignCenter)
        ic2.setStyleSheet("font-size: 15px;")
        lb2 = QLabel("保存位置:")
        lb2.setFixedWidth(118)
        theme.style_widget(self._skin_hooks, lb2, theme.field_label_style)
        self.outdir_edit = QLineEdit(self._cfg.get("gen_out_dir", ""))
        self.outdir_edit.setPlaceholderText("请选择保存目录，用于存放生成的分子结构文件")
        self.outdir_edit.editingFinished.connect(self._save)
        self.outdir_btn = QPushButton("📁 浏览")
        self.outdir_btn.setFixedWidth(82)
        self.outdir_btn.clicked.connect(self._pick_outdir)
        r2.addWidget(ic2)
        r2.addWidget(lb2)
        r2.addWidget(self.outdir_edit, 1)
        r2.addWidget(self.outdir_btn)
        c2.addLayout(r2)
        c2.addLayout(self._hint_row(
            "系统将自动将生成的分子转换为 PDB 格式并保存到指定目录（每个分子一个同名子文件夹）"))
        root.addWidget(card2)

        # ---- card 3: generation settings ----
        card3, c3 = self._make_card()
        c3.addLayout(self._card_header("3", "生成设置"))
        r3 = QHBoxLayout()
        r3.setSpacing(8)
        ic3 = QLabel("⚙")
        ic3.setFixedWidth(16)
        ic3.setAlignment(Qt.AlignCenter)
        ic3.setStyleSheet("font-size: 15px;")
        lb3 = QLabel("生成数量:")
        lb3.setFixedWidth(118)
        theme.style_widget(self._skin_hooks, lb3, theme.field_label_style)
        self.count_spin = QSpinBox()
        self.count_spin.setRange(1, 100)
        self.count_spin.setValue(int(self._cfg.get("gen_count", 10)))
        self.count_spin.setFixedWidth(110)
        self.count_spin.setToolTip("本次要生成的有效分子数量（1–100），默认 10。")
        self.count_spin.valueChanged.connect(lambda _v: self._save())
        r3.addWidget(ic3)
        r3.addWidget(lb3)
        r3.addWidget(self.count_spin)
        r3.addStretch(1)
        c3.addLayout(r3)
        c3.addLayout(self._hint_row(
            "采样温度固定 1.0；凑够 N 个有效分子（RDKit 解析成功且 3D 嵌入成功才写出 PDB），"
            "无效自动重采，最多尝试 3N 次"))
        root.addWidget(card3)

        # ---- card 4: notes with .pt -> .pdb flow ----
        card4, c4 = self._make_card()
        c4.addLayout(self._card_header("⚙", "生成说明"))
        body = QHBoxLayout()
        body.setSpacing(12)
        checks = QVBoxLayout()
        checks.setSpacing(6)
        for line in ("支持将生成的分子自动转换为 PDB 格式（显式氢 + MMFF94 优化）",
                     "支持 MolGPT 系列 .pt 权重（词表 / 层数 / 上下文长度自动识别）",
                     "生成完成后可直接用于「单分子对接」或作为「批量对接」的输入根目录"):
            row = QHBoxLayout()
            row.setSpacing(6)
            tick = QLabel("✔")
            theme.style_widget(self._skin_hooks, tick, theme.check_tick_style)
            txt = QLabel(line)
            txt.setWordWrap(True)
            theme.style_widget(self._skin_hooks, txt, theme.check_style)
            row.addWidget(tick)
            row.addWidget(txt, 1)
            checks.addLayout(row)
        body.addLayout(checks, 1)
        flow = QHBoxLayout()
        flow.setSpacing(6)
        for text, is_icon in ((".pt", False), ("▶", True), ("🔄", True),
                              ("▶", True), (".pdb", False)):
            lbl = QLabel(text)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setFixedHeight(34)
            theme.style_widget(self._skin_hooks, lbl,
                               theme.flow_arrow_style if is_icon else theme.flow_box_style)
            flow.addWidget(lbl)
        fwrap = QVBoxLayout()
        fwrap.setContentsMargins(0, 0, 0, 0)
        fwrap.addStretch(1)
        fwrap.addLayout(flow)
        fwrap.addStretch(1)
        body.addLayout(fwrap)
        c4.addLayout(body)
        note = QLabel(f"同名 mol_XXX 文件会被覆盖；根目录同时写出 {self.CSV_NAME}"
                      "（序号、SMILES、PDB 文件、状态）。")
        note.setWordWrap(True)
        theme.style_widget(self._skin_hooks, note, theme.muted_note_style)
        c4.addWidget(note)
        root.addWidget(card4)
        root.addStretch(1)

        # ---- right: results ----
        right = QWidget()
        right.setMinimumWidth(500)
        mid.addWidget(right, 55)
        rr = QVBoxLayout(right)
        rr.setContentsMargins(0, 0, 0, 0)
        rr.setSpacing(8)

        metric = QHBoxLayout()
        metric.setSpacing(14)
        metric.addWidget(QLabel("📊  生成结果"))
        self.metric_total = QLabel("总数: -")
        self.metric_ok = QLabel("有效: -")
        self.metric_invalid = QLabel("无效: -")
        self.metric_elapsed = QLabel("用时: -")
        for m in (self.metric_total, self.metric_ok, self.metric_invalid,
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

        self.result_table = QTableWidget(0, len(self.TABLE_HEADERS))
        self.result_table.setHorizontalHeaderLabels(self.TABLE_HEADERS)
        self.result_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.result_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.result_table.setAlternatingRowColors(True)
        header = self.result_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for _col in (2, 3, 4, 5):
            header.setSectionResizeMode(_col, QHeaderView.ResizeMode.ResizeToContents)
        rr.addWidget(self.result_table, 1)
        self.table_tools = ui_tables.install_table_tools(
            self.result_table, sortable=True, csv_name="生成结果.csv")

        self.detail_label = QLabel(
            "运行中逐个填入有效分子；无效 SMILES 或 3D 嵌入失败会自动重采。"
            "完成后到「单分子对接」选 PDB，或把保存位置直接作为「批量对接」的输入根目录。")
        self.detail_label.setWordWrap(True)
        theme.style_widget(self._skin_hooks, self.detail_label, theme.muted_note_style)
        rr.addWidget(self.detail_label)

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
        self._dot_kind = "ok"
        theme.style_widget(self._skin_hooks, self.status_dot, theme.dot_style, "ok")
        self.status_label = QLabel("就绪")
        self.status_label.setWordWrap(True)
        theme.style_widget(self._skin_hooks, self.status_label, theme.status_text_style)
        bl2.addWidget(self.status_dot)
        bl2.addWidget(self.status_label, 1)
        self.reset_btn = QPushButton("↺  重置")
        self.reset_btn.setFixedWidth(104)
        self.reset_btn.clicked.connect(self._reset)
        self.run_btn = QPushButton("▶  开始生成")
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

    # -- helpers ---------------------------------------------------------
    def _params(self) -> dict:
        return {
            "model_path": self.model_edit.text().strip(),
            "out_dir": self.outdir_edit.text().strip(),
            "count": int(self.count_spin.value()),
            "seed": int(self._cfg.get("gen_seed", 42)),
        }

    def _save(self):
        save_config({
            "gen_model_path": self.model_edit.text().strip(),
            "gen_out_dir": self.outdir_edit.text().strip(),
            "gen_count": int(self.count_spin.value()),
        })

    def _pick_model(self):
        start = browse_start(self.model_edit.text())
        path, _ = QFileDialog.getOpenFileName(
            self, "选择生成模型文件 (.pt)", start,
            "PyTorch 权重 (*.pt *.pth);;所有文件 (*)")
        if path:
            self.model_edit.setText(path)
            remember_dir(path)
            self._save()

    def _pick_outdir(self):
        start = browse_start(self.outdir_edit.text())
        path = QFileDialog.getExistingDirectory(self, "选择保存位置", start)
        if path:
            self.outdir_edit.setText(path)
            remember_dir(path)
            self._save()

    def _reset(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self.model_edit.clear()
        self.outdir_edit.clear()
        self.count_spin.setValue(10)
        self._rows = []
        self._last_result = None
        self.table_tools.reset_sort_state()
        self.result_table.setRowCount(0)
        self.metric_total.setText("总数: -")
        self.metric_ok.setText("有效: -")
        self.metric_invalid.setText("无效: -")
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
            self.status_label.setText("正在停止生成...")
            self._set_dot("warn")
            self.run_btn.setEnabled(False)
            return
        p = self._params()
        if not p["model_path"]:
            QMessageBox.warning(self, "输入缺失", "请选择生成模型文件（.pt）。")
            return
        if not Path(p["model_path"]).is_file():
            QMessageBox.warning(self, "文件不存在", f"模型文件不存在：{p['model_path']}")
            return
        if not p["out_dir"]:
            QMessageBox.warning(self, "输入缺失", "请选择保存位置。")
            return
        try:
            Path(p["out_dir"]).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "保存位置无效", f"无法创建保存目录：{exc}")
            return
        missing = gen.missing_requirements()
        if missing:
            QMessageBox.warning(
                self, "缺少依赖",
                "生成功能依赖未就绪：\n  " + "\n  ".join(missing)
                + "\n\n请确认使用桌面快捷方式（已安装副本）启动，或重新运行「一键安装.bat」。")
            return
        self._save()

        self._rows = []
        self._last_result = None
        self._total = p["count"]
        self._run_started = time.monotonic()
        self.table_tools.reset_sort_state()
        self.result_table.setRowCount(0)
        self.metric_total.setText(f"总数: {p['count']}")
        self.metric_ok.setText("有效: 0")
        self.metric_invalid.setText("无效: 0")
        self.metric_elapsed.setText("用时: 00:00")
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("启动生成环境...")
        self.open_dir_btn.setEnabled(False)
        self.status_label.setText("启动生成环境（首次加载 torch 需几秒）...")
        self._set_dot("busy")
        self.reset_btn.setEnabled(False)
        self.run_btn.setText("⏹  停止生成")
        self._timer.start()

        self._worker = GenWorker(p)
        self._worker.log.connect(self._on_log)
        self._worker.row_ready.connect(self._on_row)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_fail)
        self._worker.start()

    # -- worker slots ----------------------------------------------------
    def _on_log(self, msg: str):
        self.status_label.setText(msg)

    def _set_row(self, row: int, values: list, state: str,
                 tooltips: dict | None = None):
        palette = {
            "done": (None, QColor(theme.c("text_primary"))),
        }
        bg, fg = palette.get(state, (None, None))
        tooltips = tooltips or {}
        for col, val in enumerate(values):
            item = QTableWidgetItem(str(val))
            if bg is not None:
                item.setBackground(bg)
            if fg is not None:
                item.setForeground(fg)
            if col in tooltips:
                item.setToolTip(str(tooltips[col]))
            elif col == 1:
                item.setToolTip(str(val))
            self.result_table.setItem(row, col, item)

    def _on_row(self, row: dict):
        self._rows.append(row)
        props = ligand_props.describe_smiles(str(row.get("smiles", "")))
        row["props"] = props
        idx = self.result_table.rowCount()
        self.result_table.insertRow(idx)
        mw = props.get("mw") if props else None
        values = [str(row.get("index", idx + 1)), row.get("smiles", ""),
                  "-" if mw is None else f"{mw:.2f}",
                  ligand_props.summary_text(props),
                  row.get("pdb", ""), row.get("status", "完成")]
        self._set_row(idx, values, "done", tooltips={
            3: ligand_props.tooltip_text(props, str(row.get("smiles", "")))})
        self.result_table.scrollToBottom()
        done = len(self._rows)
        self.metric_ok.setText(f"有效: {done}")
        pct = int(100 * done / max(1, self._total))
        self.progress_bar.setValue(min(99, pct))
        self.progress_bar.setFormat(f"生成 {done}/{self._total}  {min(99, pct)}%")
        self.status_label.setText(f"已生成 {done}/{self._total} 个有效分子...")

    def _tick(self):
        if self._run_started is None:
            return
        elapsed = time.monotonic() - self._run_started
        text = f"用时: {_fmt_dur(elapsed)}"
        if self._rows:
            text += f" · 均 {elapsed / len(self._rows):.1f} s/个"
        self.metric_elapsed.setText(text)

    def _write_csv(self, out_dir: Path) -> str:
        path = out_dir / self.CSV_NAME
        prop_cols = ligand_props.PROP_COLUMNS
        with open(path, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow(["序号", "SMILES"]
                            + [title for _key, title in prop_cols]
                            + ["类药性", "PDB 文件", "状态"])
            for i, row in enumerate(self._rows, start=1):
                props = row.get("props") or {}
                writer.writerow(
                    [row.get("index", i), row.get("smiles", "")]
                    + [("" if props.get(key) is None else props.get(key))
                       for key, _title in prop_cols]
                    + [("通过" if props.get("lipinski_ok") else
                        (f"违规{props.get('lipinski_violations')}项"
                         if props else "")),
                       row.get("pdb", ""), row.get("status", "完成")])
        return str(path)

    def _on_finished(self, result: dict):
        self._timer.stop()
        self.run_btn.setEnabled(True)
        self.run_btn.setText("▶  开始生成")
        self.reset_btn.setEnabled(True)
        p = self._params()
        out_dir = Path(p["out_dir"])
        cancelled = bool(result.get("cancelled"))
        if cancelled:
            self.progress_bar.setFormat(f"已取消（已生成 {len(self._rows)} 个）")
            self.status_label.setText(
                f"已取消：已生成 {len(self._rows)} 个分子，文件保留在 {out_dir}")
            self._set_dot("warn")
        else:
            self.progress_bar.setValue(100)
            self.progress_bar.setFormat("完成 100%")
            self.metric_invalid.setText(f"无效: {result.get('invalid', 0)}")
            self.metric_elapsed.setText(f"用时: {_fmt_dur(result.get('elapsed', 0))}")
            n_ok = int(result.get("n_ok", len(self._rows)))
            note = str(result.get("note", "") or "")
            if note:
                self.status_label.setText(f"完成：{n_ok}/{self._total} 个有效分子。{note}")
                self._set_dot("warn")
            else:
                self.status_label.setText(
                    f"完成：{n_ok} 个有效分子已写入 {out_dir}（CSV：{self.CSV_NAME}）")
                self._set_dot("ok")
        csv_path = ""
        if self._rows:
            try:
                csv_path = self._write_csv(out_dir)
            except OSError as exc:
                self.status_label.setText(self.status_label.text() + f"（CSV 写出失败：{exc}）")
        self._last_result = {
            "out_dir": str(out_dir), "csv": csv_path,
            "n_ok": len(self._rows), "cancelled": cancelled,
            "invalid": int(result.get("invalid", 0)),
            "note": str(result.get("note", "") or ""),
            "rows": list(self._rows),
        }
        self.open_dir_btn.setEnabled(out_dir.is_dir())

    def _on_fail(self, msg: str):
        self._timer.stop()
        self.run_btn.setEnabled(True)
        self.run_btn.setText("▶  开始生成")
        self.reset_btn.setEnabled(True)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("失败")
        self.status_label.setText("生成失败")
        self._set_dot("err")
        ui_errors.show_error(self, "生成失败", msg)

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
