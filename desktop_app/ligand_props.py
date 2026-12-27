# -*- coding: utf-8 -*-
"""Ligand physicochemical / drug-likeness descriptors (RDKit only, no new deps).

Used by the generation page (per-molecule rows + CSV), the single docking
page (result table + Excel 「配体性质」 sheet) and the batch page (table column
+ Excel columns). All numbers are computed from the 2D graph; nothing here
depends on the GUI.
"""
from __future__ import annotations

from pathlib import Path

from rdkit import Chem, RDLogger
from rdkit.Chem import Crippen, Descriptors, QED, rdMolDescriptors

RDLogger.DisableLog("rdApp.error")

# Column order used by CSV / Excel exports.
PROP_COLUMNS = [
    ("mw", "MW"),
    ("logp", "cLogP"),
    ("tpsa", "TPSA"),
    ("hbd", "HBD"),
    ("hba", "HBA"),
    ("rotb", "可旋转键"),
    ("arom_rings", "芳香环"),
    ("qed", "QED"),
    ("lipinski_violations", "Lipinski 违规数"),
    ("formula", "分子式"),
]


def describe_mol(mol) -> dict | None:
    """Compute the descriptor dict for an RDKit mol (None on failure)."""
    if mol is None:
        return None
    try:
        mw = float(Descriptors.MolWt(mol))
        logp = float(Crippen.MolLogP(mol))
        tpsa = float(rdMolDescriptors.CalcTPSA(mol))
        try:
            hbd = int(rdMolDescriptors.CalcNumHDonors(mol))
            hba = int(rdMolDescriptors.CalcNumHAcceptors(mol))
        except AttributeError:
            from rdkit.Chem import Lipinski
            hbd = int(Lipinski.NumHDonors(mol))
            hba = int(Lipinski.NumHAcceptors(mol))
        rotb = int(rdMolDescriptors.CalcNumRotatableBonds(mol))
        arom = int(rdMolDescriptors.CalcNumAromaticRings(mol))
        heavy = int(mol.GetNumHeavyAtoms())
        try:
            qed = float(QED.qed(mol))
        except Exception:  # noqa: BLE001
            qed = None
        viol = int(sum([mw > 500.0, logp > 5.0, hbd > 5, hba > 10]))
        formula = rdMolDescriptors.CalcMolFormula(mol)
        return {
            "mw": round(mw, 2),
            "logp": round(logp, 2),
            "tpsa": round(tpsa, 2),
            "hbd": hbd,
            "hba": hba,
            "rotb": rotb,
            "arom_rings": arom,
            "heavy": heavy,
            "qed": round(qed, 3) if qed is not None else None,
            "lipinski_violations": viol,
            "lipinski_ok": viol == 0,
            "formula": formula,
        }
    except Exception:  # noqa: BLE001
        return None


def describe_smiles(smiles: str) -> dict | None:
    """Compute descriptors from a SMILES string."""
    text = str(smiles or "").strip()
    if not text:
        return None
    mol = Chem.MolFromSmiles(text)
    if mol is None:
        return None
    return describe_mol(mol)


def describe_pdbqt(path: str) -> tuple[dict | None, str]:
    """Rebuild the ligand from a meeko PDBQT (REMARK SMILES) and describe it.

    Returns ``(props, smiles)``; ``(None, "")`` when the PDBQT carries no
    SMILES remark (e.g. a bare Vina pose without remarks).
    """
    try:
        from meeko import PDBQTMolecule, RDKitMolCreate
        pmol = PDBQTMolecule.from_file(str(path), is_dlg=False)
        mols = RDKitMolCreate.from_pdbqt_mol(pmol)
        if mols:
            mol = mols[0]
            smiles = Chem.MolToSmiles(Chem.RemoveHs(mol))
            return describe_smiles(smiles), smiles
    except Exception:  # noqa: BLE001
        pass
    return None, ""


