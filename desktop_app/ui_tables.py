# -*- coding: utf-8 -*-
"""Shared table helpers: click-to-sort headers, copy (TSV) and CSV export.

``install_table_tools(table, sortable=True, csv_name="...")`` attaches a
``TableTools`` object to any QTableWidget:

* click a header cell to sort asc/desc (numeric-aware; blank cells last);
  sorting can be disabled while a worker is filling rows by index;
* Ctrl+C / right-click menu: copy selected cells, current row, or the whole
  table (tab separated, ready to paste into Excel);
* right-click → 导出为 CSV… (UTF-8 with BOM so Excel opens Chinese correctly).

No new dependencies — pure PySide6 + stdlib.
"""
from __future__ import annotations

import csv
from pathlib import Path

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QCursor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QMenu,
    QMessageBox,
    QTableWidget,
    QToolTip,
)

_BLANK_TEXTS = {"", "-", "—", "–"}


class TableTools(QObject):
    """Sorting / copying / CSV export for one QTableWidget."""

    def __init__(self, table: QTableWidget, *, sortable: bool = True,
                 csv_name: str = "table.csv", parent=None):
        super().__init__(parent or table)
        self.table = table
        self.sortable = bool(sortable)
        self.sort_enabled = bool(sortable)
        self.csv_name = str(csv_name or "table.csv")
        self._sort_col = -1
        self._sort_desc = False
        self._snapshot: list[list] | None = None

        header = table.horizontalHeader()
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self._on_header_clicked)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(self._on_context_menu)
        self._copy_sc = QShortcut(QKeySequence.Copy, table)
        self._copy_sc.setContext(Qt.WidgetWithChildrenShortcut)
        self._copy_sc.activated.connect(self.copy_selection)
        table._aidd_tools = self  # keep the helper alive / discoverable

    # -- sorting ---------------------------------------------------------
    def set_sorting_enabled(self, enabled: bool) -> None:
        """Panels disable sorting while a worker fills rows by index."""
        self.sort_enabled = bool(enabled) and self.sortable
        if not self.sort_enabled:
            self.reset_sort_state()

    def reset_sort_state(self) -> None:
        """Forget the snapshot / sort indicator (call before refilling)."""
        self._sort_col = -1
        self._sort_desc = False
        self._snapshot = None
        try:
            self.table.horizontalHeader().setSortIndicatorShown(False)
        except RuntimeError:
            pass

    @staticmethod
    def _cell_key(text: str) -> tuple[int, float, str]:
        """(kind, number, text) — kind 0 numeric, 1 text, 2 blank."""
        t = str(text or "").strip()
        if t in _BLANK_TEXTS:
            return (2, 0.0, "")
        cleaned = t.replace(",", "").replace("Å", "").replace("kcal/mol", "").strip()
        try:
            return (0, float(cleaned), "")
        except ValueError:
            pass
        try:
            tok = cleaned.split()[0]
            return (0, float(tok), t.lower())
        except (ValueError, IndexError):
            return (1, 0.0, t.lower())

    def _on_header_clicked(self, col: int) -> None:
        if not self.sort_enabled:
            return
        if self._sort_col == col:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col = col
            self._sort_desc = False
        self._sort_by(col, self._sort_desc)
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSortIndicator(col, Qt.DescendingOrder if self._sort_desc
                                else Qt.AscendingOrder)

    def _sort_by(self, col: int, desc: bool) -> None:
        table = self.table
        n_rows, n_cols = table.rowCount(), table.columnCount()
        if n_rows <= 1:
            return
        if self._snapshot is None:
            # Remember the original row order so "取消排序" can restore it.
            self._snapshot = [
                [(table.item(r, c).clone() if table.item(r, c) is not None else None)
                 for c in range(n_cols)]
                for r in range(n_rows)
            ]
        rows: list[tuple[tuple, list]] = []
        for r in range(n_rows):
            items = [table.takeItem(r, c) for c in range(n_cols)]
            it = items[col] if col < len(items) else None
            rows.append((self._cell_key(it.text() if it is not None else ""), items))
        non_blank = [p for p in rows if p[0][0] != 2]
        blanks = [p for p in rows if p[0][0] == 2]
        non_blank.sort(key=lambda p: p[0], reverse=desc)
        ordered = non_blank + blanks
        table.setRowCount(0)
        table.setRowCount(len(ordered))
        for r, (_key, items) in enumerate(ordered):
            for c, it in enumerate(items):
                if it is not None:
                    table.setItem(r, c, it)

    def reset_sort(self) -> None:
        """Restore the row order captured before the first sort."""
        if self._snapshot is None:
            self.reset_sort_state()
            return
        table = self.table
        table.setRowCount(0)
        table.setRowCount(len(self._snapshot))
        for r, row_items in enumerate(self._snapshot):
            for c, it in enumerate(row_items):
                if it is not None:
                    table.setItem(r, c, it.clone())
        self._snapshot = None
        self._sort_col = -1
        self._sort_desc = False
        table.horizontalHeader().setSortIndicatorShown(False)

    # -- copying ---------------------------------------------------------
    def _flash(self, text: str) -> None:
        try:
            QToolTip.showText(QCursor.pos(), text, self.table, msecShowTime=1200)
        except RuntimeError:
            pass

    def _row_cells(self, row: int) -> list[str]:
        out = []
        for c in range(self.table.columnCount()):
            it = self.table.item(row, c)
            out.append(it.text() if it is not None else "")
        return out

    def _headers(self) -> list[str]:
        out = []
        for c in range(self.table.columnCount()):
            h = self.table.horizontalHeaderItem(c)
            out.append(h.text() if h is not None else "")
        return out

    def _selected_rows_cols(self) -> tuple[list[int], list[int]]:
        table = self.table
        model = table.selectionModel()
        idxs = model.selectedIndexes() if model is not None else []
        if idxs:
            return (sorted({i.row() for i in idxs}),
                    sorted({i.column() for i in idxs}))
        it = table.currentItem()
        if it is not None:
            return ([it.row()], [it.column()])
        return ([], [])

    def copy_selection(self) -> None:
        rows, cols = self._selected_rows_cols()
        if not rows or not cols:
            return
        lines = []
        for r in rows:
            cells = []
            for c in cols:
                it = self.table.item(r, c)
                cells.append(it.text() if it is not None else "")
            lines.append("\t".join(cells))
        QApplication.clipboard().setText("\n".join(lines))
        self._flash("已复制到剪贴板")

    def copy_current_row(self) -> None:
        rows, _cols = self._selected_rows_cols()
        if not rows:
            return
        QApplication.clipboard().setText("\t".join(self._row_cells(rows[0])))
        self._flash("已复制整行")

    def copy_all(self) -> None:
        lines = ["\t".join(self._headers())]
        for r in range(self.table.rowCount()):
            lines.append("\t".join(self._row_cells(r)))
        QApplication.clipboard().setText("\n".join(lines))
        self._flash("已复制全部内容")

    # -- CSV export ------------------------------------------------------
    def export_csv(self) -> str:
        from app_config import browse_start, remember_dir
        start = str(Path(browse_start()) / self.csv_name)
        path, _ = QFileDialog.getSaveFileName(
            self.table, "导出表格为 CSV", start, "CSV 文件 (*.csv)")
        if not path:
            return ""
        if not path.lower().endswith(".csv"):
            path += ".csv"
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.writer(fh)
                writer.writerow(self._headers())
                for r in range(self.table.rowCount()):
                    writer.writerow(self._row_cells(r))
        except OSError as exc:
            QMessageBox.warning(self.table, "导出 CSV", f"写入失败：{exc}")
            return ""
        remember_dir(path)
        QMessageBox.information(self.table, "导出 CSV", f"已导出：\n{path}")
        return path

    # -- context menu ----------------------------------------------------
    def _on_context_menu(self, pos) -> None:
        table = self.table
        menu = QMenu(table)
        rows, _cols = self._selected_rows_cols()
        has_sel = bool(rows)
        act_copy = menu.addAction("复制所选（制表符分隔）\tCtrl+C")
        act_copy.setEnabled(has_sel)
        act_row = menu.addAction("复制整行")
        act_row.setEnabled(has_sel)
        menu.addSeparator()
        act_all = menu.addAction("复制全部（含表头）")
        act_all.setEnabled(table.rowCount() > 0)
        act_csv = menu.addAction("导出为 CSV…")
        act_csv.setEnabled(table.rowCount() > 0)
        act_unsort = None
        if self.sortable:
            menu.addSeparator()
            act_unsort = menu.addAction("取消排序（恢复原始顺序）")
            act_unsort.setEnabled(self._sort_col >= 0)
        chosen = menu.exec(table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_copy:
            self.copy_selection()
        elif chosen is act_row:
            self.copy_current_row()
        elif chosen is act_all:
            self.copy_all()
        elif chosen is act_csv:
            self.export_csv()
        elif act_unsort is not None and chosen is act_unsort:
            self.reset_sort()


def install_table_tools(table: QTableWidget, *, sortable: bool = True,
                        csv_name: str = "table.csv") -> TableTools:
    """Attach :class:`TableTools` to ``table`` and return it."""
    return TableTools(table, sortable=sortable, csv_name=csv_name)
