# -*- coding: utf-8 -*-
"""Molecule visualization panel (Stage 1)."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

import engine_bridge as bridge
from app_config import load_config, save_config
import theme
from engine_bridge import BridgeError

EXAMPLES = [
    ("乙醇", "CCO"),
    ("阿司匹林", "CC(=O)Oc1ccccc1C(=O)O"),
    ("咖啡因", "Cn1cnc2c1c(=O)n(C)c(=O)n2C"),
    ("苯", "c1ccccc1"),
]


class MoleculeView(QWidget):
    """SMILES input, 2D structure preview and basic RDKit descriptors."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current_mol = None
        self._build_ui()
        # Restore last SMILES from config; fall back to the first example.
        last = load_config().get("last_smiles", "")
        self._show_example(last if last else EXAMPLES[0][1])

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # --- input row ---
        input_row = QHBoxLayout()
        input_row.addWidget(QLabel("SMILES："))
        self.smiles_edit = QLineEdit()
        self.smiles_edit.setPlaceholderText("例如 CCO")
        self.smiles_edit.returnPressed.connect(self.render_current)
        input_row.addWidget(self.smiles_edit, stretch=1)

        self.render_button = QPushButton("渲染")
        self.render_button.setObjectName("primary")
        self.render_button.clicked.connect(self.render_current)
        input_row.addWidget(self.render_button)
        root.addLayout(input_row)

        # --- examples ---
        example_row = QHBoxLayout()
        example_row.addWidget(QLabel("示例："))
        for name, smiles in EXAMPLES:
            button = QPushButton(name)
            button.setToolTip(smiles)
            button.clicked.connect(lambda _=False, s=smiles: self._show_example(s))
            example_row.addWidget(button)
        example_row.addStretch(1)
        root.addLayout(example_row)

        # --- content ---
        content = QHBoxLayout()
        content.setSpacing(12)

        structure_box = QGroupBox("二维结构")
        structure_layout = QVBoxLayout(structure_box)
        self.structure_label = QLabel()
        self.structure_label.setAlignment(Qt.AlignCenter)
        self.structure_label.setMinimumSize(420, 340)
        self.structure_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        # RDKit renders on white; keep a white canvas so bonds stay legible.
        self.structure_label.setStyleSheet(
            f"QLabel {{ background: white; border: 1px solid {theme.COLORS['border_light']}; "
            "border-radius: 4px; }"
        )
        structure_layout.addWidget(self.structure_label)
        content.addWidget(structure_box, stretch=3)

        descriptor_box = QGroupBox("分子描述符")
        descriptor_layout = QVBoxLayout(descriptor_box)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["描述符", "数值"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        descriptor_layout.addWidget(self.table)
        content.addWidget(descriptor_box, stretch=2)

        root.addLayout(content, stretch=1)

        self.message_label = QLabel("就绪。")
        self.message_label.setWordWrap(True)
        root.addWidget(self.message_label)

    def _show_example(self, smiles: str):
        self.smiles_edit.setText(smiles)
        self.render_current()

    def render_current(self):
        smiles = self.smiles_edit.text()
        try:
            mol = bridge.parse_smiles(smiles)
        except BridgeError as exc:
            self._set_error(str(exc))
            return

        try:
            png = bridge.render_png(mol)
        except Exception as exc:  # noqa: BLE001
            self._set_error(f"渲染失败：{exc}")
            return

        image = QImage()
        if not image.loadFromData(png, "PNG"):
            self._set_error("渲染失败：RDKit 输出的 PNG 无效。")
            return
        self.structure_label.setPixmap(
            QPixmap.fromImage(image).scaled(
                self.structure_label.size(),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )

        self._current_mol = mol
        rows = bridge.calc_descriptors(mol)
        self.table.setRowCount(len(rows))
        for row, (label, value) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(label))
            self.table.setItem(row, 1, QTableWidgetItem(value))

        # Remember the last successfully rendered SMILES.
        save_config({"last_smiles": smiles})

        self.message_label.setStyleSheet(theme.status_style(True))
        self.message_label.setText(
            f"正常 - 已计算 {len(rows)} 个描述符。"
            "图中为前体分子/配体，不是碳点本身。"
        )

    def _set_error(self, text: str):
        self._current_mol = None
        self.structure_label.clear()
        self.table.setRowCount(0)
        self.message_label.setStyleSheet(theme.status_style(False))
        self.message_label.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._current_mol is not None:
            self.render_current()