def describe_file(path: str) -> tuple[dict | None, str]:
    """Best-effort descriptors from a ligand file (sdf/mol/mol2/pdb/pdbqt/smi)."""
    p = Path(str(path or ""))
    if not p.is_file():
        return None, ""
    ext = p.suffix.lower()
    if ext == ".pdbqt":
        return describe_pdbqt(str(p))
    try:
        if ext in (".smi", ".txt"):
            text = p.read_text(encoding="utf-8", errors="replace")
            smi = next((ln.strip() for ln in text.splitlines()
                        if ln.strip() and not ln.startswith("#")), "")
            return describe_smiles(smi), smi
        if ext == ".sdf":
            mol = next((m for m in Chem.SDMolSupplier(str(p), removeHs=True)
                        if m is not None), None)
        elif ext in (".mol", ".mdl"):
            mol = Chem.MolFromMolFile(str(p), removeHs=True)
        elif ext == ".mol2":
            mol = Chem.MolFromMol2File(str(p), removeHs=True)
        elif ext in (".pdb", ".ent"):
            mol = Chem.MolFromPDBFile(str(p), removeHs=True)
        else:
            mol = None
        if mol is None:
            return None, ""
        smiles = Chem.MolToSmiles(mol)
        return describe_smiles(smiles), smiles
    except Exception:  # noqa: BLE001
        return None, ""


def summary_text(props: dict | None) -> str:
    """Compact table cell text: '✔ 类药' or '✗ 2 项' or '-'."""
    if not props:
        return "-"
    if props.get("lipinski_ok"):
        return "✔ 类药"
    return f"✗ {props.get('lipinski_violations', '?')} 项"


def tooltip_text(props: dict | None, smiles: str = "") -> str:
    """Multi-line tooltip with the full descriptor breakdown."""
    if not props:
        return "无性质数据（缺少配体 SMILES）"
    lines = []
    if smiles:
        lines.append(f"SMILES: {smiles}")
    lines += [
        f"分子式: {props.get('formula', '-')}    分子量: {props.get('mw', '-')}",
        f"cLogP: {props.get('logp', '-')}    TPSA: {props.get('tpsa', '-')} Å²",
        f"氢键供体: {props.get('hbd', '-')}    受体: {props.get('hba', '-')}",
        f"可旋转键: {props.get('rotb', '-')}    芳香环: {props.get('arom_rings', '-')}",
        f"QED: {props.get('qed', '-')}    Lipinski 违规: {props.get('lipinski_violations', '-')} 项",
        "Lipinski 判据: MW≤500、cLogP≤5、HBD≤5、HBA≤10",
    ]
    return "\n".join(lines)


def rows_for_xlsx(props: dict | None, smiles: str = "") -> list[list]:
    """Rows for the docking Excel 「配体性质」 sheet."""
    if not props:
        return [["项目", "数值"], ["说明", "无法计算：配体缺少 SMILES 信息"]]
    rows = [["项目", "数值"]]
    if smiles:
        rows.append(["SMILES", smiles])
    rows += [
        ["分子式", props.get("formula", "")],
        ["分子量 (MW)", props.get("mw", "")],
        ["cLogP", props.get("logp", "")],
        ["TPSA (Å²)", props.get("tpsa", "")],
        ["氢键供体 (HBD)", props.get("hbd", "")],
        ["氢键受体 (HBA)", props.get("hba", "")],
        ["可旋转键", props.get("rotb", "")],
        ["芳香环数", props.get("arom_rings", "")],
        ["重原子数", props.get("heavy", "")],
        ["QED", props.get("qed", "")],
        ["Lipinski 违规数", props.get("lipinski_violations", "")],
        ["类药性结论", "通过（0 项违规）" if props.get("lipinski_ok")
         else f"不通过（{props.get('lipinski_violations')} 项违规）"],
        ["判据说明", "Lipinski 五规则常用 4 项：MW≤500、cLogP≤5、HBD≤5、HBA≤10；"
                    "QED 为类药性综合估计（0–1，越大越好）"],
    ]
    return rows
