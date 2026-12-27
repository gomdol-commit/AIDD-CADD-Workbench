# -*- coding: utf-8 -*-
"""
Library screening panel (Stage 3).

IMPORTANT SCOPE NOTE (shown in the UI):
    This panel does NOT generate molecules de novo. It screens the cached
    FLAME library (3797 molecules) by normalized distance to the target
    properties and returns the closest matches. No new structures are
    invented -- every result already exists in the library.
"""
from __future__ import annotations

import os

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt, QThread, Signal
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import engine_bridge as bridge
import theme
from app_config import load_config, save_config

# (key in engine.KEYMAP, label, default, suffix)
TARGET_FIELDS = [
    ("lf", "荧光波长 S1 (nm)", 450.0),
    ("phif", "荧光量子产率 ΦF", 0.5),
    ("lp", "磷光波长 T1 (nm)", 520.0),
    ("taup", "磷光寿命 τP (ms)", 1.0),
    ("phip", "磷光量子产率 ΦP", 0.1),
]

RESULT_COLUMNS = [
    ("rank", "#"),
    ("mol_name", "分子名称"),
    ("pred_lf", "荧光波长 S1 (nm)"),
    ("pred_phif", "ΦF"),
    ("pred_lp", "磷光波长 T1 (nm)"),
    ("pred_taup_ms", "τP (ms)"),
    ("pred_phip", "ΦP"),
    ("mol_ok", "已写出 .mol"),
]


class RecommendWorker(QThread):
    """Run library screening off the GUI thread."""

    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, params: dict, top_n: int, out_dir: str):
        super().__init__()
        self._params = params
        self._top_n = top_n
        self._out_dir = out_dir

    def run(self):
        try:
            result = bridge.EngineBridge.safe_recommend(
                self._params, self._top_n, self._out_dir
            )
            self.finished_ok.emit(result)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"筛选失败：{exc}")


