"""Data Check Agent — loads a grid table, maps columns to layers, and tests
whether every layer actually sits on the right cells.

Test: neighbour correlation = corr(cell value, mean of its 4 nearest cells).
Real urban layers are spatially smooth (r > 0.5). r ≈ 0 means the values were
attached to the wrong cells (typically a join by row order instead of zone ID).
When that happens the agent searches the table for a zone-ID column that
restores spatial coherence and proposes it as a fix — the human approves it.
"""
from __future__ import annotations

import io
import warnings
import zipfile
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree

from .catalog import ALIASES, X_ALIASES, Y_ALIASES

OK_R, WEAK_R = 0.5, 0.3


# ---------------------------------------------------------------- loading
def read_table(name: str, data: bytes) -> pd.DataFrame:
    low = name.lower()
    if low.endswith(".csv"):
        df = None
        for enc in ("utf-8", "utf-8-sig", "cp949"):  # CarbonMap CSVs are CP949 (Korean Windows)
            try:
                df = pd.read_csv(io.BytesIO(data), encoding=enc)
                break
            except UnicodeDecodeError:
                continue
        if df is None:
            df = pd.read_csv(io.BytesIO(data), encoding="cp949", encoding_errors="replace")
    elif low.endswith((".xls", ".xlsx")):
        sheets = pd.read_excel(io.BytesIO(data), sheet_name=None)
        # the data sheet is the one with the most rows that has coordinates
        df = max(sheets.values(), key=lambda d: (find_col(d, X_ALIASES) is not None, len(d)))
    elif low.endswith(".zip"):
        df = read_zipped_shapefile(data)
    else:
        raise ValueError("Unsupported file type — use CSV, XLS/XLSX or a zipped shapefile.")
    if find_col(df, X_ALIASES) is None:
        df = add_coords_from_korean_grid(df)
    return df


# Korean national grid code (국가지점번호 격자), e.g. "다사35a50b":
# 2 Hangul letters = 100 km square (easting from 700,000 m, northing from 1,300,000 m, EPSG:5179),
# 2 digits = km inside the square, optional a/b = 500 m half of that km.
_HANGUL = "가나다라마바사아자차카타파하"
_GRID_RE = r"^([가-힣])([가-힣])(\d{2})([ab]?)(\d{2})([ab]?)$"


def add_coords_from_korean_grid(df: pd.DataFrame) -> pd.DataFrame:
    import re
    pat = re.compile(_GRID_RE)
    col = next((c for c in df.columns if df[c].dtype.kind not in "biufc" and
                df[c].astype(str).str.match(pat).mean() > 0.95), None)
    if col is None:
        return df
    parts = df[col].astype(str).str.extract(pat)
    ok = parts[0].isin(list(_HANGUL)) & parts[1].isin(list(_HANGUL))
    if not ok.all():
        return df
    bx = 700_000 + parts[0].map(_HANGUL.index) * 100_000 + parts[2].astype(int) * 1000
    by = 1_300_000 + parts[1].map(_HANGUL.index) * 100_000 + parts[4].astype(int) * 1000
    # Which letter is the upper half is not documented here, so pick the convention that makes
    # the data most spatially coherent (verified on CarbonMap Seoul: 'b' = east / north half).
    value_col = next((c for c in df.columns if c != col and df[c].dtype.kind == "f"), None)
    best = None
    for sx, sy in (("b", "b"), ("a", "a"), ("b", "a"), ("a", "b")):
        x = (bx + np.where(parts[3] == sx, 500, 0) + 250).to_numpy(float)
        y = (by + np.where(parts[5] == sy, 500, 0) + 250).to_numpy(float)
        if value_col is None:
            best = (0, x, y, sx + sy)
            break
        xy = np.column_stack([x, y])
        r = neighbour_corr(df[value_col].to_numpy(float), cKDTree(xy), xy)
        if best is None or r > best[0]:
            best = (r, x, y, sx + sy)
    df = df.copy()
    df["x"], df["y"] = best[1], best[2]
    df.attrs["prj_wkt"] = ""
    df.attrs["coord_note"] = (f"Coordinates decoded from Korean national grid code `{col}` "
                              f"(EPSG:5179, upper half = '{best[3][0]}'/'{best[3][1]}').")
    return df


