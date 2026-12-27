# -*- coding: utf-8 -*-
"""Molecular dynamics worker (runs inside envs\\md_env python).

Invoked by md_bridge.run_md():

    python md_worker.py --receptor rec.pdb --ligand pose.pdbqt --out <dir>
                        --ns 5 --seed 42 [--save-trajectory] [--stop-file <f>]

Pipeline (OpenMM):
  receptor PDBFixer clean → ligand (PDBQT/SDF/MOL/PDB) → OpenFF Sage params
  → complex + TIP3P water + 0.15 M NaCl (padding 1.0 nm)
  → minimize → NVT 100 ps (restraints) → NPT 500 ps (restraints)
  → production <ns> (300 K, 1 bar, 2 fs, HBonds, frame every 10 ps)
  → mdtraj analysis + matplotlib charts + md_results.json

Protocol — one JSON object per line on stdout:
  {"event": "log", "msg": "..."}
  {"event": "stage", "stage": "...", "pct": 12, "msg": "..."}
  {"event": "progress", "ns": 1.2, "total_ns": 5.0,
   "speed_ns_day": 35.0, "eta_s": 3600, "pct": 45}
  {"event": "done", "out_dir": "...", "metrics": {...}, "files": {...},
   "params": {...}, "cancelled": false, "notes": [...]}
  {"event": "error", "msg": "..."}          (then exit code 1)
"""
from __future__ import annotations

import argparse
import collections
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np

# ---- OpenMM stack ---------------------------------------------------------
import openmm
from openmm import app, unit
from openmm.app import Modeller, PDBFile
from pdbfixer import PDBFixer
from openff.toolkit import Molecule as OffMolecule
from openff.units import unit as off_unit
try:  # openmmforcefields >= 0.16 renamed OpenFFTemplateGenerator
    from openmmforcefields.generators import SMIRNOFFTemplateGenerator as _TemplateGen
except Exception:  # noqa: BLE001
    from openmmforcefields.generators import OpenFFTemplateGenerator as _TemplateGen

# ---- RDKit / meeko (ligand reading) --------------------------------------
from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem

RDLogger.DisableLog("rdApp.error")

# ---- analysis --------------------------------------------------------------
import mdtraj as md
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

WATER_IONS = {"HOH", "WAT", "TIP3", "NA", "CL", "K", "NA+", "CL-", "SOD", "CLA"}
OPENFF_CANDIDATES = (
    "openff-2.2.1", "openff-2.1.0", "openff-2.0.0",
    "openff_unconstrained-2.2.1.offxml", "openff-2.2.1.offxml",
    "openff_unconstrained-2.1.0.offxml", "openff-2.1.0.offxml",
    "openff_unconstrained-2.0.0.offxml", "openff-2.0.0.offxml",
)
FRAME_PS = 10.0
CHUNK_PS = 50.0


def emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def log(msg: str) -> None:
    emit({"event": "log", "msg": str(msg)})


def stage(name: str, pct: int, msg: str = "") -> None:
    emit({"event": "stage", "stage": name, "pct": int(pct), "msg": msg})


class MdError(Exception):
    """User-facing MD error."""


# ---------------------------------------------------------------------------
# Ligand / receptor preparation
# ---------------------------------------------------------------------------
_AD_TYPE_ELEMENT = {
    "A": "C", "G": "C", "NA": "N", "NS": "N", "OA": "O", "OS": "O",
    "SA": "S", "HD": "H", "HS": "H",
}


def _ad_type_to_element(ad_type: str) -> str:
    """Map an AutoDock atom type (C/A/N/OA/HD/Cl...) to an element symbol."""
    t = ad_type.strip()
    if t in _AD_TYPE_ELEMENT:
        return _AD_TYPE_ELEMENT[t]
    for two in ("Cl", "Br", "Mg", "Zn", "Ca", "Fe", "Mn", "Na", "Cu",
                "Li", "Si", "Se", "As"):
        if t.startswith(two):
            return two
    t = t.split(".")[0]
    return (t[:1].upper() + t[1:].lower()) if t else "C"


def _mol_from_pdbqt_coords(p: Path) -> Chem.Mol | None:
    """Fallback for PDBQT poses without REMARK SMILES: perceive bonds from 3D."""
    rw = Chem.RWMol()
    coords, qsum = [], 0.0
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if not (line.startswith("ATOM") or line.startswith("HETATM")):
            continue
        if len(line) < 54:
            continue
        try:
            x, y, z = float(line[30:38]), float(line[38:46]), float(line[46:54])
        except ValueError:
            continue
        parts = line[54:].split()
        ad_type = line[77:79].strip() if len(line) >= 78 else (parts[-1] if parts else "C")
        try:
            q = float(line[70:76]) if len(line) >= 76 else 0.0
        except ValueError:
            q = 0.0
        try:
            atom = Chem.Atom(_ad_type_to_element(ad_type))
        except Exception:  # noqa: BLE001
            continue
        rw.AddAtom(atom)
        coords.append((x, y, z))
        qsum += q
    if rw.GetNumAtoms() == 0:
        return None
    base = rw.GetMol()
    conf = Chem.Conformer(base.GetNumAtoms())
    for i, (x, y, z) in enumerate(coords):
        conf.SetAtomPosition(i, (x, y, z))
    base.AddConformer(conf, assignId=True)
    try:
        from rdkit.Chem import rdDetermineBonds
    except Exception:  # noqa: BLE001
        return None
    guesses = [int(round(qsum))]
    if 0 not in guesses:
        guesses.append(0)
    for charge in guesses:
        trial = Chem.Mol(base)
        try:
            rdDetermineBonds.DetermineConnectivity(trial)
            trial.UpdatePropertyCache(strict=False)
            for atom in trial.GetAtoms():
                atom.SetNoImplicit(False)
                atom.SetNumExplicitHs(0)
            trial.UpdatePropertyCache(strict=False)
            # PDBQT only carries polar H: add the missing ones before bond
            # orders are perceived, otherwise unsaturated carbons fail.
            trial = Chem.AddHs(trial, addCoords=True)
            rdDetermineBonds.DetermineBondOrders(trial, charge=charge)
            Chem.SanitizeMol(trial)
            return trial
        except Exception:  # noqa: BLE001
            continue
    return None


