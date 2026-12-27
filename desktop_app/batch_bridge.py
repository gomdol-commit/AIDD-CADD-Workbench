# -*- coding: utf-8 -*-
"""Batch docking helpers: root-directory scanning, batch Excel workbook and
summary bar chart. Pure functions, no Qt imports — unit-testable headless.

Two batch modes:
  * multi_ligand  — one protein  × many ligands  (root subfolder = ligand)
  * multi_protein — one ligand   × many proteins (root subfolder = protein)

The root directory holds one immediate subfolder per object; the subfolder
name is the object name shown in Excel and figures. Nothing here touches the
input directories: every product goes under the user-chosen output dir.
"""
from __future__ import annotations

import time
import zipfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

MODE_MULTI_LIGAND = "multi_ligand"
MODE_MULTI_PROTEIN = "multi_protein"

LIGAND_EXTS = {".sdf", ".mol", ".mol2", ".pdb", ".pdbqt"}
PROTEIN_EXTS = {".pdb"}

MODE_LABELS = {
    MODE_MULTI_LIGAND: "单蛋白 × 多配体（1 个蛋白，筛多个药物）",
    MODE_MULTI_PROTEIN: "单配体 × 多蛋白（1 个药物，试多个蛋白）",
}


def mode_exts(mode: str) -> set[str]:
    return LIGAND_EXTS if mode == MODE_MULTI_LIGAND else PROTEIN_EXTS


def safe_name(name: str) -> str:
    """Make a folder/file-name-safe token out of a user-supplied object name."""
    bad = '<>:"/\\|?*'
    cleaned = "".join("_" if ch in bad else ch for ch in str(name)).strip(" .")
    return cleaned or "batch"


def scan_root(root_dir: str | Path, mode: str) -> dict:
    """Scan immediate subfolders of ``root_dir`` for batch objects.

    Rules (settled with the user):
      * only one level of subfolders; loose files in the root are ignored
        and reported in ``ignored_root_files``;
      * the subfolder name is the object name;
      * files matching the mode's extensions directly inside the subfolder
        are candidates; none -> ``skipped``; several -> prefer the one whose
        stem equals the folder name, else the first by name (warning set).
    """
    root = Path(root_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"根目录不存在：{root_dir}")
    exts = mode_exts(mode)
    result = {
        "root": str(root),
        "mode": mode,
        "items": [],
        "skipped": [],
        "ignored_root_files": [],
    }
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        raise RuntimeError(f"无法读取根目录：{exc}") from exc
    for entry in entries:
        if entry.is_file():
            result["ignored_root_files"].append(entry.name)
            continue
        if not entry.is_dir():
            continue
        try:
            files = sorted(
                (p for p in entry.iterdir()
                 if p.is_file() and p.suffix.lower() in exts),
                key=lambda p: p.name.lower(),
            )
        except OSError as exc:
            result["skipped"].append(
                {"name": entry.name, "reason": f"无法读取文件夹：{exc}"})
            continue
        if not files:
            result["skipped"].append(
                {"name": entry.name, "reason": "未找到匹配文件"})
            continue
        chosen, warning = files[0], ""
        if len(files) > 1:
            same = [p for p in files if p.stem.lower() == entry.name.lower()]
            chosen = same[0] if same else files[0]
            warning = f"发现 {len(files)} 个候选文件，已选 {chosen.name}"
        result["items"].append({
            "name": entry.name,
            "folder": str(entry),
            "file": str(chosen),
            "candidates": [p.name for p in files],
            "warning": warning,
        })
    return result


def is_same_or_inside(path: str | Path, parent: str | Path) -> bool:
    """True when ``path`` equals ``parent`` or lies inside it."""
    try:
        Path(path).resolve().relative_to(Path(parent).resolve())
        return True
    except (ValueError, OSError):
        return False


def make_batch_dir(out_dir: str | Path, single_name: str) -> Path:
    """Create ``<out_dir>/批量对接_<单对象名>_<YYYYMMDD_HHMMSS>/`` (unique)."""
    base = Path(out_dir)
    base.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    stem = f"批量对接_{safe_name(single_name)}_{stamp}"
    candidate = base / stem
    n = 2
    while candidate.exists():
        candidate = base / f"{stem}_{n}"
        n += 1
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


