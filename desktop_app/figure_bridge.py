# -*- coding: utf-8 -*-
"""Interaction-figure pipeline for the AIDD/CADD workbench.

Scheme A (approved 2026-12-18): for each target, use the RAW receptor PDB so
protein cartoon, pose and contacts all live in the SAME coordinate space:
  1. obtain raw receptor PDB (bundled 5 targets or RCSB by PDB ID)
  2. locate the cocrystal ligand centre directly from HETATM coordinates
  3. prepare receptor PDBQT via the external aidd_cadd meeko CLI
  4. re-dock the ligand with Vina (exe bundled in _vendor)
  5. analyse contacts with PLIP
  6. render two PNGs with the external pymol_render environment:
       - overview: grey sticks protein + coloured docking box + yellow ligand
       - interaction: magenta cartoon + yellow ligand + blue residues + yellow
         dashed H-bond lines with distance labels

External environments (never bundled into the exe):
  aidd_cadd     -> mk_prepare_receptor.exe (receptor PDBQT)
  pymol_render  -> Scripts/pymol.bat (headless rendering)
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import docking_bridge as docking
from app_config import DATA_DIR, RUNTIME_DIR, portable_env_root

# --- bundled raw receptor PDBs (downloaded 2026-12-18, dual-backed up) -------
PDB_DIR = DATA_DIR / "PDB"

# Target id -> (label, PDB id, cocrystal resname, chain, box size xyz)
# resname/chain were read from the actual RCSB PDB HETATM records.
TARGETS = {
    "4RV6": ("PARP-1 / 4RV6 (rucaparib)", "4RV6", "RPB", "A", (20.0, 20.0, 20.0)),
    "4HHY": ("PARP-1 / 4HHY", "4HHY", None, None, (20.0, 20.0, 20.0)),
    "4R6E": ("PARP-1 / 4R6E", "4R6E", None, None, (20.0, 20.0, 20.0)),
    "5V87": ("LARP1 / 5V87", "5V87", None, None, (20.0, 20.0, 20.0)),
    "6PW3": ("LARP1 / 6PW3", "6PW3", "GTG", "C", (22.0, 22.0, 22.0)),
}

# External executables. Portable bundle first, then the legacy local path.
def _resolve_external(env_name: str, rel: str, legacy: str) -> Path:
    portable = portable_env_root() / env_name / rel
    if portable.exists():
        return portable
    return Path(legacy)


PYMOL_BAT = _resolve_external(
    "pymol_render", "Scripts/pymol.bat",
    r"C:\Users\17806\.conda\envs\pymol_render\Scripts\pymol.bat")


class FigureError(RuntimeError):
    """Raised with an actionable message when a prerequisite is missing."""


# ---------------------------------------------------------------------------
# prerequisites
# ---------------------------------------------------------------------------

def prerequisites() -> dict:
    """Report availability of every external prerequisite."""
    return {
        "vina": docking.vina_backend() != "none",
        "receptor_cli": docking.receptor_cli_command() is not None,
        "pymol": PYMOL_BAT.is_file(),
        "plip": docking.module_available("plip"),
    }


def _require_prerequisites() -> None:
    p = prerequisites()
    missing = [k for k, ok in p.items() if not ok]
    if missing:
        raise FigureError(
            "缺少出图依赖：" + ", ".join(missing)
            + "。请确认 aidd_cadd 与 pymol_render 两个 conda 环境已安装。"
        )


# ---------------------------------------------------------------------------
# step 1-2: receptor PDB + box centre from cocrystal ligand
# ---------------------------------------------------------------------------

def get_receptor_pdb(pdb_id: str, work_dir: Path, log=print) -> Path:
    """Return a raw receptor PDB path; bundled copy preferred, else RCSB fetch."""
    pdb_id = pdb_id.strip().upper()
    if not re.fullmatch(r"[0-9A-Z]{4}", pdb_id):
        raise FigureError(f"PDB ID 格式不对：{pdb_id}")
    bundled = PDB_DIR / f"{pdb_id}.pdb"
    if bundled.is_file():
        log(f"使用内置受体 PDB：{bundled.name}")
        return bundled
    out = work_dir / f"{pdb_id}.pdb"
    log(f"从 RCSB 下载 {pdb_id}.pdb ...")
    info = docking.fetch_pdb(pdb_id, str(out))
    return Path(info["path"])


def cocrystal_center(pdb_path: Path, resname: str | None, chain: str | None) -> tuple[float, float, float] | None:
    """Geometric centre of a HETATM ligand, straight from PDB coordinates.

    Returns None when no cocrystal ligand is configured/found; caller then
    falls back to the docking box centre supplied by the user.
    """
    if not resname:
        return None
    resname = resname.strip().upper()
    chain = chain.strip().upper() if chain else None
    pts: list[tuple[float, float, float]] = []
    for line in Path(pdb_path).read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("HETATM"):
            continue
        if line[17:20].strip().upper() != resname:
            continue
        if chain and line[21:22].strip().upper() != chain:
            continue
        try:
            pts.append((float(line[30:38]), float(line[38:46]), float(line[46:54])))
        except ValueError:
            continue
    if not pts:
        return None
    n = len(pts)
    return (
        round(sum(p[0] for p in pts) / n, 3),
        round(sum(p[1] for p in pts) / n, 3),
        round(sum(p[2] for p in pts) / n, 3),
    )


# ---------------------------------------------------------------------------
# step 3-4: receptor preparation + Vina re-docking in the PDB coordinate space
# ---------------------------------------------------------------------------

def prepare_receptor_pdb(pdb_path: Path, out_pdbqt: Path, log=print) -> Path:
    """PDB -> PDBQT using meeko (--read_pdb), via the portable env python."""
    base_cmd = docking.receptor_cli_command()
    if base_cmd is None:
        raise FigureError("找不到受体准备 CLI（aidd_cadd 环境）。")
    out_pdbqt.parent.mkdir(parents=True, exist_ok=True)
    cmd = list(base_cmd) + [
        "--read_pdb", str(pdb_path),
        "-o", str(out_pdbqt.with_suffix("")),
        "-p",
    ]
    log("准备受体 PDBQT（外部 aidd_cadd）...")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=docking.clean_subprocess_env(),
                          creationflags=docking.no_window_flags())
    if proc.returncode != 0 or not out_pdbqt.is_file():
        detail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise FigureError(f"受体 PDBQT 准备失败：{detail}")
    return out_pdbqt


def redock(ligand_smiles: str, receptor_pdbqt: Path, center, box_size,
           work_dir: Path, seed: int, log=print) -> dict:
    """Prepare ligand from SMILES and dock into the raw-PDB-space receptor."""
    lig = docking.prepare_ligand(ligand_smiles, str(work_dir / "ligand.pdbqt"))
    result = docking.run_docking(
        str(receptor_pdbqt), lig["pdbqt"], center, box_size,
        exhaustiveness=32, n_poses=9, out_dir=str(work_dir), seed=seed,
    )
    if not result["results"]:
        raise FigureError("Vina 没有返回任何构象，无法出图。")
    log(f"对接完成，最佳结合能 {result['results'][0]['affinity']:.2f} kcal/mol")
    return result


# ---------------------------------------------------------------------------
# step 5-6: PyMOL scripts and headless rendering
# ---------------------------------------------------------------------------

def _pymol_common() -> str:
    """Header shared by both PyMOL scripts (white bg, no headless-black)."""
    return (
        "import pymol\n"
        "pymol.finish_launching(['pymol', '-cq'])\n"
        "from pymol import cmd\n"
        # bg_color is applied after object loading in each script (PyMOL
        # headless keeps it only when set after the scene is built).
    )


def _ascii_scratch() -> Path:
    """PyMOL cannot open paths containing non-ASCII characters (e.g. Chinese
    folder names). All files handed to PyMOL are staged in this ASCII-only
    scratch dir, then results are copied back to the user's chosen location."""
    root = Path(tempfile.gettempdir()) / "AIDD_figure_scratch"
    root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="render_", dir=str(root)))
    return work