def load_ligand(path: str, template: str = "") -> Chem.Mol:
    """Read ligand pose (pdbqt/sdf/mol/mol2/pdb) into an RDKit mol with H + 3D.

    ``template`` is an optional prepared-ligand PDBQT carrying REMARK SMILES;
    when the pose itself lacks those remarks (Vina output strips them) they are
    prepended so meeko can rebuild bond orders. Without a template, bonds are
    perceived from the 3D coordinates as a fallback.
    """
    p = Path(path)
    if not p.is_file():
        raise MdError(f"配体文件不存在：{p}")
    suffix = p.suffix.lower()
    mol = None
    if suffix == ".pdbqt":
        text = p.read_text(encoding="utf-8", errors="replace")
        if "REMARK SMILES" not in text and template:
            tp = Path(template)
            if tp.is_file():
                rem = [ln for ln in tp.read_text(encoding="utf-8", errors="replace")
                       .splitlines() if ln.startswith("REMARK")]
                if rem:
                    text = "\n".join(rem) + "\n" + text
        err = ""
        try:
            from meeko import PDBQTMolecule, RDKitMolCreate
            pmol = PDBQTMolecule(text, is_dlg=False)
            mols = RDKitMolCreate.from_pdbqt_mol(pmol)
            if mols:
                mol = mols[0]
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
        if mol is None:
            mol = _mol_from_pdbqt_coords(p)
        if mol is None:
            raise MdError(f"无法从 PDBQT 恢复配体结构：{p.name}（{err or '缺少 SMILES 信息'}）")
    elif suffix in (".sdf", ".mol2"):
        if suffix == ".sdf":
            supplier = Chem.SDMolSupplier(str(p), removeHs=False)
            mol = next((m for m in supplier if m is not None), None)
        else:
            mol = Chem.MolFromMol2File(str(p), removeHs=False)
    elif suffix == ".mol":
        mol = Chem.MolFromMolFile(str(p), removeHs=False)
    elif suffix == ".pdb":
        mol = Chem.MolFromPDBFile(str(p), removeHs=False, sanitize=True)
    else:
        raise MdError(f"不支持的配体格式：{suffix}（支持 .pdbqt/.sdf/.mol/.mol2/.pdb）")
    if mol is None:
        raise MdError(f"配体文件无法解析：{p.name}")
    # keep largest fragment
    frags = Chem.GetMolFrags(mol, asMols=True, sanitizeFrags=True)
    if len(frags) > 1:
        mol = max(frags, key=lambda m: m.GetNumHeavyAtoms())
    if mol.GetNumConformers() == 0 or mol.GetConformer().Is3D() is False:
        raise MdError("配体缺少 3D 坐标（需要对接 pose 或 3D 结构文件）")
    has_h = any(a.GetAtomicNum() == 1 for a in mol.GetAtoms())
    if not has_h:
        mol = Chem.AddHs(mol, addCoords=True)
    if any(a.GetAtomicNum() == 1 for a in mol.GetAtoms()):
        # make sure hydrogens have coordinates
        if mol.GetNumConformers() == 0:
            mol = Chem.AddHs(Chem.RemoveHs(mol), addCoords=True)
    Chem.SanitizeMol(mol)
    return mol


def assign_ligand_charges(off_mol) -> str:
    """Assign partial charges (NAGL AM1-BCC → MMFF94 → Gasteiger fallback)."""
    try:
        from openff.nagl_models import list_available_nagl_models
        models = [str(x) for x in list_available_nagl_models()]
        pref = [m for m in models if m.endswith("openff-gnn-am1bcc-1.0.0.pt")]
        cand = pref or [m for m in models if m.endswith(".pt")]
        if cand:
            off_mol.assign_partial_charges(cand[0])
            return "OpenFF NAGL AM1-BCC (openff-gnn-am1bcc-1.0.0)"
    except Exception as exc:  # noqa: BLE001
        log(f"[提示] NAGL AM1-BCC 电荷不可用（{type(exc).__name__}），改用 MMFF94 电荷")
    for method in ("mmff94", "gasteiger"):
        try:
            off_mol.assign_partial_charges(method)
            return f"RDKit {method.upper()}（近似电荷）"
        except Exception:  # noqa: BLE001
            continue
    raise MdError("配体电荷分配失败（NAGL/MMFF94/Gasteiger 均不可用）")


def build_ligand_topology(rdmol: Chem.Mol):
    """RDKit mol -> (OpenFF mol, OpenMM Topology, positions, template name, charge method).

    The OpenFF template generator names the residue template after the
    canonical SMILES and assigns atom names ``<Element><per-element counter>``;
    the topology built here mirrors both so ForceField template matching works.
    """
    try:
        off_mol = OffMolecule.from_rdkit(rdmol, allow_undefined_stereo=True)
    except Exception as exc:  # noqa: BLE001
        raise MdError(f"配体转换为 OpenFF 分子失败：{exc}") from exc
    charge_method = assign_ligand_charges(off_mol)
    template_name = off_mol.to_smiles()
    top = app.Topology()
    chain = top.addChain("L")
    res = top.addResidue(template_name, chain, id="1")
    counts = collections.defaultdict(int)
    atom_map = []
    for atom in off_mol.atoms:
        counts[atom.symbol] += 1
        atom_map.append(top.addAtom(
            f"{atom.symbol}{counts[atom.symbol]}",
            app.Element.getBySymbol(atom.symbol), res))
    for bond in off_mol.bonds:
        top.addBond(atom_map[bond.atom1_index], atom_map[bond.atom2_index])
    xyz = off_mol.conformers[0].m_as(off_unit.nanometer)
    positions = [openmm.Vec3(float(x), float(y), float(z))
                 for x, y, z in xyz] * unit.nanometer
    return off_mol, top, positions, template_name, charge_method


