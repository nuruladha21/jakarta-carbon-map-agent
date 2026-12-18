"""Map Agent — 500 m grid polygons in lat/lon + CarbonMap-style colour classes."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pydeck as pdk
from pyproj import Transformer

# 7-class yellow → red ramp, similar to the CarbonMap legend
RAMP = [(255, 224, 130), (253, 196, 95), (248, 160, 72), (238, 122, 56),
        (222, 84, 45), (198, 48, 36), (165, 15, 21)]


def snap_centers(x: np.ndarray, y: np.ndarray, cell: float = 500.0, area: np.ndarray | None = None):
    """Clipped edge cells have shifted centroids; snap every cell back to the
    regular fishnet so squares tile cleanly."""
    full = np.ones_like(x, dtype=bool) if area is None else np.asarray(area) >= 0.99 * cell * cell
    if full.sum() < 10:
        full = np.ones_like(x, dtype=bool)
    ox = pd.Series(np.round(x[full] % cell, 1)).mode().iloc[0]
    oy = pd.Series(np.round(y[full] % cell, 1)).mode().iloc[0]
    cx = np.floor((x - (ox - cell / 2)) / cell) * cell + ox
    cy = np.floor((y - (oy - cell / 2)) / cell) * cell + oy
    return cx, cy


def grid_polygons(x, y, crs: str, cell: float = 500.0, area=None):
    cx, cy = snap_centers(np.asarray(x, float), np.asarray(y, float), cell, area)
    tr = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    h = cell / 2
    corners = [(-h, -h), (h, -h), (h, h), (-h, h)]
    polys = [[] for _ in range(len(cx))]
    for dx, dy in corners:
        lon, lat = tr.transform(cx + dx, cy + dy)
        for i in range(len(cx)):
            polys[i].append([float(lon[i]), float(lat[i])])
    clon, clat = tr.transform(cx, cy)
    return polys, np.asarray(clon), np.asarray(clat)


def class_breaks(values: np.ndarray, mode: str = "relative", shared: np.ndarray | None = None) -> np.ndarray:
    """relative = quantile classes within this city; absolute = equal-count
    classes computed on the pooled values of both cities (same legend)."""
    base = shared if (mode == "absolute" and shared is not None) else values
    base = base[np.isfinite(base) & (base > 0)]
    if base.size == 0:
        return np.linspace(0, 1, len(RAMP) + 1)
    return np.unique(np.quantile(base, np.linspace(0, 1, len(RAMP) + 1)))


def colours(values: np.ndarray, breaks: np.ndarray, alpha: int = 190):
    idx = np.clip(np.searchsorted(breaks, values, side="right") - 1, 0, len(RAMP) - 1)
    out = []
    for v, i in zip(values, idx):
        if not np.isfinite(v) or v <= 0:
            out.append([120, 120, 120, 40])
        else:
            out.append([*RAMP[i], alpha])
    return out


def deck(polys, values, breaks, clon, clat, label: str, extra: dict | None = None, zoom: float = 9.6):
    df = pd.DataFrame({"poly": polys, "value": np.round(values, 1), "color": colours(values, breaks)})
    for k, v in (extra or {}).items():
        df[k] = v
    layer = pdk.Layer("PolygonLayer", df, get_polygon="poly", get_fill_color="color",
                      get_line_color=[0, 0, 0, 0], pickable=True, stroked=False)
    view = pdk.ViewState(latitude=float(np.nanmedian(clat)), longitude=float(np.nanmedian(clon)), zoom=zoom)
    tip = "<b>{value}</b> " + label
    for k in (extra or {}):
        tip += f"<br/>{k}: {{{k}}}"
    return pdk.Deck(layers=[layer], initial_view_state=view, tooltip={"html": tip}, map_provider="carto", map_style="dark")


def legend_html(breaks: np.ndarray, unit: str) -> str:
    items = []
    for i in range(len(breaks) - 1):
        r, g, b = RAMP[min(i, len(RAMP) - 1)]
        items.append(f"<div style='display:flex;align-items:center;gap:6px'>"
                     f"<span style='width:18px;height:12px;background:rgb({r},{g},{b});display:inline-block'></span>"
                     f"<span style='font-size:.78rem'>{breaks[i]:,.0f} – {breaks[i+1]:,.0f}</span></div>")
    return f"<div style='font-size:.8rem;margin-bottom:4px'><b>{unit}</b></div>" + "".join(items)