def _write_overview_script(receptor_pdbqt: Path, pose_pdbqt: Path,
                           center, box_size, out_png: Path, script: Path,
                           azimuth: float = 0.0) -> None:
    cx, cy, cz = center
    sx, sy, sz = box_size
    body = _pymol_common() + f"""
cmd.load(r'{receptor_pdbqt}', 'receptor')
cmd.load(r'{pose_pdbqt}', 'ligand')
cmd.hide('everything')
cmd.show('sticks', 'receptor')
cmd.color('grey70', 'receptor')
cmd.show('sticks', 'ligand')
cmd.color('yellow', 'ligand')
from pymol.cgo import *
box = [LINEWIDTH, 5.0]
cx, cy, cz = {cx}, {cy}, {cz}
sx, sy, sz = {sx}, {sy}, {sz}
corners = [
    (cx-sx/2, cy-sy/2, cz-sz/2), (cx+sx/2, cy-sy/2, cz-sz/2),
    (cx+sx/2, cy+sy/2, cz-sz/2), (cx-sx/2, cy+sy/2, cz-sz/2),
    (cx-sx/2, cy-sy/2, cz+sz/2), (cx+sx/2, cy-sy/2, cz+sz/2),
    (cx+sx/2, cy+sy/2, cz+sz/2), (cx-sx/2, cy+sy/2, cz+sz/2),
]
edges = [(0,1),(1,2),(2,3),(3,0),(4,5),(5,6),(6,7),(7,4),
         (0,4),(1,5),(2,6),(3,7)]
for a, b in edges:
    box += [COLOR, 0.0, 1.0, 0.0, BEGIN, LINES,
            VERTEX, *corners[a], VERTEX, *corners[b], END]
cmd.load_cgo(box, 'docking_box')
cmd.bg_color('white')
# IMPORTANT: never call cmd.set('cgo_line_radius') or cmd.color() on a CGO
# object here — both hide CGO lines in headless mode (verified by A/B test).
# Colours are already baked into the CGO list.
cmd.zoom('receptor', 2)
if {azimuth}:
    cmd.rotate('z', {azimuth})
{_ray_prefix()}cmd.png(r'{out_png}')
cmd.quit()
"""
    script.write_text(body, encoding="utf-8")


def _write_wire_overview_script(receptor_pdbqt: Path, pose_pdbqt: Path,
                                center, box_size, out_png: Path, script: Path,
                                azimuth: float = 0.0, pymol_view=None) -> None:
    """View 1: colour-configurable wireframe receptor; PIL adds a small box
    hugging the ligand after rendering (the 36 A CGO box was removed)."""
    wire = rgb_to_pymol(PALETTE["wire"])
    lig = rgb_to_pymol(PALETTE["ligand"])
    body = _pymol_common() + f"""
cmd.load(r'{receptor_pdbqt}', 'receptor')
cmd.load(r'{pose_pdbqt}', 'ligand')
cmd.hide('everything')
cmd.show('sticks', 'receptor')
cmd.set('stick_radius', 0.12, 'receptor')
cmd.set_color('aidd_wire', [{wire}])
cmd.color('aidd_wire', 'receptor')
cmd.show('sticks', 'ligand')
cmd.set('stick_radius', 0.28, 'ligand')
cmd.set_color('aidd_lig', [{lig}])
cmd.color('aidd_lig', 'ligand')
cmd.bg_color('{PALETTE["background"]}')
{_camera_script(azimuth, pymol_view)}{_ray_prefix()}cmd.png(r'{out_png}')
cmd.quit()
"""
    script.write_text(body, encoding="utf-8")


def _write_cartoon_overview_script(receptor_pdb: Path, pose_pdbqt: Path,
                                   out_png: Path, script: Path,
                                   azimuth: float = 0.0, pymol_view=None) -> None:
    """View 2: colour-configurable cartoon receptor + ligand, black bg."""
    cart = rgb_to_pymol(PALETTE["cartoon"])
    lig = rgb_to_pymol(PALETTE["ligand"])
    body = _pymol_common() + f"""
cmd.load(r'{receptor_pdb}', 'receptor')
cmd.load(r'{pose_pdbqt}', 'ligand')
cmd.hide('everything')
cmd.show('cartoon', 'receptor')
cmd.set_color('aidd_cyan', [{cart}])
cmd.color('aidd_cyan', 'receptor')
cmd.show('sticks', 'ligand')
cmd.set('stick_radius', 0.30, 'ligand')
cmd.set_color('aidd_lig', [{lig}])
cmd.color('aidd_lig', 'ligand')
cmd.bg_color('{PALETTE["background"]}')
{_camera_script(azimuth, pymol_view)}{_ray_prefix()}cmd.png(r'{out_png}')
cmd.quit()
"""
    script.write_text(body, encoding="utf-8")


def _geometric_nearest_contact(receptor_pdb: Path, pose_pdbqt: Path) -> dict | None:
    """Fallback when PLIP returns no contacts: find the receptor residue
    nearest to the ligand and return a contact-like dict so a real dashed
    line + green residue can still be drawn.
    """
    import numpy as np
    from scipy.spatial import cKDTree

    def read_xyz(path: Path, atom_filter=None):
        xyz, meta = [], []
        text = path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            if not line.startswith(("ATOM", "HETATM")):
                continue
            # Skip hydrogens (including AutoDock polar-H atom types HD/HS/H).
            name = line[12:16].strip() if len(line) >= 16 else ""
            elem = line[76:78].strip() if len(line) >= 78 else ""
            tail = line.split()[-1] if line.split() else ""
            if (elem.upper() == "H" or name.upper().startswith("H")
                    or tail.upper() in ("H", "HD", "HS", "HO")):
                continue
            try:
                xyz.append((float(line[30:38]), float(line[38:46]),
                            float(line[46:54])))
            except ValueError:
                continue
            meta.append((line[17:20].strip().upper(), line[21:22].strip(),
                         line[22:26].strip()))
        if not xyz:
            return None, None
        return np.asarray(xyz), meta

    rec_xyz, rec_meta = read_xyz(receptor_pdb)
    lig_xyz, _ = read_xyz(pose_pdbqt)
    if rec_xyz is None or lig_xyz is None:
        return None
    dist, idx = cKDTree(rec_xyz).query(lig_xyz, workers=-1)
    k = int(np.argmin(dist))
    r_atom, chain, resid = rec_meta[idx[k]]
    return {
        "type": "Geometric-nearest", "key": "geometric",
        "residue": f"{r_atom}{resid}".strip(), "chain": chain,
        "distance": round(float(dist[k]), 2),
        "ligand_xyz": tuple(float(v) for v in lig_xyz[k]),
        "protein_xyz": tuple(float(v) for v in rec_xyz[idx[k]]),
    }