# ---------------------------------------------------------------------------
# Batch Excel workbook (pure stdlib, three sheets)
# ---------------------------------------------------------------------------

def _col_letter(idx: int) -> str:
    name = ""
    while idx >= 0:
        name = chr(65 + idx % 26) + name
        idx = idx // 26 - 1
    return name


def _cell_xml(ref: str, value, style: int = 0) -> str:
    s_attr = f' s="{style}"' if style else ""
    if value is None or value == "":
        return f'<c r="{ref}"{s_attr}/>'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value != value:  # NaN
            return f'<c r="{ref}"{s_attr}/>'
        num = int(value) if float(value).is_integer() else round(float(value), 4)
        return f'<c r="{ref}"{s_attr}><v>{num}</v></c>'
    text = escape(str(value))
    return f'<c r="{ref}"{s_attr} t="inlineStr"><is><t>{text}</t></is></c>'


def _sheet_xml(rows, *, cols=None, header_style=None, best_rows=None,
               freeze_header=False) -> str:
    """rows: list of lists (row 1 = first row). ``best_rows`` are 0-based
    data-row indexes that get the highlight style (all cells)."""
    header_style = header_style or {}
    best_rows = best_rows or set()
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">']
    if freeze_header:
        parts.append(
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
            'state="frozen"/></sheetView></sheetViews>')
    if cols:
        col_xml = "".join(
            f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
            for i, w in enumerate(cols))
        parts.append(f"<cols>{col_xml}</cols>")
    row_xml = []
    for rn, row in enumerate(rows, start=1):
        cells = []
        for cn, value in enumerate(row):
            style = 0
            if rn - 1 in header_style:
                style = header_style[rn - 1]
            if (rn - 2) in best_rows and style == 0:
                style = 2
            cells.append(_cell_xml(f"{_col_letter(cn)}{rn}", value, style))
        row_xml.append(f'<row r="{rn}">{"".join(cells)}</row>')
    parts.append("<sheetData>" + "".join(row_xml) + "</sheetData>")
    parts.append("</worksheet>")
    return "".join(parts)


def _write_workbook(path: Path, sheets: list[dict]) -> None:
    """Write a minimal valid .xlsx from sheet descriptors."""
    n = len(sheets)
    sheet_overrides = "".join(
        f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.worksheet+xml"/>'
        for i in range(n))
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + sheet_overrides +
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    sheet_tags = "".join(
        f'<sheet name="{escape(s["name"])}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
        for i, s in enumerate(sheets))
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets>{sheet_tags}</sheets></workbook>'
    )
    rels = "".join(
        f'<Relationship Id="rId{i + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        f'Target="worksheets/sheet{i + 1}.xml"/>'
        for i in range(n))
    rels += (
        f'<Relationship Id="rId{n + 1}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + rels + '</Relationships>'
    )
    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="2">'
        '<font><sz val="11"/><name val="Calibri"/></font>'
        '<font><b/><sz val="11"/><name val="Calibri"/></font>'
        '</fonts>'
        '<fills count="4">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFD9E1F2"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFC6EFCE"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="3">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '<xf numFmtId="0" fontId="1" fillId="3" borderId="0" xfId="0" applyFont="1" applyFill="1"/>'
        '</cellXfs>'
        '</styleSheet>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/styles.xml", styles)
        for i, s in enumerate(sheets):
            zf.writestr(f"xl/worksheets/sheet{i + 1}.xml", _sheet_xml(
                s["rows"], cols=s.get("cols"),
                header_style=s.get("header_style"),
                best_rows=s.get("best_rows"),
                freeze_header=s.get("freeze_header", False)))


