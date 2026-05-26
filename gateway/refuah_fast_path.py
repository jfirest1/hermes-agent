"""Deterministic fast replies for common Refuah Telegram questions.

These handlers intentionally bypass the LLM for high-frequency, read-only
queries so Jason gets answers at Telegram/API speed instead of model speed.
They only use the Refuah backend API; they never touch storage directly.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


_REFUAH_API_BASE = os.getenv("REFUAH_API_BASE", "http://localhost:8000").rstrip("/")

_MEDICATION_PATTERNS = [
    re.compile(r"\bwhat\s+(meds|medications|medicines)\s+(am\s+i\s+on|do\s+i\s+take)\b", re.I),
    re.compile(r"\bwhat\s+am\s+i\s+taking\b", re.I),
    re.compile(r"\b(list|show|tell\s+me)\s+(my\s+)?(meds|medications|medicines)\b", re.I),
]


def is_refuah_medication_query(text: str | None) -> bool:
    """Return True when text is a safe read-only active-medication lookup."""
    if not text:
        return False
    cleaned = text.strip()
    if not cleaned or cleaned.startswith("/"):
        return False
    return any(pattern.search(cleaned) for pattern in _MEDICATION_PATTERNS)


def _request_json(path: str, *, query: dict[str, Any] | None = None, timeout: float = 5) -> Any:
    if not path.startswith("/"):
        path = f"/{path}"
    url = f"{_REFUAH_API_BASE}{path}"
    if query:
        url = f"{url}?{urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw else None


def _doctor_index() -> dict[str, dict[str, Any]]:
    doctors = _request_json("/doctors")
    if not isinstance(doctors, list):
        return {}
    return {doctor.get("id"): doctor for doctor in doctors if doctor.get("id")}


def _format_medication(med: dict[str, Any], doctors: dict[str, dict[str, Any]]) -> str:
    lines = [f"• **{med.get('name') or 'Medication'}**"]
    if med.get("current_dosage"):
        lines.append(f"  • Dose: {med['current_dosage']}")
    instructions = med.get("instructions") or med.get("frequency")
    if instructions:
        lines.append(f"  • Instructions: {instructions}")
    prescriber = doctors.get(med.get("prescribed_by_doctor_id") or "")
    if prescriber:
        specialty = f" — {prescriber.get('specialty')}" if prescriber.get("specialty") else ""
        lines.append(f"  • Prescriber: {prescriber.get('name')}{specialty}")
    if med.get("pharmacy"):
        lines.append(f"  • Pharmacy: {med['pharmacy']}")
    return "\n".join(lines)


def _medication_reply_sync() -> str:
    start = time.perf_counter()
    meds = _request_json("/medications", query={"active": "true"})
    doctors = _doctor_index()
    elapsed_ms = (time.perf_counter() - start) * 1000

    if not isinstance(meds, list):
        return "I couldn’t read your active medications from Refuah right now."
    if not meds:
        return f"⚡ Fast Refuah lookup: {elapsed_ms:.0f} ms\n\nNo active medications are currently on file."

    parts = [
        f"⚡ Fast Refuah lookup: {elapsed_ms:.0f} ms",
        "",
        f"You’re currently on **{len(meds)} active medication{'s' if len(meds) != 1 else ''}**:",
        "",
    ]
    parts.extend(_format_medication(med, doctors) for med in meds)
    return "\n\n".join(parts)


async def maybe_handle_refuah_fast_path(event: Any) -> str | None:
    """Return a ready-to-send reply for matched Refuah fast queries, else None."""
    text = getattr(event, "text", None)
    if not is_refuah_medication_query(text):
        return None
    try:
        return await asyncio.to_thread(_medication_reply_sync)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError):
        # Fall back to normal LLM/tool handling if the fast path cannot reach Refuah.
        return None
