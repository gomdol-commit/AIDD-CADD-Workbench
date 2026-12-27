# -*- coding: utf-8 -*-
"""MolGPT generation worker.

Runs inside the portable env python (torch + rdkit live there; the frozen
exe itself ships no torch). Invoked by gen_bridge.run_generation():

    python gen_worker.py --model <weights.pt> --out <dir> --count 10 [--seed 42]

Protocol — one JSON object per line on stdout:
    {"event": "log",      "msg": "..."}
    {"event": "progress", "done": 3, "total": 10,
     "row": {"index": 3, "smiles": "...", "pdb": "mol_003/mol_003.pdb", "status": "完成"}}
    {"event": "done",     "n_ok": 10, "attempts": 14, "invalid": 4, "note": "..."}
    {"event": "error",    "msg": "..."}          (then exit code 1)

Pipeline: load MolGPT state_dict → infer vocab/context/layers/width from tensor
shapes → sample SMILES (temperature 1.0, stop token '<') → RDKit sanitize →
AddHs + ETKDGv3 3D embed + MMFF94 optimize → write PDB to
<out>/mol_XXX/mol_XXX.pdb. Invalid SMILES / failed embeddings are skipped and
re-sampled until `count` valid molecules exist (at most 3*count attempts).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

# torch MUST be imported before rdkit on Windows (c10.dll load order).
import torch

from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem

RDLogger.DisableLog("rdApp.error")

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from molgpt_model import GPT, GPTConfig  # noqa: E402

# Same SMILES tokenizer regex as devalab/molgpt generate/generate.py.
TOKEN_RE = re.compile(
    r"(\[[^\]]+]|<|Br?|Cl?|N|O|S|P|F|I|b|c|n|o|s|p|\(|\)|\.|=|#|-|\+|\\|\/|:|~|@|\?|>|\*|\$|\%[0-9]{2}|[0-9])")
CONTEXT = "C"
STOP_TOKEN = "<"
VOCABS = {26: "moses2_stoi.json", 94: "guacamol2_stoi.json"}
MAX_ATTEMPT_FACTOR = 3
BATCH_CAP = 16


class WorkerError(Exception):
    """User-facing error (shown in the dialog by the GUI)."""


def emit(obj: dict) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


# --------------------------------------------------------------------------
# Model loading
# --------------------------------------------------------------------------
def load_state_dict(model_path: str) -> dict:
    path = Path(model_path)
    if not path.is_file():
        raise WorkerError(f"模型文件不存在：{path}")
    try:
        ckpt = torch.load(str(path), map_location="cpu", weights_only=False)
    except Exception as exc:  # noqa: BLE001
        raise WorkerError(f"无法读取 .pt 权重（不是有效的 PyTorch 文件）：{exc}") from exc
    sd = ckpt
    if isinstance(ckpt, dict):
        for key in ("state_dict", "model", "model_state_dict", "net"):
            if isinstance(ckpt.get(key), dict):
                sd = ckpt[key]
                break
    if not isinstance(sd, dict):
        raise WorkerError("权重文件格式不受支持：应为 MolGPT 的 state_dict")
    sd = {k: v for k, v in sd.items() if isinstance(v, torch.Tensor)}
    sd = {(k[7:] if k.startswith("module.") else k): v for k, v in sd.items()}
    if "tok_emb.weight" not in sd or "pos_emb" not in sd:
        raise WorkerError(
            "不是 MolGPT 权重：缺少 tok_emb.weight / pos_emb（请提供 devalab/molgpt 的 .pt）")
    return sd


def _pick_heads(n_embd: int) -> int:
    for heads in (8, 4, 2, 1):
        if n_embd % heads == 0:
            return heads
    return 1


def infer_config(sd: dict) -> dict:
    """Infer MolGPT architecture + tokenizer from the state_dict shapes."""
    ignored = []
    if any(k.startswith("prop_nn.") for k in sd):
        ignored.append("prop_nn")
    if any(k.startswith("lstm.") for k in sd):
        ignored.append("lstm")
    vocab_size, n_embd = (int(x) for x in sd["tok_emb.weight"].shape[:2])
    pos = sd["pos_emb"]
    if pos.ndim == 3:
        block_size = int(pos.shape[1])
    else:
        block_size = int(pos.shape[0])
    layers = sorted({int(m.group(1)) for k in sd
                     if (m := re.match(r"blocks\.(\d+)\.", k))})
    if not layers:
        raise WorkerError("不是 MolGPT 权重：未找到 transformer 层（blocks.*）")
    vocab_file = VOCABS.get(vocab_size)
    if not vocab_file:
        raise WorkerError(
            f"不支持的词表大小 {vocab_size}（仅支持 MolGPT 的 moses2=26 / guacamol2=94 词表）")
    return {
        "vocab_size": vocab_size, "n_embd": n_embd, "block_size": block_size,
        "n_layer": layers[-1] + 1, "n_head": _pick_heads(n_embd),
        "vocab_file": vocab_file, "ignored": ignored,
    }


def build_model(sd: dict, cfg: dict) -> GPT:
    mconf = GPTConfig(
        cfg["vocab_size"], cfg["block_size"], num_props=0,
        n_layer=cfg["n_layer"], n_head=cfg["n_head"], n_embd=cfg["n_embd"],
        scaffold=False, scaffold_maxlen=0, lstm=False, lstm_layers=2)
    model = GPT(mconf)
    # Conditional heads (prop_nn / scaffold lstm) and the causal-mask buffers
    # are not part of unconditional sampling: drop them and rebuild the mask
    # from block_size. Some "nocond" Kaggle weights still carry prop_nn.
    clean = {k: v for k, v in sd.items()
             if not k.startswith("prop_nn.") and not k.startswith("lstm.")
             and not k.endswith(".attn.mask")}
    missing, unexpected = model.load_state_dict(clean, strict=False)
    allowed_missing = {k for k in model.state_dict() if k.endswith(".attn.mask")}
    bad_missing = [k for k in missing if k not in allowed_missing]
    if bad_missing or unexpected:
        raise WorkerError(
            "权重与 MolGPT 结构不匹配：缺少 "
            f"{bad_missing[:3]} 多余 {list(unexpected)[:3]}")
    model.eval()
    return model


# --------------------------------------------------------------------------
# Sampling
# --------------------------------------------------------------------------
def sample_smiles(model: GPT, stoi: dict, itos: dict, batch: int,
                  seed: int) -> list[str]:
    """Unconditional sampling, same scheme as MolGPT utils.sample (temp 1.0)."""
    torch.manual_seed(int(seed))
    block_size = model.get_block_size()
    ctx_ids = [stoi[ch] for ch in TOKEN_RE.findall(CONTEXT)]
    x = torch.tensor([ctx_ids], dtype=torch.long).repeat(batch, 1)
    with torch.no_grad():
        for _ in range(block_size):
            x_cond = x if x.size(1) <= block_size else x[:, -block_size:]
            logits, _, _ = model(x_cond)
            probs = torch.softmax(logits[:, -1, :], dim=-1)
            ix = torch.multinomial(probs, num_samples=1)
            x = torch.cat((x, ix), dim=1)
    out = []
    for row in x.tolist():
        text = "".join(itos[int(i)] for i in row)
        out.append(text.split(STOP_TOKEN, 1)[0])
    return out


# --------------------------------------------------------------------------
# SMILES -> 3D PDB
# --------------------------------------------------------------------------
def smiles_to_pdb(smiles: str, pdb_path: str) -> str:
    """Convert SMILES to a 3D PDB file (explicit H, ETKDGv3 + MMFF94).

    Returns the canonical SMILES. Raises ValueError when the SMILES cannot be
    parsed or a 3D conformer cannot be embedded.
    """
    text = (smiles or "").strip()
    if not text:
        raise ValueError("空 SMILES")
    mol = Chem.MolFromSmiles(text)
    if mol is None:
        raise ValueError("SMILES 无法解析")
    canon = Chem.MolToSmiles(mol)
    mol = Chem.AddHs(mol)
    params = AllChem.ETKDGv3()
    params.randomSeed = 42
    if AllChem.EmbedMolecule(mol, params) != 0:
        params.useRandomCoords = True
        if AllChem.EmbedMolecule(mol, params) != 0:
            raise ValueError("3D 嵌入失败")
    try:
        AllChem.MMFFOptimizeMolecule(mol, maxIters=200)
    except Exception:  # noqa: BLE001 - force field is best-effort
        pass
    out = Path(pdb_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    Chem.MolToPDBFile(mol, str(out))
    if not out.is_file() or out.stat().st_size == 0:
        raise ValueError("PDB 写出失败")
    return canon


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--count", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)
    count = max(1, int(args.count))
    out_dir = Path(args.out)
    started = time.monotonic()
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        emit({"event": "log", "msg": "加载 MolGPT 权重..."})
        sd = load_state_dict(args.model)
        cfg = infer_config(sd)
        model = build_model(sd, cfg)
        stoi = json.loads((HERE / cfg["vocab_file"]).read_text(encoding="utf-8"))
        itos = {int(v): k for k, v in stoi.items()}
        emit({"event": "log",
              "msg": (f"模型就绪：MolGPT 词表 {cfg['vocab_size']} · 上下文 {cfg['block_size']} "
                      f"· {cfg['n_layer']} 层 × {cfg['n_embd']} 维（{cfg['vocab_file']}）")})
        if cfg.get("ignored"):
            emit({"event": "log",
                  "msg": ("检测到条件头（" + "/".join(cfg["ignored"]) +
                          "），已忽略，按无条件方式采样；如效果不佳请换用 nocond 权重。")})

        rows: list[dict] = []
        attempts = 0
        invalid = 0
        max_attempts = count * MAX_ATTEMPT_FACTOR
        while len(rows) < count and attempts < max_attempts:
            need = count - len(rows)
            batch = min(BATCH_CAP, max(need, 4), max_attempts - attempts)
            raw = sample_smiles(model, stoi, itos, batch, seed=args.seed + attempts)
            attempts += batch
            for smiles in raw:
                if len(rows) >= count:
                    break
                idx = len(rows) + 1
                name = f"mol_{idx:03d}"
                pdb = out_dir / name / f"{name}.pdb"
                try:
                    canon = smiles_to_pdb(smiles, str(pdb))
                except Exception:  # noqa: BLE001 - invalid candidate, resample
                    invalid += 1
                    continue
                row = {"index": idx, "smiles": canon,
                       "pdb": f"{name}/{name}.pdb", "status": "完成"}
                rows.append(row)
                emit({"event": "progress", "done": len(rows), "total": count, "row": row})
            emit({"event": "log",
                  "msg": (f"已生成 {len(rows)}/{count} 个有效分子"
                          f"（已尝试 {attempts} 次，无效 {invalid} 个）")})

        note = ""
        if len(rows) < count:
            note = (f"尝试 {attempts} 次后仅得到 {len(rows)}/{count} 个有效分子"
                    f"（无效 {invalid} 个）；可换用训练更充分的权重或重试。")
            emit({"event": "log", "msg": note})
        emit({"event": "done", "n_ok": len(rows), "attempts": attempts,
              "invalid": invalid, "note": note,
              "elapsed": round(time.monotonic() - started, 1)})
        return 0
    except WorkerError as exc:
        emit({"event": "error", "msg": str(exc)})
        return 1
    except Exception as exc:  # noqa: BLE001
        emit({"event": "error", "msg": f"生成失败：{type(exc).__name__}: {exc}"})
        return 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(main())