def write_batch_xlsx(
    out_path: str | Path,
    *,
    mode: str,
    single_file: str,
    root_dir: str,
    batch_dir: str,
    rows: list[dict],
    params: dict,
    single_name: str = "",
    log=print,
) -> str:
    """Write the batch workbook: 汇总 / 明细 / 说明.

    ``rows`` are already in final order (successful rows sorted by affinity
    ascending, failures last) with ``rank`` set for successful rows.
    Every row also carries a 「配对」 label ``<单对象名> × <对象名>`` so the
    workbook never reads as ligand-vs-ligand.
    """
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ok_rows = [r for r in rows if r.get("ok")]
    n_fail = len(rows) - len(ok_rows)
    single_label = str(single_name).strip() or Path(str(single_file)).stem

    def pair_of(row: dict) -> str:
        name = str(row.get("name", ""))
        return f"{single_label} × {name}" if single_label else name

    # ---- Sheet 1: 汇总 ----
    summary_header = [
        "序号", "配对", "对象", "最佳结合能 (kcal/mol)", "LE", "重原子数",
        "MW", "cLogP", "TPSA", "QED", "类药性",
        "RMSD l.b. (Å)", "RMSD u.b. (Å)", "PLIP 接触数", "状态", "相互作用图",
    ]
    summary = [summary_header]
    for r in rows:
        ok = bool(r.get("ok"))
        props = r.get("props") or {}
        lip = ""
        if ok and props:
            lip = ("通过" if props.get("lipinski_ok")
                   else f"违规{props.get('lipinski_violations')}项")
        summary.append([
            r.get("rank") if ok else "",
            pair_of(r),
            r.get("name", ""),
            r.get("affinity") if ok else "",
            (round(float(r["le"]), 4) if ok and r.get("le") is not None else ""),
            r.get("heavy_atoms") if ok and r.get("heavy_atoms") is not None else "",
            props.get("mw", "") if ok else "",
            props.get("logp", "") if ok else "",
            props.get("tpsa", "") if ok else "",
            (props.get("qed", "") if ok and props.get("qed") is not None else ""),
            lip,
            (round(float(r["rmsd_lb"]), 3)
             if ok and r.get("rmsd_lb") is not None else ""),
            (round(float(r["rmsd_ub"]), 3)
             if ok and r.get("rmsd_ub") is not None else ""),
            r.get("contacts") if ok else "",
            r.get("status", "完成" if ok else "失败"),
            r.get("figure_rel", "") if ok else "",
        ])
    best_row = 0 if (ok_rows and rows and rows[0].get("ok")) else None

    # ---- Sheet 2: 明细 ----
    detail_header = [
        "配对", "对象", "状态", "mode", "结合能 (kcal/mol)", "RMSD l.b. (Å)",
        "RMSD u.b. (Å)", "LE", "接触数",
    ]
    detail = [detail_header]
    for r in rows:
        if not r.get("ok"):
            detail.append([pair_of(r), r.get("name", ""), r.get("status", "失败"),
                           "", "", "", "", "", ""])
            continue
        modes = r.get("modes") or [{
            "rank": 1, "affinity": r.get("affinity"),
            "rmsd_lb": r.get("rmsd_lb"), "rmsd_ub": r.get("rmsd_ub"),
            "le": r.get("le"),
        }]
        for m_idx, m in enumerate(modes):
            le = m.get("le")
            detail.append([
                pair_of(r),
                r.get("name", ""),
                r.get("status", "完成") if m_idx == 0 else "",
                m.get("rank", m_idx + 1),
                m.get("affinity") if m.get("affinity") is not None else "",
                round(float(m["rmsd_lb"]), 3) if m.get("rmsd_lb") is not None else "",
                round(float(m["rmsd_ub"]), 3) if m.get("rmsd_ub") is not None else "",
                round(float(le), 4) if le is not None else "",
                r.get("contacts", "") if m_idx == 0 else "",
            ])

    # ---- Sheet 3: 说明 ----
    do_fig = bool(params.get("do_figures"))
    notes = [
        ["项目", "内容"],
        ["生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")],
        ["对接模式", MODE_LABELS.get(mode, mode)],
        ["单对象文件", str(single_file)],
        ["配对方式", f"{single_label} × 各对象（见汇总/明细的「配对」列）"
                     if single_label else "-"],
        ["输入根目录", str(root_dir)],
        ["批次目录", str(batch_dir)],
        ["对象总数", len(rows)],
        ["成功数", len(ok_rows)],
        ["失败数", n_fail],
        ["盒子定位", "自动适配：单蛋白模式只算一次；多蛋白模式每个蛋白各自定位"
                     "（有共晶配体按配体范围，裸 PDB 用几何裂隙扫描）"],
        ["搜索强度 (exhaustiveness)", params.get("exhaustiveness", "")],
        ["输出构象数 (num_modes)", params.get("n_poses", "")],
        ["随机种子 (seed)", params.get("seed", "")],
        ["出图", "开启：每对 1 张局部·标注相互作用图 + 1 张结合能柱状图"
                 if do_fig else "关闭（仅 Excel）"],
        ["打分说明", "Vina 结合能为经验性打分，仅用于相对排序参考，"
                     "不等于实测亲和力；误差约 2-3 kcal/mol。"],
        ["接触数说明", "PLIP 接触数来自最佳构象；PLIP 不可用时记为 0。"],
        ["配体性质列", "MW/cLogP/TPSA/QED/类药性 由 RDKit 计算；类药性按 Lipinski 常用 4 项"
                     "（MW≤500、cLogP≤5、HBD≤5、HBA≤10）判定：通过 = 0 项违规；"
                     "QED 为类药性综合估计（0–1，越大越好）。多蛋白模式下性质取自同一配体。"],
    ]
    notes_rows = [list(n) for n in notes]

    header_style = {0: 1}
    _write_workbook(path, [
        {"name": "汇总", "rows": summary,
         "cols": [7, 26, 26, 20, 10, 10, 9, 9, 9, 9, 10, 14, 14, 12, 26, 40],
         "header_style": header_style, "freeze_header": True,
         "best_rows": {best_row} if best_row is not None else set()},
        {"name": "明细", "rows": detail,
         "cols": [26, 26, 26, 8, 18, 14, 14, 10, 10],
         "header_style": header_style, "freeze_header": True},
        {"name": "说明", "rows": notes_rows, "cols": [28, 90],
         "header_style": header_style},
    ])
    log(f"Excel 汇总表已生成：{path.name}")
    return str(path)


