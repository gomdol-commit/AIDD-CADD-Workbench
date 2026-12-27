"""Centralized configuration for the AIDD/CADD desktop app."""

import json
import os
from pathlib import Path

import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _runtime_dir() -> Path:
    """Directory that holds data (bundled or beside the exe).

    Priority for a frozen exe:
      1. data/ next to the exe  (preferred: fast startup, no 82 MB unpack)
      2. data/ inside _MEIPASS  (fallback if data was bundled)
    Source runs use data/ next to the package.
    """
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        beside = exe_dir / "data"
        if beside.is_dir():
            return beside
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle:
            inside = Path(bundle) / "data"
            if inside.is_dir():
                return inside
        return exe_dir
    local = Path(__file__).resolve().parent / "data"
    return local if local.is_dir() else Path(__file__).resolve().parent


RUNTIME_DIR = _runtime_dir()
DATA_DIR = RUNTIME_DIR


def portable_env_root() -> Path:
    """Root of the portable conda environments shipped beside the exe.

    Layout: <exe dir>/envs/aidd_cadd/... and <exe dir>/envs/pymol_render/...
    Frozen exe uses its own folder; source runs use the project folder.
    """
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = Path(__file__).resolve().parent
    return base / "envs"
def _output_dir() -> Path:
    """Results go to a user-writable dir; source runs keep the existing path."""
    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("APPDATA", str(Path.home()))) / "AIDD_CADD_Workbench"
        target = base / "outputs"
        target.mkdir(parents=True, exist_ok=True)
        return target
    return PROJECT_ROOT / "outputs"


OUTPUT_DIR = _output_dir()


def _config_path() -> Path:
    """User-writable config location.

    Source runs keep config.json next to the code (preserves existing user
    settings). A frozen exe writes under %APPDATA% so a read-only install
    directory never breaks preference saving.
    """
    if getattr(sys, "frozen", False):
        base = Path(os.environ.get("APPDATA", str(Path.home()))) / "AIDD_CADD_Workbench"
        base.mkdir(parents=True, exist_ok=True)
        return base / "config.json"
    return Path(__file__).resolve().parent / "config.json"


CONFIG_PATH = _config_path()

APP_TITLE = "AIDD工作台"
APP_VERSION = "0.12.0"

# Default values restored when config.json is absent or unreadable.
DEFAULT_CONFIG = {
    "last_smiles": "CCO",
    "prop_filter": "",
    "targets": {},
    "top_n": 10,
    "csv_dir": "",
    "mol_dir": "",
    # Stage 4 docking inputs. No receptor is preselected by the app.
    "dock_mode": "file",              # "file" or "pdbid"
    "dock_receptor": "",
    "dock_pdb_id": "",
    "dock_chain": "",
    "dock_resname": "",
    "dock_smiles": "CCO",             # batch: one SMILES per line
    "dock_cocrystal_smiles": "",      # self-check / manual-mode ligand
    "dock_center": [0.0, 0.0, 0.0],
    "dock_box_size": [24.0, 20.0, 22.0],
    "dock_exhaustiveness": 32,
    "dock_n_poses": 9,
    "dock_seed": 42,
    # Tab 3 figure output directory (chosen by the user).
    "figure_out_dir": "",
    # Molecule generation page (first tab): MolGPT .pt weights + save dir.
    "gen_model_path": "",
    "gen_out_dir": "",
    "gen_count": 10,
    "gen_seed": 42,
    # Batch docking page (second tab). Inputs are remembered separately from
    # the single-docking page.
    "batch_mode": "multi_ligand",     # "multi_ligand" or "multi_protein"
    "batch_single_file": "",
    "batch_root_dir": "",
    "batch_out_dir": "",
    "batch_exhaustiveness": 32,
    "batch_n_poses": 9,
    "batch_seed": 42,
    "batch_do_figures": True,
    # Molecular dynamics page (fourth tab).
    "md_receptor": "",
    "md_ligand": "",
    "md_out_dir": "",
    "md_ns": 5.0,
    "md_seed": 42,
    "md_save_traj": True,
    # Interface skin: "navy" (default deep navy) or "light" (white).
    "ui_skin": "navy",
    # UI memory: last browsed directory and last window rectangle [x, y, w, h].
    "last_dir": "",
    "win_rect": [],
}


def ensure_output_dir() -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR


def load_config() -> dict:
    """Read config.json from the program directory; fall back to defaults.

    Never raises: corrupt or missing config must not block app startup.
    """
    result = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_PATH.is_file():
            with open(CONFIG_PATH, encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                for key in DEFAULT_CONFIG:
                    if key in data:
                        result[key] = data[key]
    except (OSError, ValueError, TypeError):
        pass
    return result


def save_config(patch: dict) -> None:
    """Merge patch into config.json. Failures are non-fatal."""
    data = load_config()
    data.update(patch)
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Directory memory for file / folder pickers
# ---------------------------------------------------------------------------

def last_dir() -> str:
    """Last directory the user picked from ("" when unknown / gone)."""
    d = str(load_config().get("last_dir", "") or "")
    return d if d and Path(d).is_dir() else ""


def remember_dir(path) -> None:
    """Remember the directory of a picked file (or the picked directory)."""
    try:
        p = Path(str(path))
        d = p if p.is_dir() else p.parent
        if d.is_dir():
            save_config({"last_dir": str(d)})
    except OSError:
        pass


def browse_start(current: str = "") -> str:
    """Start directory for a picker: current path → last_dir → home."""
    cur = str(current or "").strip()
    if cur:
        p = Path(cur)
        if p.exists():
            return str(p if p.is_dir() else p.parent)
    return last_dir() or str(Path.home())
