"""Skinnable theme for the AIDD/CADD workbench (navy + light).

Two skins share one token palette (``SKINS``): the default deep-navy skin and
a white/light skin. Every colour used by the global QSS and by the inline
style helpers below is a token, so ``set_skin(name)`` + re-applying
``app_stylesheet()`` (and the panels' ``apply_skin()`` hooks) switches the
whole interface. No business logic in this module.
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# Palettes
# ---------------------------------------------------------------------------
# Keys shared by both skins (identical values) are repeated on purpose so each
# palette is self-contained and readable.
SKINS: dict[str, dict] = {
    "navy": {
        # base
        "bg_app": "#070D1A",
        "bg_surface": "#0B1526",
        "bg_elevated": "#111E33",
        "bg_panel": "#0F1A2E",
        "bg_input": "#0A1526",
        "bg_hover": "#16263F",
        "text_primary": "#E8EEF8",
        "text_secondary": "#9FB2CC",
        "text_muted": "#64789A",
        "primary": "#2F8BFF",
        "primary_light": "#5AC8FF",
        "primary_dark": "#1C5FCC",
        "success": "#34C759",
        "warning": "#E6B450",
        "error": "#E5484D",
        "border": "#1B2C47",
        "border_light": "#263A5A",
        # title bar (white in both skins)
        "title_bg": "#FFFFFF",
        "title_border": "#D9DEE8",
        "title_text": "#15181F",
        "title_version": "#8A94A6",
        "title_sep": "#DDE3EC",
        "title_btn_fg": "#2B3240",
        "title_btn_hover": "#EDF1F7",
        "title_btn_pressed": "#DCE3EE",
        "close_hover": "#E81123",
        "close_pressed": "#C50F1F",
        "close_fg": "#FFFFFF",
        # tooltip
        "tooltip_bg": "#12213A",
        # sidebar
        "sidebar_fg": "#B7C7DF",
        "sidebar_hover_bg": "#13233B",
        "sidebar_sel0": "#1E6FE8",
        "sidebar_sel1": "#2FA4FF",
        "sidebar_sel_border": "#3FA4FF",
        "sidebar_sel_fg": "#FFFFFF",
        # generic buttons
        "btn_bg": "#14233B",
        "btn_border": "#2A4166",
        "btn_hover_bg": "#1B2F4D",
        "btn_hover_border": "#3A5A8C",
        "btn_checked_bg": "#2E9E4F",
        "btn_checked_border": "#49D37A",
        "btn_checked_hover": "#37B85D",
        "on_primary": "#FFFFFF",
        # primary (gradient) button
        "primary_g0": "#1E78F0",
        "primary_g1": "#38B6FF",
        "primary_h0": "#2F8BFF",
        "primary_h1": "#5AC8FF",
        "primary_p0": "#1660C4",
        "primary_p1": "#2A93D6",
        "primary_border": "#3FA4FF",
        "primary_disabled_fg": "#C9DAF2",
        "primary_disabled_border": "#2A4C7C",
        # inputs
        "input_border": "#22375A",
        "input_focus_border": "#3D9BFF",
        "selection_bg": "#1E6FE8",
        # tables
        "table_alt_bg": "#0F1C31",
        "table_sel_bg": "#1C5FCC",
        "header_bg": "#12213A",
        "header_fg": "#DCE9FF",
        "group_title_fg": "#DCE9FF",
        # scrollbars
        "scroll_handle": "#22375A",
        "scroll_handle_hover": "#3D9BFF",
        # misc text
        "field_label": "#C9D8EE",
        "status_text": "#C6D4E8",
        "dim_text": "#8FB3D9",
        "warn_text": "#E6A23C",
        "ok_text": "#7BC95A",
        "metric_fg": "#9FB2CC",
        "text_success": "#5BE07F",
        "text_error": "#FF8A8A",
        "notice_bg": "#1C2A1E",
        "notice_fg": "#D8F2C8",
        "notice_border": "#3C6B3F",
        # hero banner
        "banner_border": "#2A4C8C",
        "banner_g0": "#0D2A66",
        "banner_g1": "#123F9C",
        "banner_g2": "#1B2E86",
        "banner_icon_g0": "#3FA4FF",
        "banner_icon_g1": "#2F6BFF",
        "banner_icon_border": "#6FC2FF",
        "banner_title": "#FFFFFF",
        "banner_subtitle": "#B9D0F2",
        # cards / badges
        "card_bg": "#0F1A2E",
        "card_border": "#1B2C47",
        "card_heading": "#EAF2FF",
        "badge_g0": "#3FA4FF",
        "badge_g1": "#1E6FE8",
        # hints / notes
        "hint_fg": "#6FB6FF",
        "muted_fg": "#7F93B3",
        # action bar
        "actionbar_bg": "#0B1526",
        "actionbar_border": "#1B2C47",
        # flow boxes
        "flow_bg": "#0E1E38",
        "flow_fg": "#8FD3FF",
        "flow_border": "#2F8BFF",
        "flow_arrow": "#4FA8FF",
        # check list
        "check_fg": "#D5E3F7",
        # angle pills (legacy helper)
        "angle_bg": "#111E33",
        "angle_fg": "#9FB2CC",
        "angle_border": "#263A5A",
        "angle_hover_bg": "#16263F",
        "angle_hover_fg": "#E8EEF8",
        # log / item list
        "log_bg": "#0A1526",
        "log_fg": "#C6D4E8",
        "log_border": "#1B2C47",
        "list_bg": "#0A1526",
        "list_fg": "#E8EEF8",
        "list_border": "#22375A",
        "list_sel_bg": "#1C5FCC",
        "list_sel_fg": "#FFFFFF",
        # 3D preview frame + floating tool buttons (viewer stays black)
        "preview_border": "#2E3250",
        "tool_btn_bg": "rgba(10,20,38,215)",
        "tool_btn_fg": "#E8EEF8",
        "tool_btn_border": "#2A4166",
        "tool_btn_hover_bg": "#1B2F4D",
        "tool_btn_hover_border": "#3D9BFF",
        # status dots
        "dot_ok": "#34C759",
        "dot_warn": "#E6B450",
        "dot_busy": "#5AC8FF",
        "dot_err": "#FF8A8A",
        # batch table row states
        "row_wait_fg": "#A0A4B8",
        "row_run_bg": "#1E3A5F",
        "row_run_fg": "#CFE3FF",
        "row_done_fg": "#E8EAF0",
        "row_warn_bg": "#4A3B14",
        "row_warn_fg": "#F2DC94",
        "row_fail_bg": "#4A1D1D",
        "row_fail_fg": "#FFB4B4",
        # banner decoration
        "art_nodes": ["#7C5CFF", "#3DA2FD", "#38B6FF", "#8A63FF", "#2F8BFF", "#5AC8FF"],
        "art_edge": (110, 170, 255, 105),
        "art_ring": (120, 150, 255, 60),
    },
    "light": {
        # base
        "bg_app": "#F2F5FA",
        "bg_surface": "#FFFFFF",
        "bg_elevated": "#FFFFFF",
        "bg_panel": "#FFFFFF",
        "bg_input": "#FFFFFF",
        "bg_hover": "#EAF1FB",
        "text_primary": "#1B2433",
        "text_secondary": "#4A5A73",
        "text_muted": "#8593A8",
        "primary": "#2F8BFF",
        "primary_light": "#2F8BFF",
        "primary_dark": "#1C5FCC",
        "success": "#2E9E4F",
        "warning": "#D98A00",
        "error": "#D93025",
        "border": "#D8E1EE",
        "border_light": "#C3D1E4",
        # title bar (white in both skins)
        "title_bg": "#FFFFFF",
        "title_border": "#D9DEE8",
        "title_text": "#15181F",
        "title_version": "#8A94A6",
        "title_sep": "#DDE3EC",
        "title_btn_fg": "#2B3240",
        "title_btn_hover": "#EDF1F7",
        "title_btn_pressed": "#DCE3EE",
        "close_hover": "#E81123",
        "close_pressed": "#C50F1F",
        "close_fg": "#FFFFFF",
        # tooltip
        "tooltip_bg": "#FFFFFF",
        # sidebar
        "sidebar_fg": "#3D4C63",
        "sidebar_hover_bg": "#E8F0FC",
        "sidebar_sel0": "#1E78F0",
        "sidebar_sel1": "#38B6FF",
        "sidebar_sel_border": "#2F8BFF",
        "sidebar_sel_fg": "#FFFFFF",
        # generic buttons
        "btn_bg": "#FFFFFF",
        "btn_border": "#C9D5E6",
        "btn_hover_bg": "#EAF1FB",
        "btn_hover_border": "#9DBBE6",
        "btn_checked_bg": "#2E9E4F",
        "btn_checked_border": "#49D37A",
        "btn_checked_hover": "#37B85D",
        "on_primary": "#FFFFFF",
        # primary (gradient) button
        "primary_g0": "#1E78F0",
        "primary_g1": "#38B6FF",
        "primary_h0": "#2F8BFF",
        "primary_h1": "#5AC8FF",
        "primary_p0": "#1660C4",
        "primary_p1": "#2A93D6",
        "primary_border": "#3FA4FF",
        "primary_disabled_fg": "#E3ECF8",
        "primary_disabled_border": "#9DBBE6",
        # inputs
        "input_border": "#C9D5E6",
        "input_focus_border": "#2F8BFF",
        "selection_bg": "#2F8BFF",
        # tables
        "table_alt_bg": "#F5F8FC",
        "table_sel_bg": "#DCEBFF",
        "header_bg": "#EDF3FA",
        "header_fg": "#2A3A52",
        "group_title_fg": "#1B2433",
        # scrollbars
        "scroll_handle": "#C9D5E6",
        "scroll_handle_hover": "#2F8BFF",
        # misc text
        "field_label": "#33445E",
        "status_text": "#33445E",
        "dim_text": "#5B6C85",
        "warn_text": "#B26A00",
        "ok_text": "#1E8E3E",
        "metric_fg": "#4A5A73",
        "text_success": "#1E8E3E",
        "text_error": "#C62828",
        "notice_bg": "#EAF6EC",
        "notice_fg": "#1F5A2B",
        "notice_border": "#A9D8B0",
        # hero banner
        "banner_border": "#A9C8F2",
        "banner_g0": "#EAF3FF",
        "banner_g1": "#D6E8FF",
        "banner_g2": "#E6EEFF",
        "banner_icon_g0": "#5AC8FF",
        "banner_icon_g1": "#2F8BFF",
        "banner_icon_border": "#7CC6FF",
        "banner_title": "#14315E",
        "banner_subtitle": "#35557F",
        # cards / badges
        "card_bg": "#FFFFFF",
        "card_border": "#D5DFEC",
        "card_heading": "#1B2433",
        "badge_g0": "#3FA4FF",
        "badge_g1": "#1E6FE8",
        # hints / notes
        "hint_fg": "#2B6FD6",
        "muted_fg": "#7A879C",
        # action bar
        "actionbar_bg": "#FFFFFF",
        "actionbar_border": "#D5DFEC",
        # flow boxes
        "flow_bg": "#F0F6FF",
        "flow_fg": "#1C5FCC",
        "flow_border": "#2F8BFF",
        "flow_arrow": "#2F8BFF",
        # check list
        "check_fg": "#2A3648",
        # angle pills (legacy helper)
        "angle_bg": "#EEF3FA",
        "angle_fg": "#4A5A73",
        "angle_border": "#D5DFEC",
        "angle_hover_bg": "#E3ECF8",
        "angle_hover_fg": "#1B2433",
        # log / item list
        "log_bg": "#FFFFFF",
        "log_fg": "#1B2433",
        "log_border": "#D5DFEC",
        "list_bg": "#FFFFFF",
        "list_fg": "#1B2433",
        "list_border": "#C9D5E6",
        "list_sel_bg": "#2F8BFF",
        "list_sel_fg": "#FFFFFF",
        # 3D preview frame + floating tool buttons (viewer stays black)
        "preview_border": "#C9D5E6",
        "tool_btn_bg": "rgba(10,20,38,215)",
        "tool_btn_fg": "#E8EEF8",
        "tool_btn_border": "#2A4166",
        "tool_btn_hover_bg": "#1B2F4D",
        "tool_btn_hover_border": "#3D9BFF",
        # status dots
        "dot_ok": "#2E9E4F",
        "dot_warn": "#D98A00",
        "dot_busy": "#2F8BFF",
        "dot_err": "#D93025",
        # batch table row states
        "row_wait_fg": "#7A879C",
        "row_run_bg": "#DCEBFF",
        "row_run_fg": "#14418A",
        "row_done_fg": "#1B2433",
        "row_warn_bg": "#FFF3D6",
        "row_warn_fg": "#8A5A00",
        "row_fail_bg": "#FFE3E3",
        "row_fail_fg": "#A32626",
        # banner decoration
        "art_nodes": ["#6C8CFF", "#3DA2FD", "#2F8BFF", "#8A63FF", "#2F8BFF", "#38B6FF"],
        "art_edge": (60, 120, 220, 110),
        "art_ring": (80, 130, 230, 55),
    },
}

SKIN_LABELS = {"navy": "深海军蓝（默认）", "light": "洁白浅色"}

_current = "navy"
COLORS: dict = dict(SKINS[_current])

# Lighter variants for text on dark surfaces (kept for backwards compat).
TEXT_SUCCESS = COLORS["text_success"]
TEXT_ERROR = COLORS["text_error"]
NOTICE_BG = COLORS["notice_bg"]
NOTICE_FG = COLORS["notice_fg"]
NOTICE_BORDER = COLORS["notice_border"]


def skin_names() -> list[str]:
    return list(SKINS.keys())


def skin_label(name: str) -> str:
    return SKIN_LABELS.get(name, name)


def current_skin() -> str:
    return _current


def is_light() -> bool:
    return _current == "light"


def set_skin(name: str) -> str:
    """Switch the active palette; unknown names fall back to ``navy``."""
    global _current, TEXT_SUCCESS, TEXT_ERROR, NOTICE_BG, NOTICE_FG, NOTICE_BORDER
    if name not in SKINS:
        name = "navy"
    _current = name
    pal = SKINS[name]
    COLORS.clear()
    COLORS.update(pal)
    TEXT_SUCCESS = pal["text_success"]
    TEXT_ERROR = pal["text_error"]
    NOTICE_BG = pal["notice_bg"]
    NOTICE_FG = pal["notice_fg"]
    NOTICE_BORDER = pal["notice_border"]
    return _current


def c(key: str) -> str:
    """Return a colour token of the active skin."""
    return SKINS[_current][key]


def banner_art() -> dict:
    """Colours for the decorative banner molecule network."""
    pal = SKINS[_current]
    return {"nodes": list(pal["art_nodes"]), "edge": pal["art_edge"],
            "ring": pal["art_ring"]}


# ---------------------------------------------------------------------------
# Global stylesheet
# ---------------------------------------------------------------------------
def app_stylesheet() -> str:
    """Return the global Qt stylesheet for the active skin."""
    p = SKINS[_current]
    return f"""
    QWidget {{
        background: {p['bg_app']};
        color: {p['text_primary']};
        font-family: "Microsoft YaHei", "Noto Sans SC", sans-serif;
        font-size: 13px;
    }}
    QMainWindow, QDialog {{ background: {p['bg_app']}; }}
    QToolTip {{
        background: {p['tooltip_bg']}; color: {p['text_primary']};
        border: 1px solid {p['border_light']}; padding: 4px;
    }}

    /* ---- frameless window shell + white title bar ---- */
    QWidget#resizeFrame {{ background: {p['bg_app']}; }}
    QFrame#windowBody {{ background: {p['bg_app']}; }}
    QFrame#titlebar {{
        background: {p['title_bg']};
        border-bottom: 1px solid {p['title_border']};
    }}
    QLabel#titleText {{
        color: {p['title_text']}; font-size: 12px; font-weight: 500;
    }}
    QLabel#titleVersion {{
        color: {p['title_version']}; font-size: 11px;
    }}
    QFrame#titleSep {{ background: {p['title_sep']}; border: none; }}
    QPushButton#titleHelpBtn {{
        background: transparent; color: {p['title_btn_fg']};
        border: 1px solid transparent; border-radius: 4px;
        padding: 3px 8px; font-size: 12px; min-height: 0;
    }}
    QPushButton#titleHelpBtn:hover {{ background: {p['title_btn_hover']}; }}
    QPushButton#titleHelpBtn::menu-indicator {{ image: none; width: 0; }}
    QMenu {{
        background: {p['bg_elevated']}; color: {p['text_primary']};
        border: 1px solid {p['border_light']}; padding: 4px;
    }}
    QMenu::item {{ padding: 5px 18px 5px 8px; border-radius: 4px; }}
    QMenu::item:selected {{ background: {p['selection_bg']}; color: {p['on_primary']}; }}
    QPushButton#winBtn {{
        background: transparent; color: {p['title_btn_fg']};
        border: none; border-radius: 0; padding: 0;
        font-size: 14px; min-height: 0;
    }}
    QPushButton#winBtn:hover {{ background: {p['title_btn_hover']}; }}
    QPushButton#winBtn:pressed {{ background: {p['title_btn_pressed']}; }}
    QPushButton#winClose {{
        background: transparent; color: {p['title_btn_fg']};
        border: none; border-radius: 0; padding: 0;
        font-size: 14px; min-height: 0;
    }}
    QPushButton#winClose:hover {{ background: {p['close_hover']}; color: {p['close_fg']}; }}
    QPushButton#winClose:pressed {{ background: {p['close_pressed']}; color: {p['close_fg']}; }}

    /* ---- left sidebar navigation ---- */
    QListWidget#sidebar {{
        background: {p['bg_surface']};
        border: none;
        border-right: 1px solid {p['border']};
        padding: 10px 0 10px 0;
        outline: none;
        font-size: 13px;
    }}
    QListWidget#sidebar::item {{
        color: {p['sidebar_fg']};
        padding: 11px 12px;
        margin: 3px 10px;
        border-radius: 9px;
        border: 1px solid transparent;
    }}
    QListWidget#sidebar::item:hover {{
        background: {p['sidebar_hover_bg']};
        color: {p['text_primary']};
    }}
    QListWidget#sidebar::item:selected {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {p['sidebar_sel0']}, stop:1 {p['sidebar_sel1']});
        color: {p['sidebar_sel_fg']};
        font-weight: bold;
        border: 1px solid {p['sidebar_sel_border']};
    }}

    /* ---- generic buttons ---- */
    QPushButton {{
        background: {p['btn_bg']};
        color: {p['text_primary']};
        border: 1px solid {p['btn_border']};
        border-radius: 6px;
        padding: 6px 12px;
        min-height: 20px;
    }}
    QPushButton:hover {{ background: {p['btn_hover_bg']}; border-color: {p['btn_hover_border']}; }}
    QPushButton:pressed {{ background: {p['primary_dark']}; }}
    QPushButton:disabled {{ color: {p['text_muted']}; border-color: {p['border']}; }}
    /* Toggle buttons (e.g. 字体加粗) must show a clearly checked state. */
    QPushButton:checked {{
        background: {p['btn_checked_bg']};
        color: {p['on_primary']};
        border-color: {p['btn_checked_border']};
        font-weight: bold;
    }}
    QPushButton:checked:hover {{ background: {p['btn_checked_hover']}; }}
    QPushButton#primary {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {p['primary_g0']}, stop:1 {p['primary_g1']});
        color: {p['on_primary']};
        border: 1px solid {p['primary_border']};
        border-radius: 7px;
        font-weight: bold;
    }}
    QPushButton#primary:hover {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {p['primary_h0']}, stop:1 {p['primary_h1']});
    }}
    QPushButton#primary:pressed {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {p['primary_p0']}, stop:1 {p['primary_p1']});
    }}
    QPushButton#primary:disabled {{ color: {p['primary_disabled_fg']}; border-color: {p['primary_disabled_border']}; }}

    /* ---- inputs ---- */
    QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox {{
        background: {p['bg_input']};
        color: {p['text_primary']};
        border: 1px solid {p['input_border']};
        border-radius: 6px;
        padding: 5px 8px;
        selection-background-color: {p['selection_bg']};
    }}
    QLineEdit:focus, QDoubleSpinBox:focus, QSpinBox:focus, QComboBox:focus {{
        border-color: {p['input_focus_border']};
    }}
    QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
        color: {p['text_muted']};
    }}
    QDoubleSpinBox, QSpinBox {{ min-height: 24px; text-align: center; }}
    QLineEdit {{ min-height: 24px; }}
    QComboBox QAbstractItemView {{
        background: {p['bg_elevated']};
        color: {p['text_primary']};
        border: 1px solid {p['border_light']};
        selection-background-color: {p['selection_bg']};
    }}
    QComboBox QLineEdit {{
        background: {p['bg_input']};
        color: {p['text_primary']};
        border: none;
        padding: 0px;
    }}

    /* ---- progress ---- */
    QProgressBar {{
        background: {p['bg_input']};
        color: {p['text_primary']};
        border: 1px solid {p['input_border']};
        border-radius: 6px;
        text-align: center;
        font-size: 12px;
    }}
    QProgressBar::chunk {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                    stop:0 {p['primary_g0']}, stop:1 {p['primary_g1']});
        border-radius: 5px;
    }}

    /* ---- tables ---- */
    QTableWidget, QTableView {{
        background: {p['bg_surface']};
        alternate-background-color: {p['table_alt_bg']};
        color: {p['text_primary']};
        gridline-color: {p['border']};
        border: 1px solid {p['border']};
        border-radius: 8px;
        selection-background-color: {p['table_sel_bg']};
    }}
    QHeaderView::section {{
        background: {p['header_bg']};
        color: {p['header_fg']};
        border: none;
        border-bottom: 1px solid {p['border']};
        border-right: 1px solid {p['border']};
        padding: 6px;
        font-weight: bold;
    }}
    QTableWidget::item {{ padding: 3px; }}
    QTableCornerButton::section {{ background: {p['header_bg']}; border: none; }}

    /* ---- group boxes (cards) ---- */
    QGroupBox {{
        background: {p['bg_panel']};
        border: 1px solid {p['border']};
        border-radius: 10px;
        margin-top: 0px;
        padding: 32px 12px 10px 12px;
        font-weight: bold;
        color: {p['group_title_fg']};
    }}
    QGroupBox::title {{
        subcontrol-origin: padding;
        subcontrol-position: top left;
        left: 12px;
        top: 9px;
        color: {p['group_title_fg']};
        background: transparent;
    }}

    QLabel {{ background: transparent; }}
    QCheckBox, QRadioButton {{ background: transparent; }}
    QMessageBox {{ background: {p['bg_panel']}; color: {p['text_primary']}; }}
    QScrollArea {{ background: transparent; border: none; }}
    QScrollBar:vertical {{
        background: transparent;
        width: 10px;
        margin: 2px;
    }}
    QScrollBar::handle:vertical {{
        background: {p['scroll_handle']};
        border-radius: 4px;
        min-height: 24px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {p['scroll_handle_hover']}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar:horizontal {{
        background: transparent;
        height: 10px;
        margin: 2px;
    }}
    QScrollBar::handle:horizontal {{
        background: {p['scroll_handle']};
        border-radius: 4px;
        min-width: 24px;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
    """


# ---------------------------------------------------------------------------
# Inline style helpers (all token based -> safe to re-apply on skin switch)
# ---------------------------------------------------------------------------
def notice_style() -> str:
    """Inline style for the scope/disclaimer banner."""
    return (
        f"QLabel {{ background: {c('notice_bg')}; color: {c('notice_fg')}; "
        f"border: 1px solid {c('notice_border')}; border-radius: 4px; padding: 6px; }}"
    )


def status_style(ok: bool) -> str:
    """Inline style for one-line status labels."""
    color = c("text_success") if ok else c("text_error")
    return f"QLabel {{ color: {color}; }}"


def card_title(text: str) -> str:
    """Group-box title with a subtle icon prefix (Unicode, no icon files)."""
    return text


def tool_button_style() -> str:
    """Small square floating tool buttons over the big preview (dark overlay)."""
    return (
        f"QPushButton {{ background: {c('tool_btn_bg')}; color: {c('tool_btn_fg')}; "
        f"border: 1px solid {c('tool_btn_border')}; border-radius: 5px; font-size: 15px; }}"
        f"QPushButton:hover {{ background: {c('tool_btn_hover_bg')}; border-color: {c('tool_btn_hover_border')}; }}"
    )


def angle_preset_style(checked: bool = False) -> str:
    """Pill-shaped angle preset button; blue when selected."""
    if checked:
        return (
            f"QPushButton {{ background: {c('primary')}; color: {c('on_primary')}; "
            f"border: 1px solid {c('primary')}; border-radius: 12px; "
            "padding: 3px 12px; font-weight: bold; }"
        )
    return (
        f"QPushButton {{ background: {c('angle_bg')}; color: {c('angle_fg')}; "
        f"border: 1px solid {c('angle_border')}; border-radius: 12px; padding: 3px 12px; }}"
        f"QPushButton:hover {{ background: {c('angle_hover_bg')}; color: {c('angle_hover_fg')}; }}"
    )


def metric_style() -> str:
    """Top metric bar labels (label + value pairs)."""
    return f"QLabel {{ color: {c('metric_fg')}; font-size: 12px; }}"


AXIS_COLOURS = {"X": "#F0524B", "Y": "#4FD07A", "Z": "#3D9BFF"}


# --- Components for the navy/light card layout ----------------------------

def banner_style() -> str:
    """Gradient hero banner at the top of the generation / MD pages."""
    return (
        f"QFrame#banner {{ border-radius: 14px; border: 1px solid {c('banner_border')}; "
        "background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
        f"stop:0 {c('banner_g0')}, stop:0.45 {c('banner_g1')}, stop:1 {c('banner_g2')}); }}"
    )


def banner_icon_style() -> str:
    return (
        "QLabel { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
        f"stop:0 {c('banner_icon_g0')}, stop:1 {c('banner_icon_g1')}); border-radius: 23px; "
        f"border: 1px solid {c('banner_icon_border')}; font-size: 24px; }}"
    )


def banner_title_style() -> str:
    return (f"QLabel {{ color: {c('banner_title')}; font-size: 22px; font-weight: bold; "
            "letter-spacing: 1px; }")


def banner_subtitle_style() -> str:
    return f"QLabel {{ color: {c('banner_subtitle')}; font-size: 12px; }}"


def card_style() -> str:
    """Card used by the numbered setting cards."""
    return (
        f"QFrame#card {{ background: {c('card_bg')}; border: 1px solid {c('card_border')}; "
        "border-radius: 10px; }"
    )


def badge_style() -> str:
    """Circular blue number badge (① ② ③ / ⚙)."""
    return (
        "QLabel { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
        f"stop:0 {c('badge_g0')}, stop:1 {c('badge_g1')}); color: {c('on_primary')}; "
        "border-radius: 12px; font-size: 13px; font-weight: bold; }"
    )


def card_heading_style() -> str:
    return f"QLabel {{ color: {c('card_heading')}; font-size: 14px; font-weight: bold; }}"


def hint_style() -> str:
    """Blue info hint line (ⓘ ...)."""
    return f"QLabel {{ color: {c('hint_fg')}; font-size: 11px; }}"


def muted_note_style() -> str:
    return f"QLabel {{ color: {c('muted_fg')}; font-size: 11px; }}"


def actionbar_style() -> str:
    """Bottom action bar (status dot + reset + primary run button)."""
    return (
        f"QFrame#actionbar {{ background: {c('actionbar_bg')}; border: 1px solid {c('actionbar_border')}; "
        "border-radius: 10px; }"
    )


def flow_box_style(compact: bool = False) -> str:
    """Small .pt / .pdb box in the generation notes diagram.

    ``compact`` shrinks padding/font for 3-step flows in the narrower MD column.
    """
    pad = "5px 8px" if compact else "8px 12px"
    size = "12px" if compact else "13px"
    return (
        f"QLabel {{ background: {c('flow_bg')}; color: {c('flow_fg')}; "
        f"border: 1.5px solid {c('flow_border')}; border-radius: 8px; "
        f"font-size: {size}; font-weight: bold; padding: {pad}; }}"
    )


def flow_arrow_style() -> str:
    return f"QLabel {{ color: {c('flow_arrow')}; font-size: 14px; font-weight: bold; }}"


def check_style() -> str:
    return f"QLabel {{ color: {c('check_fg')}; font-size: 12px; }}"


# --- Helpers for panel widgets that used to carry inline hex colours ------

def field_label_style() -> str:
    """Form field labels (label text left of an input)."""
    return f"QLabel {{ color: {c('field_label')}; font-size: 12px; }}"


def checkbox_style() -> str:
    return f"QCheckBox {{ color: {c('field_label')}; font-size: 12px; }}"


def check_tick_style() -> str:
    """Green check mark in the notes card."""
    return f"QLabel {{ color: {c('dot_ok')}; font-size: 13px; font-weight: bold; }}"


def status_text_style() -> str:
    """Status line inside the bottom action bar."""
    return f"QLabel {{ color: {c('status_text')}; }}"


def dim_label_style() -> str:
    """Small muted helper text (11 px)."""
    return f"QLabel {{ color: {c('dim_text')}; font-size: 11px; }}"


def dim_label_plain_style() -> str:
    """Muted helper text at normal size (e.g. 状态 line in docking/batch)."""
    return f"QLabel {{ color: {c('dim_text')}; }}"


def dot_style(kind: str) -> str:
    """Status dot colour by semantic kind: ok / warn / busy / err."""
    key = {"ok": "dot_ok", "warn": "dot_warn", "busy": "dot_busy",
           "err": "dot_err"}.get(kind, "dot_ok")
    return f"QLabel {{ color: {c(key)}; font-size: 15px; }}"


def log_style() -> str:
    """Read-only run log box on the MD page."""
    return (
        f"QPlainTextEdit {{ background: {c('log_bg')}; color: {c('log_fg')}; "
        f"border: 1px solid {c('log_border')}; border-radius: 8px; padding: 6px; "
        "font-size: 12px; }"
    )


def item_list_style() -> str:
    """Object list on the batch page."""
    return (
        f"QListWidget {{ background: {c('list_bg')}; color: {c('list_fg')}; "
        f"border: 1px solid {c('list_border')}; border-radius: 6px; }}"
        "QListWidget::item { padding: 3px 4px; }"
        f"QListWidget::item:selected {{ background: {c('list_sel_bg')}; color: {c('list_sel_fg')}; }}"
    )


def preview_frame_style() -> str:
    """Dark frame that hosts the 3Dmol viewer (viewer itself stays black)."""
    return (
        f"QFrame {{ background: #05070C; border: 1px solid {c('preview_border')}; "
        "border-radius: 8px; }"
    )


def row_palette(state: str):
    """(background, foreground) hex colours for a batch table row state."""
    table = {
        "waiting": (None, c("row_wait_fg")),
        "running": (c("row_run_bg"), c("row_run_fg")),
        "done": (None, c("row_done_fg")),
        "warn": (c("row_warn_bg"), c("row_warn_fg")),
        "failed": (c("row_fail_bg"), c("row_fail_fg")),
    }
    return table.get(state, (None, None))


def scan_colour(skipped: bool, n: int) -> str:
    """Colour of the batch scan-result label."""
    if skipped:
        return c("warn_text")
    return c("ok_text") if n else c("dim_text")


# --- Skin-switch plumbing for the panels -----------------------------------

def style_widget(hooks: list, widget, fn, *args) -> None:
    """Apply ``fn(*args)`` to ``widget`` now and register it for re-apply."""
    hooks.append(lambda: widget.setStyleSheet(fn(*args)))
    widget.setStyleSheet(fn(*args))


def apply_hooks(hooks: list) -> None:
    """Re-run all registered style hooks (after the skin changed)."""
    for hook in hooks:
        try:
            hook()
        except RuntimeError:  # underlying C++ widget already deleted
            pass
