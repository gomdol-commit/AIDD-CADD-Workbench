# -*- coding: utf-8 -*-
"""Application shell pieces for the navy card UI (2026-12-22 rework).

* WindowTitleBar — self-drawn WHITE title bar for the frameless main window:
  app icon + title + version chip on the left, 帮助 + min/max/close on the
  right (replaces the dark in-app top bar).
* ResizeFrame   — outer 5 px frame that gives a frameless window edge/corner
  resizing via QWindow.startSystemResize.
* SideBar       — left navigation list (blue gradient highlight).
* NavTabs       — SideBar + QStackedWidget; keeps the QTabWidget-style API
                  (count / tabText / isTabEnabled / setCurrentIndex /
                  currentIndex / addTab) so existing code + selftest work.
* BannerArt     — decorative molecule graphic for the hero banner.
"""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import theme


class WindowTitleBar(QFrame):
    """White title bar drawn by the app (window is frameless).

    Left : app icon + title + vX.Y.Z chip.
    Right: 🎨 换肤 ❓ 帮助 | — ☐ ✕  (dragging / double-click handled here).
    """

    help_clicked = Signal()
    skin_selected = Signal(str)
    minimize_clicked = Signal()
    maximize_clicked = Signal()
    close_clicked = Signal()

    def __init__(self, title: str, version: str,
                 icon_path: Path | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName("titlebar")
        self.setFixedHeight(36)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 0, 0)
        row.setSpacing(8)

        self.logo = QLabel()
        self.logo.setFixedSize(18, 18)
        self.logo.setAttribute(Qt.WA_TransparentForMouseEvents)
        if icon_path and Path(icon_path).is_file():
            pm = QPixmap(str(icon_path))
            if not pm.isNull():
                self.logo.setPixmap(pm.scaled(18, 18, Qt.KeepAspectRatio,
                                              Qt.SmoothTransformation))
        row.addWidget(self.logo)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("titleText")
        self.title_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.title_label)

        self.version_label = QLabel(f"v{version}")
        self.version_label.setObjectName("titleVersion")
        self.version_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(self.version_label)
        row.addStretch(1)

        # 🎨 换肤: drop-down menu with the available skins (active one marked ✓)
        self.skin_btn = QPushButton("🎨 换肤")
        self.skin_btn.setObjectName("titleHelpBtn")
        self.skin_btn.setCursor(Qt.PointingHandCursor)
        self.skin_btn.setToolTip("切换界面皮肤（深海军蓝 / 洁白浅色）")
        self.skin_menu = QMenu(self.skin_btn)
        self._skin_actions: dict = {}
        for name in theme.skin_names():
            act = self.skin_menu.addAction(theme.skin_label(name))
            act.setData(name)
            act.triggered.connect(
                lambda _checked=False, n=name: self.skin_selected.emit(n))
            self._skin_actions[name] = act
        self.skin_btn.setMenu(self.skin_menu)
        row.addWidget(self.skin_btn)

        self.help_btn = QPushButton("❓ 帮助")
        self.help_btn.setObjectName("titleHelpBtn")
        self.help_btn.setCursor(Qt.PointingHandCursor)
        self.help_btn.clicked.connect(self.help_clicked.emit)
        row.addWidget(self.help_btn)

        sep = QFrame()
        sep.setObjectName("titleSep")
        sep.setFixedSize(1, 18)
        row.addWidget(sep)

        self.min_btn = QPushButton("—")
        self.min_btn.setObjectName("winBtn")
        self.min_btn.setFixedSize(44, 34)
        self.min_btn.setToolTip("最小化")
        self.min_btn.clicked.connect(self.minimize_clicked.emit)
        row.addWidget(self.min_btn)

        self.max_btn = QPushButton("☐")
        self.max_btn.setObjectName("winBtn")
        self.max_btn.setFixedSize(44, 34)
        self.max_btn.setToolTip("最大化")
        self.max_btn.clicked.connect(self.maximize_clicked.emit)
        row.addWidget(self.max_btn)

        self.close_btn = QPushButton("✕")
        self.close_btn.setObjectName("winClose")
        self.close_btn.setFixedSize(44, 34)
        self.close_btn.setToolTip("关闭")
        self.close_btn.clicked.connect(self.close_clicked.emit)
        row.addWidget(self.close_btn)

    def set_maximized(self, maximized: bool):
        self.max_btn.setText("❐" if maximized else "☐")
        self.max_btn.setToolTip("还原" if maximized else "最大化")

    def set_skin_checked(self, name: str):
        """Mark the active skin in the menu (✓ prefix, independent of QSS)."""
        for key, act in self._skin_actions.items():
            act.setText(("✓ " if key == name else "   ") + theme.skin_label(key))

    # -- drag / double-click on the empty bar area ----------------------
    def mousePressEvent(self, event):  # noqa: N802 - Qt naming
        if event.button() == Qt.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None and not self.window().isMaximized():
                handle.startSystemMove()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):  # noqa: N802 - Qt naming
        if event.button() == Qt.LeftButton:
            self.maximize_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ResizeFrame(QWidget):
    """Outer frame of the frameless window: 5 px border for edge resizing."""

    MARGIN = 5

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("resizeFrame")
        self.setMouseTracking(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(self.MARGIN, self.MARGIN, self.MARGIN, self.MARGIN)
        lay.setSpacing(0)
        self.body = QFrame()
        self.body.setObjectName("windowBody")
        lay.addWidget(self.body)

    def set_border(self, enabled: bool):
        m = self.MARGIN if enabled else 0
        self.layout().setContentsMargins(m, m, m, m)
        self.setMouseTracking(enabled)

    def _margin(self) -> int:
        win = self.window()
        return 0 if (win is None or win.isMaximized() or win.isFullScreen()) else self.MARGIN

    def _edges_at(self, pos) -> Qt.Edges:
        m = self._margin()
        edges = Qt.Edges(0)
        if m <= 0:
            return edges
        w, h = self.width(), self.height()
        if pos.x() <= m:
            edges |= Qt.LeftEdge
        if pos.x() >= w - m:
            edges |= Qt.RightEdge
        if pos.y() <= m:
            edges |= Qt.TopEdge
        if pos.y() >= h - m:
            edges |= Qt.BottomEdge
        return edges

    @staticmethod
    def _cursor_for(edges: Qt.Edges) -> Qt.CursorShape:
        left = bool(edges & Qt.LeftEdge)
        right = bool(edges & Qt.RightEdge)
        top = bool(edges & Qt.TopEdge)
        bottom = bool(edges & Qt.BottomEdge)
        if (left and top) or (right and bottom):
            return Qt.SizeFDiagCursor
        if (right and top) or (left and bottom):
            return Qt.SizeBDiagCursor
        if left or right:
            return Qt.SizeHorCursor
        if top or bottom:
            return Qt.SizeVerCursor
        return Qt.ArrowCursor

    def mouseMoveEvent(self, event):  # noqa: N802 - Qt naming
        self.setCursor(self._cursor_for(self._edges_at(event.position().toPoint())))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):  # noqa: N802 - Qt naming
        self.unsetCursor()
        super().leaveEvent(event)

    def mousePressEvent(self, event):  # noqa: N802 - Qt naming
        if event.button() == Qt.LeftButton:
            edges = self._edges_at(event.position().toPoint())
            handle = self.window().windowHandle()
            if edges and handle is not None:
                handle.startSystemResize(edges)
                event.accept()
                return
        super().mousePressEvent(event)