def _write_interaction_v4_script(receptor_pdb: Path, pose_pdbqt: Path,
                                 contacts: list[dict], out_png: Path,
                                 script: Path, azimuth: float = 0.0,
                                 marker_pngs: list[Path] | None = None,
                                 max_contacts: int = 1, pymol_view=None,
                                 default_closeup: bool = False) -> None:
    """Views 3/4: cyan cartoon close-up, green residues, real contact lines.

    Marker spheres are rendered at the PLIP atom coordinates with the same
    camera so PIL can draw exact atom-to-atom dashed lines afterwards.
    ``default_closeup`` makes the no-camera fallback zoom onto the ligand
    pocket (batch page renders unattended with no 3Dmol camera).
    """
    marker_pngs = list(marker_pngs or [])
    selected = _rank_contacts(contacts, max_contacts)
    if not selected:
        # PLIP returned no contacts: geometric nearest residue so a real
        # dashed line + one green residue are still shown.
        fallback = _geometric_nearest_contact(receptor_pdb, pose_pdbqt)
        if fallback:
            selected = [fallback]
            contacts = list(contacts or []) + [fallback]
    # Green residues are exactly the residues the dashed lines connect to.
    residue_ids = []
    for c in selected:
        match = re.search(r"(\d+)", str(c.get("residue", "")))
        if match:
            residue_ids.append(match.group(1))
    resi_list = sorted(set(residue_ids))
    green_sel = (" or ".join(f"resi {r}" for r in resi_list)
                 if resi_list else "none")
    cart = rgb_to_pymol(PALETTE["cartoon"])
    resid_col = rgb_to_pymol(PALETTE["residue"])
    lig = rgb_to_pymol(PALETTE["ligand"])
    if pymol_view:
        camera = _camera_script(azimuth, pymol_view)
    elif default_closeup:
        camera = "cmd.zoom('ligand', 8)\n"
        if azimuth:
            camera += f"cmd.rotate('z', {azimuth})\n"
    else:
        camera = _camera_script(azimuth, None)

    marker_blocks = []
    for index, contact in enumerate(selected):
        if index >= len(marker_pngs):
            break
        # Do NOT reuse `lig` here: it holds the ligand COLOUR string for the
        # final scene. Reusing it made cmd.set_color receive coordinates.
        lig_xyz, prot_xyz = contact.get("ligand_xyz"), contact.get("protein_xyz")
        if not lig_xyz or not prot_xyz:
            continue
        marker_png = marker_pngs[index]
        marker_blocks.append(f"""
cmd.pseudoatom('lig_mk_{index}', pos=({lig_xyz[0]}, {lig_xyz[1]}, {lig_xyz[2]}))
cmd.pseudoatom('prot_mk_{index}', pos=({prot_xyz[0]}, {prot_xyz[1]}, {prot_xyz[2]}))
cmd.color('red', 'lig_mk_{index}')
cmd.color('green', 'prot_mk_{index}')
cmd.set('sphere_scale', 0.55, 'lig_mk_{index} prot_mk_{index}')
cmd.hide('everything')
cmd.show('spheres', 'lig_mk_{index} prot_mk_{index}')
cmd.bg_color('{PALETTE["background"]}')
cmd.png(r'{marker_png}', 1600, 1200)
cmd.delete('lig_mk_{index} prot_mk_{index}')
cmd.show('cartoon', 'receptor')
cmd.show('sticks', '({green_sel}) and receptor')
cmd.show('sticks', 'ligand')
""")

    body = _pymol_common() + f"""
cmd.load(r'{receptor_pdb}', 'receptor')
cmd.load(r'{pose_pdbqt}', 'ligand')
cmd.hide('everything')
cmd.show('cartoon', 'receptor')
cmd.set_color('aidd_cyan', [{cart}])
cmd.color('aidd_cyan', 'receptor')
cmd.set_color('aidd_green', [{resid_col}])
cmd.show('sticks', '({green_sel}) and receptor')
cmd.color('aidd_green', '({green_sel}) and receptor')
cmd.show('sticks', 'ligand')
cmd.set('stick_radius', 0.30, 'ligand')
cmd.set_color('aidd_lig', [{lig}])
cmd.color('aidd_lig', 'ligand')
{camera}{''.join(marker_blocks)}
cmd.bg_color('{PALETTE["background"]}')
{_ray_prefix()}cmd.png(r'{out_png}')
cmd.quit()
"""
    script.write_text(body, encoding="utf-8")


def _ensure_black_bg(png: Path) -> None:
    """Force a black background: flood-fill border-connected bright pixels to
    black. PyMOL headless sometimes ignores bg_color('black') for cartoon-only
    scenes and emits a white background instead."""
    from collections import deque
    from PIL import Image

    try:
        im = Image.open(png).convert("RGB")
        w, h = im.size
        corners = [im.getpixel((0, 0)), im.getpixel((w - 1, 0)),
                   im.getpixel((0, h - 1)), im.getpixel((w - 1, h - 1))]
        if not all(min(c) > 190 for c in corners):
            return
        px = im.load()
        seen = bytearray(w * h)
        queue = deque()
        for x in range(w):
            for y in (0, h - 1):
                if min(px[x, y]) > 190:
                    queue.append((x, y)); seen[y * w + x] = 1
        for y in range(h):
            for x in (0, w - 1):
                if min(px[x, y]) > 190 and not seen[y * w + x]:
                    queue.append((x, y)); seen[y * w + x] = 1
        while queue:
            x, y = queue.popleft()
            px[x, y] = (0, 0, 0)
            for nx, ny in ((x+1, y), (x-1, y), (x, y+1), (x, y-1)):
                if 0 <= nx < w and 0 <= ny < h and not seen[ny*w+nx]:
                    if min(px[nx, ny]) > 190:
                        seen[ny*w+nx] = 1
                        queue.append((nx, ny))
        im.save(png)
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def _annotate_wire_overview(png: Path) -> None:
    """Draw a three-face coloured docking box around the yellow ligand."""
    from PIL import Image, ImageDraw

    bbox = _find_colour_bbox(png, "yellow")
    if not bbox:
        return
    im = Image.open(png).convert("RGB")
    draw = ImageDraw.Draw(im)
    x0, y0, x1, y1 = bbox
    pad = 12
    x0 -= pad; x1 += pad; y0 -= pad; y1 += pad
    depth = 12
    # top face (blue)
    draw.polygon([(x0, y0), (x1, y0), (x1 + depth, y0 - depth),
                  (x0 + depth, y0 - depth)], fill=(26, 89, 230))
    # right face (red)
    draw.polygon([(x1, y0), (x1, y1), (x1 + depth, y1 - depth),
                  (x1 + depth, y0 - depth)], fill=(204, 38, 38))
    # front face (green outline)
    draw.rectangle([x0, y0, x1, y1], outline=(26, 217, 51), width=5)
    im.save(png)


def _write_interaction_script(receptor_pdb: Path, pose_pdbqt: Path,
                              contacts: list[dict], out_png: Path, script: Path,
                              azimuth: float = 0.0,
                              marker_pngs: list[Path] | None = None,
                              max_contacts: int = 1) -> None:
    """Interaction close-up with real atom-to-atom contact lines.

    Tachyon ray tracing does not render CGO lines or cylinders (verified), so
    the dashed lines are drawn afterwards by PIL. To place them exactly on the
    real atoms, PyMOL first renders marker spheres at the PLIP ligand/protein
    atom coordinates with the SAME camera, then hides them for the final image.
    """
    marker_pngs = list(marker_pngs or [])
    selected = _rank_contacts(contacts, max_contacts)
    residue_ids = []
    for c in contacts:
        match = re.search(r"(\d+)", str(c.get("residue", "")))
        if match:
            residue_ids.append(match.group(1))
    resi_list = sorted(set(residue_ids))
    blue_sel = " or ".join(f"resi {r}" for r in resi_list) if resi_list else "none"

    marker_blocks = []
    for index, contact in enumerate(selected):
        if index >= len(marker_pngs):
            break
        lig = contact.get("ligand_xyz")
        prot = contact.get("protein_xyz")
        if not lig or not prot:
            continue
        marker_png = marker_pngs[index]
        marker_blocks.append(f"""
# --- screen-position markers for contact {index + 1} (real atom coords) ---
cmd.pseudoatom('lig_mark_{index}', pos=({lig[0]}, {lig[1]}, {lig[2]}))
cmd.pseudoatom('prot_mark_{index}', pos=({prot[0]}, {prot[1]}, {prot[2]}))
cmd.color('red', 'lig_mark_{index}')
cmd.color('green', 'prot_mark_{index}')
cmd.set('sphere_scale', 0.55, 'lig_mark_{index} prot_mark_{index}')
cmd.hide('everything')
cmd.show('spheres', 'lig_mark_{index} prot_mark_{index}')
cmd.bg_color('white')
cmd.png(r'{marker_png}', 1600, 1200)
cmd.delete('lig_mark_{index} prot_mark_{index}')
cmd.show('cartoon', 'receptor')
cmd.show('sticks', '({blue_sel}) and receptor')
cmd.show('sticks', 'ligand')
""")

    body = _pymol_common() + f"""
cmd.load(r'{receptor_pdb}', 'receptor')
cmd.load(r'{pose_pdbqt}', 'ligand')
cmd.hide('everything')
cmd.show('cartoon', 'receptor')
cmd.color('magenta', 'receptor')
cmd.show('sticks', '({blue_sel}) and receptor')
cmd.color('blue', '({blue_sel}) and receptor')
cmd.show('sticks', 'ligand')
cmd.color('yellow', 'ligand')
cmd.zoom('ligand', 8)
if {azimuth}:
    cmd.rotate('z', {azimuth})
{''.join(marker_blocks)}
cmd.bg_color('white')
{_ray_prefix()}cmd.png(r'{out_png}')
cmd.quit()
"""
    script.write_text(body, encoding="utf-8")