class GenerationPanel(QWidget):
    """Screen the cached library by target properties; show Top-5 structures."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._result: dict | None = None
        self._worker: RecommendWorker | None = None
        self._structure_widgets: list[QWidget] = []
        self._saved = load_config()
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        notice = QLabel(
            "仅库内筛选 — 本面板不从零生成新分子（does NOT generate new molecules）。"
            "它按目标性质的归一化距离，对已缓存 FLAME 库中的 3797 个分子排序，"
            "返回最接近的候选。不进行从头分子设计。"
        )
        notice.setWordWrap(True)
        notice.setStyleSheet(theme.notice_style())
        root.addWidget(notice)

        # --- target inputs ---
        target_box = QGroupBox("目标性质")
        form = QGridLayout(target_box)
        self.spinboxes: dict[str, QDoubleSpinBox] = {}
        saved_targets = self._saved.get("targets", {})
        for row, (key, label, default) in enumerate(TARGET_FIELDS):
            spin = QDoubleSpinBox()
            spin.setRange(0.0, 100000.0)
            spin.setDecimals(4)
            spin.setValue(float(saved_targets.get(key, default)))
            form.addWidget(QLabel(label), row, 0)
            form.addWidget(spin, row, 1)
            self.spinboxes[key] = spin

        form.addWidget(QLabel("前 N 个"), len(TARGET_FIELDS), 0)
        self.top_spin = QSpinBox()
        self.top_spin.setRange(1, 50)
        self.top_spin.setValue(int(self._saved.get("top_n", 10)))
        form.addWidget(self.top_spin, len(TARGET_FIELDS), 1)

        controls = QHBoxLayout()
        self.run_button = QPushButton("库内筛选")
        self.run_button.setObjectName("primary")
        self.run_button.clicked.connect(self._run)
        controls.addWidget(self.run_button)
        self.export_button = QPushButton("导出 .mol 文件")
        self.export_button.clicked.connect(self._export_mols)
        controls.addWidget(self.export_button)
        controls.addStretch(1)
        form.addLayout(controls, len(TARGET_FIELDS) + 1, 0, 1, 2)
        root.addWidget(target_box)

        self.status_label = QLabel("就绪。设置目标性质后点击「库内筛选」。")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        # --- Top-5 structures ---
        struct_box = QGroupBox("前 5 个结构（来自库内）")
        struct_layout = QHBoxLayout(struct_box)
        for _ in range(5):
            holder = QLabel("—")
            holder.setAlignment(Qt.AlignCenter)
            holder.setMinimumSize(150, 150)
            holder.setStyleSheet(
                f"QLabel {{ border: 1px solid {theme.COLORS['border_light']}; "
                f"background: white; }}"
            )
            struct_layout.addWidget(holder)
            self._structure_widgets.append(holder)
        root.addWidget(struct_box)

        # --- results table ---
        self.table = QTableWidget(0, len(RESULT_COLUMNS))
        self.table.setHorizontalHeaderLabels([label for _, label in RESULT_COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        for index, (_, label) in enumerate(RESULT_COLUMNS):
            header.setSectionResizeMode(index, QHeaderView.ResizeToContents)
        root.addWidget(self.table, stretch=1)

    def _run(self):
        if self._worker is not None and self._worker.isRunning():
            return
        params = {key: spin.value() for key, spin in self.spinboxes.items()}
        top_n = self.top_spin.value()
        save_config({"targets": params, "top_n": top_n})
        out_dir = r"D:\AIDD_CADD\outputs\stage3_mols"
        self.status_label.setText("正在筛选库（后台线程）...")
        self._worker = RecommendWorker(params, top_n, out_dir)
        self._worker.finished_ok.connect(self._on_done)
        self._worker.failed.connect(self._on_fail)
        self._worker.start()

    def _on_done(self, result: dict):
        self._result = result
        self.status_label.setText(result.get("note", "筛选完成。"))
        rows = result["results"]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for i, rec in enumerate(rows):
            values = [
                str(i + 1), rec["mol_name"], rec["pred_lf"], rec["pred_phif"],
                rec["pred_lp"], rec["pred_taup_ms"], rec["pred_phip"],
                "yes" if rec["mol_ok"] else "no",
            ]
            for col, value in enumerate(values):
                self.table.setItem(i, col, QTableWidgetItem(str(value)))
        self.table.setSortingEnabled(True)

        for i, holder in enumerate(self._structure_widgets):
            if i >= len(rows):
                holder.setText("—")
                continue
            svg = rows[i].get("svg") or ""
            if not svg:
                holder.setText("无图像")
                continue
            png = self._svg_to_png(svg)
            if png is None:
                holder.setText("渲染失败")
                continue
            image = QImage.fromData(png, "PNG")
            holder.setPixmap(QPixmap.fromImage(image).scaled(150, 150, Qt.KeepAspectRatio))

    @staticmethod
    def _svg_to_png(svg: str):
        """Render RDKit SVG to PNG bytes using QtSvg."""
        try:
            from PySide6.QtSvg import QSvgRenderer

            renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
            if not renderer.isValid():
                return None
            image = QImage(QSize(400, 400), QImage.Format_ARGB32)
            image.fill(0xFFFFFFFF)
            painter = QPainter(image)
            renderer.render(painter)
            painter.end()
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            image.save(buffer, "PNG")
            return bytes(buffer.data())
        except Exception:  # noqa: BLE001
            return None

    def _on_fail(self, message: str):
        self.status_label.setText(message)
        QMessageBox.warning(self, "筛选失败", message)

    def _export_mols(self):
        if self._result is None:
            QMessageBox.information(self, "导出", "请先运行库内筛选。")
            return
        default_dir = self._saved.get("mol_dir", "")
        dest = QFileDialog.getExistingDirectory(
            self, "选择 .mol 输出目录", default_dir
        )
        if not dest:
            return
        save_config({"mol_dir": dest})
        written = 0
        for rec in self._result["results"]:
            if not rec.get("mol_ok"):
                continue
            src = rec.get("mol_path")
            if not src or not os.path.isfile(src):
                continue
            name = os.path.basename(src)
            with open(src, "rb") as fin, open(os.path.join(dest, name), "wb") as fout:
                fout.write(fin.read())
            written += 1
        self.status_label.setText(f"已导出 {written} 个 .mol 文件到 {dest}")
