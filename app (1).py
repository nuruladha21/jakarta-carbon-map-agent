"""Jakarta Carbon Map Agent — estimate building-electricity carbon for Jakarta
on a 500 m grid, in the format of Korea's CarbonMap (탄소공간지도), with every
data problem surfaced and every key decision confirmed by the researcher.

Run:  streamlit run app.py
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from core.catalog import DATASETS, PROXY_KEYS, X_ALIASES, Y_ALIASES
from core.data_check import (STATUS_TEXT, auto_map, check_layers, find_col, guess_crs, read_table)
from core.estimate import learned_weights, method_a, method_b, spearman
from core.llm import LLMConfig
from core.maps import class_breaks, deck, deck_diff, diff_category, diff_legend_html, grid_polygons, legend_html
from core.planner import PIPELINE, feasibility, parse

APP_DIR = Path(__file__).parent
DEMO_FILE = APP_DIR / "data" / "Jakarta_500m_proxies_demo.csv"
SEOUL_FILE = APP_DIR / "data" / "Seoul_CarbonMap_building_electricity_500m_2022.csv"
CELL_KM2 = 0.25
SEOUL_ANNUAL_TCO2 = 18_555_362  # bundled CarbonMap 2022 total, used to flag partial-year uploads

st.set_page_config(page_title="Jakarta Carbon Map Agent", page_icon="🗺️", layout="wide")
st.markdown("""
<style>
.hero{background:linear-gradient(135deg,#0f2027 0%,#1b3a4b 55%,#21495e 100%);border:1px solid #2c5364;
 border-radius:14px;padding:20px 24px;margin-bottom:12px;display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}
.hero h1{color:#f1f5f9;font-size:1.4rem;line-height:1.35;margin:0 0 6px 0;font-weight:650}
.hero p{color:#b6c7d3;margin:0;font-size:.9rem;max-width:640px}
.badges{display:flex;flex-direction:column;gap:5px;align-items:flex-end}
.badge{background:#e6f4f1;color:#0f3d3e;border-radius:999px;padding:3px 12px;font-size:.76rem;font-weight:600;white-space:nowrap}
.note{border-left:3px solid #f59e0b;padding:6px 10px;background:rgba(245,158,11,.08);border-radius:4px;font-size:.88rem}
</style>
<div class="hero"><div>
<h1>Jakarta Carbon Map Agent<br/>Building-electricity carbon on a 500 m grid, benchmarked against Korea's CarbonMap</h1>
<p><b>Why:</b> Seoul has CarbonMap because Korea meters every building. Jakarta has no such data, so this tool
<b>estimates</b> Jakarta from open data and uses Seoul's metered map only as the benchmark.
<b>Scope:</b> building electricity only (not gas, heating or transport).</p>
<p style="margin-top:6px">Type what you want to map → the agents list the data you need, check that every layer sits on the right
cells, estimate Jakarta with two independent methods, and draw the map next to Seoul. You approve every fix,
every assumption and the final estimate.</p></div>
<div class="badges"><span class="badge">A1 Planner</span><span class="badge">A2 Data Catalog</span>
<span class="badge">A3 Data Check</span><span class="badge">A4 Estimation</span><span class="badge">A5 Map &amp; Compare</span></div></div>
""", unsafe_allow_html=True)

# ------------------------------------------------------------------ state
S = st.session_state
for k, v in {"plan": None, "audit": [], "jk": None, "sl": None, "result": None, "accepted": False, "runs": []}.items():
    S.setdefault(k, v)


def log(agent, action, detail=""):
    S.audit.append({"time": datetime.now().isoformat(timespec="seconds"), "agent": agent, "action": action, "detail": detail})


def secret(name: str, default: str = "") -> str:
    """Credentials come from Streamlit secrets or environment variables, never from the code."""
    try:
        if name in st.secrets:
            return str(st.secrets[name])
    except Exception:  # no secrets.toml at all
        pass
    return os.environ.get(name, default)


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("⚙️ Settings")
    ef_id = st.number_input("Emission factor Jakarta (tCO₂/MWh)", 0.1, 2.0, 0.87, 0.01,
                            help="Jawa-Madura-Bali grid, ESDM decree.")
    ef_kr = st.number_input("Emission factor Korea (tCO₂/MWh)", 0.1, 2.0, 0.4173, 0.001,
                            help="Used only to convert Seoul tCO₂ back to MWh for a fair energy comparison. Confirm with GIR.")
    st.divider()
    srv_key = {"gemini": secret("GEMINI_API_KEY"), "openai": secret("OPENAI_API_KEY")}
    default_provider = "gemini" if srv_key["gemini"] else ("openai" if srv_key["openai"] else "offline")
    providers = ["offline", "gemini", "openai"]
    provider = st.selectbox("LLM for the Planner (optional)", providers, index=providers.index(default_provider),
                            format_func={"offline": "Offline rules", "gemini": "Google Gemini", "openai": "OpenAI"}.get)
    key = model = ""
    if provider != "offline":
        if srv_key[provider]:
            key = srv_key[provider]
            st.caption("🔑 API key loaded from the server's secrets (not stored in the code).")
        else:
            key = st.text_input("API key", type="password", help="Kept only in this browser session.")
        model = st.text_input("Model", secret("GEMINI_MODEL", "gemini-2.5-flash-lite") if provider == "gemini"
                              else secret("OPENAI_MODEL", "gpt-4o-mini"))
    cfg = LLMConfig(provider, key, model)
    st.caption("The LLM only parses your request. Datasets, checks and numbers come from fixed code and the curated catalog.")


# ------------------------------------------------------------------ helpers
def load_city(name: str, data: bytes) -> dict:
    df = read_table(name, data)
    x, y = find_col(df, X_ALIASES), find_col(df, Y_ALIASES)
    return {"name": name, "df": df, "map": auto_map(df), "x": x, "y": y,
            "crs": guess_crs(df[x].values, df[y].values, df.attrs.get("prj_wkt", "")) if x and y else "EPSG:32748",
            "checks": None, "approved": {}}


def load_city_safe(name: str, data: bytes) -> dict | None:
    """Load a table and explain, in plain words, why it cannot be used."""
    try:
        city = load_city(name, data)
    except Exception as exc:
        st.error(f"Could not read **{name}**: {exc}. Use a CSV, XLS/XLSX or a zipped shapefile with one row per 500 m cell.")
        log("A3 Data Check", "load failed", f"{name}: {exc}")
        return None
    if not (city["x"] and city["y"]):
        st.error(f"**{name}** has no coordinate columns (looked for x/y, POINT_X/POINT_Y, lon/lat, or a Korean grid code). "
                 "Add cell-centre coordinates and upload again.")
        log("A3 Data Check", "load failed", f"{name}: no coordinates")
        return None
    if not any(city["map"].get(k) for k in PROXY_KEYS + ["TARGET"]):
        st.warning(f"No known layer columns were recognised in **{name}**. Map them by hand in the column-mapping box below.")
    return city


def run_checks(city: dict):
    mapping = {k: v for k, v in city["map"].items()}
    city["checks"] = {c.layer: c for c in check_layers(city["df"], mapping, city["x"], city["y"])}
    city["approved"] = {k: False for k, c in city["checks"].items() if c.status == "misaligned_fixable"}


def clean_layer(city: dict, layer: str):
    """Return the values to use for a layer, or None if unusable."""
    c = city["checks"].get(layer) if city.get("checks") else None
    if c is None or c.status in ("missing", "misaligned"):
        return None
    if c.status == "misaligned_fixable":
        return c.values_fixed if city["approved"].get(layer) else None
    return city["df"][c.column].to_numpy(dtype=float)


def layer_status(city: dict | None, layer: str) -> str:
    if not city or not city.get("checks") or layer not in city["checks"]:
        return "⬜ not loaded"
    c = city["checks"][layer]
    if c.status == "misaligned_fixable":
        return "✅ fixed (approved)" if city["approved"].get(layer) else "🔧 fix waiting for your approval"
    return STATUS_TEXT[c.status]


@st.cache_data(show_spinner=False)
def polygons_cached(x: tuple, y: tuple, crs: str, area: tuple | None):
    return grid_polygons(np.array(x), np.array(y), crs, area=None if area is None else np.array(area))


def city_polys(city: dict):
    df = city["df"]
    area = tuple(df["Shape_Area"].values) if "Shape_Area" in df.columns else None
    return polygons_cached(tuple(df[city["x"]].values), tuple(df[city["y"]].values), city["crs"], area)


def ab_pair(r: pd.DataFrame):
    """Method A and Method B per cell on the same scale (MWh if a PLN total exists, else share of the city)."""
    if "B_MWh" not in r:
        return None
    b = r["B_MWh"].to_numpy(float)
    if "A_MWh" in r:
        return r["A_MWh"].to_numpy(float), b, "MWh/yr"
    return r["A_share"].to_numpy(float), b / np.nansum(b), "share"


def progress_steps():
    jk_checked = bool(S.jk and S.jk.get("checks"))
    pending = [k for k, v in (S.jk or {}).get("approved", {}).items() if not v] if jk_checked else []
    exported = any(a["action"] == "downloaded" for a in S.audit)
    return [("Plan", S.plan is not None, "tab 1: type a request → Plan ▶"),
            ("Load data", bool(S.jk), "tab 2: Load demo table (or upload)"),
            ("Check data", jk_checked, "tab 2: ▶ Run A3 data check"),
            ("Decide fixes", jk_checked and not pending,
             "tab 2: tick or leave each proposed fix (unticked fixes = layer not used)"),
            ("Estimate", S.result is not None, "tab 3: ▶ Run A4 estimation"),
            ("Accept", bool(S.accepted), "tab 3: tick the acceptance box after reviewing"),
            ("Export", exported, "tab 5: download the results")]


progress_box = st.container()  # filled at the end of the script, so it reflects this run's actions

tabs = st.tabs(["🧭 1. Plan & data catalog", "🔍 2. Data check", "⚙️ 3. Proxies & estimate",
                "🗺️ 4. Map & compare with Seoul", "📤 5. Export"])

# ================================================================== 1 PLAN
with tabs[0]:
    st.subheader("What do you want to map?")
    c1, c2 = st.columns([4, 1])
    q = c1.text_input("Request", "emisi listrik bangunan Jakarta", label_visibility="collapsed")
    if c2.button("Plan ▶", type="primary", width="stretch"):
        with st.spinner("Planning…"):
            S.plan = parse(q, cfg)
        log("A1 Planner", "parsed request", f"'{q}' → {S.plan.model_dump()}")
    if S.plan:
        ok, msgs = feasibility(S.plan)
        p = S.plan
        st.markdown(f"**Sector:** {p.sector} · **Energy carrier:** {p.carrier} · **City:** {p.city} "
                    f"<span style='color:#94a3b8;font-size:.8rem'>(parsed by {p.parsed_by})</span>", unsafe_allow_html=True)
        if p.llm_error:
            st.warning(f"The LLM could not be used ({p.llm_error}). The request was parsed with the offline rules instead — "
                       "check that the sector, carrier and city above are what you meant.")
        for m in msgs:
            (st.info if ok else st.error)(m)
        if ok:
            st.markdown("##### Plan")
            st.dataframe(pd.DataFrame(PIPELINE, columns=["Step", "What"]), hide_index=True, width="stretch")

            st.markdown("##### A2 Data catalog — what is needed, where to get it, what you already have")
            rows = []
            for k, d in DATASETS.items():
                if k in PROXY_KEYS:
                    status = layer_status(S.jk, k)
                elif k == "PLN":
                    status = "✅ entered" if (S.get("pln_total") or 0) > 0 else "❌ not entered (tab 3)"
                elif k == "EF_ID":
                    status = f"✅ {ef_id} tCO₂/MWh"
                else:
                    sl_ok = S.sl and S.sl.get("checks") and S.sl["checks"]["TARGET"].status in ("ok", "weak")
                    status = "✅ loaded & aligned" if sl_ok else ("⚠ loaded but misaligned" if S.sl else "⬜ optional, not loaded")
                rows.append({"layer": k, "role": d["role"], "dataset": d["name"], "status": status,
                             "resolution": d["resolution"], "per cell": d["stat"], "access": d["access"],
                             "source": d["url"], "why it matters": d["why"]})
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                         column_config={"source": st.column_config.LinkColumn(display_text="open ↗")})

            if S.jk and S.jk.get("checks"):
                need = [k for k in ["HEIGHT", "BLDG", "POP", "NTL", "GHSL", "ESA", "ROAD"]
                        if clean_layer(S.jk, k) is None]
                if need:
                    st.markdown("##### What to obtain next (priority order)")
                    for k in need:
                        d = DATASETS[k]
                        st.markdown(f"- **{d['name']}** — {layer_status(S.jk, k)}. {d['why']} "
                                    f"[Download]({d['url']}) · compute *{d['stat']}* with zone field `CELL_ID`.")
            else:
                st.caption("Load your Jakarta grid in tab 2 to see which layers you already have.")

# ================================================================== 2 DATA CHECK
with tabs[1]:
    st.subheader("A3 Data check — does every layer sit on the right cells?")
    st.markdown("<div class='note'>Test: <b>neighbour correlation</b> = correlation between a cell and the mean of its 4 nearest "
                "cells. Real urban layers are smooth (r &gt; 0.5). r ≈ 0 means values were attached to the wrong cells — "
                "typically a zonal-statistics table joined by row order instead of zone ID. If a zone-ID column in the "
                "file restores the pattern, the agent proposes a fix; you approve it.</div>", unsafe_allow_html=True)
    st.write("")
    src = st.radio("Jakarta grid", ["Demo: my Jakarta 500 m proxy table", "Upload a file"], horizontal=True)
    if src.startswith("Demo"):
        if st.button("Load demo table", disabled=not DEMO_FILE.exists()):
            S.jk = load_city_safe(DEMO_FILE.name, DEMO_FILE.read_bytes()); S.result = None; S.accepted = False
            if S.jk:
                log("A3 Data Check", "loaded", DEMO_FILE.name)
    else:
        up = st.file_uploader("Jakarta grid table (CSV / XLS / XLSX / zipped shapefile)", type=["csv", "xls", "xlsx", "zip"])
        if up and (not S.jk or S.jk["name"] != up.name):
            S.jk = load_city_safe(up.name, up.getvalue()); S.result = None; S.accepted = False
            if S.jk:
                log("A3 Data Check", "loaded", up.name)

    def mapping_editor(city: dict, key: str):
        cols = ["—"] + list(city["df"].columns)
        with st.expander(f"Column mapping for {city['name']} (auto-detected — correct if needed)"):
            g = st.columns(4)
            city["x"] = g[0].selectbox("X", cols[1:], index=cols[1:].index(city["x"]) if city["x"] in cols else 0, key=f"{key}x")
            city["y"] = g[1].selectbox("Y", cols[1:], index=cols[1:].index(city["y"]) if city["y"] in cols else 0, key=f"{key}y")
            city["crs"] = g[2].text_input("CRS", city["crs"], key=f"{key}crs")
            g[3].metric("Cells", len(city["df"]))
            g = st.columns(4)
            for i, layer in enumerate(city["map"]):
                cur = city["map"][layer] or "—"
                sel = g[i % 4].selectbox(layer, cols, index=cols.index(cur) if cur in cols else 0, key=f"{key}{layer}")
                city["map"][layer] = None if sel == "—" else sel

    def check_table(city: dict):
        rows = []
        for layer, c in city["checks"].items():
            rows.append({"layer": layer, "column": c.column, "coverage": round(c.coverage, 2),
                         "r before": None if np.isnan(c.r_before) else round(c.r_before, 2),
                         "status": STATUS_TEXT[c.status], "fix: re-key by": c.fix_key or "",
                         "r after fix": None if c.r_after is None else round(c.r_after, 2)})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

    if S.jk:
        mapping_editor(S.jk, "jk")
        if st.button("▶ Run A3 data check", type="primary"):
            try:
                run_checks(S.jk)
            except Exception as exc:
                st.error(f"Data check failed: {exc}. Check that X, Y and the layer columns in the mapping box are numeric.")
                log("A3 Data Check", "check failed", str(exc))
                st.stop()
            S.result = None; S.accepted = False
            bad = [k for k, c in S.jk["checks"].items() if c.status in ("misaligned", "misaligned_fixable")]
            log("A3 Data Check", "checked Jakarta", f"misaligned: {bad}")
        if S.jk.get("checks"):
            check_table(S.jk)
            fixable = [k for k, c in S.jk["checks"].items() if c.status == "misaligned_fixable"]
            if fixable:
                st.markdown("**Human control point — approve fixes**")
                cols = st.columns(len(fixable))
                for col, k in zip(cols, fixable):
                    c = S.jk["checks"][k]
                    new = col.checkbox(f"Apply fix to {k} (r {c.r_before:.2f} → {c.r_after:.2f})",
                                       value=S.jk["approved"].get(k, False), key=f"ap_{k}")
                    if new != S.jk["approved"].get(k):
                        S.jk["approved"][k] = new; S.result = None; S.accepted = False
                        log("Researcher", f"{'approved' if new else 'revoked'} fix", f"{k} via {c.fix_key}")
                show = st.selectbox("Before / after map", fixable)
                c = S.jk["checks"][show]
                polys, clon, clat = city_polys(S.jk)
                before = S.jk["df"][c.column].to_numpy(dtype=float)
                m1, m2 = st.columns(2)
                for col, vals, title in ((m1, before, f"As joined (r = {c.r_before:.2f})"),
                                         (m2, c.values_fixed, f"Re-keyed by {c.fix_key} (r = {c.r_after:.2f})")):
                    col.markdown(f"**{show} — {title}**")
                    col.pydeck_chart(deck(polys, vals, class_breaks(vals), clon, clat, show, zoom=9.2), height=330)
            okl = [k for k, c in S.jk["checks"].items() if c.status in ("ok", "weak")]
            if okl:
                with st.expander("🗺️ Preview any aligned layer on the map"):
                    lay = st.selectbox("Layer", okl, key="prev_layer")
                    polys, clon, clat = city_polys(S.jk)
                    v = S.jk["df"][S.jk["checks"][lay].column].to_numpy(dtype=float)
                    st.pydeck_chart(deck(polys, v, class_breaks(v), clon, clat, lay, zoom=9.2), height=330)
            dead = [k for k, c in S.jk["checks"].items() if c.status == "misaligned"]
            if dead:
                st.error(f"Excluded from estimation: {', '.join(dead)} — no zone ID in the file can restore them. "
                         "Recompute their zonal statistics with a fixed `CELL_ID` field (see tab 1 for sources).")

    st.divider()
    st.markdown("#### Seoul reference (optional) — CarbonMap 500 m building electricity")
    st.caption("Upload the CarbonMap grid (zipped shapefile `bldg_grid_ctpv_elcty_shp`, or a table with coordinates + `e_tot`). "
               "If it also carries aligned proxies, tab 3 can learn proxy weights from Seoul's metered data.")
    sc1, sc2 = st.columns([1, 2])
    if sc1.button("Load bundled Seoul CarbonMap 2022", disabled=not SEOUL_FILE.exists(),
                  help="Public download from carbonmap.kr: 500 m grid, metered building electricity, 2022."):
        S.sl = load_city_safe(SEOUL_FILE.name, SEOUL_FILE.read_bytes())
        if S.sl:
            run_checks(S.sl)
            log("A3 Data Check", "loaded + checked Seoul", SEOUL_FILE.name)
    sup = sc2.file_uploader(
        "Optional — upload your own CarbonMap file instead (not needed for the demo)",
        type=["csv", "xls", "xlsx", "zip"], key="seoul_up",
        help="For example another year of the same layer. Download from carbonmap.kr → open data (공개 데이터): "
             "500 m grid, building ELECTRICITY (e_tot), as CSV or zipped shapefile. Gas, heating or transport files "
             "are a different energy type and will not be used.")
    sc2.caption("Where to get one: [carbonmap.kr open data ↗](https://carbonmap.kr/gis/openGis.do) — building "
                "electricity, 500 m grid. The file must cover a full year to compare with Jakarta's annual estimate.")
    if sup and (not S.sl or S.sl["name"] != sup.name):
        S.sl = load_city_safe(sup.name, sup.getvalue())
        if S.sl:
            run_checks(S.sl)
            log("A3 Data Check", "loaded + checked Seoul", sup.name)
    if S.sl:
        if S.sl["df"].attrs.get("coord_note"):
            st.info("📍 " + S.sl["df"].attrs["coord_note"] + " Spatial coherence of `e_tot` confirms the decoding.")
        mapping_editor(S.sl, "sl")
        if st.button("↻ Re-check Seoul"):
            run_checks(S.sl)
        check_table(S.sl)
        t = S.sl["checks"]["TARGET"]
        if t.status not in ("ok", "weak"):
            st.error("Seoul `e_tot` does not form a spatial pattern on these coordinates — the reference map would be "
                     "scrambled. Comparison and learned weights are blocked. Use the original CarbonMap shapefile.")

# ================================================================== 3 ESTIMATE
with tabs[2]:
    st.subheader("A4 Proxies & estimation")
    if not (S.jk and S.jk.get("checks")):
        st.info("Run the data check in tab 2 first.")
    else:
        usable = {k: v for k in PROXY_KEYS if (v := clean_layer(S.jk, k)) is not None}
        blocked = {k: layer_status(S.jk, k) for k in PROXY_KEYS if k not in usable}
        st.markdown("**Usable proxies:** " + (", ".join(usable) or "none"))
        waiting = [k for k in PROXY_KEYS if S.jk["checks"].get(k) is not None
                   and S.jk["checks"][k].status == "misaligned_fixable" and not S.jk["approved"].get(k)]
        if waiting:
            st.warning(f"**{', '.join(waiting)}** can be used only after you approve the proposed fix in tab 2 "
                       "(\"Human control point — approve fixes\"). Until then these layers are left out.")
        if blocked:
            st.caption("Not usable: " + " · ".join(f"{k}: {v}" for k, v in blocked.items()))
        sel = st.multiselect("Proxies to use (Method A)", list(usable), default=list(usable))

        if len(sel) >= 2:
            corr = pd.DataFrame({k: usable[k] for k in sel}).corr(method="spearman").round(2)
            with st.expander("Proxy correlation (Spearman) — redundancy check"):
                st.dataframe(corr, width="stretch")
                hi = [(a, b) for a in sel for b in sel if a < b and corr.loc[a, b] > 0.85]
                if hi:
                    st.warning(f"Highly redundant pairs: {hi} — they double-count the same signal.")

        # ---- weights
        st.markdown("##### Weights (Method A)")
        sl_ready = False
        if S.sl and S.sl.get("checks"):
            t = S.sl["checks"]["TARGET"]
            sl_layers = {k: clean_layer(S.sl, k) for k in sel}
            sl_ready = t.status in ("ok", "weak") and all(v is not None for v in sl_layers.values()) and len(sel) > 0
        modes = ["Equal (like CAI)", "Custom"] + (["Learned from Seoul CarbonMap"] if sl_ready else [])
        wmode = st.radio("Weighting", modes, horizontal=True)
        if not sl_ready:
            st.caption("🔒 *Learned from Seoul* unlocks when a Seoul table with an aligned `e_tot` **and** the same aligned "
                       "proxies is loaded in tab 2.")
        weights = {k: 1.0 for k in sel}
        if wmode == "Custom":
            g = st.columns(max(1, len(sel)))
            weights = {k: g[i].slider(k, 0.0, 1.0, 1.0, 0.05, key=f"w_{k}") for i, k in enumerate(sel)}
        elif wmode.startswith("Learned"):
            weights, r2 = learned_weights({k: clean_layer(S.sl, k) for k in sel},
                                          S.sl["df"][S.sl["checks"]["TARGET"].column].to_numpy(dtype=float))
            st.success(f"Weights fitted on Seoul metered electricity (R² = {r2:.2f}): "
                       + ", ".join(f"{k} {w:.2f}" for k, w in weights.items()))

        # ---- method parameters
        a, b = st.columns(2)
        with a:
            st.markdown("##### Method A — top-down (PLN total → cells)")
            pln = st.number_input("PLN building electricity, DKI Jakarta (MWh/yr, excl. industry)", 0.0, 1e9,
                                  float(S.get("pln_total") or 0.0), 1000.0, format="%.0f",
                                  help="From PLN Statistik / your PLN table. 0 = unknown → map shows relative shares only.")
            S.pln_total = pln
            if pln == 0:
                st.warning("No PLN total: Method A can only give each cell's **share** of the city, not MWh or tCO₂.")
        with b:
            st.markdown("##### Method B — bottom-up (footprint × floors × EUI)")
            has_h = clean_layer(S.jk, "HEIGHT") is not None
            floors = st.slider("Average floors (assumption)", 1.0, 10.0, 2.0, 0.5, disabled=has_h,
                               help="Replaced per cell by building height / 3.3 m when a height layer is available.")
            eui = st.slider("Average EUI, electricity (kWh/m²/yr, assumption)", 40, 250, 70, 5,
                            help="Default 70 = residential archetype EUI (largest share of Jakarta floor area). Raise for CBD-heavy areas.")
            if "BLDG" not in usable:
                st.error("Method B needs an aligned building footprint layer.")

        if st.button("▶ Run A4 estimation", type="primary", disabled=not sel):
            df = S.jk["df"]
            mA, lowA, highA, idx = method_a({k: usable[k] for k in sel}, weights, pln if pln > 0 else None)
            res = pd.DataFrame({"CELL_ID": np.arange(1, len(df) + 1), "x": df[S.jk["x"]], "y": df[S.jk["y"]],
                                "proxy_index": idx})
            if pln > 0:
                res["A_MWh"], res["A_MWh_low"], res["A_MWh_high"] = mA, lowA, highA
                for c in ("A_MWh", "A_MWh_low", "A_MWh_high"):
                    res[c.replace("MWh", "tCO2")] = res[c] * ef_id
            else:
                res["A_share"] = mA
            if "BLDG" in usable:
                h = clean_layer(S.jk, "HEIGHT")
                mB, lowB, highB, fl = method_b(usable["BLDG"], floors, eui, height_m=h)
                res["B_MWh"], res["B_MWh_low"], res["B_MWh_high"], res["B_floors"] = mB, lowB, highB, fl
                for c in ("B_MWh", "B_MWh_low", "B_MWh_high"):
                    res[c.replace("MWh", "tCO2")] = res[c] * ef_id
            S.result = res; S.accepted = False
            S.settings = {"proxies": sel, "weights": weights, "weighting": wmode, "pln_total_MWh": pln,
                          "floors": None if has_h else floors, "eui": eui, "ef_jakarta": ef_id,
                          "fixes_approved": {k: v for k, v in S.jk["approved"].items() if v}}
            log("A4 Estimation", "ran", json.dumps(S.settings))
            # ---- keep a summary of every run so the researcher can compare them
            a_col = "A_MWh" if "A_MWh" in res else "A_share"
            a_share = res[a_col].to_numpy(float) / max(np.nansum(res[a_col].to_numpy(float)), 1e-12)
            n_top = max(1, int(round(0.10 * np.isfinite(a_share).sum())))
            S.runs.append({
                "Run": len(S.runs) + 1,
                "Time": datetime.now().strftime("%H:%M:%S"),
                "Proxies": ", ".join(sel),
                "Weights": wmode if wmode != "Custom" else ", ".join(f"{k} {weights[k]:.2f}" for k in sel),
                "PLN (MWh)": f"{pln:,.0f}" if pln > 0 else "—",
                "Floors": "height" if has_h else floors,
                "EUI": eui,
                "A total (TWh)": round(res["A_MWh"].sum() / 1e6, 2) if "A_MWh" in res else "shares only",
                "B total (TWh)": round(res["B_MWh"].sum() / 1e6, 2) if "B_MWh" in res else None,
                "B ÷ PLN": round(res["B_MWh"].sum() / pln, 2) if ("B_MWh" in res and pln > 0) else None,
                "A vs B (Spearman)": round(spearman(res[a_col], res["B_MWh"]), 2) if "B_MWh" in res else None,
                "_share": a_share,
                "_top": set(np.argsort(-np.nan_to_num(a_share, nan=-1))[:n_top].tolist()),
            })
            log("A4 Estimation", "run saved for comparison", f"run {len(S.runs)}")

        r = S.result
        if r is not None:
            m = st.columns(4)
            if "A_MWh" in r:
                m[0].metric("Method A total", f"{r.A_MWh.sum()/1e6:,.2f} TWh", f"{r.A_tCO2.sum()/1e6:,.2f} MtCO₂", delta_color="off")
            if "B_MWh" in r:
                m[1].metric("Method B total", f"{r.B_MWh.sum()/1e6:,.2f} TWh", f"{r.B_tCO2.sum()/1e6:,.2f} MtCO₂", delta_color="off")
                if pln > 0:
                    ratio = r.B_MWh.sum() / pln
                    m[2].metric("B ÷ PLN total", f"{ratio:.2f}×",
                                help="Bottom-up assumptions checked against metered PLN. Far from 1 → revisit floors / EUI.")
                a_col = "A_MWh" if "A_MWh" in r else "A_share"
                m[3].metric("A vs B pattern (Spearman)", f"{spearman(r[a_col], r.B_MWh):.2f}",
                            help="Do the two independent methods agree on WHERE electricity is used?")
            if "B_MWh" in r and pln > 0 and not (0.5 <= r.B_MWh.sum() / pln <= 2):
                st.warning("Bottom-up total is more than 2× off the PLN total — floors or EUI assumptions are unrealistic.")

            # ---- how close are Method A and Method B?
            pair = ab_pair(r)
            if pair is not None:
                a, b, u = pair
                ok = np.isfinite(a) & np.isfinite(b) & (a > 0) & (b > 0)
                ratio = b[ok] / a[ok]
                within2 = float(np.mean((ratio >= 0.5) & (ratio <= 2)))
                n_top = max(1, int(round(0.10 * ok.sum())))
                ta = set(np.argsort(-np.nan_to_num(a, nan=-1))[:n_top]); tb = set(np.argsort(-np.nan_to_num(b, nan=-1))[:n_top])
                overlap = len(ta & tb) / n_top
                rho = spearman(a, b)
                st.markdown("**📐 Method A vs Method B — two independent methods, how close are they?**")
                st.caption("Method A splits the city total by proxies (night light, population, buildings, roads). "
                           "Method B builds each cell up from floor area × EUI. They use different assumptions, so "
                           "agreement between them is evidence; disagreement shows where to look closer."
                           + ("" if u == "MWh/yr" else " No PLN total yet, so both are compared as shares of the city."))
                k = st.columns(4)
                if u == "MWh/yr":
                    k[0].metric("Totals: B vs A", f"{np.nansum(b) / np.nansum(a):.2f}×",
                                f"A {np.nansum(a) / 1e6:,.2f} · B {np.nansum(b) / 1e6:,.2f} TWh", delta_color="off")
                else:
                    k[0].metric("Totals: B vs A", "—", "enter a PLN total", delta_color="off")
                k[1].metric("Same ranking of cells (Spearman)", f"{rho:.2f}", help="1 = identical order of cells, 0 = unrelated.")
                k[2].metric("Cells where A and B differ < 2×", f"{within2:.0%}")
                k[3].metric("Same top-10 % hotspots", f"{overlap:.0%}")
                if rho >= 0.8 and within2 >= 0.7:
                    st.success("The two methods agree well on where electricity is used.")
                elif rho >= 0.6:
                    st.info("The two methods broadly agree, but differ in some cells — see the A vs B maps in tab 4.")
                else:
                    st.warning("The two methods disagree — check the proxies, weights, floors and EUI before accepting.")
                import altair as alt
                pts = pd.DataFrame({"Method A": a[ok], "Method B": b[ok]})
                if len(pts) > 4000:
                    pts = pts.sample(4000, random_state=0)
                lo_, hi_ = float(min(pts.min())), float(max(pts.max()))
                sc = alt.Scale(type="log", domain=[lo_, hi_])
                dots = alt.Chart(pts).mark_circle(size=12, opacity=0.35).encode(
                    x=alt.X("Method A", scale=sc, title=f"Method A per cell ({u})"),
                    y=alt.Y("Method B", scale=sc, title=f"Method B per cell ({u})"))
                line = alt.Chart(pd.DataFrame({"v": [lo_, hi_]})).mark_line(color="#ef4444", strokeDash=[5, 4]).encode(
                    x=alt.X("v", scale=sc), y=alt.Y("v", scale=sc))
                st.altair_chart((dots + line).properties(height=330), width="stretch")
                st.caption("Each dot is one 500 m cell. On the red line A = B; dots close to the line mean the two "
                           "methods give the same value for that cell.")

            # ---- compare runs
            if S.runs:
                st.markdown("**🔁 Run history — change a setting and run again to compare**")
                show = pd.DataFrame([{k: v for k, v in run.items() if not k.startswith("_")} for run in S.runs])
                st.dataframe(show.astype(str), hide_index=True, width="stretch")
                if len(S.runs) >= 2:
                    prev, cur = S.runs[-2], S.runs[-1]
                    changed = [k for k in ("Proxies", "Weights", "PLN (MWh)", "Floors", "EUI")
                               if str(prev[k]) != str(cur[k])]
                    keep = len(prev["_top"] & cur["_top"]) / max(len(cur["_top"]), 1)
                    moved = np.nansum(np.abs(cur["_share"] - prev["_share"])) / 2
                    st.markdown(f"**What changed from run {prev['Run']} to run {cur['Run']}**")
                    st.write("Settings changed: " + (", ".join(f"**{k}** {prev[k]} → {cur[k]}" for k in changed)
                                                    if changed else "none (same settings)"))
                    c = st.columns(3)
                    c[0].metric("Top-10 % hotspot cells kept", f"{keep:.0%}",
                                help="Share of the previous run's top-10 % Method A cells that are still top-10 %.")
                    c[1].metric("Electricity moved between cells", f"{moved:.1%}",
                                help="Share of the city total that Method A puts in a different cell than the previous run "
                                     "(0 % = identical map, 100 % = completely different).")
                    if isinstance(prev["B total (TWh)"], float) and isinstance(cur["B total (TWh)"], float):
                        c[2].metric("Method B total", f"{cur['B total (TWh)']:.2f} TWh",
                                    f"{cur['B total (TWh)'] - prev['B total (TWh)']:+.2f} TWh vs run {prev['Run']}")
                    if not changed:
                        st.caption("Same settings give the same result — the estimation is deterministic.")
                    elif keep >= 0.8 and moved < 0.1:
                        st.success("The map is robust to this change: hotspots stay in the same places.")
                    else:
                        st.info("This change moves the hotspots noticeably — record why you chose these settings.")
                if st.button("Clear run history"):
                    S.runs = []
                    log("Researcher", "cleared run history")
                    st.rerun()
            st.markdown("**Human control point — accept the estimate**")
            acc = st.checkbox("I have reviewed the data check, assumptions and totals, and accept this estimate for mapping/export.",
                              value=S.accepted)
            if acc != S.accepted:
                S.accepted = acc
                log("Researcher", "accepted estimate" if acc else "withdrew acceptance")

        # ---- what-if explorer: same data, different choices, side by side
        st.divider()
        st.markdown("### 🧪 What-if explorer — what changes if I choose differently?")
        st.caption("Runs a set of alternative choices on the same data and compares each with your current settings. "
                   "Nothing here changes your estimate; it shows how much each choice matters before you accept.")
        if "BLDG" not in usable or not sel:
            st.info("Needs an aligned building layer and at least one proxy.")
        elif st.button("▶ Run all what-if scenarios"):
            h_ = clean_layer(S.jk, "HEIGHT")
            raw = {k: (S.jk["df"][S.jk["checks"][k].column].to_numpy(dtype=float)
                       if S.jk["checks"].get(k) is not None and S.jk["checks"][k].column in S.jk["df"].columns else None)
                   for k in PROXY_KEYS}

            def run(layers, w, pln_, fl_, eui_):
                w = {k: w.get(k, 0.0) for k in layers}
                if sum(w.values()) <= 0:
                    w = {k: 1.0 for k in layers}
                a_, _, _, _ = method_a(layers, w, pln_ if pln_ > 0 else None)
                b_, _, _, _ = method_b(usable["BLDG"], fl_, eui_, height_m=h_)
                return np.asarray(a_, float), np.asarray(b_, float)

            base_layers = {k: usable[k] for k in sel}
            scen = [("① Your current settings", base_layers, weights, pln, floors, eui,
                     "The reference all other rows are compared with.")]
            fixable = [k for k in sel if S.jk["checks"].get(k) is not None
                       and S.jk["checks"][k].status == "misaligned_fixable" and raw.get(k) is not None]
            if fixable:
                naive = {k: (raw[k] if k in fixable else v) for k, v in base_layers.items()}
                scen.append(("② Without the data fix (" + ", ".join(fixable) + " as joined)", naive, weights, pln, floors, eui,
                             "What you would get if the misaligned layers were used without the agent's check."))
            scen.append(("③ Equal weights", base_layers, {k: 1.0 for k in sel}, pln, floors, eui,
                         "Every proxy counts the same (like the CAI)."))
            if "BLDG" in sel and "NTL" in sel:
                scen.append(("④ Seoul-based weights (BLDG 0.6, NTL 0.4)", base_layers,
                             {k: {"BLDG": 0.6, "NTL": 0.4}.get(k, 0.0) for k in sel}, pln, floors, eui,
                             "Weights from my earlier test against Seoul's metered CarbonMap."))
            scen.append(("⑤ Buildings only", {"BLDG": usable["BLDG"]}, {"BLDG": 1.0}, pln, floors, eui,
                         "Only building footprint distributes the city total. A and B then use the same layer, so their "
                         "agreement is no longer independent evidence."))
            if "NTL" in sel and len(sel) > 1:
                scen.append(("⑥ Without night light", {k: v for k, v in base_layers.items() if k != "NTL"},
                             weights, pln, floors, eui, "Drops the satellite night-light layer."))
            if not has_h:
                scen.append(("⑦ One more floor everywhere", base_layers, weights, pln, floors + 1, eui,
                             "Tests the floors assumption (Method B)."))
            scen.append(("⑧ EUI +30 %", base_layers, weights, pln, floors, round(eui * 1.3),
                         "Tests the energy-intensity assumption (Method B)."))
            scen.append(("⑨ EUI −30 %", base_layers, weights, pln, floors, round(eui * 0.7),
                         "Tests the energy-intensity assumption (Method B)."))

            rows, base_a = [], None
            for name, lay, w, pln_, fl_, eui_, why in scen:
                a_, b_ = run(lay, w, pln_, fl_, eui_)
                sh = a_ / max(np.nansum(a_), 1e-12)
                n_top = max(1, int(round(0.10 * np.isfinite(sh).sum())))
                top = set(np.argsort(-np.nan_to_num(sh, nan=-1))[:n_top])
                if base_a is None:
                    base_a, base_top = sh, top
                okc = (a_ > 0) & (b_ > 0)
                ab = b_[okc] / (a_[okc] * (np.nansum(b_) / np.nansum(a_)) if pln_ <= 0 else a_[okc])
                rows.append({
                    "Scenario": name,
                    "Method B total (TWh)": round(np.nansum(b_) / 1e6, 2),
                    "B ÷ PLN": round(np.nansum(b_) / pln_, 2) if pln_ > 0 else None,
                    "A vs B agreement (Spearman)": round(spearman(a_, b_), 2),
                    "Cells A≈B (< 2×)": f"{np.mean((ab >= 0.5) & (ab <= 2)):.0%}",
                    "Hotspots kept vs ①": f"{len(top & base_top) / n_top:.0%}",
                    "Electricity moved vs ①": f"{np.nansum(np.abs(sh - base_a)) / 2:.1%}",
                    "What it tests": why,
                })
            S.whatif = pd.DataFrame(rows)
            log("A4 Estimation", "what-if scenarios run", f"{len(rows)} scenarios")
        if S.get("whatif") is not None:
            st.dataframe(S.whatif, hide_index=True, width="stretch")
            st.markdown(
                "**How to read it**\n"
                "- **Method B total / B ÷ PLN** — changes only with floors and EUI: these assumptions set the *size* "
                "of the estimate.\n"
                "- **Hotspots kept / Electricity moved** — change with proxies and weights: these choices set *where* "
                "the electricity goes.\n"
                "- **A vs B agreement** — the higher, the more the two independent methods support each other. "
                "Compare ② with ①: the drop is what the data check protects you from.\n"
                "- Choices that move many hotspots need a reason in your report; choices that change little are safe.")

# ================================================================== 4 MAP
with tabs[3]:
    st.subheader("A5 Map & comparison")
    r = S.result
    if r is None:
        st.info("Run the estimation in tab 3 first.")
    else:
        opts = [c for c in ("A_tCO2", "A_MWh", "B_tCO2", "B_MWh", "A_share") if c in r]
        labels = {"A_tCO2": "Method A — tCO₂/yr", "A_MWh": "Method A — MWh/yr", "B_tCO2": "Method B — tCO₂/yr",
                  "B_MWh": "Method B — MWh/yr", "A_share": "Method A — share of city (no PLN total)"}
        g = st.columns([2, 1])
        col = g[0].selectbox("Layer", opts, format_func=labels.get)
        legend_mode = g[1].radio("Legend", ["relative", "absolute"], horizontal=True,
                                 help="relative = classes within each city; absolute = one shared legend for Jakarta and Seoul")
        unit = "tCO₂/yr" if "tCO2" in col else ("MWh/yr" if "MWh" in col else "share")

        sl_ok = S.sl and S.sl.get("checks") and S.sl["checks"]["TARGET"].status in ("ok", "weak")
        seoul_vals = None
        if sl_ok:
            e = S.sl["df"][S.sl["checks"]["TARGET"].column].to_numpy(dtype=float)
            seoul_vals = e if "tCO2" in col else (e / ef_kr if "MWh" in col else e / np.nansum(e))
        jk_vals = r[col].to_numpy(dtype=float)
        pooled = np.concatenate([jk_vals, seoul_vals]) if seoul_vals is not None else None

        if not S.accepted:
            st.markdown("<div class='note'>⚠ Draft — estimate not yet accepted in tab 3.</div>", unsafe_allow_html=True)
        polys, clon, clat = city_polys(S.jk)
        br = class_breaks(jk_vals, legend_mode, pooled)
        extra = {"cell": r.CELL_ID.values}
        if col.replace("tCO2", "tCO2_low").replace("MWh", "MWh_low") in r:
            lo = col.replace("tCO2", "tCO2_low").replace("MWh", "MWh_low")
            hi = col.replace("tCO2", "tCO2_high").replace("MWh", "MWh_high")
            extra["range"] = [f"{a:,.0f} – {b:,.0f}" for a, b in zip(r[lo], r[hi])]

        if sl_ok:
            e_t = np.nansum(S.sl["df"][S.sl["checks"]["TARGET"].column].to_numpy(dtype=float))
            st.caption(f"Seoul reference in use: **{S.sl['name']}** — total {e_t:,.0f} tCO₂ "
                       f"({e_t / ef_kr / 1e6:,.1f} TWh). Jakarta estimate: {np.nansum(jk_vals):,.0f} {unit}.")
            if e_t < 0.5 * SEOUL_ANNUAL_TCO2:
                st.warning(f"This Seoul file totals {e_t / 1e6:.2f} MtCO₂, far below a full year "
                           f"(≈{SEOUL_ANNUAL_TCO2 / 1e6:.1f} MtCO₂ in 2022). It is probably one month or part of the city, "
                           "so it cannot be compared with Jakarta's annual estimate.")
            if legend_mode == "relative":
                st.caption("Legend is **relative**: colours are ranked within each city, so a file with smaller numbers "
                           "looks the same. Switch to **absolute** to see differences in size.")
            left, right = st.columns(2)
        else:
            left, right = st.container(), None
        with left:
            st.markdown("**Jakarta — ESTIMATE** (" + labels[col] + ")")
            mc, lc = st.columns([5, 1])
            mc.pydeck_chart(deck(polys, jk_vals, br, clon, clat, unit, extra), height=520)
            lc.markdown(legend_html(br, unit), unsafe_allow_html=True)
        if right is not None:
            with right:
                st.markdown("**Seoul — METERED** (CarbonMap)")
                spolys, sclon, sclat = city_polys(S.sl)
                sbr = class_breaks(seoul_vals, legend_mode, pooled)
                mc, lc = st.columns([5, 1])
                mc.pydeck_chart(deck(spolys, seoul_vals, sbr, sclon, sclat, unit, zoom=9.8), height=520)
                lc.markdown(legend_html(sbr, unit), unsafe_allow_html=True)
        else:
            st.caption("Load Seoul's CarbonMap grid in tab 2 to see it side by side.")

        def stats(v, name):
            v = v[np.isfinite(v)]
            return {"city": name, "cells": int((v > 0).sum()), "total": v.sum(), "mean per cell": v.mean(),
                    "median": np.median(v), "P90": np.quantile(v, .9), "per km²": v.sum() / (len(v) * CELL_KM2)}
        rows = [stats(jk_vals, "Jakarta (estimate)")]
        if seoul_vals is not None:
            rows.append(stats(seoul_vals, "Seoul (metered)"))
        st.markdown(f"##### Summary ({unit})")
        st.dataframe(pd.DataFrame(rows).round(2), hide_index=True, width="stretch")
        pair = ab_pair(r)
        if pair is not None:
            st.markdown("##### Method A vs Method B on the map — same legend for both")
            a, b, u = pair
            abr = class_breaks(a, "absolute", np.concatenate([a, b]))
            la, lb = st.columns(2)
            with la:
                st.markdown("**Method A** — city total split by proxies")
                mc, lc = st.columns([5, 1])
                mc.pydeck_chart(deck(polys, a, abr, clon, clat, u, {"cell": r.CELL_ID.values}), height=430)
                lc.markdown(legend_html(abr, u), unsafe_allow_html=True)
            with lb:
                st.markdown("**Method B** — floor area × EUI")
                mc, lc = st.columns([5, 1])
                mc.pydeck_chart(deck(polys, b, abr, clon, clat, u, {"cell": r.CELL_ID.values}), height=430)
                lc.markdown(legend_html(abr, u), unsafe_allow_html=True)
            st.caption("Where both maps show the same colour, the two methods agree. Method B is sharper because it "
                       "follows individual buildings; Method A is smoother because night light and population spread out.")

            # ---- where exactly do they differ?
            st.markdown("##### Where do Method A and Method B differ?")
            with np.errstate(divide="ignore", invalid="ignore"):
                rat = np.where((a > 0) & (b > 0), b / a, np.nan)
            dm, dl = st.columns([5, 2])
            dm.pydeck_chart(deck_diff(polys, rat, clon, clat, {"cell": r.CELL_ID.values}, zoom=10.2), height=480)
            dl.markdown(diff_legend_html(rat), unsafe_allow_html=True)
            cat = diff_category(rat)
            plon, plat = np.asarray(clon), np.asarray(clat)
            mlon, mlat = np.nanmedian(plon), np.nanmedian(plat)

            def where(mask):
                if mask.sum() < 5:
                    return "few cells"
                dy, dx = np.nanmean(plat[mask]) - mlat, np.nanmean(plon[mask]) - mlon
                ns = "north" if dy > 0.01 else ("south" if dy < -0.01 else "")
                ew = "east" if dx > 0.01 else ("west" if dx < -0.01 else "")
                return (ns + ("-" if ns and ew else "") + ew) or "spread across the city"
            hi_m, lo_m = cat >= 3, (cat >= 0) & (cat <= 1)
            nv = max((cat >= 0).sum(), 1)
            frac = lambda m: m.sum() / nv
            st.markdown(
                f"- **Similar (grey):** {frac(cat == 2):.0%} of cells — here the two methods give nearly the same value.\n"
                f"- **B higher (red):** {frac(hi_m):.0%} of cells, mostly **{where(hi_m)}** — more floor area than "
                f"night light and population suggest (possible reasons: large low-rise buildings, warehouses, malls).\n"
                f"- **B lower (blue):** {frac(lo_m):.0%} of cells, mostly **{where(lo_m)}** — brighter or more populated than "
                f"their building footprint suggests (possible reasons: main roads, ports, dense kampung with small roofs).\n"
                f"- Hover a cell to see its B ÷ A value. Red and blue cells are where a human should look closer "
                f"(or where a building-height layer would help most).")
        if seoul_vals is not None and "tCO2" in col:
            st.info(f"Carbon comparison mixes two things: electricity use **and** grid carbon intensity "
                    f"(Jakarta {ef_id} vs Korea {ef_kr} tCO₂/MWh). Switch to an MWh layer to compare energy use alone.")

# ================================================================== 5 EXPORT
with tabs[4]:
    st.subheader("Export")
    r = S.result
    if r is None:
        st.info("Nothing to export yet.")
    elif not S.accepted:
        st.warning("Accept the estimate in tab 3 before exporting (human control point).")
    else:
        polys, clon, clat = city_polys(S.jk)
        out = r.copy()
        out.insert(3, "lon", np.round(clon, 6)); out.insert(4, "lat", np.round(clat, 6))
        meta = {"exported_at": datetime.now().isoformat(timespec="seconds"), "crs_input": S.jk["crs"],
                "source_file": S.jk["name"], "settings": S.get("settings", {}),
                "session_minutes": round((datetime.now() - datetime.fromisoformat(S.audit[0]["time"])).total_seconds() / 60, 1)
                if S.audit else None,
                "data_check": {k: {"column": c.column, "status": c.status, "r_before": c.r_before,
                                   "fix_key": c.fix_key, "r_after": c.r_after,
                                   "approved": S.jk["approved"].get(k)} for k, c in S.jk["checks"].items()},
                "note": "Jakarta values are estimates (not metered). Seoul CarbonMap values are metered."}
        d = st.columns(3)
        def _dl(what):
            return lambda: log("Researcher", "downloaded", what)
        d[0].download_button("⬇ Grid estimate (CSV)", out.to_csv(index=False).encode("utf-8-sig"),
                             "jakarta_building_electricity_500m.csv", "text/csv", width="stretch",
                             on_click=_dl("grid CSV"))
        d[1].download_button("⬇ Method & checks (JSON)", json.dumps(meta, indent=2, default=str),
                             "method_and_checks.json", "application/json", width="stretch",
                             on_click=_dl("method JSON"))
        d[2].download_button("⬇ Audit log (CSV)", pd.DataFrame(S.audit).to_csv(index=False).encode("utf-8-sig"),
                             "audit_log.csv", "text/csv", width="stretch", on_click=_dl("audit log"))
        st.dataframe(out.head(20), hide_index=True, width="stretch")
    with st.expander("🧾 Audit trail"):
        if S.audit:
            t0 = datetime.fromisoformat(S.audit[0]["time"]); t1 = datetime.fromisoformat(S.audit[-1]["time"])
            st.caption(f"Session time from first to last action: {(t1 - t0).total_seconds() / 60:.1f} min "
                       f"({len(S.audit)} logged actions).")
        st.dataframe(pd.DataFrame(S.audit), hide_index=True, width="stretch")


# ================================================================== progress (rendered at the top)
with progress_box:
    steps = progress_steps()
    done = sum(d for _, d, _ in steps)
    nxt = next(((n, h) for n, d, h in steps if not d), None)
    pc = st.columns([3, 2])
    pc[0].progress(done / len(steps), text="  ·  ".join(("✅ " if d else "⬜ ") + n for n, d, _ in steps))
    pc[1].markdown(f"**Next step →** {nxt[1]}" if nxt else "**All steps done.** ✅")