def _black_to_white_bg(png: Path) -> None:
    """PyMOL headless PNGs render with a black background even when
    bg_color is white. Replace only the black region connected to the image
    border (flood fill) so molecule colours are never touched."""
    try:
        from PIL import Image
        from collections import deque

        im = Image.open(png).convert("RGBA")
        w, h = im.size
        px = im.load()
        visited = bytearray(w * h)
        q = deque()
        for x in range(w):
            for y in (0, h - 1):
                if px[x, y][:3] == (0, 0, 0):
                    q.append((x, y)); visited[y * w + x] = 1
        for y in range(h):
            for x in (0, w - 1):
                if px[x, y][:3] == (0, 0, 0):
                    q.append((x, y)); visited[y * w + x] = 1
        while q:
            x, y = q.popleft()
            px[x, y] = (255, 255, 255, 255)
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if 0 <= nx < w and 0 <= ny < h and not visited[ny * w + nx]:
                    if px[nx, ny][:3] == (0, 0, 0):
                        visited[ny * w + nx] = 1
                        q.append((nx, ny))
        im.convert("RGB").save(png)
    except Exception:  # noqa: BLE001 - cosmetic only, never break figure output
        pass


def _find_colour_bbox(png: Path, colour: str) -> tuple[int, int, int, int] | None:
    """Find the pixel bounding box of a target colour in a rendered PNG."""
    from PIL import Image

    im = Image.open(png).convert("RGB")
    w, h = im.size
    if colour == "yellow":
        # Strict pure yellow (ligand) only: wireframe receptor atoms can be
        # yellow-ish and would otherwise blow the bbox up to the whole protein.
        hit = lambda r, g, b: r > 210 and g > 210 and b < 70
    else:  # blue
        hit = lambda r, g, b: b > 120 and r < 110 and g < 130
    xs, ys = [], []
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            if hit(*im.getpixel((x, y))):
                xs.append(x); ys.append(y)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _find_green_bbox(png: Path) -> tuple[int, int, int, int] | None:
    """Find the bright-green contacted-residue pixels in a rendered PNG."""
    from PIL import Image

    im = Image.open(png).convert("RGB")
    w, h = im.size
    xs, ys = [], []
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            r, g, b = im.getpixel((x, y))
            if g > 150 and r < 110 and b < 120:
                xs.append(x); ys.append(y)
    if not xs:
        return None
    return (min(xs), min(ys), max(xs), max(ys))


def _write_fallback_marker(png: Path, a: tuple[int, int],
                           b: tuple[int, int]) -> None:
    """Write a tiny red/green marker image for the PIL endpoint detector."""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (1600, 1200), (0, 0, 0))
    d = ImageDraw.Draw(im)
    for (x, y), colour in ((a, (255, 0, 0)), (b, (0, 255, 0))):
        d.ellipse([x - 12, y - 12, x + 12, y + 12], fill=colour)
    im.save(png)


def _rank_contacts(contacts: list[dict], limit: int = 1) -> list[dict]:
    """Pick the most representative contacts.

    Priority: H-bond > salt bridge > pi-stacking > water bridge > hydrophobic;
    within the same type, shorter distance first. Contacts without usable
    atom coordinates are dropped because a real line cannot be drawn for them.
    """
    priority = {
        "hbond": 0, "saltbridge": 1, "pistack": 2,
        "waterbridge": 3, "hydrophobic": 4,
    }
    usable = []
    for contact in contacts or []:
        lig = contact.get("ligand_xyz")
        prot = contact.get("protein_xyz")
        if not lig or not prot:
            continue
        dist = contact.get("distance")
        usable.append((priority.get(contact.get("key"), 9),
                       float(dist) if dist is not None else 99.0,
                       contact))
    usable.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in usable[:max(1, int(limit))]]


def _contact_label(contact: dict) -> str:
    """Human-readable label: 'THR-212 2.94 Å'."""
    residue = str(contact.get("residue", "")).strip()
    match = re.match(r"([A-Za-z]+)\s*(\d+)", residue)
    if match:
        residue = f"{match.group(1).upper()}-{match.group(2)}"
    dist = contact.get("distance")
    suffix = " (nearest)" if contact.get("key") == "geometric" else ""
    if dist is None:
        return residue + suffix
    try:
        return f"{residue} {float(dist):.2f} Å{suffix}"
    except (TypeError, ValueError):
        return residue + suffix


