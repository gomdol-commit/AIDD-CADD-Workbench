# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the AIDD/CADD workbench (single-file exe).

Build (from the aidd_cadd environment):
    conda run -n aidd_cadd pyinstaller desktop_app\\build.spec --noconfirm
"""
from pathlib import Path
import glob

APP = Path(SPECPATH)


def _pkg_dir(name: str, fallback: str) -> Path:
    """Locate a package directory from the interpreter running PyInstaller."""
    try:
        import importlib.util
        spec = importlib.util.find_spec(name)
        if spec and spec.origin:
            return Path(spec.origin).resolve().parent
    except Exception:  # noqa: BLE001
        pass
    return Path(fallback)


# Build happens in the aidd_cadd env (PySide6 + WebEngine + PyInstaller).
MEEKO_DATA = _pkg_dir(
    "meeko",
    r"C:\Users\17806\AppData\Local\Temp\AIDD_prep_scratch\aidd310"
    r"\Lib\site-packages\meeko") / "data"
# OpenBabel data (atom types, parameters) + format/plugin descriptors. Without
# these, frozen PLIP can import but fails to perceive/convert the ligand, which
# silently showed 0 contacts in the packaged app.
OPENBABEL_BIN = _pkg_dir(
    "openbabel", r"C:\Users\17806\AppData\Local\Temp\AIDD_prep_scratch\aidd310"
    r"\Lib\site-packages\openbabel") / "bin"
OPENBABEL_DATAS = []
if (OPENBABEL_BIN / "data").is_dir():
    OPENBABEL_DATAS.append((str(OPENBABEL_BIN / "data"), "openbabel/bin/data"))
for _obf in sorted(glob.glob(str(OPENBABEL_BIN / "*.obf"))):
    OPENBABEL_DATAS.append((_obf, "openbabel/bin"))


a = Analysis(
    [str(APP / "main.py")],
    # _vendor holds the PySide6/shiboken6 wheels the app actually runs with
    # (main.py prepends it to sys.path). Without it, PyInstaller would collect
    # the conda env's Qt copy, producing a broken bundle with duplicate Qt DLLs.
    pathex=[str(APP), str(APP / "_vendor")],
    binaries=[],
    datas=[
        # No bundled docking data: the user supplies their own receptor PDB
        # and ligand. Only the icon and the Vina engine are embedded.
        (str(APP / "app_icon.ico"), "."),
        # Vina engine: docking_bridge.VINA_EXE resolves to
        # <_MEIPASS>/_vendor/bin/vina.exe at runtime.
        (str(APP / "_vendor" / "bin" / "vina.exe"), "_vendor/bin"),
        # meeko needs its packaged JSON atom parameters at runtime
        # (preparation.py resolves <_MEIPASS>/meeko/data/params/*.json).
        (str(MEEKO_DATA), "meeko/data"),
        # OpenBabel runtime data for PLIP/ligand perception (frozen exe).
        *OPENBABEL_DATAS,
        # 3Dmol interactive viewer assets (HTML + JS) loaded by QWebEngineView.
        (str(APP / "web" / "viewer.html"), "web"),
        (str(APP / "web" / "3Dmol-min.js"), "web"),
        # MolGPT generation worker + vendored model/vocab files. Executed by
        # the portable env python (torch lives there, not in this exe).
        (str(APP / "data" / "gen"), "data/gen"),
        # MD worker script, executed by the separate envs\md_env python.
        (str(APP / "data" / "md"), "data/md"),
    ],
    hiddenimports=[
        # Cheminformatics + docking (no torch / FLAME).
        "numpy",
        "rdkit", "rdkit.Chem", "rdkit.Chem.Draw", "rdkit.Chem.rdMolDescriptors",
        "meeko", "plip", "openbabel", "openbabel.openbabel", "openbabel.pybel",
        "gemmi", "lxml", "PIL", "PIL.Image", "PIL.ImageDraw", "PIL.ImageFont",
        # meeko's molecule_pdbqt/receptor_pdbqt import scipy.spatial directly.
        "scipy", "scipy.spatial", "scipy.ndimage",
        # Qt + WebEngine (3Dmol interactive viewer)
        "PySide6", "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets",
        "PySide6.QtSvg", "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineCore", "PySide6.QtWebChannel", "PySide6.QtNetwork",
        "PySide6.QtQml", "PySide6.QtQuick",
        "molecule_viewer", "batch_bridge", "widgets.batch_panel",
        "gen_bridge", "widgets.gen_panel", "widgets.nav_shell",
        "md_bridge", "widgets.md_panel",
        "ligand_props", "ui_errors", "ui_tables",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # FLAME / optical-property stack removed from this build.
        "torch", "torch.cuda", "torch.distributed", "sklearn",
        "h5py", "joblib", "pandas", "engine", "generate",
        "matplotlib", "IPython", "jupyter", "notebook", "tkinter",
    ],
    noarchive=False,
)

# ---- conservative slimming (GitHub release build) -------------------------
# Drop unused Qt/WebEngine translations: keep only Chinese (.qm zh_CN/zh_TW)
# and the three WebEngine locales the UI can need (zh-CN / zh-TW / en-US).
#
# Also drop MKL kernel variants numpy never loads on x64 Windows (verified in
# env with only rt/core/intel_thread/avx2/def kept: BLAS/LAPACK/VML-free ops,
# det/svd/eig/fft all pass). Keeping mkl_rt/mkl_core/mkl_intel_thread/
# mkl_avx2/mkl_def plus libcblas/liblapack/libblas/libiomp5md is sufficient.
MKL_DROP = {
    "mkl_avx512.2.dll", "mkl_mc3.2.dll", "mkl_tbb_thread.2.dll",
    "mkl_sequential.2.dll",
    "mkl_vml_avx2.2.dll", "mkl_vml_avx512.2.dll", "mkl_vml_cmpt.2.dll",
    "mkl_vml_def.2.dll", "mkl_vml_mc3.2.dll",
    "mkl_scalapack_ilp64.2.dll", "mkl_scalapack_lp64.2.dll",
    "mkl_blacs_ilp64.2.dll", "mkl_blacs_intelmpi_ilp64.2.dll",
    "mkl_blacs_intelmpi_lp64.2.dll", "mkl_blacs_lp64.2.dll",
    "mkl_blacs_msmpi_ilp64.2.dll", "mkl_blacs_msmpi_lp64.2.dll",
    "mkl_cdft_core.2.dll",
}
# DevTools resources are only loaded when a DevTools window is opened.
OTHER_DROP = {"qtwebengine_devtools_resources.pak"}


def _slim_entries(entries):
    kept = []
    for entry in entries:
        dest = str(entry[0]).replace("\\", "/").lower()
        if "translations/qtwebengine_locales/" in dest:
            if not dest.endswith(("/zh-cn.pak", "/zh-tw.pak", "/en-us.pak")):
                continue
        elif "translations/" in dest and dest.endswith(".qm"):
            if "_zh_cn" not in dest and "_zh_tw" not in dest:
                continue
        base = dest.rsplit("/", 1)[-1]
        if base in MKL_DROP or base in OTHER_DROP:
            continue
        kept.append(entry)
    return kept


a.datas = _slim_entries(a.datas)
a.binaries = _slim_entries(a.binaries)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AIDD_CADD_Workbench",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # GUI app: no console window on double-click
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(APP / "app_icon.ico"),
)