def read_zipped_shapefile(data: bytes) -> pd.DataFrame:
    import shapefile  # pyshp

    zf = zipfile.ZipFile(io.BytesIO(data))
    names = zf.namelist()
    shp = next(n for n in names if n.lower().endswith(".shp"))
    base = shp[:-4]
    def get(ext):
        n = next((n for n in names if n.lower() == (base + ext).lower()), None)
        return io.BytesIO(zf.read(n)) if n else None

    cpg = get(".cpg")
    encodings = [cpg.read().decode(errors="ignore").strip()] if cpg else []
    encodings += ["utf-8", "cp949"]  # Korean government shapefiles are often CP949 / EUC-KR
    rows = None
    for i, enc in enumerate(encodings):
        try:
            r = shapefile.Reader(shp=get(".shp"), dbf=get(".dbf"), shx=get(".shx"), encoding=enc or "utf-8",
                                 encodingErrors="replace" if i == len(encodings) - 1 else "strict")
            fields = [f[0] for f in r.fields[1:]]
            rows = []
            for sr in r.iterShapeRecords():
                pts = np.array(sr.shape.points)
                cx, cy = (pts[:, 0].mean(), pts[:, 1].mean()) if len(pts) else (np.nan, np.nan)
                rec = dict(zip(fields, sr.record))
                rec["x"], rec["y"] = cx, cy
                rows.append(rec)
            break
        except Exception:  # pyshp raises its own decode error for non-UTF-8 text fields
            if i == len(encodings) - 1:
                raise
            continue
    df = pd.DataFrame(rows)
    prj = next((n for n in names if n.lower() == (base + ".prj").lower()), None)
    df.attrs["prj_wkt"] = zf.read(prj).decode(errors="ignore") if prj else ""
    return df


def find_col(df: pd.DataFrame, aliases: list[str]) -> str | None:
    for a in aliases:
        if a in df.columns:
            return a
    lower = {c.lower(): c for c in df.columns}
    for a in aliases:
        if a.lower() in lower:
            return lower[a.lower()]
    return None


def guess_crs(x: np.ndarray, y: np.ndarray, prj_wkt: str = "") -> str:
    if prj_wkt:
        try:
            from pyproj import CRS
            epsg = CRS.from_wkt(prj_wkt).to_epsg()
            if epsg:
                return f"EPSG:{epsg}"
        except Exception:
            pass
    mx, my = np.nanmedian(x), np.nanmedian(y)
    if -180 <= mx <= 180 and -90 <= my <= 90:
        return "EPSG:4326"
    if 160_000 < mx < 840_000 and 8_500_000 < my < 10_000_000:
        return "EPSG:32748"  # UTM 48S (Jakarta)
    if 700_000 < mx < 1_400_000 and 1_400_000 < my < 2_300_000:
        return "EPSG:5179"   # Korea 2000 unified CS
    if 100_000 < mx < 400_000 and 300_000 < my < 700_000:
        return "EPSG:5186"   # Korea 2000 central belt
    return "EPSG:32748"


def auto_map(df: pd.DataFrame) -> dict[str, str | None]:
    return {k: find_col(df, v) for k, v in ALIASES.items()}


# ---------------------------------------------------------------- checks
def neighbour_corr(values, tree: cKDTree, xy: np.ndarray, k: int = 4) -> float:
    v = np.asarray(values, dtype=float)
    if np.nanmin(v) >= 0 if np.isfinite(v).any() else False:
        v = np.log1p(v)  # emissions / counts are heavy-tailed; compare on log scale
    if np.isfinite(v).sum() < 20:
        return float("nan")
    _, idx = tree.query(xy, k=k + 1)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        nb = np.nanmean(v[idx[:, 1:]], axis=1)
    ok = np.isfinite(v) & np.isfinite(nb)
    if ok.sum() < 20 or np.nanstd(v[ok]) == 0:
        return float("nan")
    return float(np.corrcoef(v[ok], nb[ok])[0, 1])


