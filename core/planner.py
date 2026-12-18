"""Planner Agent — turns a free-text request into a structured, validated plan.

Rule-based by default; uses an LLM (if configured) only to parse the request.
The plan itself (what data, which method) always comes from fixed logic + the
curated catalog, so the LLM cannot invent datasets.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ValidationError

from .llm import LLMConfig, LLMError, call_json


class Plan(BaseModel):
    sector: Literal["building", "transport", "unknown"] = "unknown"
    carrier: Literal["electricity", "gas", "district_heating", "unknown"] = "unknown"
    city: Literal["jakarta", "seoul", "other", "unknown"] = "unknown"
    parsed_by: str = "rules"
    llm_error: str | None = None   # set when the LLM was configured but failed (shown to the user)


_WORDS = {
    "sector": {"building": ["build", "bangunan", "gedung", "건물", "건축"],
               "transport": ["transport", "kendaraan", "jalan raya", "수송", "교통", "road"]},
    "carrier": {"electricity": ["electric", "listrik", "전력", "전기", "power"],
                "gas": ["gas", "가스"],
                "district_heating": ["heating", "pemanas", "난방", "열"]},
    "city": {"jakarta": ["jakarta", "dki"], "seoul": ["seoul", "서울"]},
}


def parse_rules(text: str) -> Plan:
    t = text.lower()
    out = {}
    for field, opts in _WORDS.items():
        for value, kws in opts.items():
            if any(k in t for k in kws):
                out[field] = value
                break
    if "sector" not in out and out.get("carrier") in ("electricity", "gas", "district_heating"):
        out["sector"] = "building"
    return Plan(**out)


def parse(text: str, cfg: LLMConfig) -> Plan:
    if cfg.enabled:
        try:
            data = call_json(cfg,
                             "Classify a mapping request. JSON only with keys sector (building|transport|unknown), "
                             "carrier (electricity|gas|district_heating|unknown), city (jakarta|seoul|other|unknown).",
                             text)
            return Plan(**data, parsed_by=cfg.label)
        except (LLMError, ValidationError, TypeError, ValueError) as exc:
            plan = parse_rules(text)
            plan.llm_error = str(exc)[:300]
            return plan
    return parse_rules(text)


def feasibility(plan: Plan) -> tuple[bool, list[str]]:
    """Return (supported, messages). Unsupported requests are explained, not guessed."""
    msgs = []
    if plan.sector == "transport":
        return False, ["Transport emissions need a traffic model (road network × traffic volume × vehicle EF). "
                       "Not supported in this prototype — CarbonMap uses a Level-6 road network with traffic counts."]
    if plan.carrier in ("gas", "district_heating"):
        return False, [f"Building {plan.carrier.replace('_', ' ')} is not supported: Jakarta has almost no piped gas "
                       "for buildings and no district heating, so there is nothing comparable to Seoul to estimate."]
    if plan.sector == "unknown" or plan.carrier == "unknown":
        msgs.append("Could not identify sector/energy carrier — assuming **building electricity** "
                    "(the only layer comparable between Seoul and Jakarta).")
    if plan.city not in ("jakarta", "unknown"):
        msgs.append("This prototype estimates Jakarta; Seoul is used as the metered reference.")
    return True, msgs


PIPELINE = [
    ("Target", "Building electricity per 500 m cell (MWh/yr), then × emission factor → tCO₂/yr"),
    ("Reference", "Seoul CarbonMap 500 m building electricity (metered) — benchmark map"),
    ("Method A — top-down", "Distribute PLN Jakarta building electricity to cells by weighted proxies (dasymetric)"),
    ("Method B — bottom-up", "Footprint × floors × EUI per cell (method validated against CarbonMap in Seoul)"),
    ("Checks", "Proxy alignment (neighbour correlation), coverage, A vs B agreement, total vs PLN"),
]