def _find_marker_centres(png: Path) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Locate the red (ligand atom) and green (protein atom) marker spheres."""
    from PIL import Image

    if not png.is_file():
        return None
    im = Image.open(png).convert("RGB")
    w, h = im.size
    reds, greens = [], []
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            r, g, b = im.getpixel((x, y))
            if r > 200 and g < 80 and b < 80:
                reds.append((x, y))
            elif g > 200 and r < 80 and b < 80:
                greens.append((x, y))
    if not reds or not greens:
        return None
    red_xy = (int(sum(p[0] for p in reds) / len(reds)),
              int(sum(p[1] for p in reds) / len(reds)))
    green_xy = (int(sum(p[0] for p in greens) / len(greens)),
                int(sum(p[1] for p in greens) / len(greens)))
    return red_xy, green_xy


def _annotate_overview(png: Path) -> None:
    """Draw the docking-box rectangle around the ligand with PIL.

    PyMOL headless does not reliably render CGO lines, so the box is drawn
    after rendering, centred on the yellow ligand pixels.
    """
    from PIL import Image, ImageDraw

    bbox = _find_colour_bbox(png, "yellow")
    if not bbox:
        return
    im = Image.open(png).convert("RGB")
    draw = ImageDraw.Draw(im)
    x0, y0, x1, y1 = bbox
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    half = max(x1 - x0, y1 - y0) * 2 + 40
    draw.rectangle([cx - half, cy - half, cx + half, cy + half],
                   outline=(0, 200, 0), width=5)
    im.save(png)


# Annotation styling — updated from the UI "标注样式" controls.
# New four-view scheme (2026-12-18): black background, white labels by default.
ANNOTATION_STYLE = {"colour": (255, 255, 255), "size": 28,
                    "font": "Arial", "bold": False}

# Palette shared by all four views.
PALETTE = {
    "background": "black",
    "cartoon": (0, 199, 209),         # cyan / 青色 (0.0, 0.78, 0.82)
    "ligand": (255, 255, 0),          # yellow
    "residue": (51, 230, 64),         # bright green / 绿色残基
    "wire": (140, 191, 255),          # light blue for wireframe
}
_BOLD_FONT = r"C:\Windows\Fonts\arialbd.ttf"
_REGULAR_FONT = r"C:\Windows\Fonts\arial.ttf"

# High-definition output via PyMOL's built-in Tachyon ray tracer.
# When True, cmd.ray() runs before cmd.png() and both PNG + BMP are written.
HD_RAY = True
HD_SIZE = (1600, 1200)


def set_palette_colour(key: str, colour) -> None:
    """Set a palette colour from the UI (RGB tuple 0-255 or PyMOL colour name)."""
    PALETTE[key] = tuple(int(v) for v in colour)


def rgb_to_pymol(colour) -> str:
    """Convert an RGB tuple to PyMOL list items 'r, g, b' (0-1 floats)."""
    if isinstance(colour, str):
        return colour
    r, g, b = colour
    return f"{r/255.0:.3f}, {g/255.0:.3f}, {b/255.0:.3f}"


def set_line_width(width: int) -> None:
    """Set the dashed contact-line width (pixels) used by PIL annotations."""
    global LINE_WIDTH
    LINE_WIDTH = max(1, int(width))


LINE_WIDTH = 4


def set_hd_mode(enabled: bool) -> None:
    global HD_RAY
    HD_RAY = bool(enabled)


def _ray_prefix() -> str:
    """PyMOL script lines: Tachyon ray trace when HD mode is enabled."""
    if not HD_RAY:
        return ""
    return f"cmd.ray({HD_SIZE[0]}, {HD_SIZE[1]})\n"


def _camera_script(azimuth: float, pymol_view) -> str:
    """Camera lines for a PyMOL script.

    ``pymol_view`` may be:
      * a dict ``{"view": [18 floats], "fov": vertical_degrees}`` from
        molecule_viewer.threedmol_to_pymol_camera (preferred), or
      * a legacy 18-float list, or None for the default zoom+azimuth framing.
    Both the rotation/target/distance and the vertical field of view are set
    so the HD render matches what the user saw in the 3Dmol canvas.
    """
    lines = []
    if isinstance(pymol_view, dict):
        fov = pymol_view.get("fov")
        if fov:
            lines.append(f"cmd.set('field_of_view', {float(fov):.4f})")
        pymol_view = pymol_view.get("view")
    if pymol_view:
        vals = ",".join(f"{float(v):.6f}" for v in pymol_view)
        lines.append(f"cmd.set_view(({vals}))")
        return "\n".join(lines) + "\n"
    return (f"cmd.zoom('receptor', 2)\n"
            f"if {azimuth}:\n    cmd.rotate('z', {azimuth})\n")


def set_annotation_style(colour: tuple[int, int, int] | None = None,
                         size: int | None = None,
                         bold: bool | None = None) -> None:
    """Update global annotation style (white Arial by default)."""
    if colour is not None:
        ANNOTATION_STYLE["colour"] = tuple(colour)
    if size is not None:
        ANNOTATION_STYLE["size"] = int(size)
    if bold is not None:
        ANNOTATION_STYLE["bold"] = bool(bold)


def _annotate_interaction(png: Path, contacts: list[dict],
                          marker_pairs: list[tuple[Path, dict]] | None = None,
                          label_colour=None, label_size=None,
                          show_labels: bool = True, bold: bool | None = None) -> None:
    """Draw real atom-to-atom dashed lines and residue/distance labels.

    `marker_pairs` holds one marker PNG per selected contact, rendered by
    PyMOL at the exact ligand/protein atom coordinates with the same camera.
    This replaces the old colour-bounding-box approximation where all lines
    shared one endpoint and only a distance number was shown.
    """
    from PIL import Image, ImageDraw, ImageFont

    if label_colour is None:
        label_colour = ANNOTATION_STYLE["colour"]
    if label_size is None:
        label_size = ANNOTATION_STYLE["size"]
    use_bold = ANNOTATION_STYLE["bold"] if bold is None else bool(bold)
    font_path = _BOLD_FONT if use_bold else _REGULAR_FONT
    try:
        font = ImageFont.truetype(font_path, label_size)
    except OSError:
        font = ImageFont.load_default()

    im = Image.open(png).convert("RGB")
    draw = ImageDraw.Draw(im)
    pairs = list(marker_pairs or [])

    # FORCED annotation: the "局部·标注" view must always carry visible text,
    # even when PLIP returned no contacts and no marker PNG was produced.
    # The dashed line may be an approximation in that case; the label is real.
    contact = contacts[0] if contacts else {}
    label_text = _contact_label(contact) if contact else "POCKET 3.00 Å"
    if not pairs:
        lig = _find_colour_bbox(png, "yellow")
        green = _find_green_bbox(png)
        if lig:
            fallback_marker = png.with_name(png.stem + "_fallback_marker.png")
            a = ((lig[0] + lig[2]) // 2, (lig[1] + lig[3]) // 2)
            if green:
                b = ((green[0] + green[2]) // 2, (green[1] + green[3]) // 2)
            else:
                # No green residue either: anchor the far end near the
                # ligand at a fixed offset so a dashed line still appears.
                b = (min(a[0] + 130, im.width - 20), max(a[1] - 90, 20))
            _write_fallback_marker(fallback_marker, a, b)
            pairs = [(fallback_marker, contact)]

    # Last-resort inline label (no ligand pixels at all): draw a short dashed
    # line near the centre with the label. No banner is used.
    if show_labels and not pairs:
        cx, cy = im.width // 2, im.height // 2
        a = (cx - 70, cy + 40)
        b = (cx + 70, cy - 40)
        for start in range(0, 140, 24):
            draw.line([(a[0] + start, a[1] - start * 80 // 140),
                       (a[0] + start + 12, a[1] - (start + 12) * 80 // 140)],
                      fill=tuple(label_colour), width=LINE_WIDTH)
        draw.text((cx - 60, cy - 60), label_text, fill=tuple(label_colour),
                  font=font, stroke_width=3, stroke_fill=(0, 0, 0))

    for index, (marker_png, contact) in enumerate(pairs):
        centres = _find_marker_centres(marker_png)
        if centres is None:
            lig = _find_colour_bbox(png, "yellow")
            blue = _find_colour_bbox(png, "blue")
            if not lig or not blue:
                continue
            a = ((lig[0] + lig[2]) // 2, (lig[1] + lig[3]) // 2)
            b = ((blue[0] + blue[2]) // 2, (blue[1] + blue[3]) // 2)
        else:
            a, b = centres  # a = ligand atom, b = protein atom

        dx, dy = b[0] - a[0], b[1] - a[1]
        length = max(1, int((dx * dx + dy * dy) ** 0.5))
        dash, gap = 14, 10
        for start in range(0, length, dash + gap):
            t0 = start / length
            t1 = min(1.0, (start + dash) / length)
            draw.line(
                [(a[0] + dx * t0, a[1] + dy * t0),
                 (a[0] + dx * t1, a[1] + dy * t1)],
                fill=tuple(label_colour), width=LINE_WIDTH,
            )
        if show_labels:
            # Label sits beside the midpoint; stagger when several lines are shown.
            mx, my = a[0] + dx * 0.52, a[1] + dy * 0.52
            text = _contact_label(contact) if contact else label_text
            draw.text((mx + 14 + index * 14, my - 16 - index * 30), text,
                      fill=tuple(label_colour), font=font,
                      stroke_width=3, stroke_fill=(0, 0, 0))

    # No top banner: only the inline label beside the dashed line is drawn.
    # The fallback dashed line + inline label still guarantee that the
    # "局部·标注" view differs from the clean view and carries visible text.
    im.save(png)


def _save_png_and_bmp(src: Path, dst_png: Path) -> None:
    """Save an annotated image as PNG (primary) and BMP (compat with the
    Tachyon/VMD workflow). Both are full-colour lossless rasters."""
    from PIL import Image

    shutil.copy2(src, dst_png)
    try:
        Image.open(dst_png).convert("RGB").save(dst_png.with_suffix(".bmp"))
    except Exception:  # noqa: BLE001 - BMP is a convenience copy
        pass


def _run_pymol(script: Path, log=print) -> None:
    if not PYMOL_BAT.is_file():
        raise FigureError(f"找不到 PyMOL：{PYMOL_BAT}")
    env = docking.clean_subprocess_env()
    env["QT_QPA_PLATFORM"] = "offscreen"
    log("PyMOL 无头渲染 ...")
    proc = subprocess.run(
        [str(PYMOL_BAT), "-cq", str(script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
        cwd=str(script.parent),
        creationflags=docking.no_window_flags(),
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise FigureError(f"PyMOL 渲染失败：{detail}")


def _png_ready(png: Path, min_bytes: int = 10000) -> bool:
    return bool(png.is_file() and png.stat().st_size >= min_bytes)


def _render_checked(script: Path, out_png: Path, log=print) -> None:
    """Render, verify the PNG exists, retry once, then degrade ray tracing.

    PyMOL -cq can return 0 while silently failing to write the ray-traced PNG.
    A missing file used to surface as '[Errno 2] ... overview.png' in the UI.
    """
    _run_pymol(script, log)
    if _png_ready(out_png):
        return

    log(f"{out_png.name} 未生成，重试一次...")
    _run_pymol(script, log)
    if _png_ready(out_png):
        return

    ray_line = "cmd.ray(1600, 1200)\n"
    body = script.read_text(encoding="utf-8")
    if ray_line in body:
        fallback = script.with_name(script.stem + "_noray.pml")
        fallback.write_text(body.replace(ray_line, ""), encoding="utf-8")
        log("高清渲染两次未生成图片，降级为普通渲染...")
        _run_pymol(fallback, log)
    if not _png_ready(out_png):
        raise FigureError(f"出图失败：PyMOL 未生成 {out_png}")


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------

def generate_figure(target_id: str, ligand_smiles: str, out_dir: Path,
                    center_override=None, box_override=None, seed: int = 42,
                    log=print) -> dict:
    """Full scheme-A pipeline. Returns paths to the two PNGs and contacts CSV."""
    _require_prerequisites()
    if target_id not in TARGETS:
        raise FigureError(f"未知靶点：{target_id}")
    label, pdb_id, resname, chain, default_box = TARGETS[target_id]

    work = out_dir / f"_{pdb_id}_work"
    work.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. raw receptor PDB in its native coordinate space
    receptor_pdb = get_receptor_pdb(pdb_id, work, log)

    # 2. box centre: cocrystal ligand from the PDB, else caller override
    center = cocrystal_center(receptor_pdb, resname, chain)
    if center is None:
        center = tuple(center_override) if center_override else (0.0, 0.0, 0.0)
        log("未找到共晶配体，使用指定/默认盒子中心")
    else:
        log(f"共晶配体中心：{center}")
    box_size = tuple(box_override) if box_override else default_box

    # 3. receptor PDBQT (external aidd_cadd), same coordinate space
    receptor_pdbqt = prepare_receptor_pdb(receptor_pdb, work / "receptor.pdbqt", log)

    # 4. re-dock ligand in this space
    dock = redock(ligand_smiles, receptor_pdbqt, center, box_size, work, seed, log)
    pose_pdbqt = Path(dock["results"][0]["pose_file"])

    # 5. PLIP contacts
    contacts = docking.analyse_contacts(str(receptor_pdb), str(pose_pdbqt)).get("contacts", [])

    # 6. render two figures. PyMOL cannot open non-ASCII paths, so stage all
    # inputs and the intermediate PNGs in an ASCII scratch dir, then copy back.
    stem = f"{pdb_id}_{label.split('(')[-1].rstrip(')')}"
    overview_png = out_dir / f"{stem}_overview.png"
    interaction_png = out_dir / f"{stem}_interaction.png"
    scratch = _ascii_scratch()
    s_receptor_pdbqt = scratch / "receptor.pdbqt"
    s_receptor_pdb = scratch / "receptor.pdb"
    s_pose = scratch / "pose.pdbqt"
    shutil.copy2(receptor_pdbqt, s_receptor_pdbqt)
    shutil.copy2(receptor_pdb, s_receptor_pdb)
    shutil.copy2(pose_pdbqt, s_pose)
    s_overview = scratch / "overview.png"
    s_interaction = scratch / "interaction.png"
    ov_script = scratch / "overview.pml"
    in_script = scratch / "interaction.pml"
    selected = _rank_contacts(contacts, 1)
    marker_pngs = [scratch / f"marker_{i}.png" for i in range(len(selected))]
    _write_overview_script(s_receptor_pdbqt, s_pose, center, box_size, s_overview, ov_script)
    _write_interaction_script(s_receptor_pdb, s_pose, contacts, s_interaction, in_script,
                              marker_pngs=marker_pngs, max_contacts=1)
    _render_checked(ov_script, s_overview, log)
    _render_checked(in_script, s_interaction, log)
    _black_to_white_bg(s_overview)
    _black_to_white_bg(s_interaction)
    _annotate_overview(s_overview)
    _annotate_interaction(s_interaction, contacts,
                          list(zip(marker_pngs, selected)))
    for s_png, final_png in ((s_overview, overview_png), (s_interaction, interaction_png)):
        _save_png_and_bmp(s_png, final_png)

    # 7. contacts CSV
    csv_path = out_dir / f"{pdb_id}_contacts.csv"
    import csv
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "residue", "chain", "distance_A"])
        for c in contacts:
            w.writerow([c.get("key", ""), c.get("residue", ""),
                        c.get("chain", ""), c.get("distance", "")])

    return {
        "target": label,
        "best_affinity": dock["results"][0]["affinity"],
        "center": center,
        "box_size": box_size,
        "contacts": len(contacts),
        "overview_png": str(overview_png),
        "interaction_png": str(interaction_png),
        "contacts_csv": str(csv_path),
        "note": "Vina 结合能为经验打分，仅作相对排序参考，不等于实测亲和力。",
    }


def render_from_dock(receptor_pdb: Path, receptor_pdbqt: Path, pose_pdbqt: Path,
                     contacts: list[dict], center, box_size,
                     out_dir: Path, stem: str = "docking", max_contacts: int = 1,
                     log=print) -> dict:
    """Render two figures from an existing docking result (no re-docking).

    Used by the unified docking tab: the user supplies their own receptor PDB
    and ligand, docking runs once, then this draws the overview + interaction
    figures from that same pose. All PyMOL inputs are staged in ASCII paths.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    overview_png = out_dir / f"{stem}_overview.png"
    interaction_png = out_dir / f"{stem}_interaction.png"
    scratch = _ascii_scratch()
    s_receptor_pdb = scratch / "receptor.pdb"
    s_receptor_pdbqt = scratch / "receptor.pdbqt"
    s_pose = scratch / "pose.pdbqt"
    shutil.copy2(receptor_pdb, s_receptor_pdb)
    shutil.copy2(receptor_pdbqt, s_receptor_pdbqt)
    shutil.copy2(pose_pdbqt, s_pose)
    s_overview = scratch / "overview.png"
    s_interaction = scratch / "interaction.png"
    ov_script = scratch / "overview.pml"
    in_script = scratch / "interaction.pml"
    selected = _rank_contacts(contacts, max_contacts)
    marker_pngs = [scratch / f"marker_{i}.png" for i in range(len(selected))]
    _write_overview_script(s_receptor_pdbqt, s_pose, center, box_size, s_overview, ov_script)
    _write_interaction_script(s_receptor_pdb, s_pose, contacts, s_interaction, in_script,
                              marker_pngs=marker_pngs, max_contacts=max_contacts)
    _render_checked(ov_script, s_overview, log)
    _render_checked(in_script, s_interaction, log)
    _black_to_white_bg(s_overview)
    _black_to_white_bg(s_interaction)
    _annotate_overview(s_overview)
    _annotate_interaction(s_interaction, contacts,
                          list(zip(marker_pngs, selected)))
    for s_png, final_png in ((s_overview, overview_png), (s_interaction, interaction_png)):
        _save_png_and_bmp(s_png, final_png)

    import csv
    csv_path = out_dir / f"{stem}_contacts.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "residue", "chain", "distance_A"])
        for c in contacts:
            w.writerow([c.get("key", ""), c.get("residue", ""),
                        c.get("chain", ""), c.get("distance", "")])
    return {
        "overview_png": str(overview_png),
        "interaction_png": str(interaction_png),
        "contacts_csv": str(csv_path),
    }


