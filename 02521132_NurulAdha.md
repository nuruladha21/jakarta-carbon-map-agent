# Final-term Project Report — Jakarta Carbon Map Agent

*Student ID: 02521132 — Name: Nurul Adha*
*Course: UST Agentic AI, 2026-2 — Submitted 18 December 2026*

| | |
|---|---|
| **Deployed app** | https://jakarta-carbon-map-agent.streamlit.app |
| **Code** | https://github.com/nuruladha21/jakarta-carbon-map-agent |
| **One-command local install** | `run.bat` (Windows) / `bash run.sh` (macOS, Linux) |

**In one sentence:** the app builds a CarbonMap-style 500 m map of building-electricity carbon for Jakarta, a city with no metered building data, from open geospatial proxies. Before anything is estimated, it checks that every input layer sits on the right cells, and it compares the result with Seoul's metered CarbonMap. The researcher approves every data fix and the final estimate.

**Why not just use carbonmap.kr?** CarbonMap can map Seoul because Korea meters every building and links the bills to the building register. Jakarta has no such data, so no such map exists. This tool produces the Jakarta estimate; Seoul is only the benchmark. If you only want to look at Seoul, carbonmap.kr is the better tool.

---

## 1. What changed since the mid-term (spec → final)

The mid-term delivered a working local prototype with five agents (A1 Planner, A2 Data Catalog, A3 Data Check, A4 Estimation, A5 Map & Compare). The core workflow and methods are unchanged. The final work went into making the tool usable by someone other than me, on a server, with failures handled.

| Area | Mid-term (23 Oct) | Final (18 Dec) | Why |
|---|---|---|---|
| Deployment | Local only, `streamlit run app.py` after manual setup | Deployed on Streamlit Community Cloud + `run.bat` / `run.sh` one-command install | An evaluator must use it without my help |
| Credentials | API key typed into the sidebar | Read from Streamlit secrets or an environment variable; sidebar field only as fallback; `.gitignore` for `secrets.toml` | No key in the code or repository |
| LLM failure | Planner silently fell back to rules | Falls back **and shows a warning** with the reason (wrong key, quota, network) | The user must know the plan was parsed by rules, not by the LLM |
| File errors | An unreadable file or a file without coordinates crashed the page | Plain-language error: what is wrong and which formats/columns work | Common failure case for real users |
| Seoul reference | User had to find and upload the CarbonMap file | Bundled CarbonMap 2022 file, loaded with one button; upload still possible | Testers could not find the file themselves |
| Guidance | Five tabs, no indication of what to do next | Progress bar (Plan → Load → Check → Decide fixes → Estimate → Accept → Export) with a "Next step →" hint | Steps were easy to skip |
| Evidence of effort | Audit log of decisions | Audit log + session duration; downloads logged | Measures time with the tool |
| Shared data | Demo table included my manuscript's CAI index | CAI column removed; only processed open data (VIIRS, WorldPop, OSM, GHSL, ESA) and public CarbonMap data | Submission is shared with the class; no unpublished results |
| Usability fixes | — | Header states purpose and scope; clearer optional Seoul upload with source link; active Seoul file, total and partial-year warning on the map; legend hint; tab 3 warning for unapproved fixes; layer preview map (Section 4) | Feedback from two users and from the author's own test |

**Dropped or reduced:** nothing from the mid-term scope was dropped. "Learned weights from Seoul" remains available only when a Seoul table with the same aligned proxies is loaded; the bundled Seoul file contains metered electricity only, so in the demo this option stays locked. Custom weights are used instead (Section 3).

---

## 2. Deployment description

**How to use it without reading code**

1. Open https://jakarta-carbon-map-agent.streamlit.app (no install, no account, no key).
2. Follow the progress bar at the top. A 5-minute walkthrough with the demo data is in the README.
3. Or run it locally with one command: double-click `run.bat` (Windows) or `bash run.sh`. The script creates a virtual environment, installs the requirements and opens the app. Tested in a clean environment.

**Configuration and reproducibility**

