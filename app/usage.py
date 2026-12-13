"""LLM usage of one assessment: cost and tokens.

The exact figures come from Strix's run record (``run.json`` → ``llm_usage``, an OpenAI Agents SDK
usage object plus Strix's ``cost``). Assessments whose run folder is gone fall back to the summary
Strix prints when a scan ends ("Input Tokens 13.9M · Cached Tokens 13.6M · Output Tokens 117.3K ·
Cost $2.8508"); those token counts are rounded, so they are marked ``usage_source='log'``.
"""
from __future__ import annotations

import re

_SUFFIX = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}
_TOKENS = r"([0-9]+(?:\.[0-9]+)?)\s*([KMB]?)"


def _int(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def usage_from_run_record(record) -> dict | None:
    usage = record.get("llm_usage") if isinstance(record, dict) else None
    if not isinstance(usage, dict):
        return None
    details = usage.get("input_tokens_details") if isinstance(usage.get("input_tokens_details"), dict) else {}
    try:
        cost = round(float(usage.get("cost") or 0), 6)
    except (TypeError, ValueError):
        cost = 0.0
    return {"cost_usd": cost, "input_tokens": _int(usage.get("input_tokens")),
            "cached_tokens": _int(details.get("cached_tokens")), "output_tokens": _int(usage.get("output_tokens")),
            "usage_source": "run_record"}


def _count(text: str, label: str) -> int | None:
    match = re.search(label + r"\s+" + _TOKENS, text)
    return round(float(match.group(1)) * _SUFFIX[match.group(2)]) if match else None


def usage_from_log(text: str) -> dict | None:
    # Strix prints the stats box during the scan and again at the end: only the last one is final.
    starts = [m.start() for m in re.finditer(r"Input Tokens\s", text or "")]
    text = (text or "")[starts[-1]:] if starts else ""
    cost = re.search(r"Cost\s+\$([0-9]+(?:\.[0-9]+)?)", text or "")
    inputs = _count(text or "", "Input Tokens")
    if cost is None or inputs is None:
        return None
    return {"cost_usd": round(float(cost.group(1)), 6), "input_tokens": inputs,
            "cached_tokens": _count(text, "Cached Tokens") or 0, "output_tokens": _count(text, "Output Tokens") or 0,
            "usage_source": "log"}


def public_usage(item: dict) -> dict | None:
    if item.get("cost_usd") is None:
        return None
    return {"cost_usd": item["cost_usd"], "input_tokens": item.get("input_tokens") or 0,
            "cached_tokens": item.get("cached_tokens") or 0, "output_tokens": item.get("output_tokens") or 0,
            "source": item.get("usage_source")}