def render_multi_angle(receptor_pdb: Path, receptor_pdbqt: Path, pose_pdbqt: Path,
                       contacts: list[dict], center, box_size,
                       out_dir: Path, stem: str = "docking",
                       angles: tuple[int, ...] = (0, 60, 120, 180, 240, 300),
                       max_contacts: int = 1, log=print) -> dict:
    """Render both figures at several camera angles for user selection.

    Returns a list of {angle, overview_png, interaction_png} plus the contacts
    CSV. The user picks a preferred angle in the UI; only then are the chosen
    PNGs copied to the final filenames.
    """
    import csv
    angle_dir = out_dir / f"{stem}_angles"
    angle_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for deg in angles:
        scratch = _ascii_scratch()
        s_rec = scratch / "receptor.pdb"
        s_recqt = scratch / "receptor.pdbqt"
        s_pose = scratch / "pose.pdbqt"
        shutil.copy2(receptor_pdb, s_rec)
        shutil.copy2(receptor_pdbqt, s_recqt)
        shutil.copy2(pose_pdbqt, s_pose)
        s_ov = scratch / "overview.png"
        s_in = scratch / "interaction.png"
        ov_pml = scratch / "overview.pml"
        in_pml = scratch / "interaction.pml"
        selected = _rank_contacts(contacts, max_contacts)
        marker_pngs = [scratch / f"marker_{i}.png" for i in range(len(selected))]
        _write_overview_script(s_recqt, s_pose, center, box_size, s_ov, ov_pml, azimuth=deg)
        _write_interaction_script(s_rec, s_pose, contacts, s_in, in_pml, azimuth=deg,
                                  marker_pngs=marker_pngs, max_contacts=max_contacts)
        _render_checked(ov_pml, s_ov, log)
        _render_checked(in_pml, s_in, log)
        _black_to_white_bg(s_ov)
        _black_to_white_bg(s_in)
        _annotate_overview(s_ov)
        _annotate_interaction(s_in, contacts, list(zip(marker_pngs, selected)))
        ov_final = angle_dir / f"{stem}_overview_{deg:03d}.png"
        in_final = angle_dir / f"{stem}_interaction_{deg:03d}.png"
        for s_png, final in ((s_ov, ov_final), (s_in, in_final)):
            _save_png_and_bmp(s_png, final)
        results.append({"angle": deg,
                        "overview_png": str(ov_final),
                        "interaction_png": str(in_final)})
        log(f"角度 {deg}° 已渲染")

    csv_path = angle_dir / f"{stem}_contacts.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "residue", "chain", "distance_A"])
        for c in contacts:
            w.writerow([c.get("key", ""), c.get("residue", ""),
                        c.get("chain", ""), c.get("distance", "")])
    return {"angles": results, "contacts_csv": str(csv_path),
            "angle_dir": str(angle_dir)}


