# Jakarta Carbon Map Agent

Estimate **building-electricity carbon for Jakarta on a 500 m grid**, in the format of Korea's CarbonMap
(탄소공간지도, carbonmap.kr), check that every input layer sits on the right cells, and compare the result with
Seoul's metered map. The researcher approves every data fix and the final estimate.

UST Agentic AI 2026-2 · Final-term project · Nurul Adha (02521132)

---

## Use it without reading the code

**Option 1 — deployed app:** open **[(https://jakarta-carbon-map-agent.streamlit.app)]**.

**Option 2 — one command on your own computer** (Python 3.10+ installed):

| OS | Command |
|---|---|
| Windows | double-click `run.bat` (or run `run.bat` in a terminal inside this folder) |
| macOS / Linux | `bash run.sh` |

The script creates a virtual environment, installs everything and opens the app at http://localhost:8501.
No API key is needed.

### 5-minute walkthrough (demo data included)

The bar at the top of the app shows which step is done and tells you the **next step**.

1. **Tab 1 · Plan** — keep the example request *"emisi listrik bangunan Jakarta"* → **Plan ▶**. You get the plan
   and the list of datasets the estimate needs, with download links.
2. **Tab 2 · Data check** — **Load demo table** → **▶ Run A3 data check**. Two layers (NTL, POP) are flagged as
   misaligned with a fix found; look at the before/after maps and tick the fixes you accept. GHSL and ESA cannot be
   fixed and are excluded. Optionally **Load bundled Seoul CarbonMap 2022**.
3. **Tab 3 · Estimate** — keep the proxies, set average floors and EUI → **▶ Run A4 estimation**. Review the totals
   and the A-vs-B agreement, then tick the acceptance box.
4. **Tab 4 · Map** — Jakarta estimate next to Seoul metered, in MWh or tCO₂.
5. **Tab 5 · Export** — grid CSV, method & checks JSON, audit log (only after acceptance).

---

## Configuration

| Setting | Where | Needed? |
|---|---|---|
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | Streamlit Cloud → *App settings → Secrets*, or local `.streamlit/secrets.toml` (see `secrets.toml.example`), or an environment variable | No. Without a key the Planner uses offline rules; everything else is deterministic code |
| `GEMINI_MODEL` / `OPENAI_MODEL` | same place | No (defaults `gemini-2.5-flash-lite`, `gpt-4o-mini`) |
| Emission factors | sidebar | Defaults: Jakarta 0.87, Korea 0.4173 tCO₂/MWh |

No key is stored in the code or the repository (`.streamlit/secrets.toml` is git-ignored). All files are loaded
relative to the app folder, so the app does not depend on the author's machine.

### Deploy on Streamlit Community Cloud

1. Push this folder to a public GitHub repository (without `.streamlit/secrets.toml`).
2. share.streamlit.io → **Create app** → choose the repo, branch `main`, main file `app.py`.
3. (Optional) *Advanced settings → Secrets*: paste the content of `secrets.toml.example` with a real key.

---

## Workflow and human control points

| Tab | Agent | What happens | Human control point |
|---|---|---|---|
| 1 Plan & data catalog | A1 Planner, A2 Data Catalog | Parses the request (sector / energy / city), rejects what cannot be estimated (gas, district heating, transport), lists every dataset needed with status and download link | Check the parsed plan; a warning appears if the LLM failed and rules were used |
| 2 Data check | A3 Data Check | Tests each layer for spatial alignment (neighbour correlation); proposes a re-key by zone ID when one restores the pattern; excludes layers that cannot be fixed | **Approve each fix** after seeing before/after maps; correct column mapping / CRS |
| 3 Proxies & estimate | A4 Estimation | Method A distributes a PLN city total to cells; Method B = footprint × floors × EUI; totals, B ÷ PLN, A-vs-B agreement | Enter PLN total, set floors / EUI, **accept the estimate** |
| 4 Map & compare | A5 Map | CarbonMap-style 500 m map, Seoul alongside | Marked *draft* until accepted |
| 5 Export | — | Grid CSV, method & checks JSON, audit log with timestamps | **Export blocked until acceptance** |

## Methods

* **A — top-down (dasymetric):** `MWh_cell = PLN_total × index_cell / Σ index`, index = weighted mean of min–max
  normalised proxies. Range = min/max across alternative weightings.
* **B — bottom-up:** `MWh_cell = footprint × floors × EUI / 1000` (floors = height / 3.3 m when a height layer
  exists). Range = floors ± 1 and EUI ± 25 %.
* Carbon = MWh × grid emission factor. Seoul tCO₂ is converted back to MWh with the Korean factor for a fair
  energy comparison.

## Data (in `data/`)

| File | Content | Source |
|---|---|---|
| `Jakarta_500m_proxies_demo.csv` | 3,075 cells (UTM 48S): VIIRS night light, WorldPop, OSM roads, building footprint, GHSL, ESA WorldCover — zonal statistics, **as originally joined** (contains the real join error the app detects) | Public datasets, processed by the author |
| `Seoul_CarbonMap_building_electricity_500m_2022.csv` | 2,634 cells, metered building electricity (tCO₂), Korean national grid code | carbonmap.kr open data |

## Error handling

| Situation | What the app does |
|---|---|
| Unreadable or unsupported file | Explains why and which formats work; nothing crashes |
| No coordinate columns | Says which column names it looked for |
| No known layer columns | Asks the user to map columns by hand |
| Layer joined by row order | Proposes a re-key fix (needs approval) or excludes the layer with instructions |
| Seoul table scrambled | Blocks comparison and learned weights with an explanation |
| LLM key wrong / quota / network | Falls back to offline rules **and shows a warning** |
| No PLN total | Method A shows shares only, not MWh |
| Bottom-up total far from PLN | Warning to revisit floors / EUI |
| Estimate not accepted | Map marked draft; export blocked |

## Limitations

* Jakarta values are **estimates**; there is no metered per-cell ground truth for Jakarta.
* The alignment test detects scrambled layers, not subtler errors (wrong year, wrong unit).
* Method B depends on assumed floors and EUI unless a building-height layer is supplied.
* Building gas, district heating and transport are not estimated.

## Files

```
app.py                 Streamlit UI and workflow
core/planner.py        A1 request parsing + feasibility (LLM optional)
core/catalog.py        A2 curated dataset catalog and column aliases
core/data_check.py     A3 loading, CRS guess, neighbour-correlation test, re-key search
core/estimate.py       A4 Method A, Method B, learned weights
core/maps.py           A5 500 m grid polygons, CarbonMap-style classes, pydeck map
core/llm.py            Gemini / OpenAI JSON wrapper (planner only)
run.bat / run.sh       one-command install and start
```
