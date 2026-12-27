# -*- coding: utf-8 -*-
"""
engine_bridge.py — the ONLY module that talks to legacy FLAME code and RDKit.

Import-order contract (Windows):
    torch MUST be imported before rdkit, otherwise torch's c10.dll fails to
    initialize with WinError 1114. The legacy engine.py relies on the same rule.
    Every GUI panel must import this module before importing rdkit directly.

Legacy engine loading is LAZY: calling EngineBridge.get_engine() is the only
thing that triggers the expensive model import. Stage 1 (visualization) never
calls it, so the app starts fast even before model files are validated.
"""
from __future__ import annotations

import base64
import os
import sys
import threading
from typing import Any

# --- DLL load order: torch first, rdkit second. Do not reorder. ---
try:
    import torch  # noqa: F401
    _TORCH_OK = True
except Exception:  # pragma: no cover - environment without torch
    _TORCH_OK = False

from rdkit import Chem
from rdkit import RDLogger
from rdkit.Chem import Crippen, Descriptors, Lipinski, rdMolDescriptors
from rdkit.Chem.Draw import rdMolDraw2D

from app_config import FLAME_ROOT, DATA_WORK, DATA_MODELS, RUNTIME_DIR

# RDKit writes parse warnings to stderr; GUI shows its own messages.
RDLogger.DisableLog("rdApp.error")


class BridgeError(Exception):
    """User-facing error from the compute layer."""


class EngineBridge:
    """Bridge to the existing FLAME engine. Lazy-loaded by design."""

    _engine: Any = None
    _error: str | None = None
    _prediction_table: Any = None
    _prediction_lock = threading.Lock()

    @classmethod
    def get_prediction_table(cls):
        """Return the cached 3797-row full-library prediction table.

        Uses predict_patch.safe_predict_all() (index-safe) instead of the
        legacy engine.load() (which has a broken 4088-vs-3797 index). The
        expensive computation runs at most once per process; concurrent
        callers wait on a lock. Caller is responsible for running this off
        the GUI thread -- LibraryLoadWorker does exactly that.
        """
        if cls._prediction_table is not None:
            return cls._prediction_table
        with cls._prediction_lock:
            if cls._prediction_table is None:
                engine = cls.get_engine()
                import predict_patch  # local import keeps Stage 1 startup fast
                table, n = predict_patch.safe_predict_all(engine.generate)
                if n != 3797 or len(table) != 3797:
                    raise BridgeError(
                        f"unexpected prediction library size: rows={len(table)}, n={n}"
                    )
                cls._prediction_table = table
        return cls._prediction_table

    @classmethod
    def safe_recommend(cls, params: dict, top_n: int, out_dir: str) -> dict:
        """Library screening via engine.recommend(), with two repairs.

        1. Inject the cached safe prediction table into the legacy engine so
           load() does not re-run the buggy predict_all() (4088-vs-3797 index).
        2. The legacy build_molblock() references AllChem without importing it
           and its h5 structure directory is absent on this machine, so every
           .mol export fails. Rebuild failing entries here from SMILES with
           explicit AllChem import. FLAME source files are NOT modified.
        """
        engine = cls.get_engine()
        table = cls.get_prediction_table()
        engine._SUB = table
        engine._STD = {c: float(table[c].std() + 1e-9) for c in engine.PRED_COLS}
        result = engine.recommend(params, top_n, out_dir)

        from rdkit.Chem import AllChem  # local import: explicit, fixes legacy bug

        for rec in result["results"]:
            if rec.get("mol_ok"):
                continue
            mol = Chem.MolFromSmiles(rec["smiles"])
            if mol is None:
                continue
            mol = Chem.AddHs(mol)
            try:
                if AllChem.EmbedMolecule(mol, randomSeed=42) == 0:
                    AllChem.MMFFOptimizeMolecule(mol)
                else:
                    # Some SMILES cannot embed in 3D; fall back to 2D coords
                    # so a valid .mol (V2000) is still produced.
                    AllChem.Compute2DCoords(mol)
                block = Chem.MolToMolBlock(mol)
                name = str(rec["mol_name"]).replace("/", "_").replace("\\", "_")[:120]
                path = os.path.join(out_dir, f"{name}.mol")
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(block)
                rec["mol_path"] = path
                rec["mol_ok"] = True
                rec["mol_b64"] = base64.b64encode(block.encode("utf-8")).decode("ascii")
            except Exception:  # noqa: BLE001 - leave mol_ok False, GUI shows it
                continue
        return result

    @classmethod
    def get_engine(cls):
        if cls._engine is None and cls._error is None:
            # In a frozen exe, load the bundled FLAME source; in source runs
            # prefer it too when present so behaviour matches the packaged app.
            bundled = RUNTIME_DIR / "flame" / "app"
            engine_dir = bundled if bundled.is_dir() else FLAME_ROOT / "app"
            if not engine_dir.is_dir():
                cls._error = f"FLAME engine directory not found: {engine_dir}"
                raise BridgeError(cls._error)
            sys.path.insert(0, str(engine_dir))
            try:
                import engine as _e  # type: ignore
                # Redirect the legacy module's data/model paths to the
                # self-contained copy when present. This keeps the packaged
                # exe independent of the external FLAME tree while source runs
                # fall back to the original paths if data/ is absent.
                generate_mod = getattr(_e, "generate", None)
                if generate_mod is not None:
                    generate_mod.OUT = str(DATA_WORK)
                    generate_mod.MODELS = str(DATA_MODELS)
                cls._engine = _e
            except Exception as exc:  # noqa: BLE001
                cls._error = f"Failed to load FLAME engine: {exc}"
                raise BridgeError(cls._error) from exc
        if cls._error is not None and cls._engine is None:
            raise BridgeError(cls._error)
        return cls._engine

    @classmethod
    def status(cls) -> str:
        if cls._engine is not None:
            return "FLAME engine loaded"
        if cls._error is not None:
            return f"FLAME engine unavailable: {cls._error}"
        return "FLAME engine available (not loaded yet)"