def primary_key(df: pd.DataFrame) -> np.ndarray:
    if "OBJECTID" in df.columns and (df["OBJECTID"].values == np.arange(1, len(df) + 1)).all():
        return df["OBJECTID"].values
    return np.arange(1, len(df) + 1)


def rekey(df: pd.DataFrame, value_col: str, zone_col: str) -> np.ndarray:
    pk = primary_key(df)
    pos = {k: i for i, k in enumerate(pk)}
    out = np.full(len(df), np.nan)
    s = df[[zone_col, value_col]].dropna()
    for z, v in zip(s[zone_col].astype(int).values, s[value_col].values):
        i = pos.get(z)
        if i is not None:
            out[i] = v
    return out


def candidate_zone_cols(df: pd.DataFrame, value_col: str) -> list[str]:
    """Integer ID-like columns with exactly as many entries as the value column
    (i.e. they came from the same zonal-statistics table)."""
    n = df[value_col].notna().sum()
    out = []
    for c in df.columns:
        if c == value_col or c == "OBJECTID":
            continue
        s = df[c].dropna()
        if len(s) != n or s.dtype.kind not in "if":
            continue
        if not (s % 1 == 0).all() or s.nunique() != len(s):
            continue
        if s.min() >= 1 and s.max() <= len(df) and any(t in c.upper() for t in ("OBJECTID", "OID", "ID", "ZONE")):
            out.append(c)
    return out


@dataclass
class LayerCheck:
    layer: str
    column: str
    coverage: float
    r_before: float
    status: str                 # ok | weak | misaligned_fixable | misaligned | missing
    fix_key: str | None = None
    r_after: float | None = None
    values_fixed: np.ndarray | None = field(default=None, repr=False)

    @property
    def usable_after_fix(self) -> bool:
        return self.status in ("ok", "weak", "misaligned_fixable")


def check_layers(df: pd.DataFrame, mapping: dict[str, str | None], xcol: str, ycol: str) -> list[LayerCheck]:
    xy = df[[xcol, ycol]].to_numpy(dtype=float)
    tree = cKDTree(xy)
    out = []
    for layer, col in mapping.items():
        if not col:
            out.append(LayerCheck(layer, "—", 0.0, float("nan"), "missing"))
            continue
        vals = df[col].to_numpy(dtype=float)
        cov = float(np.isfinite(vals).mean())
        r0 = neighbour_corr(vals, tree, xy)
        if np.isfinite(r0) and r0 >= OK_R:
            out.append(LayerCheck(layer, col, cov, r0, "ok"))
            continue
        best = (None, -1.0, None)
        for z in candidate_zone_cols(df, col):
            fixed = rekey(df, col, z)
            r = neighbour_corr(fixed, tree, xy)
            if np.isfinite(r) and r > best[1]:
                best = (z, r, fixed)
        if best[0] and best[1] >= OK_R:
            out.append(LayerCheck(layer, col, cov, r0, "misaligned_fixable", best[0], best[1], best[2]))
        elif np.isfinite(r0) and r0 >= WEAK_R:
            out.append(LayerCheck(layer, col, cov, r0, "weak"))
        else:
            out.append(LayerCheck(layer, col, cov, r0, "misaligned", best[0], best[1] if best[0] else None))
    return out


STATUS_TEXT = {
    "ok": "✅ aligned",
    "weak": "🟡 weak spatial pattern — usable, check",
    "misaligned_fixable": "🔧 misaligned — fix found (re-key by zone ID)",
    "misaligned": "❌ misaligned — no zone ID to fix it; recompute zonal stats with a fixed CELL_ID",
    "missing": "⬜ not in file",
}