def write_pdb_with_lig(topology, positions, path: Path, lig_range: tuple[int, int]):
    """OpenMM PDBFile.writeFile, renaming the ligand residue to LIG (3 cols).

    Renaming is done by atom order (not serial number): PDBFile.writeFile
    consumes serials for TER records too, so serial-based ranges miss the
    last ligand atom when the ligand follows another chain.
    """
    tmp = path.with_suffix(".tmp.pdb")
    with open(tmp, "w", encoding="utf-8") as fh:
        PDBFile.writeFile(topology, positions, fh, keepIds=True)
    lines = tmp.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    atom_idx = -1
    for ln in lines:
        if ln.startswith(("ATOM  ", "HETATM")):
            atom_idx += 1
            if lig_range[0] <= atom_idx < lig_range[1]:
                ln = ln[:17] + "LIG" + ln[20:]
        elif ln.startswith("TER"):
            if lig_range[0] <= atom_idx < lig_range[1]:
                ln = ln[:17] + "LIG" + ln[20:]
        out.append(ln)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    try:
        tmp.unlink()
    except OSError:
        pass


_STD_AA = {
    "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS", "ILE",
    "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP", "TYR", "VAL",
    "HID", "HIE", "HIP", "CYX", "ASH", "GLH", "LYN",
}
_TERM_O_ALIAS = {"1OCT": "O", "OCT1": "O", "OT1": "O", "O1": "O",
                 "2OCT": "OXT", "OCT2": "OXT", "OT2": "OXT", "O2": "OXT"}
_TWO_LETTER_ELEMENTS = ("CL", "BR", "MG", "ZN", "FE", "MN", "NA", "CU",
                        "SE", "SI", "LI", "CO", "NI")


def _elem_from_name(name: str) -> str:
    """Infer the element symbol from a PDB atom name (heavy atoms / H)."""
    base = name.lstrip("0123456789") or name
    up = base.upper()
    if up[:2] in _TWO_LETTER_ELEMENTS:
        return up[:2].capitalize()
    return base[0].upper()


def prepare_receptor(path: str, tmp_dir: Path):
    p = Path(path)
    if not p.is_file():
        raise MdError(f"受体文件不存在：{p}")
    try:
        # Normalise the receptor: drop pre-existing hydrogens (docking clean
        # PDBs carry H with non-AMBER names), rename non-standard terminal
        # oxygen names (1OCT/2OCT/OT1/OT2 -> O/OXT) and keep heavy atoms only,
        # so PDBFixer + Modeller can rebuild H with amber14 names.
        stripped = []
        n_h = 0
        for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.startswith(("ATOM  ", "HETATM")):
                if len(ln) < 54:
                    continue
                resname = ln[17:20].strip().upper()
                name = ln[12:16].strip()
                elem = _elem_from_name(name)
                if elem == "H":
                    n_h += 1
                    continue
                altloc = ln[16] if len(ln) > 16 else " "
                if altloc not in (" ", "A"):
                    continue
                if resname in _STD_AA and name in _TERM_O_ALIAS:
                    name = _TERM_O_ALIAS[name]
                    ln = ln[:12] + f" {name:<3}" + ln[16:]
                if altloc == "A":
                    ln = ln[:16] + " " + ln[17:]
                # rewrite the element column cleanly (some PDBs carry "O1-")
                if len(ln) >= 78:
                    ln = ln[:76] + f"{elem:>2}" + ln[78:]
                else:
                    ln = ln.rstrip().ljust(76) + f"{elem:>2}"
                stripped.append(ln)
            elif ln.startswith(("TER", "END", "REMARK", "CRYST1")):
                stripped.append(ln)
        stripped_path = Path(tmp_dir) / "receptor_noH.pdb"
        stripped_path.write_text("\n".join(stripped) + "\n", encoding="utf-8")
        if n_h:
            log(f"受体预处理：去除原有氢原子 {n_h} 个（将由 AMBER ff14SB 重新加氢）")
        fixer = PDBFixer(filename=str(stripped_path))
        fixer.removeHeterogens(keepWater=False)
        # do not rebuild missing loops (they would be modelled arbitrarily)
        fixer.findMissingResidues()
        fixer.missingResidues = {}
        fixer.findNonstandardResidues()
        fixer.replaceNonstandardResidues()
        fixer.findMissingAtoms()
        n_missing = sum(len(v) for v in fixer.missingAtoms.values())
        n_term = sum(len(v) for v in fixer.missingTerminals.values())
        fixer.addMissingAtoms()
        # Add hydrogens with OpenMM's Modeller using the same amber14 force
        # field as createSystem, so every residue is guaranteed to match a
        # template (PDBFixer's own H templates can disagree on amide H).
        modeller = Modeller(fixer.topology, fixer.positions)
        ff = app.ForceField("amber14-all.xml")
        modeller.addHydrogens(ff, pH=7.4)
        if n_missing or n_term:
            log(f"PDBFixer 补齐缺失重原子 {n_missing} 个、末端原子 {n_term} 个")
        return modeller.topology, modeller.positions
    except Exception as exc:  # noqa: BLE001
        raise MdError(f"受体准备失败（PDBFixer）：{exc}") from exc


def pick_openff_generator(off_mol):
    """Try OpenFF Sage force fields until one is available."""
    last = None
    for name in OPENFF_CANDIDATES:
        try:
            gen = _TemplateGen(molecules=off_mol, forcefield=name)
            return gen, name
        except Exception as exc:  # noqa: BLE001
            last = exc
    raise MdError(f"配体力场参数化失败（OpenFF）：{last}")