def torch_available() -> bool:
    return _TORCH_OK


def parse_smiles(smiles: str) -> Chem.Mol:
    """Parse SMILES. Raises BridgeError with a clear message on failure."""
    text = (smiles or "").strip()
    if not text:
        raise BridgeError("SMILES is empty. Enter a structure first.")
    mol = Chem.MolFromSmiles(text)
    if mol is None:
        raise BridgeError(
            "Invalid SMILES. Check brackets, ring numbers and bond symbols."
        )
    return mol


def canonical_smiles(mol: Chem.Mol) -> str:
    return Chem.MolToSmiles(mol)


def calc_descriptors(mol: Chem.Mol) -> list[tuple[str, str]]:
    """Return basic RDKit descriptors as ordered label/value pairs."""
    return [
        ("Formula", rdMolDescriptors.CalcMolFormula(mol)),
        ("Canonical SMILES", canonical_smiles(mol)),
        ("Molecular weight", f"{Descriptors.MolWt(mol):.2f} g/mol"),
        ("LogP (Crippen)", f"{Crippen.MolLogP(mol):.3f}"),
        ("TPSA", f"{Descriptors.TPSA(mol):.1f} A^2"),
        ("H-bond donors", str(Lipinski.NumHDonors(mol))),
        ("H-bond acceptors", str(Lipinski.NumHAcceptors(mol))),
        ("Rotatable bonds", str(Lipinski.NumRotatableBonds(mol))),
        ("Heavy atoms", str(mol.GetNumHeavyAtoms())),
        ("Rings", str(rdMolDescriptors.CalcNumRings(mol))),
        ("Aromatic rings", str(rdMolDescriptors.CalcNumAromaticRings(mol))),
        ("Fraction Csp3", f"{Descriptors.FractionCSP3(mol):.3f}"),
        ("Molar refractivity", f"{Descriptors.MolMR(mol):.2f}"),
    ]


def render_png(mol: Chem.Mol, width: int = 560, height: int = 420) -> bytes:
    """Render a 2D structure to PNG bytes using RDKit's Cairo backend."""
    drawer = rdMolDraw2D.MolDraw2DCairo(width, height)
    options = drawer.drawOptions()
    options.addStereoAnnotation = True
    drawer.DrawMolecule(mol)
    drawer.FinishDrawing()
    return drawer.GetDrawingText()
