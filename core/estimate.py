"""Estimation Agent — two independent ways to estimate building electricity per cell.

Method A, top-down (dasymetric): a known city total (PLN building electricity)
    is distributed to cells in proportion to a weighted proxy index.
Method B, bottom-up: footprint × floors × EUI per cell — the method that was
    validated against CarbonMap metered data in Seoul.
Both are converted to carbon with the local grid emission factor.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import nnls


def normalize(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=float)
    out = np.zeros_like(v)
    ok = np.isfinite(v)
    if ok.sum() == 0:
        return out
    lo, hi = np.nanmin(v[ok]), np.nanmax(v[ok])
    if hi > lo:
        out[ok] = (v[ok] - lo) / (hi - lo)
    return out  # missing -> 0 (no raster value: sea / outside coverage)


def proxy_index(layers: dict[str, np.ndarray], weights: dict[str, float]) -> np.ndarray:
    w = {k: max(0.0, float(weights.get(k, 0))) for k in layers}
    tot = sum(w.values())
    if tot == 0:
        raise ValueError("All proxy weights are zero.")
    return sum(w[k] * normalize(layers[k]) for k in layers) / tot


def dasymetric(index: np.ndarray, total_mwh: float | None) -> np.ndarray:
    s = index.sum()
    share = index / s if s > 0 else np.zeros_like(index)
    return share * total_mwh if total_mwh else share


def method_a(layers, weights, total_mwh):
    """Returns central estimate + low/high from alternative weighting schemes."""
    central_idx = proxy_index(layers, weights)
    schemes = [central_idx, proxy_index(layers, {k: 1.0 for k in layers})]
    if "BLDG" in layers:
        schemes.append(normalize(layers["BLDG"]))
    if "POP" in layers:
        schemes.append(normalize(layers["POP"]))
    vals = np.vstack([dasymetric(i, total_mwh) for i in schemes])
    return dasymetric(central_idx, total_mwh), vals.min(axis=0), vals.max(axis=0), central_idx


def method_b(footprint_m2, floors, eui_kwh_m2, height_m=None, storey_m=3.3, floors_pm=1.0, eui_pm=0.25):
    fp = np.nan_to_num(np.asarray(footprint_m2, dtype=float))
    if height_m is not None:
        h = np.asarray(height_m, dtype=float)
        fl = np.where(np.isfinite(h) & (h > 0), np.maximum(1.0, h / storey_m), floors)
    else:
        fl = np.full_like(fp, floors)
    mwh = fp * fl * eui_kwh_m2 / 1000.0
    low = fp * np.maximum(1.0, fl - floors_pm) * eui_kwh_m2 * (1 - eui_pm) / 1000.0
    high = fp * (fl + floors_pm) * eui_kwh_m2 * (1 + eui_pm) / 1000.0
    return mwh, low, high, fl


def learned_weights(seoul_layers: dict[str, np.ndarray], seoul_target: np.ndarray):
    """Non-negative least squares: which proxy mix best reproduces metered
    CarbonMap electricity in Seoul? Returns (weights, R²)."""
    keys = list(seoul_layers)
    X = np.column_stack([normalize(seoul_layers[k]) for k in keys])
    y = np.nan_to_num(np.asarray(seoul_target, dtype=float))
    y = y / y.max() if y.max() > 0 else y
    coef, _ = nnls(X, y)
    pred = X @ coef
    r2 = 1 - ((y - pred) ** 2).sum() / ((y - y.mean()) ** 2).sum()
    s = coef.sum()
    w = {k: float(c / s) if s > 0 else 0.0 for k, c in zip(keys, coef)}
    return w, float(r2)


def spearman(a, b) -> float:
    return float(pd.Series(a).corr(pd.Series(b), method="spearman"))