- **Credentials externalized.** `GEMINI_API_KEY` / `OPENAI_API_KEY` come from Streamlit Cloud secrets, `.streamlit/secrets.toml` (git-ignored; an example file is provided) or environment variables. **No key is needed**: without one, the Planner uses offline rules and every other step is deterministic code.
- **No machine-specific paths.** All data is loaded relative to the app folder (`data/`).
- **Same code locally and on the server.** The deployed app is the GitHub repository as-is.
- **Data shipped with the app:** the Jakarta 500 m proxy table *as originally joined* (it contains the real join error the app detects) and Seoul's CarbonMap 2022 building-electricity grid.

**Where the human stays in control**

| Step | Done by the agents | Needs the researcher |
|---|---|---|
| Parse the request, list required datasets with links | ✓ | Check the parsed plan (warned if the LLM failed) |
| Refuse unsupported requests (gas, district heating, transport) | ✓ | — |
| Test every layer for spatial alignment; search for a zone-ID re-key | ✓ | Confirm column mapping and CRS |
| Apply a re-key fix | | **Approve each fix** after before/after maps |
| Exclude layers that cannot be fixed | ✓ | — |
| Choose proxies, weights, PLN total, floors, EUI | | ✓ (all logged) |
| Run Methods A and B; check B ÷ PLN and A-vs-B agreement | ✓ | Review warnings |
| Map and export | | **Accept the estimate**; until then the map is marked *draft* and export is blocked |

---

## 3. Utility evidence — with the tool vs without

**Task.** Starting from the raw Jakarta 500 m proxy table (3,075 cells, 6 layers): (1) find which layers sit on the wrong cells, (2) repair them where possible, (3) compute the bottom-up building-electricity total (footprint × 2 floors × 70 kWh/m²).

**Method.** The same task was done once manually (QGIS to map each layer, Excel for the total) and once with the deployed app. One person (the author), one task. Times marked *measured* were taken with a stopwatch on 18 Dec 2026; times marked *estimated* come from the author's earlier manual work on the same data. The author already knew the answer, which makes the manual time **shorter** than for a new user, so the comparison is conservative.

| Step | Manual | With the app |
|---|---|---|
| Compute the bottom-up total | 2 min 45 s *(measured)* | ┐ |
| Map and inspect 6 layers to find misaligned ones | 20–30 min *(estimated)* | ├ 45 s *(measured)* |
| Work out and apply the repair (re-join by zone ID) | ~60 min *(estimated)* | ┘ |
| Human review of the output (before/after maps, totals) | — | ~1 min *(measured)* |
| **Total** | **~1.4–1.6 h** | **~1 min 45 s** |
| Misaligned layers found (correct answer: 4) | 4 only if every layer is mapped and inspected; **0 by looking at the table** | 4 (NTL, POP fixable; GHSL, ESA excluded) |

**Why the error matters — measured on the same data.** In the table, the misaligned layers look normal: plausible values, no gaps, unchanged totals. Only a map reveals them, and in my own research they went unnoticed until the mid-term agent flagged them.

| If the table is used as joined | After the approved fix |
|---|---|
| 2,996 of 3,075 cells (97 %) carry another cell's night-light value | Values on the correct cells (neighbour correlation NTL 0.03 → 0.98, POP −0.02 → 0.88) |
| Top-down vs bottom-up pattern agreement (Spearman) 0.66 | 0.86 |
| Overlap of the top-10 % hotspot cells, top-down vs bottom-up | 33 % → 44 % |

The city total does not change (footprint, which drives the total, was joined correctly). **The error moves the hotspots, not the total**, which is exactly why nobody notices it.

**Human effort that remains.** About one minute of review: looking at the before/after map for each proposed fix and reading the totals before accepting. The agent never applies a fix on its own.

**Limits of this comparison.** n = 1 task, 1 person, part of the manual times estimated from experience rather than re-measured. The comparison shows the size of the difference, not a precise speed-up factor.

**Cases that still need a human check**
- The alignment test catches values on the wrong cells, **not a wrong column choice** (for example, a coordinate mapped as the target also looks spatially smooth and passes) or a wrong CRS. The column mapping must be confirmed by the researcher.
- Floors and EUI are assumptions; when B ÷ PLN falls outside 0.5–2×, the app warns, but the researcher decides what to change.

---

## 4. Usability evaluation