class SideBar(QListWidget):
    """Left navigation list; one row per page."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(172)
        self.setFocusPolicy(Qt.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setSelectionMode(QListWidget.SingleSelection)

    def add_item(self, display_text: str):
        item = QListWidgetItem(display_text)
        item.setSizeHint(QSize(0, 42))
        self.addItem(item)


class NavTabs(QWidget):
    """Sidebar + stacked pages exposing the QTabWidget-style API."""

    currentChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sidebar = SideBar()
        self.stack = QStackedWidget()
        lay.addWidget(self.sidebar)
        lay.addWidget(self.stack, 1)
        self.sidebar.currentRowChanged.connect(self._on_row)
        self._labels: list[str] = []
        self._enabled: list[bool] = []

    # -- QTabWidget-compatible API --------------------------------------
    def addTab(self, widget, text: str, glyph: str = ""):
        self._labels.append(text)
        self._enabled.append(True)
        self.sidebar.add_item(f"{glyph}   {text}" if glyph else text)
        self.stack.addWidget(widget)
        if self.sidebar.count() == 1:
            self.sidebar.setCurrentRow(0)
            self.stack.setCurrentIndex(0)

    def count(self) -> int:
        return len(self._labels)

    def tabText(self, index: int) -> str:
        return self._labels[index] if 0 <= index < len(self._labels) else ""

    def isTabEnabled(self, index: int) -> bool:
        return bool(self._enabled[index]) if 0 <= index < len(self._enabled) else False

    def setTabEnabled(self, index: int, on: bool):
        if not (0 <= index < len(self._enabled)):
            return
        self._enabled[index] = bool(on)
        item = self.sidebar.item(index)
        if item is not None:
            flags = item.flags()
            item.setFlags(flags | Qt.ItemIsEnabled if on else flags & ~Qt.ItemIsEnabled)

    def currentIndex(self) -> int:
        return self.stack.currentIndex()

    def setCurrentIndex(self, index: int):
        if 0 <= index < self.sidebar.count():
            self.sidebar.setCurrentRow(index)
            self.stack.setCurrentIndex(index)

    # -- internals ------------------------------------------------------
    def _on_row(self, row: int):
        if row < 0:
            return
        self.stack.setCurrentIndex(row)
        self.currentChanged.emit(row)


class BannerArt(QWidget):
    """Decorative glowing molecule network on the right of the hero banner."""

    NODE_POS = [
        (28, 54, 9),
        (62, 26, 12),
        (100, 48, 8),
        (136, 18, 11),
        (168, 50, 13),
        (204, 24, 7),
    ]
    EDGES = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (1, 4), (0, 2), (2, 4)]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(232, 74)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        art = theme.banner_art()
        nodes = [(x, y, r, colour)
                 for (x, y, r), colour in zip(self.NODE_POS, art["nodes"])]
        # connecting bonds
        er, eg, eb, ea = art["edge"]
        painter.setPen(QPen(QColor(er, eg, eb, ea), 1.6))
        for a, b in self.EDGES:
            x1, y1 = nodes[a][0], nodes[a][1]
            x2, y2 = nodes[b][0], nodes[b][1]
            painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
        # faint hexagon ring in the background
        rr, rg, rb, ra = art["ring"]
        ring_pen = QPen(QColor(rr, rg, rb, ra), 1.2)
        painter.setPen(ring_pen)
        for cx, cy, rad in ((118, 38, 34), (186, 36, 26)):
            pts = [QPointF(cx + rad * math.cos(math.radians(60 * k - 30)),
                           cy + rad * math.sin(math.radians(60 * k - 30)))
                   for k in range(6)]
            for k in range(6):
                painter.drawLine(pts[k], pts[(k + 1) % 6])
        # glowing nodes
        for x, y, r, colour in nodes:
            glow = QRadialGradient(QPointF(x, y), r * 2.8)
            c = QColor(colour)
            c.setAlpha(130)
            glow.setColorAt(0.0, c)
            glow.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(QPointF(x, y), r * 2.8, r * 2.8)
            painter.setBrush(QColor(colour))
            painter.drawEllipse(QPointF(x, y), r, r)
        painter.end()