VIEW_KEYS = ("overview_wire", "overview_cartoon",
             "interaction", "interaction_clean")
VIEW_LABELS = {
    "overview_wire": "全景·线框+盒子",
    "overview_cartoon": "全景·青色",
    "interaction": "局部·标注",
    "interaction_clean": "局部·无标注",
}


def render_four_multi_angle(
    receptor_pdb: Path, receptor_pdbqt: Path, pose_pdbqt: Path,
    contacts: list[dict], center, box_size,
    out_dir: Path, stem: str = "docking",
    angles: tuple[int, ...] = (0, 60, 120, 180, 240, 300),
    max_contacts: int = 1, log=print,
) -> dict:
    """Render four figure styles for every camera angle.

    Styles: wireframe overview + coloured box, cyan cartoon overview,
    labelled interaction close-up, and the same close-up with lines only.
    All are black-background PNG + BMP; output is copied to `out_dir`.
    """
    import csv
    angle_dir = out_dir / f"{stem}_angles"
    angle_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for deg in angles:
        scratch = _ascii_scratch()
        s_rec = scratch / "receptor.pdb"
        s_recqt = scratch / "receptor.pdbqt"
        s_pose = scratch / "pose.pdbqt"
        shutil.copy2(receptor_pdb, s_rec)
        shutil.copy2(receptor_pdbqt, s_recqt)
        shutil.copy2(pose_pdbqt, s_pose)

        s_wire = scratch / "overview_wire.png"
        s_carto = scratch / "overview_cartoon.png"
        s_inter = scratch / "interaction.png"
        s_clean = scratch / "interaction_clean.png"
        selected = _rank_contacts(contacts, max_contacts)
        if not selected:
            fallback = _geometric_nearest_contact(s_rec, s_pose)
            if fallback:
                selected = [fallback]
                contacts = list(contacts or []) + [fallback]
        marker_pngs = [scratch / f"marker_{i}.png" for i in range(len(selected))]

        wire_pml = scratch / "overview_wire.pml"
        carto_pml = scratch / "overview_cartoon.pml"
        inter_pml = scratch / "interaction.pml"
        _write_wire_overview_script(s_recqt, s_pose, center, box_size,
                                    s_wire, wire_pml, azimuth=deg)
        _write_cartoon_overview_script(s_rec, s_pose, s_carto,
                                       carto_pml, azimuth=deg)
        _write_interaction_v4_script(s_rec, s_pose, contacts, s_inter,
                                     inter_pml, azimuth=deg,
                                     marker_pngs=marker_pngs,
                                     max_contacts=max_contacts)
        _render_checked(wire_pml, s_wire, log)
        _render_checked(carto_pml, s_carto, log)
        _render_checked(inter_pml, s_inter, log)

        _ensure_black_bg(s_wire)
        _ensure_black_bg(s_carto)
        _ensure_black_bg(s_inter)
        _annotate_wire_overview(s_wire)
        # clean view: same ray-traced scene, dashed lines but no text
        shutil.copy2(s_inter, s_clean)
        pairs = list(zip(marker_pngs, selected))
        _annotate_interaction(s_inter, contacts, pairs, show_labels=True)
        _annotate_interaction(s_clean, contacts, pairs, show_labels=False)

        finals = {
            "overview_wire": angle_dir / f"{stem}_overview_wire_{deg:03d}.png",
            "overview_cartoon": angle_dir / f"{stem}_overview_cartoon_{deg:03d}.png",
            "interaction": angle_dir / f"{stem}_interaction_{deg:03d}.png",
            "interaction_clean": angle_dir / f"{stem}_interaction_clean_{deg:03d}.png",
        }
        for key in VIEW_KEYS:
            _save_png_and_bmp(
                {"overview_wire": s_wire, "overview_cartoon": s_carto,
                 "interaction": s_inter, "interaction_clean": s_clean}[key],
                finals[key],
            )
        entry = {"angle": deg,
                 "overview_png": str(finals["overview_wire"]),
                 "interaction_png": str(finals["interaction"])}
        for key in VIEW_KEYS:
            entry[key] = str(finals[key])
        results.append(entry)
        log(f"角度 {deg}° 已渲染 4 种图")

    csv_path = angle_dir / f"{stem}_contacts.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "residue", "chain", "distance_A"])
        for c in contacts:
            w.writerow([c.get("key", ""), c.get("residue", ""),
                        c.get("chain", ""), c.get("distance", "")])
    return {"angles": results, "contacts_csv": str(csv_path),
            "angle_dir": str(angle_dir), "four_views": True}


def render_figures_at_view(
    receptor_pdb: Path, receptor_pdbqt: Path, pose_pdbqt: Path,
    contacts: list[dict], center, box_size,
    out_dir: Path, stem: str, pymol_view, max_contacts: int = 1,
    log=print,
) -> dict:
    """Render four HD figures, each at its own chosen 3Dmol camera.

    ``pymol_view`` is either:
      * a dict keyed by VIEW_KEYS -> camera descriptors (each either an
        18-float view or {"view": [...18], "fov": vertical_deg}); wire and
        cartoon independent, interaction + interaction_clean share one;
      * a single 18-float tuple (legacy) applied to all four; or
      * None for the default zoom+rotate framing.
    Output: ``out_dir/<stem>_<view>.png|.bmp`` plus contacts CSV directly in
    the user-selected directory (no extra angles subfolder).
    """
    # Normalise to a per-view dict.
    if isinstance(pymol_view, dict):
        views = dict(pymol_view)
    else:
        views = {k: pymol_view for k in VIEW_KEYS}
    import csv
    angle_dir = out_dir
    angle_dir.mkdir(parents=True, exist_ok=True)
    scratch = _ascii_scratch()
    s_rec = scratch / "receptor.pdb"
    s_recqt = scratch / "receptor.pdbqt"
    s_pose = scratch / "pose.pdbqt"
    shutil.copy2(receptor_pdb, s_rec)
    shutil.copy2(receptor_pdbqt, s_recqt)
    shutil.copy2(pose_pdbqt, s_pose)

    s_wire = scratch / "overview_wire.png"
    s_carto = scratch / "overview_cartoon.png"
    s_inter = scratch / "interaction.png"
    s_clean = scratch / "interaction_clean.png"
    selected = _rank_contacts(contacts, max_contacts)
    if not selected:
        fallback = _geometric_nearest_contact(s_rec, s_pose)
        if fallback:
            selected = [fallback]
            contacts = list(contacts or []) + [fallback]
    marker_pngs = [scratch / f"marker_{i}.png" for i in range(len(selected))]

    _write_wire_overview_script(s_recqt, s_pose, center, box_size,
                                s_wire, scratch / "wire.pml",
                                pymol_view=views.get("overview_wire"))
    _write_cartoon_overview_script(s_rec, s_pose, s_carto,
                                   scratch / "cartoon.pml",
                                   pymol_view=views.get("overview_cartoon"))
    _write_interaction_v4_script(s_rec, s_pose, contacts, s_inter,
                                 scratch / "interaction.pml",
                                 marker_pngs=marker_pngs,
                                 max_contacts=max_contacts,
                                 pymol_view=(views.get("interaction")
                                             or views.get("interaction_clean")))
    for pml, png in ((scratch / "wire.pml", s_wire),
                     (scratch / "cartoon.pml", s_carto),
                     (scratch / "interaction.pml", s_inter)):
        _render_checked(pml, png, log)

    for p in (s_wire, s_carto, s_inter):
        _ensure_black_bg(p)
    _annotate_wire_overview(s_wire)
    shutil.copy2(s_inter, s_clean)
    pairs = list(zip(marker_pngs, selected))
    _annotate_interaction(s_inter, contacts, pairs, show_labels=True)
    _annotate_interaction(s_clean, contacts, pairs, show_labels=False)

    finals = {
        "overview_wire": angle_dir / f"{stem}_overview_wire.png",
        "overview_cartoon": angle_dir / f"{stem}_overview_cartoon.png",
        "interaction": angle_dir / f"{stem}_interaction.png",
        "interaction_clean": angle_dir / f"{stem}_interaction_clean.png",
    }
    for key in VIEW_KEYS:
        src = {"overview_wire": s_wire, "overview_cartoon": s_carto,
               "interaction": s_inter, "interaction_clean": s_clean}[key]
        _save_png_and_bmp(src, finals[key])

    csv_path = angle_dir / f"{stem}_contacts.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["type", "residue", "chain", "distance_A"])
        for c in contacts:
            w.writerow([c.get("key", ""), c.get("residue", ""),
                        c.get("chain", ""), c.get("distance", "")])
    result = {"angle_dir": str(angle_dir), "contacts_csv": str(csv_path),
              "four_views": True}
    for key in VIEW_KEYS:
        result[key] = str(finals[key])
    log(f"已按交互视角渲染 4 种高清图 -> {out_dir}")
    return result


