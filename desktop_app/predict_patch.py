# -*- coding: utf-8 -*-
"""
Safe replacement for legacy generate.predict_all().

Why this exists:
    The legacy predict_all() indexes Xaf/Xgraph with valid_indices_full.json,
    which has 4088 entries, but the cached Xaf/Xgraph arrays only have 3797
    rows. That raises IndexError in the unmodified code.

    This module reproduces the same model logic but restricts all arrays to
    their common prefix length (3797). The legacy source files are NOT changed.
"""
from __future__ import annotations

import json
import os
import pickle

import numpy as np
import pandas as pd
import torch


def _apply_scaler(scaler, matrix):
    """NumPy-equivalent StandardScaler.transform.

    The cached scalers were pickled with scikit-learn 1.9.0, but phospho_env
    runs Python 3.10 / scikit-learn 1.7.0. Calling transform() on the
    mismatched native extension crashes the process, so use the stored
    mean_/scale_ arrays directly (mathematically identical for StandardScaler).
    """
    mean = np.asarray(scaler.mean_, dtype=np.float32)
    scale = np.asarray(scaler.scale_, dtype=np.float32)
    return ((matrix - mean) / scale).astype(np.float32)


def safe_predict_all(generate_module):
    """Run the FLAME cascade prediction with consistent array lengths."""
    out = generate_module.OUT
    models = generate_module.MODELS
    run_tag = generate_module.RUN_TAG

    master = pd.read_csv(os.path.join(out, "master_table_full.csv"))
    emb = np.load(os.path.join(out, "flame_embeddings_full.npy"))
    Xaf_full = np.load(os.path.join(out, "Xaf_final.npy"))
    Xgraph_full = np.load(os.path.join(out, "Xgraph_final.npy"))

    with open(os.path.join(models, f"preprocessors_{run_tag}.pkl"), "rb") as handle:
        pre = pickle.load(handle)

    # The preprocessor stores the authoritative index set that matches the
    # cached AF/graph features. valid_indices_full.json covers all 4088
    # master-table rows and is inconsistent with the 3797-row feature arrays.
    valid_idx = np.asarray(pre["valid_idx"], dtype=int)
    n_common = min(len(valid_idx), len(Xaf_full), len(Xgraph_full), len(emb), len(master))
    valid_idx = valid_idx[:n_common]

    # Require contiguous prefix; otherwise alignment would be ambiguous.
    if not np.array_equal(valid_idx, np.arange(n_common)):
        raise RuntimeError(
            "preprocessor valid_idx is not a contiguous prefix; "
            "refusing to guess feature alignment."
        )

    Xaf = Xaf_full[valid_idx].astype(np.float32)
    Xgraph = Xgraph_full[valid_idx].astype(np.float32)
    ckpt = torch.load(
        os.path.join(models, f"predictor_final_{run_tag}.pt"),
        map_location="cpu",
        weights_only=False,
    )

    pca = pre["pca_components"]
    emb_mean = pre["emb_mean"]
    emb_pca = ((emb[:n_common] - emb_mean) @ pca.T).astype(np.float32)

    Xaf_s = _apply_scaler(pre["sc_af"], Xaf)
    Xgraph_s = _apply_scaler(pre["sc_g"], Xgraph)

    feature_groups = pre.get("feat_groups", ["flame", "af", "graph", "dft"])
    if "dft" in feature_groups:
        dft = np.nan_to_num(
            master.iloc[valid_idx][pre["dft_cols"]].values.astype(np.float32)
        )
        dft_s = _apply_scaler(pre["sc_dft"], dft)
    else:
        dft_s = None

    blocks = []
    if "flame" in feature_groups:
        blocks.append(emb_pca)
    if "af" in feature_groups:
        blocks.append(Xaf_s)
    if "graph" in feature_groups:
        blocks.append(Xgraph_s)
    if "dft" in feature_groups:
        blocks.append(dft_s)
    X = np.concatenate(blocks, axis=1).astype(np.float32)

    net = generate_module.Predictor(
        X.shape[1],
        hidden=ckpt.get("hidden", 512),
        p=ckpt.get("dropout", 0.2),
    )
    net.load_state_dict(ckpt["state_dict"])
    net.eval()
    with torch.no_grad():
        pred_z = net(torch.from_numpy(X).float()).cpu().numpy().astype(np.float32)

    y_mu = pre.get("y_mu")
    y_std = pre.get("y_std")
    if y_mu is None or y_std is None:
        y_full = np.nan_to_num(
            master.iloc[valid_idx][generate_module.TGT].values.astype(np.float32)
        )
        y_mu = y_full.mean(0).astype(np.float32)
        y_std = (y_full.std(0) + 1e-8).astype(np.float32)
    y_mu = np.asarray(y_mu, dtype=np.float32)
    y_std = np.asarray(y_std, dtype=np.float32)
    pred = pred_z * y_std + y_mu

    sub = master.iloc[valid_idx].reset_index(drop=True).copy()
    sub["pred_lf"] = pred[:, 0]
    sub["pred_phif"] = np.power(10.0, pred[:, 1])
    sub["pred_lp"] = pred[:, 2]
    sub["pred_taup_ms"] = np.power(10.0, pred[:, 3])
    sub["pred_phip"] = np.power(10.0, pred[:, 4])
    return sub, n_common