**Users:** 2 people other than the author — KICT labmates from the urban department, working under two different professors (not involved in this project). No personal data recorded. Each used the deployed app on their own.
**Instruction given (written, no help from the author):** "Make a building-electricity carbon map for Jakarta using the demo data. If the app finds a data problem, decide yourself whether to accept the fix. You are done when you have accepted the final estimate."

| | User A | User B |
|---|---|---|
| Background | Urban researcher (KICT) | Urban researcher (KICT) |
| Finished the core task alone (load → check → approve fixes → estimate → accept)? | Yes, with some hesitation | Yes, with some hesitation |
| Time for the core task | 1 min 30 s | 2 min 03 s |
| Ease of use (1–5) | 3 | 4 |
| Useful for research (1–5) | 4 | 4 |

Both users completed the task without help, but both said they were "a bit confused" operating the app. Their questions after the task were collected together; the table below lists each observation once, without attributing it to one user.

**What users tried and where they got confused**

| Observation | Fix |
|---|---|
| Did not know what "…or upload another Seoul CarbonMap grid" meant or where to get such a file | #1 |
| After the demo worked, wanted to try other CarbonMap data (two one-month files derived from the bundled 2022 data were provided) | #1 |
| Asked whether heat or transport data can be used | #3 (scope stated up front; the Planner already refused with a reason) |
| Asked what the tool adds over carbonmap.kr | #3 |

**Changes made in response to feedback**

| # | Before | After | Triggered by |
|---|---|---|---|
| 1 | Seoul upload box labelled "…or upload another Seoul CarbonMap grid" with no explanation; a user did not know what file was meant or where to get it | Label "Optional — upload your own CarbonMap file instead (not needed for the demo)", help text on what the file must contain (500 m grid, building electricity, full year), and a link to carbonmap.kr open data | Users |
| 2 | After uploading a one-month Seoul file, the map looked unchanged and nothing said that a month was being compared with Jakarta's year | The map tab names the Seoul file in use with its total; files below half of the 2022 annual total trigger a warning that they cannot be compared with Jakarta's annual estimate; a hint explains that the relative legend hides differences in size | Author's own test, with the one-month files prepared for the users |
| 3 | The header described the workflow but not why the tool is needed when carbonmap.kr exists, nor that only building electricity is covered (a user asked about heat and transport) | The header now says in two sentences that Jakarta has no metered data (the tool estimates it; Seoul is only the benchmark) and that the scope is building electricity only | Users |
| 4 | If the NTL/POP fixes were not approved in tab 2, tab 3 listed only BLDG and ROAD, with a small grey note | A visible warning in tab 3 names the layers waiting for approval and says where to approve them | Author's own test |
| 5 | When no layer needed a fix (e.g. an already-corrected upload), tab 2 showed no map at all | "Preview any aligned layer on the map" expander | Author's own test |

Screenshots of the old and new versions at the same step: `before_after_seoul.png`, `before_after_map.png`.

---

## 5. Limitations

**What the tool cannot do**
- **Jakarta values are estimates.** There is no metered per-cell data for Jakarta, so the map cannot be validated directly; agreement between two independent methods, the PLN total and the Seoul benchmark are plausibility checks, not ground truth.
- **Proxy maps are too smooth.** With the demo data, Jakarta's highest cell (Method A) is about 2× its median, while Seoul's metered highest cell is about 50× its median. Real hotspots in Jakarta are probably underestimated and the outskirts overestimated.
- **Method B depends on assumed floors and EUI.** A building-height layer (GHS-BUILT-H) is the most valuable missing input.
- **Only building electricity.** Building gas, district heating and transport are refused by the Planner, because Jakarta has no comparable data or they need a different model.
- **Wrong column choice and wrong CRS are not detected** by the alignment test (Section 3).
- **The PLN total used in the demo** (30,000,000 MWh) is an approximation of PLN UID Jakarta Raya's annual sales and still includes industry; a research use needs the building-only figure from PLN statistics.
- **Carbon comparison mixes two effects.** Jakarta's grid factor (0.87 tCO₂/MWh) is about twice Korea's (0.4173), so Jakarta shows more carbon from less electricity; the MWh layers separate the two.

**Where the human must stay in control:** approving each data fix, confirming the column mapping and CRS, choosing weights, PLN total, floors and EUI, and accepting the estimate before it can be mapped as final or exported.