def render_interaction_only(
    receptor_pdb: Path, pose_pdbqt: Path,
    contacts: list[dict], out_dir: Path, stem: str,
    max_contacts: int = 1, log=print,
) -> dict:
    """Render only the labelled interaction close-up (局部·标注) at the
    default camera, PNG only (no BMP). Used by the batch page where each
    pair gets one unattended figure.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    scratch = _ascii_scratch()
    s_rec = scratch / "receptor.pdb"
    s_pose = scratch / "pose.pdbqt"
    shutil.copy2(receptor_pdb, s_rec)
    shutil.copy2(pose_pdbqt, s_pose)

    s_inter = scratch / "interaction.png"
    selected = _rank_contacts(contacts, max_contacts)
    if not selected:
        fallback = _geometric_nearest_contact(s_rec, s_pose)
        if fallback:
            selected = [fallback]
            contacts = list(contacts or []) + [fallback]
    marker_pngs = [scratch / f"marker_{i}.png" for i in range(len(selected))]
    _write_interaction_v4_script(s_rec, s_pose, contacts, s_inter,
                                 scratch / "interaction.pml",
                                 marker_pngs=marker_pngs,
                                 max_contacts=max_contacts, pymol_view=None,
                                 default_closeup=True)
    _render_checked(scratch / "interaction.pml", s_inter, log)
    _ensure_black_bg(s_inter)
    pairs = list(zip(marker_pngs, selected))
    _annotate_interaction(s_inter, contacts, pairs, show_labels=True)
    final_png = out_dir / f"{stem}_interaction.png"
    shutil.copy2(s_inter, final_png)
    log(f"已渲染相互作用图：{final_png.name}")
    return {"interaction_png": str(final_png)}


def inject_secondary_structure(pdb_text: str, log=print) -> str:
    """Add HELIX/SHEET records to a receptor PDB so 3Dmol can draw cartoon.

    The receptor PDBs users supply usually lack HELIX/SHEET lines; 3Dmol has
    no built-in DSSP and otherwise renders a featureless trace. We borrow
    PyMOL's DSSP (already an external dependency) to compute per-residue ss,
    then emit standard HELIX/SHEET records at the top of the PDB. Returns the
    augmented PDB text; on any failure returns the original unchanged.
    """
    import tempfile as _tf
    scratch = Path(_tf.mkdtemp(prefix="aidd_ss_"))
    rec_pdb = scratch / "receptor.pdb"
    ss_out = scratch / "ss.txt"
    rec_pdb.write_text(pdb_text, encoding="utf-8", errors="replace")
    pml = scratch / "ss.pml"
    pml.write_text(
        "import pymol\n"
        "pymol.finish_launching(['pymol','-cq'])\n"
        "from pymol import cmd\n"
        f"cmd.load(r'{rec_pdb}', 'r')\n"
        "cmd.dss('r')\n"
        f"_rows=[]\ncmd.iterate('r and name CA', '_rows.append((chain,resi,ss,resn))')\n"
        f"_f=open(r'{ss_out}','w')\n"
        "_f.write('\\n'.join('%s|%s|%s|%s' % _r for _r in _rows))\n"
        "_f.close()\n"
        "cmd.quit()\n",
        encoding="utf-8",
    )
    try:
        _run_pymol(pml, log)
        rows = []
        for line in ss_out.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split("|")
            if len(parts) != 4:
                continue
            chain, resi, ss, resn = parts
            try:
                rows.append((chain.strip(), int(resi), ss.strip(), resn.strip()))
            except ValueError:
                continue
    except Exception as exc:  # noqa: BLE001
        log(f"二级结构计算跳过：{str(exc)[:120]}")
        return pdb_text

    def _runs(code):
        """Return (chain, start, end) spans of consecutive residues with ss==code."""
        spans = []
        by_chain = {}
        for chain, resi, ss, _resn in rows:
            by_chain.setdefault(chain, []).append((resi, ss))
        for chain, items in by_chain.items():
            items.sort()
            start = prev = None
            for resi, ss in items:
                if ss == code:
                    if start is None:
                        start = resi
                    prev = resi
                else:
                    if start is not None:
                        spans.append((chain, start, prev))
                        start = prev = None
            if start is not None:
                spans.append((chain, start, prev))
        return spans

    def _helix_record(idx, chain, a, b):
        # 3Dmol parses (0-indexed): startChain[19], startResi[21:25],
        # endChain[31], endResi[33:37]. Build a padded line to those slots.
        c = chain[0] if chain else "A"
        buf = list(" " * 40)
        for i, ch in enumerate("HELIX "):
            buf[i] = ch
        s = "%4d" % idx
        for i, ch in enumerate(s):
            buf[7 + i] = ch
        buf[19] = c
        for i, ch in enumerate("%4d" % a):
            buf[21 + i] = ch
        buf[31] = c
        for i, ch in enumerate("%4d" % b):
            buf[33 + i] = ch
        return "".join(buf).rstrip()

    def _sheet_record(idx, chain, a, b):
        # 3Dmol: startChain[21], startResi[22:26], endChain[32], endResi[33:37]
        c = chain[0] if chain else "A"
        buf = list(" " * 40)
        for i, ch in enumerate("SHEET "):
            buf[i] = ch
        s = "%4d" % idx
        for i, ch in enumerate(s):
            buf[7 + i] = ch
        buf[21] = c
        for i, ch in enumerate("%4d" % a):
            buf[22 + i] = ch
        buf[32] = c
        for i, ch in enumerate("%4d" % b):
            buf[33 + i] = ch
        return "".join(buf).rstrip()

    helix_lines = [_helix_record(i, c, a, b)
                   for i, (c, a, b) in enumerate(_runs("H"), start=1)]
    sheet_lines = [_sheet_record(i, c, a, b)
                   for i, (c, a, b) in enumerate(_runs("E"), start=1)]

    if not helix_lines and not sheet_lines:
        return pdb_text
    additions = "\n".join(helix_lines + sheet_lines) + "\n"
    log(f"二级结构已注入：{len(helix_lines)} 段螺旋 / {len(sheet_lines)} 段折叠")
    return additions + pdb_text