def build_system(complex_modeller, off_mol, charge_method: str):
    """ForceField + solvation + system with restraints."""
    gen, ff_name = pick_openff_generator(off_mol)
    forcefield = app.ForceField("amber14-all.xml", "amber14/tip3p.xml")
    forcefield.registerTemplateGenerator(gen.generator)
    log(f"力场：蛋白 AMBER ff14SB · 配体 {ff_name}（电荷：{charge_method}）· 水 TIP3P")
    modeller = complex_modeller
    modeller.addSolvent(forcefield, model="tip3p", padding=1.0 * unit.nanometer,
                        ionicStrength=0.15 * unit.molar,
                        positiveIon="Na+", negativeIon="Cl-")
    system = forcefield.createSystem(
        modeller.topology, nonbondedMethod=app.PME,
        nonbondedCutoff=1.0 * unit.nanometer, constraints=app.HBonds,
        rigidWater=True, ewaldErrorTolerance=0.0005)
    # heavy-atom position restraints (k_rest = 1000 kJ/mol/nm^2), released for
    # production by setting the global parameter to 0.
    positions = modeller.positions.value_in_unit(unit.nanometer)
    restr = openmm.CustomExternalForce("0.5*k_rest*periodicdistance(x,y,z,x0,y0,z0)^2")
    restr.addGlobalParameter("k_rest", 1000.0)
    for pname in ("x0", "y0", "z0"):
        restr.addPerParticleParameter(pname)
    heavy = 0
    for atom in modeller.topology.atoms():
        if atom.element is None or atom.element.atomic_number <= 1:
            continue
        if atom.residue.name.upper() in WATER_IONS:
            continue
        x, y, z = (float(v) for v in positions[atom.index])
        restr.addParticle(atom.index, [x, y, z])
        heavy += 1
    system.addForce(restr)
    return modeller, system, heavy, ff_name


def _opencl_devices() -> list[tuple[int, str]]:
    """Return (platform_index, 'platform / device0') for each OpenCL platform.

    OpenMM's OpenCL platform needs an explicit ``OpenCLPlatformIndex`` when a
    machine exposes several OpenCL platforms (e.g. NVIDIA GPU + Intel iGPU);
    otherwise it may pick the wrong device.
    """
    out: list[tuple[int, str]] = []
    try:
        import ctypes
        lib = (ctypes.WinDLL("OpenCL.dll") if os.name == "nt"
               else ctypes.CDLL("libOpenCL.so.1"))
        c_void_p, c_uint32, c_size_t = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t
        lib.clGetPlatformIDs.argtypes = [c_uint32, ctypes.POINTER(c_void_p),
                                         ctypes.POINTER(c_uint32)]
        lib.clGetDeviceIDs.argtypes = [c_void_p, ctypes.c_uint64, c_uint32,
                                       ctypes.POINTER(c_void_p), ctypes.POINTER(c_uint32)]
        lib.clGetPlatformInfo.argtypes = [c_void_p, c_uint32, c_size_t,
                                          c_void_p, ctypes.POINTER(c_size_t)]
        lib.clGetDeviceInfo.argtypes = [c_void_p, c_uint32, c_size_t,
                                        c_void_p, ctypes.POINTER(c_size_t)]
        n = c_uint32(0)
        if lib.clGetPlatformIDs(0, None, ctypes.byref(n)) != 0 or n.value == 0:
            return out
        plats = (c_void_p * n.value)()
        lib.clGetPlatformIDs(n.value, plats, None)

        def _str(fn, handle, param):
            sz = c_size_t(0)
            fn(handle, param, 0, None, ctypes.byref(sz))
            buf = ctypes.create_string_buffer(max(1, sz.value))
            fn(handle, param, sz.value, buf, None)
            return buf.value.decode(errors="replace")

        for i in range(n.value):
            pname = _str(lib.clGetPlatformInfo, plats[i], 0x0902)
            dn = c_uint32(0)
            lib.clGetDeviceIDs(plats[i], 0xFFFFFFFF, 0, None, ctypes.byref(dn))
            dname = ""
            if dn.value:
                devs = (c_void_p * dn.value)()
                lib.clGetDeviceIDs(plats[i], 0xFFFFFFFF, dn.value, devs, None)
                dname = _str(lib.clGetDeviceInfo, devs[0], 0x102B)
            out.append((i, f"{pname} / {dname}"))
    except Exception:  # noqa: BLE001
        return out
    return out