# ---------------------------------------------------------------------------
# Summary bar chart (PNG via PIL; matplotlib stays excluded from the exe)
# ---------------------------------------------------------------------------

def _load_font(size: int, bold: bool = False):
    from PIL import ImageFont

    if bold:
        candidates = [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc"]
    else:
        candidates = [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"]
    candidates += [r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simsun.ttc",
                   r"C:\Windows\Fonts\arial.ttf"]
    for cand in candidates:
        try:
            if Path(cand).is_file():
                return ImageFont.truetype(cand, size)
        except Exception:  # noqa: BLE001
            continue
    try:
        return ImageFont.load_default()
    except Exception:  # noqa: BLE001
        return None


def _text_size(draw, text: str, font) -> tuple[int, int]:
    if font is None:
        return (len(text) * 8, 14)
    bbox = draw.textbbox((0, 0), text, font=font)
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def render_summary_chart(
    out_png: str | Path,
    labels: list[str],
    values: list[float],
    *,
    title: str = "最佳结合能排序（kcal/mol）",
    subtitle: str = "",
    log=print,
) -> str:
    """Draw a vertical bar chart (sorted ascending by affinity, best first).

    All bars hang down from 0 because Vina affinities are negative; the best
    (most negative) bar is highlighted. Chinese text uses Microsoft YaHei.
    """
    from PIL import Image, ImageDraw

    pairs = [(str(lab), float(v)) for lab, v in zip(labels, values)
             if v is not None]
    if not pairs:
        raise ValueError("没有可绘制的成功结果。")
    pairs.sort(key=lambda p: p[1])

    n = len(pairs)
    width = max(1200, 130 * n + 280)
    height = 880
    margin_l, margin_r, margin_t, margin_b = 120, 70, 170, 230
    plot_w = width - margin_l - margin_r
    plot_h = height - margin_t - margin_b

    img = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    f_title = _load_font(38, bold=True)
    f_sub = _load_font(22)
    f_tick = _load_font(20)
    f_val = _load_font(22, bold=True)
    f_label = _load_font(20)
    f_foot = _load_font(16)

    # Title + subtitle
    tw, _ = _text_size(draw, title, f_title)
    draw.text(((width - tw) / 2, 28), title, font=f_title, fill=(24, 34, 56))
    if subtitle:
        sw, _ = _text_size(draw, subtitle, f_sub)
        draw.text(((width - sw) / 2, 82), subtitle, font=f_sub, fill=(96, 106, 124))

    vmin = min(v for _, v in pairs)
    vmax = 0.0
    import math
    span = max(1.0, vmax - vmin)
    step = 1.0 if span <= 12 else (2.0 if span <= 24 else 5.0)
    y_lo = math.floor((vmin - 0.6) / step) * step
    y_hi = 0.0

    def y_of(v: float) -> float:
        return margin_t + (v - y_hi) / (y_lo - y_hi) * plot_h

    # Grid + y ticks
    tick = y_hi
    while tick >= y_lo - 1e-9:
        yy = y_of(tick)
        draw.line([(margin_l, yy), (margin_l + plot_w, yy)], fill=(228, 232, 240), width=1)
        txt = f"{tick:g}"
        tw_, th_ = _text_size(draw, txt, f_tick)
        draw.text((margin_l - 14 - tw_, yy - th_ / 2 - 2), txt, font=f_tick, fill=(70, 80, 98))
        tick -= step
    # Axes
    draw.line([(margin_l, margin_t), (margin_l, margin_t + plot_h)], fill=(70, 80, 98), width=2)
    draw.line([(margin_l, margin_t), (margin_l + plot_w, margin_t)], fill=(70, 80, 98), width=2)

    # Y axis title (rotated)
    ylabel = "最佳结合能 (kcal/mol)"
    tw_, th_ = _text_size(draw, ylabel, f_sub)
    tmp = Image.new("RGBA", (tw_ + 10, th_ + 10), (255, 255, 255, 0))
    ImageDraw.Draw(tmp).text((5, 3), ylabel, font=f_sub, fill=(50, 60, 78))
    rot = tmp.rotate(90, expand=True)
    img.paste(rot, (22, int(margin_t + plot_h / 2 - rot.height / 2)), rot)

    slot = plot_w / n
    bar_w = min(96.0, slot * 0.58)
    y_zero = y_of(0.0)
    rotate_labels = n > 8 or any(len(lab) > 8 for lab, _ in pairs)
    for i, (label, value) in enumerate(pairs):
        cx = margin_l + slot * (i + 0.5)
        x0 = cx - bar_w / 2
        x1 = cx + bar_w / 2
        y1 = y_of(value)
        colour = (230, 126, 34) if i == 0 else (46, 134, 222)
        outline = (176, 92, 18) if i == 0 else (30, 96, 168)
        draw.rectangle([x0, y_zero, x1, y1], fill=colour, outline=outline, width=2)
        val_txt = f"{value:.2f}"
        vw, vh = _text_size(draw, val_txt, f_val)
        draw.text((cx - vw / 2, y1 + 8), val_txt, font=f_val, fill=(24, 34, 56))
        short = label if len(label) <= 20 else label[:19] + "…"
        if rotate_labels:
            lw, lh = _text_size(draw, short, f_label)
            lt = Image.new("RGBA", (lw + 12, lh + 14), (255, 255, 255, 0))
            ImageDraw.Draw(lt).text((6, 4), short, font=f_label, fill=(40, 50, 68))
            lr = lt.rotate(45, expand=True)
            img.paste(lr, (int(cx - lr.width + 18), int(margin_t + plot_h + 16)), lr)
        else:
            lw, lh = _text_size(draw, short, f_label)
            draw.text((cx - lw / 2, margin_t + plot_h + 14), short,
                      font=f_label, fill=(40, 50, 68))

    foot = "注：Vina 结合能为经验性打分，仅用于相对排序参考，不等于实测亲和力。"
    draw.text((margin_l, height - 34), foot, font=f_foot, fill=(130, 138, 152))

    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, "PNG")
    log(f"结合能柱状图已生成：{out.name}")
    return str(out)
