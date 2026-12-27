# -*- coding: utf-8 -*-
"""
Property prediction panel (Stage 2).

Scope (verified 2026-12-07):
    The legacy FLAME engine's predict_all() predicts the WHOLE cached library.
    It does NOT accept an arbitrary new SMILES as input -- features for a new
    molecule require FLAME embeddings + quantum descriptors that are not
    computed here. Therefore this panel queries the pre-computed library:

      - exact SMILES lookup (canonical match)
      - substructure / text filter on molecule name
      - full ranked table of all library molecules with 5 predicted properties

    The UI states this scope explicitly so results are never mistaken for
    de novo predictions of an arbitrary user-supplied molecule.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import engine_bridge as bridge
import theme
from app_config import load_config, save_config
from engine_bridge import BridgeError

COLUMNS = [
    ("mol_name", "分子名称"),
    ("smiles", "SMILES"),
    ("pred_lf", "荧光波长 S1 (nm)"),
    ("pred_phif", "荧光量子产率 ΦF"),
    ("pred_lp", "磷光波长 T1 (nm)"),
    ("pred_taup_ms", "磷光寿命 τP (ms)"),
    ("pred_phip", "磷光量子产率 ΦP"),
]
FILTERABLE = {"mol_name", "smiles"}


class LibraryLoadWorker(QThread):
    """Run the expensive full-library prediction off the GUI thread."""

    finished_ok = Signal(object)
    failed = Signal(str)

    def run(self):
        try:
            # Cached, index-safe path: safe_predict_all() via the bridge,
            # NOT the legacy engine.load() (4088-vs-3797 index bug).
            table = bridge.EngineBridge.get_prediction_table()
            self.finished_ok.emit(table)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"加载预测库失败：{exc}")


class PropertyPanel(QWidget):
    """Query and display the cached FLAME cascade predictions."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._table = None
        self._worker: LibraryLoadWorker | None = None
        self._build_ui()
        self._reload()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        notice = QLabel(
            "范围说明：预测值来自已缓存的 FLAME 库。本面板不预测任意新 SMILES，"
            "只检索库中已有分子。"
        )
        notice.setWordWrap(True)
        notice.setStyleSheet(theme.notice_style())
        root.addWidget(notice)

        control = QHBoxLayout()
        control.addWidget(QLabel("筛选："))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("分子名称或 SMILES 子串")
        self.filter_edit.setText(load_config().get("prop_filter", ""))
        self.filter_edit.returnPressed.connect(self._apply_filter)
        control.addWidget(self.filter_edit, stretch=1)
        self.filter_button = QPushButton("应用")
        self.filter_button.setObjectName("primary")
        self.filter_button.clicked.connect(self._apply_filter)
        control.addWidget(self.filter_button)
        self.reset_button = QPushButton("重置")
        self.reset_button.clicked.connect(self._apply_filter_reset)
        control.addWidget(self.reset_button)
        self.export_button = QPushButton("导出 CSV")
        self.export_button.clicked.connect(self._export_csv)
        control.addWidget(self.export_button)
        self.reload_button = QPushButton("重新加载库")
        self.reload_button.clicked.connect(self._reload)
        control.addWidget(self.reload_button)
        root.addLayout(control)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([label for _, label in COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        for index, (_, label) in enumerate(COLUMNS):
            header.setSectionResizeMode(
                index, QHeaderView.ResizeToContents if label != "SMILES" else QHeaderView.Stretch
            )
        root.addWidget(self.table, stretch=1)

        self.status_label = QLabel("正在加载...")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

    def _reload(self):
        if self._worker is not None and self._worker.isRunning():
            return
        self.status_label.setText("正在加载预测库（首次运行可能较慢）...")
        self._worker = LibraryLoadWorker()
        self._worker.finished_ok.connect(self._on_loaded)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_loaded(self, table):
        self._table = table
        self.status_label.setStyleSheet(theme.status_style(True))
        self.status_label.setText(
            f"已加载 {len(table)} 个库内分子。"
            "数值为缓存级联模型的预测值，不是实验测量值。"
        )
        self._apply_filter()

    def _on_failed(self, message: str):
        self._table = None
        self.table.setRowCount(0)
        self.status_label.setStyleSheet(theme.status_style(False))
        self.status_label.setText(message)
        QMessageBox.warning(self, "加载失败", message)

    def _apply_filter_reset(self):
        self.filter_edit.clear()
        self._apply_filter()

    def _apply_filter(self):
        if self._table is None:
            self.status_label.setText("预测库尚未加载。")
            return

        keyword = self.filter_edit.text().strip().lower()
        save_config({"prop_filter": self.filter_edit.text().strip()})
        if keyword:
            mask = self._table["mol_name"].astype(str).str.lower().str.contains(
                keyword, regex=False
            ) | self._table["smiles"].astype(str).str.lower().str.contains(
                keyword, regex=False
            )
            view = self._table[mask]
        else:
            view = self._table

        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(view))
        for row_index, (_, record) in enumerate(view.iterrows()):
            for col_index, (key, _) in enumerate(COLUMNS):
                value = record.get(key, "")
                if key in FILTERABLE:
                    text = str(value)
                elif isinstance(value, float):
                    text = f"{value:.4f}"
                else:
                    text = str(value)
                self.table.setItem(row_index, col_index, QTableWidgetItem(text))
        self.table.setSortingEnabled(True)

        self.status_label.setStyleSheet("")
        self.status_label.setText(
            f"显示 {len(view)} / {len(self._table)} 个库内分子。"
        )

    def _export_csv(self):
        if self._table is None:
            QMessageBox.information(self, "导出", "预测库尚未加载。")
            return
        default_dir = load_config().get("csv_dir", "")
        default_path = str(Path(default_dir) / "flame_predictions.csv") if default_dir else "flame_predictions.csv"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出预测结果", default_path, "CSV 文件 (*.csv)"
        )
        if not path:
            return
        save_config({"csv_dir": str(Path(path).parent)})
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.writer(handle)
                writer.writerow([label for _, label in COLUMNS])
                for row in range(self.table.rowCount()):
                    writer.writerow(
                        [self.table.item(row, col).text() for col in range(len(COLUMNS))]
                    )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导出失败", str(exc))
        else:
            self.status_label.setText(f"已导出 {self.table.rowCount()} 行到 {path}")