def platform_candidates() -> list[tuple[str, dict, str]]:
    """Ordered (platform_name, properties, label): CUDA → discrete GPU OpenCL → CPU."""
    names = [openmm.Platform.getPlatform(i).getName()
             for i in range(openmm.Platform.getNumPlatforms())]
    cands: list[tuple[str, dict, str]] = []
    if "CUDA" in names:
        cands.append(("CUDA", {"Precision": "mixed"}, "CUDA"))
    if "OpenCL" in names:
        devs = _opencl_devices()
        gpu = [d for d in devs
               if any(k in d[1].upper() for k in ("NVIDIA", "CUDA", "AMD", "ROCM"))]
        other = [d for d in devs if d not in gpu]
        for idx, desc in gpu + other:
            cands.append(("OpenCL",
                          {"OpenCLPlatformIndex": str(idx), "DeviceIndex": "0"},
                          f"OpenCL · {desc}"))
        if not devs:
            cands.append(("OpenCL", {}, "OpenCL"))
    cands.append(("CPU", {"Threads": str(max(1, os.cpu_count() or 1))}, "CPU"))
    return cands


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
def analyse(dcd_path: str, top, out_dir: Path, total_ns: float,
            prot_range: tuple[int, int], lig_range: tuple[int, int],
            frame_ps: float = FRAME_PS):
    """Analyse a DCD trajectory against an OpenMM/mdtraj topology.

    ``top`` must be an mdtraj Topology (or an OpenMM Topology, converted here).
    Parsing system.pdb with mdtraj is avoided on purpose: >100k-atom PDBs wrap
    serial/residue numbers and crash mdtraj's PDB parser (0xC06D007F).
    ``frame_ps`` is the interval between saved frames (auto-scaled with run
    duration: 10 ps up to 10 ns, then one frame per ns-equivalent).
    """
    if not isinstance(top, md.Topology):
        top = md.Topology.from_openmm(top)
    traj = md.load(str(dcd_path), top=top)
    if traj.n_frames < 2:
        raise MdError("轨迹帧数不足（<2 帧），无法分析")
    top = traj.topology
    # select by atom index ranges (robust against residue-name truncation):
    # protein = [0, n_rec), ligand = [n_rec, n_rec + n_lig), solvent after.
    prot = np.arange(prot_range[0], prot_range[1], dtype=int)
    lig = np.arange(lig_range[0], lig_range[1], dtype=int)
    elements = [a.element.symbol if a.element is not None else "C" for a in top.atoms]
    names = [a.name for a in top.atoms]
    bb = np.array([i for i in prot if names[i] in ("N", "CA", "C", "O")], dtype=int)
    ca = np.array([i for i in prot if names[i] == "CA"], dtype=int)
    if len(bb) == 0 or len(ca) == 0 or len(lig) == 0:
        raise MdError("拓扑中找不到蛋白骨架或配体原子")
    lig_heavy = np.array([i for i in lig if elements[i] != "H"], dtype=int)
    prot_heavy = np.array([i for i in prot if elements[i] != "H"], dtype=int)
    if len(lig_heavy) == 0 or len(prot_heavy) == 0:
        raise MdError("找不到配体或蛋白重原子")

    # align every frame on protein backbone to frame 0
    aligned = traj.superpose(traj, 0, atom_indices=bb)
    # Direct numpy RMSD/RMSF in the protein-backbone-aligned frame (nm -> Å):
    # protein backbone RMSD, ligand heavy-atom RMSD (keeps drift relative to
    # the protein, unlike md.rmsd which re-centers the subset), and per-Cα
    # RMSF as fluctuation around each atom's mean position.
    _xyz = aligned.xyz
    rmsd_prot = np.sqrt(np.mean(np.sum((_xyz[:, bb, :] - _xyz[0, bb, :]) ** 2, axis=2), axis=1)) * 10.0
    rmsd_lig = np.sqrt(np.mean(np.sum((_xyz[:, lig_heavy, :] - _xyz[0, lig_heavy, :]) ** 2, axis=2), axis=1)) * 10.0
    _ca = _xyz[:, ca, :]
    rmsf = np.sqrt(np.mean(np.sum((_ca - _ca.mean(axis=0)) ** 2, axis=2), axis=0)) * 10.0
    rg = md.compute_rg(aligned.atom_slice(prot_heavy)) * 10.0  # Å

    # per-frame geometry: contacts, H-bonds, ligand drift
    xyz = aligned.xyz  # nm
    lig_pos = xyz[:, lig_heavy, :]
    prot_pos = xyz[:, prot_heavy, :]
    com_drift = []
    min_dist = []
    contacts = []
    hbonds = []

    # residue id for each protein heavy atom (index in traj.topology.residue)
    prot_res = np.array([top.atom(int(i)).residue.index for i in prot_heavy])
    uniq_res = np.unique(prot_res)

    # adjacency from topology bonds (mdtraj Atom has no .bonds attribute)
    adj: list[list[int]] = [[] for _ in range(top.n_atoms)]
    for a1, a2 in top.bonds:
        i1, i2 = a1.index, a2.index
        adj[i1].append(i2)
        adj[i2].append(i1)

    # polar atoms & bonded hydrogens for H-bond detection
    def polar_groups(indices):
        """Return list of (heavy_idx, [bonded H idx]) for N/O atoms."""
        out = []
        for idx in indices:
            atom = top.atom(int(idx))
            if atom.element is None or atom.element.symbol not in ("N", "O"):
                continue
            hs = [j for j in adj[int(idx)]
                  if top.atom(j).element is not None
                  and top.atom(j).element.symbol == "H"]
            out.append((int(idx), hs))
        return out

    prot_polar = polar_groups(prot_heavy)
    lig_polar = polar_groups(lig_heavy)

    def count_hbonds(pos):
        """Count donor-H...acceptor pairs with d(D,A)<=0.35 nm & angle>=135."""
        pairs = 0
        for donors, acceptors in ((prot_polar, lig_polar), (lig_polar, prot_polar)):
            for d_idx, hs in donors:
                if not hs:
                    continue
                dpos = pos[d_idx]
                for a_idx, _ in acceptors:
                    apos = pos[a_idx]
                    if np.linalg.norm(dpos - apos) > 0.35:
                        continue
                    ok = False
                    for h_idx in hs:
                        hpos = pos[h_idx]
                        v1 = dpos - hpos
                        v2 = apos - hpos
                        n1 = np.linalg.norm(v1)
                        n2 = np.linalg.norm(v2)
                        if n1 < 1e-6 or n2 < 1e-6:
                            continue
                        cosang = float(np.dot(v1, v2) / (n1 * n2))
                        ang = math.degrees(math.acos(max(-1.0, min(1.0, cosang))))
                        if ang >= 135.0:
                            ok = True
                            break
                    if ok:
                        pairs += 1
        return pairs

    for f in range(traj.n_frames):
        ppos = prot_pos[f]
        lpos = lig_pos[f]
        # distance matrix ligand-heavy x protein-heavy (nm)
        dmat = np.linalg.norm(lpos[:, None, :] - ppos[None, :, :], axis=2)
        min_dist.append(float(dmat.min()) * 10.0)  # Å
        near = dmat.min(axis=0) <= 0.45
        contacts.append(int(len(np.unique(prot_res[near]))))
        lcom = lpos.mean(axis=0)
        pcom = ppos.mean(axis=0)
        com_drift.append(float(np.linalg.norm(lcom - pcom)) * 10.0)  # Å
        hbonds.append(count_hbonds(xyz[f]))

    t_ns = (np.arange(traj.n_frames) + 1) * (float(frame_ps) / 1000.0)
    t_ns = np.minimum(t_ns, total_ns)
    rmsd_prot = np.asarray(rmsd_prot)
    rmsd_lig = np.asarray(rmsd_lig)
    rmsf = np.asarray(rmsf)
    rg = np.asarray(rg)
    com_drift = np.asarray(com_drift)
    min_dist = np.asarray(min_dist)
    contacts = np.asarray(contacts, dtype=float)
    hbonds = np.asarray(hbonds, dtype=float)

    # top-10 flexible residues
    res_names = []
    for i in ca:
        res = top.atom(int(i)).residue
        res_names.append(f"{res.name}{res.resSeq}")
    order = np.argsort(-rmsf)[:10]
    top_flex = [{"residue": res_names[i], "rmsf_A": round(float(rmsf[i]), 3)}
                for i in order]

    def stat(arr):
        return round(float(np.mean(arr)), 3), round(float(arr[-1]), 3)

    m_rmsd_p = stat(rmsd_prot)
    m_rmsd_l = stat(rmsd_lig)
    m_rg = stat(rg)
    m_com = stat(com_drift)
    m_min = stat(min_dist)
    metrics = {
        "frames": int(traj.n_frames),
        "frame_ps": round(float(frame_ps), 3),
        "analyzed_ns": round(float(t_ns[-1]), 3),
        "rmsd_protein_mean_A": m_rmsd_p[0], "rmsd_protein_last_A": m_rmsd_p[1],
        "rmsd_ligand_mean_A": m_rmsd_l[0], "rmsd_ligand_last_A": m_rmsd_l[1],
        "rmsf_mean_A": round(float(np.mean(rmsf)), 3),
        "rmsf_max_A": round(float(np.max(rmsf)), 3),
        "rmsf_top10": top_flex,
        "hbonds_mean": round(float(np.mean(hbonds)), 2),
        "hbonds_last": round(float(hbonds[-1]), 2),
        "contacts_mean": round(float(np.mean(contacts)), 2),
        "contacts_last": round(float(contacts[-1]), 2),
        "rg_mean_A": m_rg[0], "rg_last_A": m_rg[1],
        "lig_com_dist_mean_A": m_com[0], "lig_com_dist_last_A": m_com[1],
        "lig_min_dist_mean_A": m_min[0], "lig_min_dist_last_A": m_min[1],
        "lig_min_dist_max_A": round(float(np.max(min_dist)), 3),
    }

    # ---- plots ----
    files = {}
    plt.figure(figsize=(8, 4.2), dpi=130)
    plt.plot(t_ns, rmsd_prot, label="蛋白骨架 RMSD", color="#2F8BFF", lw=1.6)
    plt.plot(t_ns, rmsd_lig, label="配体 RMSD（按蛋白对齐）", color="#FF8A3D", lw=1.6)
    plt.xlabel("时间 (ns)")
    plt.ylabel("RMSD (Å)")
    plt.title("RMSD 随时间变化")
    plt.legend()
    plt.grid(alpha=0.3)
    plt.tight_layout()
    p = out_dir / "rmsd.png"
    plt.savefig(p)
    plt.close()
    files["rmsd_png"] = str(p)

    plt.figure(figsize=(8, 4.2), dpi=130)
    x = np.arange(len(rmsf))
    plt.plot(x, rmsf, color="#7C5CFF", lw=1.4)
    for i in order[:5]:
        plt.annotate(res_names[i], (i, rmsf[i]), fontsize=8,
                     textcoords="offset points", xytext=(0, 5), ha="center")
    plt.xlabel("Cα 序号")
    plt.ylabel("RMSF (Å)")
    plt.title("每残基 Cα RMSF")
    plt.grid(alpha=0.3)
    plt.tight_layout()
    p = out_dir / "rmsf.png"
    plt.savefig(p)
    plt.close()
    files["rmsf_png"] = str(p)

    fig, ax1 = plt.subplots(figsize=(8, 4.2), dpi=130)
    ax1.plot(t_ns, hbonds, color="#34C759", lw=1.5, label="氢键数")
    ax1.set_xlabel("时间 (ns)")
    ax1.set_ylabel("蛋白-配体氢键数", color="#2E9E4F")
    ax2 = ax1.twinx()
    ax2.plot(t_ns, contacts, color="#3D9BFF", lw=1.5, label="接触残基数")
    ax2.set_ylabel("接触残基数（≤0.45 nm）", color="#2F8BFF")
    ax1.set_title("蛋白-配体氢键与接触数")
    ax1.grid(alpha=0.3)
    fig.tight_layout()
    p = out_dir / "hbond_contacts.png"
    fig.savefig(p)
    plt.close(fig)
    files["hbond_contacts_png"] = str(p)

    fig, ax1 = plt.subplots(figsize=(8, 4.2), dpi=130)
    ax1.plot(t_ns, rg, color="#2F8BFF", lw=1.5, label="蛋白回转半径 Rg")
    ax1.set_xlabel("时间 (ns)")
    ax1.set_ylabel("Rg (Å)", color="#2F8BFF")
    ax2 = ax1.twinx()
    ax2.plot(t_ns, com_drift, color="#FF8A3D", lw=1.5, label="配体-蛋白质心距离")
    ax2.plot(t_ns, min_dist, color="#C95CFF", lw=1.2, ls="--",
             label="配体-蛋白最小距离")
    ax2.set_ylabel("距离 (Å)", color="#FF8A3D")
    ax1.set_title("蛋白 Rg 与配体漂移")
    lines1, labels1 = ax1.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax1.legend(lines1 + lines2, labels1 + labels2, loc="best", fontsize=8)
    ax1.grid(alpha=0.3)
    fig.tight_layout()
    p = out_dir / "rg_drift.png"
    fig.savefig(p)
    plt.close(fig)
    files["rg_drift_png"] = str(p)
    return metrics, files


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--receptor", required=True)
    ap.add_argument("--ligand", required=True)
    ap.add_argument("--ligand-template", default="",
                    help="prepared ligand PDBQT with REMARK SMILES (optional)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--ns", type=float, default=5.0)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--save-trajectory", action="store_true")
    ap.add_argument("--stop-file", default="")
    # equilibration lengths (ps); defaults match the UI protocol, overridable
    # for smoke tests only.
    ap.add_argument("--nvt-ps", type=float, default=100.0)
    ap.add_argument("--npt-ps", type=float, default=500.0)
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    total_ns = max(0.05, float(args.ns))
    # Auto-scale the frame interval with duration: 10 ps for ≤10 ns, then
    # 1 frame per "ns" of duration → at most ~1000 frames for any run length.
    frame_ps = max(FRAME_PS, total_ns)
    seed = int(args.seed)
    stop_file = Path(args.stop_file) if args.stop_file else None
    started = time.monotonic()

    def stop_requested() -> bool:
        return bool(stop_file and stop_file.exists())

    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir = out_dir / "_prep"
        tmp_dir.mkdir(exist_ok=True)
        log_path = out_dir / "md.log"
        log_handle = open(log_path, "a", encoding="utf-8")

        stage("准备体系", 1, "读取受体与配体...")
        lig_mol = load_ligand(args.ligand, args.ligand_template)
        log(f"配体：{Chem.MolToSmiles(Chem.RemoveHs(lig_mol))}（{lig_mol.GetNumAtoms()} 原子含氢）")
        rec_top, rec_pos = prepare_receptor(args.receptor, tmp_dir)
        log(f"受体：{rec_top.getNumAtoms()} 原子（PDBFixer 补氢/补原子完成）")

        # ligand -> OpenFF molecule + OpenMM topology (template name = SMILES)
        n_rec = rec_top.getNumAtoms()
        off_mol, lig_top, lig_pos, template_name, charge_method = \
            build_ligand_topology(lig_mol)
        lig_range = (n_rec, n_rec + off_mol.n_atoms)
        modeller = Modeller(rec_top, rec_pos)
        modeller.add(lig_top, lig_pos)

        # write starting complex (before solvation), ligand residue renamed LIG
        complex_pdb = out_dir / "complex.pdb"
        write_pdb_with_lig(modeller.topology, modeller.positions,
                           complex_pdb, lig_range)

        stage("溶剂化", 4, "OpenFF 配体参数 + TIP3P 溶剂化 + 0.15 M NaCl...")
        modeller, system, n_restrained, ff_name = build_system(
            modeller, off_mol, charge_method)
        system_pdb = out_dir / "system.pdb"
        write_pdb_with_lig(modeller.topology, modeller.positions,
                           system_pdb, lig_range)
        n_atoms = modeller.topology.getNumAtoms()
        log(f"体系：{n_atoms} 原子（含溶剂与离子），约束重原子 {n_restrained} 个")

        stage("建立模拟", 6, "创建积分器与平台...")
        simulation = None
        plat_label = ""
        for pname, props, label in platform_candidates():
            try:
                integrator = openmm.LangevinMiddleIntegrator(
                    300.0 * unit.kelvin, 1.0 / unit.picosecond, 0.002 * unit.picosecond)
                integrator.setRandomNumberSeed(seed)
                sim = app.Simulation(modeller.topology, system, integrator,
                                     openmm.Platform.getPlatformByName(pname), props)
                sim.context.setPositions(modeller.positions)
                simulation = sim
                plat_label = label
                break
            except Exception as exc:  # noqa: BLE001
                log(f"[提示] 平台 {label} 初始化失败（{exc}），尝试下一个...")
        if simulation is None:
            raise MdError("没有可用的 OpenMM 计算平台（CUDA / OpenCL / CPU 均失败）")
        log(f"计算平台：{plat_label}")
        if plat_label == "CPU":
            log("[提示] 当前使用 CPU 平台（未检测到可用 GPU），速度会明显慢于 GPU。")

        # ---- minimization ----
        stage("能量最小化", 8, "能量最小化（最多 5000 步）...")
        simulation.minimizeEnergy(
            tolerance=10.0 * unit.kilojoule_per_mole / unit.nanometer,
            maxIterations=5000)
        state = simulation.context.getState(getEnergy=True)
        e_min = state.getPotentialEnergy().value_in_unit(unit.kilojoule_per_mole)
        log(f"最小化完成，势能 {e_min:.1f} kJ/mol")
        simulation.context.setVelocitiesToTemperature(300.0 * unit.kelvin, seed)
        if stop_requested():
            raise MdError("已取消（能量最小化阶段）")

        # ---- NVT (restraints on) ----
        nvt_ps = max(1.0, float(args.nvt_ps))
        stage("NVT 平衡", 12, f"NVT 升温平衡 {nvt_ps:g} ps（重原子位置约束）...")
        nvt_steps = int(round(nvt_ps / 0.002))
        nvt_chunk = max(100, min(5000, nvt_steps))
        done = 0
        while done < nvt_steps:
            if stop_requested():
                raise MdError("已取消（NVT 平衡阶段）")
            step = min(nvt_chunk, nvt_steps - done)
            simulation.step(step)
            done += step
            stage("NVT 平衡", 12 + int(8 * done / nvt_steps),
                  f"NVT {done * 0.002:.0f} ps / {nvt_ps:g} ps")
        log(f"NVT 平衡完成（{nvt_ps:g} ps）")

        # ---- NPT (restraints on) ----
        npt_ps = max(1.0, float(args.npt_ps))
        stage("NPT 平衡", 20, f"NPT 平衡 {npt_ps:g} ps（1 bar，重原子位置约束）...")
        barostat = openmm.MonteCarloBarostat(1.0 * unit.bar, 300.0 * unit.kelvin, 25)
        system.addForce(barostat)
        simulation.context.reinitialize(preserveState=True)
        npt_steps = int(round(npt_ps / 0.002))
        npt_chunk = max(100, min(10000, npt_steps))
        done = 0
        while done < npt_steps:
            if stop_requested():
                raise MdError("已取消（NPT 平衡阶段）")
            step = min(npt_chunk, npt_steps - done)
            simulation.step(step)
            done += step
            stage("NPT 平衡", 20 + int(8 * done / npt_steps),
                  f"NPT {done * 0.002:.0f} ps / {npt_ps:g} ps")
        log(f"NPT 平衡完成（{npt_ps:g} ps）")

        # release restraints
        simulation.context.setParameter("k_rest", 0.0)
        log("释放重原子位置约束，进入生产模拟")

        # ---- production ----
        prod_steps = int(round(total_ns * 1_000_000.0 / 2.0))  # 2 fs steps
        chunk_steps = int(CHUNK_PS * 1000.0 / 2.0)  # 50 ps chunks
        frame_steps = int(round(frame_ps * 1000.0 / 2.0))  # auto-scaled frames
        est_frames = max(1, int(round(total_ns * 1000.0 / frame_ps)))
        dcd_path = out_dir / "trajectory.dcd"
        # restart step counting at 0 for production, so md.log progress and DCD
        # frame times refer to production only (equilibration is not counted)
        simulation.currentStep = 0
        dcd_reporter = app.DCDReporter(str(dcd_path), frame_steps)
        simulation.reporters.append(dcd_reporter)
        simulation.reporters.append(app.StateDataReporter(
            log_handle, chunk_steps, step=True,
            potentialEnergy=True, temperature=True, speed=True,
            progress=True, remainingTime=True, totalSteps=prod_steps,
            separator="\t"))
        log(f"生产模拟：{total_ns:g} ns（{prod_steps} 步，每 {frame_ps:g} ps 存一帧，"
            f"约 {est_frames} 帧）")
        stage("生产模拟", 28, f"生产模拟 0 / {total_ns:g} ns")
        prod_done = 0
        cancelled = False
        prod_t0 = time.monotonic()
        while prod_done < prod_steps:
            if stop_requested():
                cancelled = True
                log("收到停止请求，将在当前块结束后停止。")
                break
            step = min(chunk_steps, prod_steps - prod_done)
            simulation.step(step)
            prod_done += step
            sim_ns = prod_done * 2.0 / 1_000_000.0
            elapsed = max(0.001, time.monotonic() - prod_t0)
            speed = sim_ns / (elapsed / 86400.0)  # ns/day
            remain_ns = max(0.0, total_ns - sim_ns)
            eta = remain_ns / speed * 86400.0 if speed > 1e-6 else 0.0
            pct = 28 + int(66 * prod_done / prod_steps)
            emit({"event": "progress", "ns": round(sim_ns, 3),
                  "total_ns": round(total_ns, 3), "speed_ns_day": round(speed, 2),
                  "eta_s": int(eta), "pct": min(94, pct)})
            stage("生产模拟", min(94, pct),
                  f"{sim_ns:.2f} / {total_ns:g} ns · {speed:.1f} ns/day")
        log(f"生产模拟结束：{prod_done * 2.0 / 1e6:.2f} ns"
            + ("（已停止）" if cancelled else ""))
        # Close the DCD before analysis: DCDReporter keeps the file open and
        # buffered, so without flushing md.load sees a truncated trajectory.
        simulation.reporters.clear()
        try:
            _fh = getattr(dcd_reporter, "_out", None)
            if _fh is not None and not _fh.closed:
                _fh.flush()
                _fh.close()
        except OSError:
            pass
        log_handle.close()

        # ---- analysis ----
        metrics, files = {}, {}
        analysis_note = ""
        if prod_done > 0 and dcd_path.is_file() and dcd_path.stat().st_size > 0:
            stage("轨迹分析", 95, "分析 RMSD / RMSF / 氢键 / 接触 / Rg ...")
            try:
                md_top = md.Topology.from_openmm(modeller.topology)
                metrics, files = analyse(
                    str(dcd_path), md_top, out_dir,
                    prod_done * 2.0 / 1e6, (0, n_rec), lig_range,
                    frame_ps=frame_ps)
                log(f"分析完成：{metrics.get('frames')} 帧，"
                    f"蛋白 RMSD 均值 {metrics.get('rmsd_protein_mean_A')} Å，"
                    f"配体 RMSD 均值 {metrics.get('rmsd_ligand_mean_A')} Å")
            except Exception as exc:  # noqa: BLE001
                analysis_note = f"轨迹分析失败：{exc}"
                log(analysis_note)
        else:
            analysis_note = "没有写出任何轨迹帧，跳过分析。"
            log(analysis_note)

        # remove trajectory when the user asked not to keep it
        if not args.save_trajectory and dcd_path.is_file():
            try:
                dcd_path.unlink()
                analysis_note += "（轨迹文件已按设置删除）"
            except OSError:
                pass

        params = {
            "receptor": str(args.receptor), "ligand": str(args.ligand),
            "total_ns": total_ns, "seed": seed,
            "platform": plat_label, "forcefield_ligand": ff_name,
            "ligand_charges": charge_method,
            "atoms": n_atoms, "restrained_heavy_atoms": n_restrained,
            "save_trajectory": bool(args.save_trajectory),
            "frame_ps": round(float(frame_ps), 3),
        }
        result = {
            "out_dir": str(out_dir), "cancelled": cancelled,
            "simulated_ns": round(prod_done * 2.0 / 1e6, 3),
            "metrics": metrics, "files": files, "params": params,
            "notes": [analysis_note] if analysis_note else [],
            "elapsed": round(time.monotonic() - started, 1),
        }
        (out_dir / "md_results.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        stage("完成", 100, "完成")
        emit({"event": "done", **result})
        return 0
    except MdError as exc:
        emit({"event": "error", "msg": str(exc)})
        return 1
    except Exception as exc:  # noqa: BLE001
        tail = traceback.format_exc().strip().splitlines()[-3:]
        emit({"event": "error",
              "msg": f"MD 运行失败：{type(exc).__name__}: {exc} | {' / '.join(tail)}"})
        return 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
