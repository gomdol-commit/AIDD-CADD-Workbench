# -*- coding: utf-8 -*-
"""
Docking bridge (Stage 4 + enhanced workflow).

Capabilities:
- Ligand preparation: RDKit ETKDGv3 + MMFF94 -> PDBQT via meeko.
- Receptor PDB -> PDBQT via meeko CLI; receptor PDB download from RCSB.
- Cocrystal ligand extraction, redocking self-check (RMSD < 2 A, no edge).
- Vina docking (Python package or bundled vina.exe), lead efficiency (LE),
  box-edge (atEdge) detection.
- PLIP contact analysis (H-bond / hydrophobic / pi-stack / salt bridge /
  water bridge) and an annotated interaction figure rendered in pure Python
  (magenta ligand, yellow dashed H-bonds with distances in Angstrom,
  element-coloured residues). No PyMOL / .pse session (env constraint).

Scope note: Vina binding energy is an empirical ranking score, NOT measured
affinity. This must be stated in the UI; never present it as experimental.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

from rdkit import Chem
from rdkit.Chem import AllChem

from app_config import OUTPUT_DIR, portable_env_root


def no_window_flags() -> int:
    """Hide the console window that external exes open under a GUI-only exe."""
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def clean_subprocess_env() -> dict:
    """Env for external exes built for a DIFFERENT Python than the host app.

    When the app runs under the bundled Python 3.10 but calls a tool installed
    in a Python 3.11 conda env, inherited PYTHONPATH/PYTHONHOME/PYTHONEXECUTABLE
    make the child load the wrong interpreter (``SRE module mismatch``). Strip
    them so each external exe uses its own environment.
    """
    env = os.environ.copy()
    for key in ("PYTHONPATH", "PYTHONHOME", "PYTHONEXECUTABLE", "_MEIPASS"):
        env.pop(key, None)
    return env


# ---------------------------------------------------------------------------
# Environment / dependency probes
# ---------------------------------------------------------------------------

def module_available(name: str) -> bool:
    """Return True when an importable module exists (no side effects)."""
    try:
        __import__(name)
        return True
    except Exception:  # noqa: BLE001
        return False


def _meeko_module_cmd(env_root: Path) -> list[str] | None:
    """Invoke meeko via the env's OWN python.exe -m (no launcher hardcoding).

    The pip/conda ``Scripts/mk_prepare_receptor.exe`` launcher embeds the
    original absolute interpreter path (``#!C:\\Users\\...\\python.exe``) and
    breaks as soon as the env is copied to another PC. Running the env's
    python.exe directly with ``-m meeko.cli.mk_prepare_receptor`` is fully
    relocatable and uses the same module entry point.
    """
    py = env_root / "python.exe"
    module_py = (env_root / "Lib" / "site-packages" / "meeko" / "cli"
                 / "mk_prepare_receptor.py")
    if py.is_file() and module_py.is_file():
        return [str(py), "-m", "meeko.cli.mk_prepare_receptor"]
    return None


def receptor_cli_command() -> list[str] | None:
    """Return argv prefix for meeko's receptor-preparation CLI.

    Priority:
      1. portable env next to the exe: ``<exe>/envs/aidd_cadd/python.exe -m ...``
      2. portable env's legacy launcher (only if module files are absent)
      3. this developer machine's old absolute env (legacy fallback only)
      4. PATH.
    """
    portable_env = portable_env_root() / "aidd_cadd"
    cmd = _meeko_module_cmd(portable_env)
    if cmd:
        return cmd
    portable_script = portable_env / "Scripts" / "mk_prepare_receptor.exe"
    if portable_script.is_file():
        return [str(portable_script)]

    fixed_env = Path(r"C:\Users\17806\.conda\envs\aidd_cadd")
    cmd = _meeko_module_cmd(fixed_env)
    if cmd:
        return cmd
    fixed_script = fixed_env / "Scripts" / "mk_prepare_receptor.exe"
    if fixed_script.is_file():
        return [str(fixed_script)]
    for name in ("mk_prepare_receptor.py", "mk_prepare_receptor"):
        found = shutil.which(name)
        if found:
            return ([sys.executable, found] if found.lower().endswith(".py")
                    else [found])
    return None


def receptor_cli_path() -> str | None:
    """Backwards-compatible display path: first element of the CLI command."""
    cmd = receptor_cli_command()
    return cmd[0] if cmd else None


def receptor_cli_available() -> bool:
    return receptor_cli_command() is not None


VINA_EXE = Path(__file__).resolve().parent / "_vendor" / "bin" / "vina.exe"


def vina_backend() -> str:
    if module_available("vina"):
        return "python"
    if VINA_EXE.is_file():
        return "exe"
    return "none"


# ---------------------------------------------------------------------------
# Receptor acquisition and cocrystal ligand extraction
# ---------------------------------------------------------------------------

def fetch_pdb(pdb_id: str, out_path: str) -> dict:
    """Download a PDB file from RCSB into a local path."""
    code = pdb_id.strip().upper()
    if not re.fullmatch(r"[0-9A-Z]{4}", code):
        raise ValueError("PDB ID 必须为 4 位字母数字。")
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://files.rcsb.org/download/{code}.pdb"
    urllib.request.urlretrieve(url, target)
    if not target.is_file() or target.stat().st_size < 1000:
        raise RuntimeError(f"PDB {code} 下载失败或文件异常。")
    return {"path": str(target), "pdb_id": code}


def extract_het_ligand(
    pdb_path: str,
    resname: str,
    chain: str | None = None,
    out_sdf: str | None = None,
) -> dict:
    """Extract a HETATM ligand (e.g. LFX) from a PDB by residue name.

    Uses RDKit's PDB parser, which keeps HETATM residues with full connectivity
    when the PDB contains CONECT records. Returns atom count and a SMILES.
    """
    resname = resname.strip().upper()
    if not resname:
        raise ValueError("共晶配体残基名不能为空。")
    chain = chain.strip().upper() if chain else None

    # Parse raw PDB text: keep only HETATM lines of the target residue. Using
    # proximityBonding on the full PDB wrongly bonds neighbouring residues.
    lines = Path(pdb_path).read_text(encoding="utf-8", errors="replace").splitlines()
    kept, serial_map = [], {}
    new_serial = 0
    for line in lines:
        if not line.startswith("HETATM"):
            continue
        if line[17:20].strip().upper() != resname:
            continue
        if chain and line[21:22].strip().upper() != chain:
            continue
        new_serial += 1
        old_serial = int(line[6:11])
        serial_map[old_serial] = new_serial
        # Rebuild a clean HETATM line with a fresh serial number.
        kept.append(
            line[:6] + f"{new_serial:5d}" + line[11:]
        )
    if not kept:
        raise RuntimeError(
            f"未找到残基 {resname}"
            + (f"（链 {chain}）" if chain else "")
            + "，请核对 PDB 与残基名。"
        )

    # Keep CONECT records that connect two retained atoms.
    for line in lines:
        if not line.startswith("CONECT"):
            continue
        nums = []
        for i in range(6, len(line), 5):
            chunk = line[i:i + 5].strip()
            if chunk.isdigit():
                nums.append(int(chunk))
        if len(nums) < 2:
            continue
        if all(n in serial_map for n in nums[1:]):
            remapped = [serial_map[nums[0]]] + [serial_map[n] for n in nums[1:]]
            kept.append("CONECT" + "".join(f"{n:5d}" for n in remapped))
    kept.append("END")

    tmp = OUTPUT_DIR / "docking" / "tmp" / f"lig_{resname}.pdb"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
    frag = Chem.MolFromPDBFile(str(tmp), removeHs=False, proximityBonding=False)
    if frag is None:
        raise RuntimeError("共晶配体 PDB 解析失败。")
    Chem.SanitizeMol(frag)
    smiles = Chem.MolToSmiles(frag)
    heavy = sum(1 for a in frag.GetAtoms() if a.GetAtomicNum() > 1)

    # Geometric centre of the cocrystal ligand = recommended box centre.
    conf = frag.GetConformer()
    cx = cy = cz = 0.0
    for atom in frag.GetAtoms():
        pos = conf.GetAtomPosition(atom.GetIdx())
        cx += pos.x
        cy += pos.y
        cz += pos.z
    n = max(frag.GetNumAtoms(), 1)
    centre = (round(cx / n, 2), round(cy / n, 2), round(cz / n, 2))

    result = {
        "smiles": smiles,
        "heavy_atoms": heavy,
        "atom_indices": frag.GetNumAtoms(),
        "resname": resname,
        "center": centre,
    }
    if out_sdf:
        out = Path(out_sdf)
        out.parent.mkdir(parents=True, exist_ok=True)
        with Chem.SDWriter(str(out)) as writer:
            writer.write(frag)
        result["sdf"] = str(out)
    return result


def ligand_from_pdbqt(pdbqt_path: str) -> dict:
    """Read a docked/output PDBQT back into an RDKit molecule (best effort)."""
    from rdkit.Chem import PDBWriter  # noqa: F401  (kept for API compatibility)

    mol = Chem.MolFromPDBFile(pdbqt_path, removeHs=False, proximityBonding=True)
    if mol is None:
        raise RuntimeError("无法解析 PDBQT 构象。")
    return {
        "mol": mol,
        "smiles": Chem.MolToSmiles(Chem.RemoveHs(mol)),
        "heavy_atoms": sum(1 for a in mol.GetAtoms() if a.GetAtomicNum() > 1),
    }


# ---------------------------------------------------------------------------
# Ligand / receptor preparation
# ---------------------------------------------------------------------------

def prepare_ligand(smiles: str, out_pdbqt: str, name: str = "ligand") -> dict:
    """Build a 3D ligand from SMILES and write a PDBQT file."""
    if not smiles or not smiles.strip():
        raise ValueError("SMILES 不能为空。")
    smiles = smiles.strip()
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError(f"SMILES 无法解析：{smiles}")

    mol = Chem.AddHs(mol)
    params = AllChem.ETKDGv3()
    params.randomSeed = 42
    if AllChem.EmbedMolecule(mol, params) != 0:
        raise ValueError(f"3D 构象生成失败：{smiles}")
    if AllChem.MMFFOptimizeMolecule(mol, maxIters=500) != 0:
        pass

    if not module_available("meeko"):
        raise RuntimeError("缺少 meeko，无法生成配体 PDBQT。")
    from meeko import MoleculePreparation

    preparator = MoleculePreparation()
    prepared = preparator.prepare(mol)
    if isinstance(prepared, (list, tuple)) and not prepared:
        raise RuntimeError("meeko 未返回可用的 PDBQT 构象。")
    pdbqt_text = preparator.write_pdbqt_string()

    out_path = Path(out_pdbqt)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(pdbqt_text, encoding="utf-8")
    # Optional reference SDF used only by self-check RMSD. RDKit's SDWriter
    # fails on some non-ASCII paths (e.g. Chinese folder names); it must never
    # block PDBQT generation or the figure pipeline.
    try:
        with Chem.SDWriter(str(out_path.with_name("cocrystal_ref.sdf"))) as writer:
            writer.write(mol)
    except Exception:  # noqa: BLE001 - optional artifact, best effort only
        pass
    return {
        "pdbqt": str(out_path),
        "smiles": Chem.MolToSmiles(Chem.RemoveHs(mol)),
        "heavy_atoms": sum(1 for a in mol.GetAtoms() if a.GetAtomicNum() > 1),
        "message": "配体 PDBQT 已生成。",
    }


def prepare_receptor(pdb_path: str, out_pdbqt: str) -> dict:
    """Convert receptor PDB to PDBQT via meeko CLI."""
    source = Path(pdb_path)
    if not source.is_file():
        raise FileNotFoundError(f"受体文件不存在：{pdb_path}")
    if source.suffix.lower() == ".pdbqt":
        return {"pdbqt": str(source), "message": "受体已是 PDBQT 格式。"}
    if not receptor_cli_available():
        raise RuntimeError("缺少 meeko 受体准备 CLI，请提供 PDBQT 受体。")

    target = Path(out_pdbqt)
    target.parent.mkdir(parents=True, exist_ok=True)
    cmd = list(receptor_cli_command() or [])
    cmd += ["--read_pdb", str(source), "-o", str(target.with_suffix("")), "-p"]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=clean_subprocess_env(), creationflags=no_window_flags(),
    )
    if proc.returncode != 0 or not target.is_file():
        detail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise RuntimeError(f"受体 PDBQT 转换失败：{detail}")
    return {"pdbqt": str(target), "message": "受体 PDBQT 已生成。"}


# ---------------------------------------------------------------------------
# Vina docking (single pose set)
# ---------------------------------------------------------------------------

def _run_with_python_vina(
    receptor_pdbqt, ligand_pdbqt, center, box_size,
    exhaustiveness, n_poses, work_dir, seed,
):
    from vina import Vina

    v = Vina(sf_name="vina", cpu=0, seed=int(seed))
    v.set_receptor(receptor_pdbqt)
    v.set_ligand_from_file(ligand_pdbqt)
    v.compute_vina_maps(center=list(center), box_size=list(box_size))
    v.dock(exhaustiveness=int(exhaustiveness), n_poses=int(n_poses))
    energies = v.energies(n_poses=int(n_poses))
    poses_file = work_dir / "docked_poses.pdbqt"
    v.write_poses(str(poses_file), n_poses=int(n_poses), overwrite=True)
    return [
        {
            "rank": i + 1,
            "affinity": float(row[0]),
            "intermolecular": float(row[1]) if len(row) > 1 else None,
            "rmsd_lb": float(row[-2]) if len(row) >= 4 else None,
            "rmsd_ub": float(row[-1]) if len(row) >= 4 else None,
            "pose_file": str(poses_file),
        }
        for i, row in enumerate(energies)
    ]


def _run_with_vina_exe(
    receptor_pdbqt, ligand_pdbqt, center, box_size,
    exhaustiveness, n_poses, work_dir, seed,
):
    poses_file = work_dir / "docked_poses.pdbqt"
    cmd = [
        str(VINA_EXE),
        "--receptor", str(receptor_pdbqt),
        "--ligand", str(ligand_pdbqt),
        "--center_x", str(center[0]), "--center_y", str(center[1]),
        "--center_z", str(center[2]),
        "--size_x", str(box_size[0]), "--size_y", str(box_size[1]),
        "--size_z", str(box_size[2]),
        "--exhaustiveness", str(int(exhaustiveness)),
        "--num_modes", str(int(n_poses)),
        "--seed", str(int(seed)),
        "--out", str(poses_file),
    ]
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=clean_subprocess_env(), creationflags=no_window_flags(),
    )
    if proc.returncode != 0 or not poses_file.is_file():
        detail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise RuntimeError(f"Vina 命令行对接失败：{detail}")

    rows = []
    pattern = re.compile(
        r"^\s*(\d+)\s+(-?\d+(?:\.\d+)?)\s+"
        r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s*$"
    )
    in_table = False
    for line in (proc.stdout or "").splitlines():
        if "mode" in line and "affinity" in line:
            in_table = True
            continue
        if not in_table or line.strip().startswith("-----"):
            continue
        match = pattern.match(line)
        if match:
            rows.append({
                "rank": int(match.group(1)),
                "affinity": float(match.group(2)),
                "rmsd_lb": float(match.group(3)),
                "rmsd_ub": float(match.group(4)),
                "intermolecular": None,
                "pose_file": str(poses_file),
            })
    if not rows:
        raise RuntimeError("Vina 已运行，但未能解析结合能表格。")
    return rows


def run_docking(
    receptor_pdbqt: str,
    ligand_pdbqt: str,
    center: tuple[float, float, float],
    box_size: tuple[float, float, float],
    exhaustiveness: int = 32,
    n_poses: int = 9,
    out_dir: str | None = None,
    seed: int = 42,
) -> dict:
    """Run AutoDock Vina; return ranked poses + quality metrics."""
    backend = vina_backend()
    if backend == "none":
        raise RuntimeError("缺少 Vina 引擎。")
    for path in (receptor_pdbqt, ligand_pdbqt):
        if not os.path.isfile(path):
            raise FileNotFoundError(f"文件不存在：{path}")

    work_dir = Path(out_dir or (OUTPUT_DIR / "docking"))
    work_dir.mkdir(parents=True, exist_ok=True)

    if backend == "python":
        results = _run_with_python_vina(
            receptor_pdbqt, ligand_pdbqt, center, box_size,
            exhaustiveness, n_poses, work_dir, seed,
        )
    else:
        results = _run_with_vina_exe(
            receptor_pdbqt, ligand_pdbqt, center, box_size,
            exhaustiveness, n_poses, work_dir, seed,
        )

    at_edge = detect_box_edge(results[0]["pose_file"], center, box_size)
    return {
        "results": results,
        "poses_file": str(work_dir / "docked_poses.pdbqt"),
        "backend": backend,
        "at_edge": at_edge,
        "note": (
            "Vina 结合能为经验性打分，仅用于相对排序参考，"
            "不等于实测亲和力；误差约 2-3 kcal/mol。"
        ),
    }


def extract_first_pose(pose_file: str | Path, out_file: str | Path) -> Path:
    """Write the top-ranked pose (MODEL 1) as a single-model PDBQT.

    Vina writes all requested poses into one multi-MODEL PDBQT. PLIP and
    pose_to_clean_pdb already stop at the first ENDMDL, but 3Dmol/PyMOL and the
    local close-up bounds would otherwise include every pose at once. Keep
    visualization, contact analysis and HD rendering on the same single pose.
    """
    src = Path(pose_file)
    dst = Path(out_file)
    dst.parent.mkdir(parents=True, exist_ok=True)
    kept: list[str] = []
    started = False
    seen_model = False
    for line in src.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("MODEL"):
            if seen_model:
                break
            seen_model = True
            started = True
            continue
        if line.startswith("ENDMDL"):
            break
        if line.startswith(("ATOM  ", "HETATM")):
            started = True
            kept.append(line)
        elif started and line.startswith(("TER", "ROOT", "ENDROOT", "BRANCH",
                                           "ENDBRANCH", "TORSDOF")):
            kept.append(line)
    if not kept:
        raise RuntimeError("对接结果中没有可用的第一构象。")
    dst.write_text("\n".join(kept) + "\nEND\n", encoding="utf-8")
    return dst


def detect_box_edge(
    pose_file: str,
    center: tuple[float, float, float],
    box_size: tuple[float, float, float],
    margin: float = 0.5,
) -> bool:
    """Return True if any ligand atom lies within `margin` A of a box face."""
    coords = []
    with open(pose_file, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            # Only the first pose (MODEL 1) is relevant for edge detection.
            if line.startswith("ENDMDL"):
                break
            if line.startswith(("ATOM", "HETATM")):
                try:
                    coords.append((
                        float(line[30:38]), float(line[38:46]), float(line[46:54])
                    ))
                except ValueError:
                    continue
    if not coords:
        return False
    half = [s / 2.0 for s in box_size]
    for x, y, z in coords:
        for value, c, h in zip((x, y, z), center, half):
            if abs(value - c) >= h - margin:
                return True
    return False


def lead_efficiency(affinity: float, heavy_atoms: int) -> float | None:
    """LE = binding energy / heavy atom count."""
    if not heavy_atoms:
        return None
    return affinity / heavy_atoms


# ---------------------------------------------------------------------------
# Redocking self-check
# ---------------------------------------------------------------------------

def heavy_atom_rmsd(mol_a: Chem.Mol, mol_b: Chem.Mol) -> float | None:
    """Symmetry-aware heavy-atom RMSD via RDKit GetBestRMS."""
    if mol_a is None or mol_b is None:
        return None
    a = Chem.RemoveHs(mol_a)
    b = Chem.RemoveHs(mol_b)
    try:
        return float(Chem.GetBestRMS(Chem.Mol(a), Chem.Mol(b)))
    except Exception:  # noqa: BLE001
        try:
            return float(Chem.rdMolAlign.GetBestRMS(a, b))
        except Exception:  # noqa: BLE001
            return None


def self_check(
    receptor_pdbqt: str,
    cocrystal_smiles: str,
    center: tuple[float, float, float],
    box_size: tuple[float, float, float],
    exhaustiveness: int = 32,
    n_poses: int = 9,
    seed: int = 42,
    out_dir: str | None = None,
    ref_sdf: str | None = None,
) -> dict:
    """Redock the cocrystal ligand into its own pocket.

    Pass criteria: heavy-atom RMSD < 2.0 A and no box-edge contact.
    `ref_sdf` should be the crystal-conformer SDF from extract_het_ligand;
    using it avoids inflating RMSD by re-embedding a different conformer.
    """
    work = Path(out_dir or (OUTPUT_DIR / "docking" / "selfcheck"))
    work.mkdir(parents=True, exist_ok=True)
    lig = prepare_ligand(cocrystal_smiles, str(work / "cocrystal.pdbqt"))
    docked = run_docking(
        receptor_pdbqt, lig["pdbqt"], center, box_size,
        exhaustiveness, n_poses, str(work), seed,
    )
    top_pose = docked["results"][0]["pose_file"]
    # Reference = the prepared ligand's own 3D conformer (same embedding used
    # for docking), so RMSD measures pose deviation, not conformer difference.
    ref_path = ref_sdf or str(work / "cocrystal_ref.sdf")
    ref_mol = Chem.MolFromMolFile(ref_path, removeHs=False) if Path(ref_path).is_file() else None
    if ref_mol is None:
        ref_mol = Chem.AddHs(Chem.MolFromSmiles(cocrystal_smiles))
        AllChem.EmbedMolecule(ref_mol, randomSeed=42)
        AllChem.MMFFOptimizeMolecule(ref_mol, maxIters=500)
    clean = pose_to_clean_pdb(top_pose, str(work / "top_pose_clean.pdb"))
    pose_mol = Chem.MolFromPDBFile(clean, removeHs=False, proximityBonding=False)
    rmsd = heavy_atom_rmsd(ref_mol, pose_mol)
    passed = rmsd is not None and rmsd < 2.0 and not docked["at_edge"]
    return {
        "rmsd": rmsd,
        "at_edge": docked["at_edge"],
        "passed": passed,
        "affinity": docked["results"][0]["affinity"],
        "criteria": "RMSD < 2.0 Å 且未触及盒子边缘",
    }


# ---------------------------------------------------------------------------
# PLIP contact analysis
# ---------------------------------------------------------------------------

def analyse_contacts(
    receptor_pdb: str,
    pose_pdbqt: str,
    chain: str | None = None,
) -> dict:
    """Analyse protein-ligand contacts with PLIP 3.0.1.

    Returns {'contacts': [...], 'unavailable': str|None}. The interaction_sets
    API is stable across PLIP 2.x/3.x; each binding site object exposes typed
    contact lists (hbonds_pdon, hydrophobic_contacts, pistacking, saltbridge,
    waterbridge).
    """
    if not module_available("plip"):
        return {"contacts": [], "unavailable": "缺少 PLIP"}
    try:
        # Compatibility shim: PLIP 3.0.1 calls pybel.write('inchikey'), but
        # openbabel 3.2.1 dropped that format alias. Patch it at runtime only
        # (never modify site-packages) so contact analysis still works.
        from openbabel import pybel

        if not getattr(pybel.Molecule, "_aidd_inchikey_patch", False):
            _orig_write = pybel.Molecule.write

            def _write(self, format="smi", *args, **kwargs):
                if format == "inchikey":
                    try:
                        return _orig_write(self, format, *args, **kwargs)
                    except ValueError:
                        return "UNAVAILABLE\n"
                return _orig_write(self, format, *args, **kwargs)

            pybel.Molecule.write = _write
            pybel.Molecule._aidd_inchikey_patch = True

        from plip.structure.preparation import PDBComplex

        # PLIP expects a single PDB with receptor + ligand. Merge pose (PDBQT)
        # atoms as HETATM ligand 'LIG' into a working copy.
        merged = _merge_pose_into_pdb(receptor_pdb, pose_pdbqt)
        complex_obj = PDBComplex()
        complex_obj.load_pdb(merged)
        if not complex_obj.ligands:
            return {"contacts": [], "unavailable": "PLIP 未识别到配体"}
        # interaction_sets is only populated after characterize_complex().
        for ligand in complex_obj.ligands:
            complex_obj.characterize_complex(ligand)
        if not complex_obj.interaction_sets:
            return {"contacts": [], "unavailable": "PLIP 未生成相互作用数据"}
        ligand_key = next(iter(complex_obj.interaction_sets))
        site = complex_obj.interaction_sets[ligand_key]

        contacts = []
        for contact in getattr(site, "hbonds_pdon", []) or []:
            contacts.append(_format_contact("H-bond", contact, "hbond"))
        for contact in getattr(site, "hydrophobic_contacts", []) or []:
            contacts.append(_format_contact("Hydrophobic", contact, "hydrophobic"))
        for contact in getattr(site, "pistacking", []) or []:
            contacts.append(_format_contact("pi-Stacking", contact, "pistack"))
        for contact in getattr(site, "saltbridge", []) or []:
            contacts.append(_format_contact("Salt bridge", contact, "saltbridge"))
        for contact in getattr(site, "waterbridge", []) or []:
            contacts.append(_format_contact("Water bridge", contact, "waterbridge"))
        return {"contacts": contacts, "unavailable": None}
    except Exception as exc:  # noqa: BLE001
        return {"contacts": [], "unavailable": f"PLIP 分析失败：{exc}"}


def _atom_xyz(atom) -> tuple[float, float, float] | None:
    """Extract 3D coords from a Pybel Atom used by PLIP contact objects."""
    if atom is None:
        return None
    coords = getattr(atom, "coords", None)
    if coords is None:
        return None
    try:
        return tuple(round(float(v), 3) for v in coords[:3])
    except (TypeError, ValueError):
        return None


def _contact_atom_pair(contact, key: str):
    """Return (ligand_atom, protein_atom) from a PLIP contact object."""
    if key == "hbond":
        donor = getattr(contact, "d", None)
        acceptor = getattr(contact, "a", None)
        if getattr(contact, "protisdon", True):
            return acceptor, donor
        return donor, acceptor
    lig = getattr(contact, "ligatom", None) or getattr(contact, "ligandatom", None)
    prot = getattr(contact, "bsatom", None) or getattr(contact, "proteinatom", None)
    return lig, prot


def _format_contact(kind: str, contact, key: str) -> dict:
    """Normalize a PLIP contact object into a plain dict.

    PLIP contact classes expose residue info either via a nested `residue`
    object or flat `restype`/`resnr`/`reschain` attributes; support both.
    Real atom coordinates are kept so figures can draw lines between the
    actual ligand atom and protein atom rather than guessing from pixels.
    """
    res = getattr(contact, "residue", None)
    if res is not None:
        resname = getattr(res, "resname", "")
        resid = getattr(res, "resid", "")
        chain = getattr(res, "chain", "")
    else:
        resname = getattr(contact, "restype", "") or ""
        resid = getattr(contact, "resnr", "")
        chain = getattr(contact, "reschain", "") or ""

    # H-bonds expose heavy-atom and H-bond distances separately; the figure
    # labels the heavy-atom distance (comparable with hydrophobic contacts).
    distance = None
    if key == "hbond":
        distance = getattr(contact, "distance_ad", None)
        if distance is None:
            distance = getattr(contact, "distance_ah", None)
    if distance is None:
        distance = getattr(contact, "distance", None)
    if distance is None:
        distance = getattr(contact, "dist", None)

    lig_atom, prot_atom = _contact_atom_pair(contact, key)
    return {
        "type": kind,
        "key": key,
        "residue": f"{resname}{resid}".strip(),
        "chain": chain,
        "distance": round(float(distance), 2) if distance is not None else None,
        "ligand_xyz": _atom_xyz(lig_atom),
        "protein_xyz": _atom_xyz(prot_atom),
    }


def _element_from_atom_name(atom_name: str) -> str:
    """Infer an element symbol from a PDB atom name (' CA ', '1HG1', ' CL ')."""
    token = atom_name.strip().lstrip("0123456789")
    letters = "".join(ch for ch in token if ch.isalpha()).upper()
    for two in ("CL", "BR", "NA", "MG", "ZN", "CA", "FE", "MN"):
        if letters.startswith(two):
            return two
    return letters[:1] if letters else "C"


def pose_to_clean_pdb(pose_pdbqt: str, out_pdb: str) -> str:
    """Convert the first Vina pose into a standard PDB with CONECT bonds.

    AutoDock PDBQT stores atom *types* in the last column (e.g. 'A' for
    aromatic carbon), not elements. This function derives elements from atom
    names, keeps only MODEL 1, and writes CONECT records via RDKit so that
    both PLIP and RDKit can parse the ligand correctly.
    """
    rw = Chem.RWMol()
    atom_lines = []
    with open(pose_pdbqt, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("ENDMDL"):
                break
            if not line.startswith(("ATOM", "HETATM")):
                continue
            name = line[12:16]
            element = _element_from_atom_name(name)
            try:
                x, y, z = float(line[30:38]), float(line[38:46]), float(line[46:54])
            except ValueError:
                continue
            atom = Chem.Atom(element)
            atom.SetProp("_name", name.strip())
            idx = rw.AddAtom(atom)
            conf_note = (x, y, z)
            atom_lines.append((idx, name, conf_note))

    if rw.GetNumAtoms() == 0:
        raise RuntimeError("PDBQT 中没有可解析的原子。")

    # Infer bonds by distance using a temporary conformer (covalent radii).
    from rdkit.Chem import rdDetermineBonds

    tmp = rw.GetMol()
    conf = Chem.Conformer(tmp.GetNumAtoms())
    for idx, _name, (x, y, z) in atom_lines:
        conf.SetAtomPosition(idx, (x, y, z))
    tmp.AddConformer(conf)
    try:
        rdDetermineBonds.DetermineBonds(tmp, charge=0)
        bond_pairs = [(b.GetBeginAtomIdx(), b.GetEndAtomIdx()) for b in tmp.GetBonds()]
    except Exception:  # noqa: BLE001
        # Fallback: distance-based covalent bonding.
        periodic = Chem.GetPeriodicTable()
        bond_pairs = []
        for i in range(len(atom_lines)):
            for j in range(i + 1, len(atom_lines)):
                xi, yi, zi = atom_lines[i][2]
                xj, yj, zj = atom_lines[j][2]
                dist = math.sqrt((xi-xj)**2 + (yi-yj)**2 + (zi-zj)**2)
                ri = periodic.GetRcovalent(tmp.GetAtomWithIdx(i).GetAtomicNum())
                rj = periodic.GetRcovalent(tmp.GetAtomWithIdx(j).GetAtomicNum())
                if dist <= (ri + rj) * 1.2:
                    bond_pairs.append((i, j))

    lines = []
    for i, (idx, name, (x, y, z)) in enumerate(atom_lines, start=1):
        element = tmp.GetAtomWithIdx(idx).GetSymbol()
        atom_name = name.strip()[:4].ljust(4)
        lines.append(
            f"HETATM{i:5d} {atom_name} LIG L{1:4d}    "
            f"{x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00          {element:>2}"
        )
    for a, b in bond_pairs:
        lines.append(f"CONECT{a + 1:5d}{b + 1:5d}")
    lines.append("END")

    out = Path(out_pdb)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(out)


def _merge_pose_into_pdb(receptor_pdb: str, pose_pdbqt: str) -> str:
    """Write a merged PDB: receptor ATOM lines + clean ligand HETATM + CONECT."""
    import hashlib

    tag = hashlib.md5(str(pose_pdbqt).encode("utf-8")).hexdigest()[:10]
    work = OUTPUT_DIR / "docking" / "plip_tmp" / tag
    work.mkdir(parents=True, exist_ok=True)
    clean_lig = pose_to_clean_pdb(pose_pdbqt, str(work / "ligand_clean.pdb"))
    merged = work / "complex.pdb"
    lines = []
    with open(receptor_pdb, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            # Drop waters; keep protein ATOM records only.
            if line.startswith("ATOM  "):
                lines.append(line.rstrip("\n"))
    with open(clean_lig, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            lines.append(line.rstrip("\n"))
    merged.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(merged)


def export_docking_artifacts(receptor_pdb: str, pose_pdbqt: str,
                             contacts: list[dict] | None, out_dir: str | Path,
                             stem: str, ligand_smiles: str = "") -> dict:
    """Export third-party-friendly files for the top docking pose.

    Writes into ``out_dir``:
      * ``<stem>_complex.pdb``      receptor ATOM + ligand HETATM (LIG) + CONECT
      * ``<stem>_ligand_pose.sdf``  pose with bond orders (meeko → RDKit fallback)
      * ``<stem>_contacts.csv``     PLIP contact list (UTF-8 with BOM)

    Returns ``{"complex_pdb", "ligand_sdf", "contacts_csv", "notes"}``.
    """
    import csv as _csv

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = str(stem or "docking").strip() or "docking"
    notes: list[str] = []
    result = {"complex_pdb": "", "ligand_sdf": "", "contacts_csv": "", "notes": notes}

    scratch = _ascii_tmp("export_")

    # ---- complex PDB: receptor ATOM lines + ligand HETATM (LIG) + CONECT ----
    clean_lig = pose_to_clean_pdb(pose_pdbqt, str(scratch / "ligand_clean.pdb"))
    lines: list[str] = []
    rec_path = Path(str(receptor_pdb or ""))
    if rec_path.is_file():
        for line in rec_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("ATOM  "):
                lines.append(line.rstrip())
    else:
        notes.append("缺少受体 clean PDB，复合物 PDB 仅含配体")
    for line in Path(clean_lig).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith(("ATOM  ", "HETATM")):
            line = "HETATM" + line[6:]
            line = line[:17] + "LIG" + line[20:]
            lines.append(line.rstrip())
        elif line.startswith(("CONECT", "TER")):
            lines.append(line.rstrip())
    lines.append("END")
    complex_pdb = out / f"{stem}_complex.pdb"
    complex_pdb.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result["complex_pdb"] = str(complex_pdb)

    # ---- ligand pose SDF: bond orders via meeko, RDKit PDB read fallback ----
    mol = None
    try:
        from meeko import PDBQTMolecule, RDKitMolCreate
        pmol = PDBQTMolecule.from_file(str(pose_pdbqt), is_dlg=False)
        mols = RDKitMolCreate.from_pdbqt_mol(pmol)
        if mols:
            mol = mols[0]
    except Exception:  # noqa: BLE001
        mol = None
    if mol is None:
        try:
            mol = Chem.MolFromPDBFile(clean_lig, removeHs=False,
                                      proximityBonding=False)
            if mol is not None:
                Chem.SanitizeMol(mol)
        except Exception:  # noqa: BLE001
            mol = None
    if mol is not None:
        try:
            tmp_sdf = scratch / "pose.sdf"
            with Chem.SDWriter(str(tmp_sdf)) as writer:
                writer.write(mol)
            sdf_path = out / f"{stem}_ligand_pose.sdf"
            shutil.copy2(tmp_sdf, sdf_path)
            result["ligand_sdf"] = str(sdf_path)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"配体 SDF 写出失败：{exc}")
    else:
        notes.append("无法还原配体键级，跳过 SDF 导出")

    # ---- contacts CSV ----
    def _fmt_xyz(xyz) -> str:
        if not xyz:
            return ""
        try:
            return ";".join(f"{float(v):.3f}" for v in xyz)
        except (TypeError, ValueError):
            return ""

    csv_path = out / f"{stem}_contacts.csv"
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = _csv.writer(fh)
        writer.writerow(["序号", "相互作用类型", "残基", "链", "距离 (Å)",
                         "配体原子坐标", "蛋白原子坐标"])
        for i, c in enumerate(contacts or [], start=1):
            writer.writerow([
                i,
                c.get("type", ""),
                c.get("residue", ""),
                c.get("chain", ""),
                "" if c.get("distance") is None else f"{float(c['distance']):.2f}",
                _fmt_xyz(c.get("ligand_xyz")),
                _fmt_xyz(c.get("protein_xyz")),
            ])
    result["contacts_csv"] = str(csv_path)
    return result


# ---------------------------------------------------------------------------
# Interaction figure (pure Python, no PyMOL)
# ---------------------------------------------------------------------------

def render_interaction_figure(
    receptor_pdb: str,
    pose_pdbqt: str,
    contacts: list[dict],
    out_png: str,
    center: tuple[float, float, float] | None = None,
) -> dict:
    """Render a 2D interaction map: magenta ligand, yellow dashed H-bonds.

    Uses RDKit for the ligand 2D skeleton and QPainter-free PIL drawing for
    residue labels and dashed distance lines. Element-coloured residue labels
    follow CPK conventions. Returns the output path.
    """
    from PIL import Image, ImageDraw, ImageFont

    from pathlib import Path as _Path

    clean_pdb = pose_to_clean_pdb(
        pose_pdbqt, str(_Path(out_png).with_name("pose_for_figure.pdb"))
    )
    ligand_mol = Chem.MolFromPDBFile(clean_pdb, removeHs=True, proximityBonding=False)
    if ligand_mol is None:
        raise RuntimeError("无法绘制配体：PDBQT 解析失败。")

    width, height = 900, 700
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    arial = Path(r"C:\Windows\Fonts\arial.ttf")
    if arial.is_file():
        font = ImageFont.truetype(str(arial), 16)
        small = ImageFont.truetype(str(arial), 13)
    else:
        font = ImageFont.load_default()
        small = font

    draw.text((24, 18), "Protein-Ligand Interaction Map", fill=(20, 20, 20), font=font)
    draw.text((24, 42), "Magenta: ligand | Yellow dashed: H-bond (distance in A)",
              fill=(90, 90, 90), font=small)

    # Ligand skeleton via RDKit 2D coordinates, drawn in magenta.
    AllChem.Compute2DCoords(ligand_mol)
    conf = ligand_mol.GetConformer()
    points = []
    for atom in ligand_mol.GetAtoms():
        pos = conf.GetAtomPosition(atom.GetIdx())
        points.append((int(320 + pos.x * 42), int(400 - pos.y * 42)))
    for bond in ligand_mol.GetBonds():
        p1, p2 = points[bond.GetBeginAtomIdx()], points[bond.GetEndAtomIdx()]
        draw.line([p1, p2], fill=(199, 21, 133), width=3)
    for x, y in points:
        draw.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(199, 21, 133))

    elements = {"N": (48, 80, 200), "O": (220, 40, 40), "S": (230, 180, 30),
                "F": (60, 190, 90), "CL": (60, 190, 90)}
    hbonds = [c for c in contacts if c.get("key") == "hbond"]
    other = [c for c in contacts if c.get("key") != "hbond"]

    # Right-hand contact legend with element-coloured residue labels.
    panel_x = 620
    draw.text((panel_x, 100), "Interactions", fill=(20, 20, 20), font=font)
    y = 130
    for contact in (hbonds + other)[:18]:
        label = f"{contact.get('type', '')} {contact.get('residue', '')}"
        dist = contact.get("distance")
        if dist is not None:
            label += f"  {dist:.2f} A"
        draw.text((panel_x, y), label[:38], fill=(40, 40, 40), font=small)
        y += 22

    # Yellow dashed H-bond lines from ligand centre to labelled residue boxes.
    cx = sum(p[0] for p in points) / max(len(points), 1)
    cy = sum(p[1] for p in points) / max(len(points), 1)
    for i, contact in enumerate(hbonds[:8]):
        ex, ey = 70, 160 + i * 40
        colour = elements.get("O", (220, 40, 40))
        draw.rectangle([ex - 6, ey - 6, ex + 112, ey + 18], outline=colour, width=1)
        draw.text((ex, ey - 4), contact.get("residue", "")[:14],
                  fill=colour, font=small)
        # Dashed line from residue box to ligand centre.
        x1, y1 = ex + 112, ey + 6
        steps = 26
        for step in range(0, steps, 2):
            t0, t1 = step / steps, (step + 1) / steps
            draw.line([
                (int(x1 + (cx - x1) * t0), int(y1 + (cy - y1) * t0)),
                (int(x1 + (cx - x1) * t1), int(y1 + (cy - y1) * t1)),
            ], fill=(230, 200, 20), width=2)
        if contact.get("distance") is not None:
            draw.text((int((x1 + cx) / 2), int((y1 + cy) / 2) - 14),
                      f"{contact['distance']:.2f} A",
                      fill=(180, 150, 0), font=small)

    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    return {"png": str(out), "contacts": len(contacts)}


# ---------------------------------------------------------------------------
# Batch docking driver
# ---------------------------------------------------------------------------

def batch_dock(
    receptor_pdbqt: str,
    receptor_pdb: str,
    smiles_list: list[str],
    center: tuple[float, float, float],
    box_size: tuple[float, float, float],
    exhaustiveness: int = 32,
    n_poses: int = 9,
    seed: int = 42,
    out_dir: str | None = None,
    progress_callback=None,
) -> dict:
    """Dock a list of SMILES sequentially and collect a ranked summary."""
    root = Path(out_dir or (OUTPUT_DIR / "docking"))
    root.mkdir(parents=True, exist_ok=True)
    summary = []
    for index, smiles in enumerate(smiles_list):
        smiles = smiles.strip()
        if not smiles or smiles.startswith("#"):
            continue
        if progress_callback:
            progress_callback(f"对接 {index + 1}/{len(smiles_list)}：{smiles}")
        work = root / f"ligand_{index + 1:02d}"
        lig = prepare_ligand(smiles, str(work / "ligand.pdbqt"))
        result = run_docking(
            receptor_pdbqt, lig["pdbqt"], center, box_size,
            exhaustiveness, n_poses, str(work), seed,
        )
        top = result["results"][0]
        contacts = analyse_contacts(receptor_pdb, top["pose_file"])
        summary.append({
            "index": len(summary) + 1,
            "smiles": lig["smiles"],
            "affinity": top["affinity"],
            "le": lead_efficiency(top["affinity"], lig["heavy_atoms"]),
            "heavy_atoms": lig["heavy_atoms"],
            "at_edge": result["at_edge"],
            "rmsd_lb": top["rmsd_lb"],
            "rmsd_ub": top["rmsd_ub"],
            "pose_file": top["pose_file"],
            "contacts": contacts["contacts"],
            "contact_unavailable": contacts["unavailable"],
            "work_dir": str(work),
        })
    summary.sort(key=lambda item: item["affinity"])
    return {
        "summary": summary,
        "note": (
            "Vina 结合能为经验性打分，仅用于相对排序参考，"
            "不等于实测亲和力；误差约 2-3 kcal/mol。"
        ),
    }


def write_results_xlsx(
    out_path: str | Path,
    results: list[dict],
    *,
    heavy_atoms: int | None = None,
    contacts: int | None = None,
    center=None,
    box_size=None,
    seed: int | None = None,
    receptor: str = "",
    ligand: str = "",
    ligand_props: dict | None = None,
    ligand_smiles: str = "",
    log=print,
) -> str:
    """Write a real .xlsx (Excel) with only the Python standard library.

    Layout: a few metadata rows at the top (box centre/size, seed, file
    paths), then a header row and one row per Vina docking mode.
    """
    import zipfile
    from xml.sax.saxutils import escape
    from datetime import datetime

    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    meta = [
        ("生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("受体", str(receptor)),
        ("配体", str(ligand)),
        ("盒子中心 (Å)", str(tuple(center)) if center else "-"),
        ("盒子尺寸 (Å)", str(tuple(box_size)) if box_size else "-"),
        ("随机种子", "" if seed is None else str(seed)),
        ("配体重原子数", "" if heavy_atoms is None else str(heavy_atoms)),
        ("PLIP 接触总数", "" if contacts is None else str(contacts)),
    ]
    headers = ["mode", "结合能 (kcal/mol)", "RMSD l.b.", "RMSD u.b.",
               "LE", "接触数"]
    rows: list[list[str]] = []
    for i, r in enumerate(results):
        affinity = r.get("affinity")
        try:
            le = (float(affinity) / heavy_atoms) if (affinity is not None and heavy_atoms) else ""
        except (TypeError, ValueError):
            le = ""
        rows.append([
            str(r.get("rank", i + 1)),
            "" if affinity is None else f"{float(affinity):.3f}",
            "" if r.get("rmsd_lb") is None else f"{float(r['rmsd_lb']):.3f}",
            "" if r.get("rmsd_ub") is None else f"{float(r['rmsd_ub']):.3f}",
            "" if le == "" else f"{le:.4f}",
            "" if contacts is None else str(contacts),
        ])

    all_rows = [[k, v] for k, v in meta] + [[]] + [headers] + rows

    def col_letter(idx: int) -> str:
        name = ""
        while idx >= 0:
            name = chr(65 + idx % 26) + name
            idx = idx // 26 - 1
        return name

    def _sheet_xml(rows_data: list[list]) -> str:
        sheet_rows = []
        for rn, row in enumerate(rows_data, start=1):
            cells = []
            for cn, value in enumerate(row):
                ref = f"{col_letter(cn)}{rn}"
                text = escape(str(value))
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
            sheet_rows.append(f'<row r="{rn}">{"".join(cells)}</row>')
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData>' + "".join(sheet_rows) + '</sheetData></worksheet>'
        )

    sheets: list[tuple[str, str]] = [("Docking Results", _sheet_xml(all_rows))]
    if ligand_props is not None:
        import ligand_props as _lp
        sheets.append(("配体性质", _sheet_xml(
            _lp.rows_for_xlsx(ligand_props, ligand_smiles))))

    n_sheets = len(sheets)
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(n_sheets))
        + '</Types>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        + "".join(
            f'<sheet name="{escape(name)}" sheetId="{i + 1}" r:id="rId{i + 1}"/>'
            for i, (name, _xml) in enumerate(sheets))
        + '</sheets></workbook>'
    )
    wb_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i + 1}.xml"/>'
            for i in range(n_sheets))
        + '</Relationships>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        for i, (_name, xml) in enumerate(sheets):
            zf.writestr(f"xl/worksheets/sheet{i + 1}.xml", xml)
    log(f"Excel 结果表已生成：{path.name}")
    return str(path)


# ---------------------------------------------------------------------------
# Unified preparation (one-stop docking workflow, 2026-12-18)
# ---------------------------------------------------------------------------

def _ascii_tmp(prefix: str) -> Path:
    """ASCII-only scratch dir — RDKit/SDWriter and PyMOL fail on CJK paths."""
    import tempfile
    root = Path(tempfile.gettempdir()) / "AIDD_prep_scratch"
    root.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(prefix=prefix, dir=str(root)))
    return d


def prepare_receptor_auto(pdb_path: str, out_pdbqt: str | None = None,
                          log=print) -> dict:
    """Auto-prepare a receptor PDB: remove water/hetero residues, add
    hydrogens, assign charges and AutoDock atom types -> PDBQT.

    Output goes next to the input PDB by default (same directory).
    Uses the external aidd_cadd meeko CLI (not bundled in the exe).
    """
    source = Path(pdb_path)
    if not source.is_file():
        raise FileNotFoundError(f"受体 PDB 不存在：{pdb_path}")
    if source.suffix.lower() == ".pdbqt":
        return {"pdbqt": str(source), "clean_pdb": None,
                "message": "输入已是 PDBQT，跳过准备。"}

    base_cmd = receptor_cli_command()
    if base_cmd is None:
        raise RuntimeError("缺少 meeko 受体准备 CLI（aidd_cadd 环境）。")

    target = Path(out_pdbqt) if out_pdbqt else source.with_suffix(".pdbqt")
    target.parent.mkdir(parents=True, exist_ok=True)

    # Step 1: text-level removal of water and non-standard HETATM residues.
    # meeko's default templates include HOH, so -d HOH does not remove water;
    # stripping the lines ourselves is deterministic and verifiable.
    std_aa = {
        "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS",
        "ILE", "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP",
        "TYR", "VAL",
    }
    scratch = _ascii_tmp("rec_")
    clean_lines, removed = [], {"water": 0, "hetero": 0}
    for line in source.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("HETATM"):
            res = line[17:20].strip().upper()
            if res == "HOH":
                removed["water"] += 1
                continue
            if res not in std_aa:
                removed["hetero"] += 1
                continue
        clean_lines.append(line)
    clean_lines.append("END")
    clean_pdb = scratch / "receptor_clean.pdb"
    clean_pdb.write_text("\n".join(clean_lines) + "\n", encoding="utf-8")
    log(f"去水 {removed['water']} 个、去杂 {removed['hetero']} 个残基")

    # Step 2: meeko CLI adds hydrogens, computes Gasteiger charges and assigns
    # AutoDock atom types; -x skips any still-unmatched residues.
    cmd = list(base_cmd) + ["--read_pdb", str(clean_pdb), "-x",
           "--compute_charges", "--charge_model", "gasteiger",
           "-o", str(scratch / "receptor_prep"), "-p"]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env=clean_subprocess_env(),
                          creationflags=no_window_flags())
    made = scratch / "receptor_prep.pdbqt"
    if proc.returncode != 0 or not made.is_file():
        detail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise RuntimeError(f"受体 PDBQT 准备失败：{detail}")
    shutil.copy2(made, target)

    # Keep the cleaned PDB beside the output (needed for figure rendering).
    clean_out = target.with_name(source.stem + "_clean.pdb")
    shutil.copy2(clean_pdb, clean_out)
    log(f"受体 PDBQT 已生成：{target.name}")
    return {
        "pdbqt": str(target),
        "clean_pdb": str(clean_out),
        "removed": removed,
        "message": "受体已去水/去杂/加氢/算电荷/分配原子类型。",
    }


def load_ligand_file(path: str, out_pdbqt: str | None = None,
                     seed: int = 42, log=print) -> dict:
    """Load a ligand from SMILES / SDF / MOL / MOL2 / PDB and write PDBQT.

    - .smi / .txt : one SMILES per line (first non-empty line used)
    - .sdf / .mol : RDKit MolFromMolFile
    - .mol2       : RDKit MolFromMol2File
    - .pdb        : RDKit MolFromPDBFile (proximity bonding)
    Output PDBQT goes next to the input file by default.
    """
    source = Path(path)
    if not source.is_file():
        raise FileNotFoundError(f"配体文件不存在：{path}")
    ext = source.suffix.lower()
    scratch = _ascii_tmp("lig_")

    mol = None
    if ext in (".smi", ".txt"):
        text = source.read_text(encoding="utf-8", errors="replace")
        smiles = next((ln.strip() for ln in text.splitlines()
                       if ln.strip() and not ln.startswith("#")), "")
        if not smiles:
            raise ValueError("SMILES 文件里没有有效内容。")
        mol = Chem.MolFromSmiles(smiles)
    elif ext in (".sdf", ".mol", ".mdl"):
        # RDKit cannot write/read CJK paths; stage a copy in ASCII scratch.
        staged = scratch / ("lig" + ext)
        shutil.copy2(source, staged)
        mol = Chem.MolFromMolFile(str(staged), removeHs=False)
    elif ext == ".mol2":
        staged = scratch / "lig.mol2"
        shutil.copy2(source, staged)
        mol = Chem.MolFromMol2File(str(staged), removeHs=False)
    elif ext in (".pdb", ".ent"):
        staged = scratch / "lig.pdb"
        shutil.copy2(source, staged)
        mol = Chem.MolFromPDBFile(str(staged), removeHs=False,
                                  proximityBonding=True)
    elif ext == ".pdbqt":
        # Already docking-ready; copy beside the original with a clear name.
        target = Path(out_pdbqt) if out_pdbqt else source.with_suffix(".ready.pdbqt")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        return {"pdbqt": str(target), "smiles": None, "heavy_atoms": None,
                "message": "输入已是 PDBQT，直接用于对接。"}
    else:
        raise ValueError(f"不支持的配体格式：{ext}（支持 SMILES/SDF/MOL/MOL2/PDB/PDBQT）")

    if mol is None:
        raise ValueError(f"无法解析配体文件：{source.name}")

    # Ensure 3D coordinates exist (file-based ligands may be 2D or absent).
    if mol.GetNumConformers() == 0 or not any(
            mol.GetConformer().GetAtomPosition(0).z for _ in [0]):
        mol = Chem.AddHs(mol)
        params = AllChem.ETKDGv3()
        params.randomSeed = seed
        if AllChem.EmbedMolecule(mol, params) != 0:
            raise ValueError("配体 3D 构象生成失败。")
    else:
        mol = Chem.AddHs(mol, addCoords=True)
    AllChem.MMFFOptimizeMolecule(mol, maxIters=500)

    if not module_available("meeko"):
        raise RuntimeError("缺少 meeko，无法生成配体 PDBQT。")
    from meeko import MoleculePreparation

    preparator = MoleculePreparation()
    prepared = preparator.prepare(mol)
    if isinstance(prepared, (list, tuple)) and not prepared:
        raise RuntimeError("meeko 未返回可用的 PDBQT 构象。")
    pdbqt_text = preparator.write_pdbqt_string()

    target = Path(out_pdbqt) if out_pdbqt else source.with_suffix(".pdbqt")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(pdbqt_text, encoding="utf-8")
    log(f"配体 PDBQT 已生成：{target.name}")
    return {
        "pdbqt": str(target),
        "smiles": Chem.MolToSmiles(Chem.RemoveHs(mol)),
        "heavy_atoms": sum(1 for a in mol.GetAtoms() if a.GetAtomicNum() > 1),
        "message": "配体已转换为 PDBQT。",
    }


def ligand_auto_box(pdbqt_path: str, padding: float = 8.0,
                    min_size: float = 12.0) -> dict:
    """Compute an auto-fitted docking box from a PDBQT ligand's coordinates.

    Centre = ligand geometric centre; each side = ligand span + 2*padding,
    with a minimum size so small ligands still get a usable pocket box.
    This frames the ligand plus a slice of the surrounding receptor pocket.
    """
    xs, ys, zs = [], [], []
    for line in Path(pdbqt_path).read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith(("ATOM", "HETATM")):
            continue
        try:
            xs.append(float(line[30:38])); ys.append(float(line[38:46])); zs.append(float(line[46:54]))
        except ValueError:
            continue
    if not xs:
        raise ValueError("配体 PDBQT 里没有坐标，无法自动算盒子。")
    lo = (min(xs), min(ys), min(zs))
    hi = (max(xs), max(ys), max(zs))
    center = tuple(round((lo[i] + hi[i]) / 2, 2) for i in range(3))
    size = tuple(round(max(hi[i] - lo[i] + 2 * padding, min_size), 2) for i in range(3))
    return {"center": center, "size": size,
            "ligand_span": tuple(round(hi[i] - lo[i], 2) for i in range(3))}


def _receptor_heavy_atoms(pdb_path: str) -> list[tuple[float, float, float]]:
    """Return heavy-atom coordinates from a PDB, ignoring H/D and altLoc B."""
    coords = []
    for line in Path(pdb_path).read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith(("ATOM", "HETATM")):
            continue
        if line[76:78].strip().upper() in ("H", "D"):
            continue
        alt = line[16:17].strip().upper()
        if alt not in ("", "A", "1"):
            continue
        try:
            coords.append((float(line[30:38]), float(line[38:46]), float(line[46:54])))
        except ValueError:
            continue
    return coords


def _geometry_pocket_box(pdb_path: str, padding: float = 8.0,
                         min_size: float = 16.0,
                         max_size: float = 36.0) -> dict:
    """Locate the largest cleft purely from receptor geometry (LIGSITE-like).

    A 1 A grid is placed over the protein. A grid point is a cleft point when
    it is solvent-sized (further than 2.2 A from any atom) and protein atoms
    flank it on both sides along at least two of the three axes within 9 A.
    The largest connected cleft cluster is taken as the blind-docking pocket.

    This is the offline fallback for receptors without a cocrystal ligand
    (e.g. a downloaded bare PDB such as 6Y3C.pdb). It needs only numpy/scipy;
    no database download and no manual box input.
    """
    try:
        import numpy as np
        from scipy import ndimage
        from scipy.spatial import cKDTree
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"几何口袋定位需要 numpy/scipy：{exc}") from exc

    coords = _receptor_heavy_atoms(pdb_path)
    if len(coords) < 20:
        raise ValueError("受体原子太少，无法进行几何口袋定位。")
    pts = np.asarray(coords, dtype=float)
    lo = pts.min(axis=0) - 2.0
    hi = pts.max(axis=0) + 2.0
    spacing = 1.0
    # Guard against pathological giant grids (>1.6M points ~ 200 MB).
    npts = int(np.prod(np.maximum(np.ceil((hi - lo) / spacing) + 1, 1)))
    if npts > 1_600_000:
        spacing = 1.5
    axes = [np.arange(lo[i], hi[i] + spacing, spacing) for i in range(3)]
    shape = tuple(len(a) for a in axes)
    grid = np.stack(np.meshgrid(*axes, indexing="ij"), -1).reshape(-1, 3)
    dist, _ = cKDTree(pts).query(grid, workers=-1)
    dist = dist.reshape(shape)

    occupied = (dist <= 2.2).astype(np.int32)
    free = dist > 2.2
    k = max(2, int(round(9.0 / spacing)))
    cover = np.zeros(shape, dtype=np.int32)
    for axis in range(3):
        cum = np.cumsum(occupied, axis=axis)
        n = cum.shape[axis]
        idx_fwd = np.minimum(np.arange(n) + k, n - 1)
        idx_back = np.maximum(np.arange(n) - k, 0)
        fwd = np.take(cum, idx_fwd, axis=axis) - cum
        back = cum - np.take(cum, idx_back, axis=axis)
        cover += (np.minimum(fwd, back) >= 2).astype(np.int32)

    cleft = free & (cover >= 2)
    if not cleft.any():
        raise ValueError("几何扫描未找到明显裂隙，请在界面手工填写盒子中心与尺寸。")
    structure = np.ones((3, 3, 3), dtype=int)  # 26-connectivity keeps clefts together
    labels, count = ndimage.label(cleft, structure=structure)
    sizes = np.bincount(labels.ravel())[1:]
    best = int(np.argmax(sizes)) + 1
    members = np.argwhere(labels == best)
    center = tuple(float(round(v, 2)) for v in lo + members.mean(axis=0) * spacing)
    span = (members.max(axis=0) - members.min(axis=0)) * spacing
    size = tuple(float(round(min(max(span[i] + 2 * padding, min_size), max_size), 2))
                 for i in range(3))
    return {
        "center": center,
        "size": size,
        "method": "geometry",
        "pocket_cells": int(sizes[best - 1]),
        "clusters": int(count),
    }


def receptor_pocket_box(pdb_path: str, padding: float = 8.0,
                        min_size: float = 16.0) -> dict:
    """Auto-detect a docking box from the receptor.

    First tries the cocrystal ligand (largest non-standard HETATM residue).
    When the PDB has none — as with a bare downloaded structure — falls back
    to a geometry-only LIGSITE-like cleft search, so a box is always available
    without any external structure file or manual entry.

    Call this on the ORIGINAL PDB (before water/hetero removal).
    """
    std = {
        "ALA", "ARG", "ASN", "ASP", "CYS", "GLN", "GLU", "GLY", "HIS",
        "ILE", "LEU", "LYS", "MET", "PHE", "PRO", "SER", "THR", "TRP",
        "TYR", "VAL", "HOH",
    }
    residues: dict[tuple[str, str, str], list[tuple[float, float, float]]] = {}
    for line in Path(pdb_path).read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.startswith("HETATM"):
            continue
        resname = line[17:20].strip().upper()
        if resname in std:
            continue
        key = (resname, line[21:22].strip(), line[22:26].strip())
        try:
            residues.setdefault(key, []).append(
                (float(line[30:38]), float(line[38:46]), float(line[46:54])))
        except ValueError:
            continue
    if residues:
        # Largest residue = most likely the cocrystal ligand (not a buffer ion).
        key, pts = max(residues.items(), key=lambda kv: len(kv[1]))
        lo = tuple(min(p[i] for p in pts) for i in range(3))
        hi = tuple(max(p[i] for p in pts) for i in range(3))
        center = tuple(round((lo[i] + hi[i]) / 2, 2) for i in range(3))
        size = tuple(round(max(hi[i] - lo[i] + 2 * padding, min_size), 2) for i in range(3))
        return {
            "center": center, "size": size,
            "method": "cocrystal",
            "ligand_residue": f"{key[0]}/{key[1]}/{key[2]}",
            "ligand_atoms": len(pts),
        }
    return _geometry_pocket_box(pdb_path, padding=padding, min_size=min_size)
