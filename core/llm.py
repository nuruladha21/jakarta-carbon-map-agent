"""Thin provider-agnostic LLM wrapper (Gemini / OpenAI) returning parsed JSON.

If no provider is configured the agents fall back to their offline,
rule-based mode, so the prototype is always demo-able.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass


@dataclass
class LLMConfig:
    provider: str = "offline"   # offline | gemini | openai
    api_key: str = ""
    model: str = ""
    temperature: float = 0.0

    @property
    def enabled(self) -> bool:
        return self.provider in ("gemini", "openai") and bool(self.api_key)

    @property
    def label(self) -> str:
        return f"{self.provider}:{self.model}" if self.enabled else "offline-rules"


class LLMError(RuntimeError):
    pass


def _extract_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


def call_json(cfg: LLMConfig, system: str, user: str) -> dict:
    """Send a prompt and return the parsed JSON object."""
    if not cfg.enabled:
        raise LLMError("LLM provider not configured")
    try:
        if cfg.provider == "openai":
            from openai import OpenAI

            client = OpenAI(api_key=cfg.api_key)
            resp = client.chat.completions.create(
                model=cfg.model or "gpt-4o-mini",
                temperature=cfg.temperature,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user}],
            )
            return _extract_json(resp.choices[0].message.content or "{}")

        if cfg.provider == "gemini":
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=cfg.api_key)
            resp = client.models.generate_content(
                model=cfg.model or "gemini-2.5-flash-lite",
                contents=user,
                config=types.GenerateContentConfig(
                    system_instruction=system,
                    temperature=cfg.temperature,
                    response_mime_type="application/json",
                ),
            )
            return _extract_json(resp.text or "{}")
    except LLMError:
        raise
    except Exception as exc:  # network / auth / parse errors surface in the UI
        raise LLMError(f"{cfg.provider} call failed: {exc}") from exc
    raise LLMError(f"Unknown provider {cfg.provider}")
