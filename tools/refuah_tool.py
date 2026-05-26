"""Native Refuah tools backed by the local Refuah FastAPI service.

These tools keep the conversational agent out of Refuah's JSON storage while
making common health-management reads fast and structured.  The backend remains
the source of truth; this module is a thin HTTP client with small convenience
normalizers for chat-oriented responses.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from tools.registry import registry, tool_error, tool_result


DEFAULT_REFUAH_API_BASE = "http://localhost:8000"


def _base_url() -> str:
    """Return the Refuah API base URL, overridable for tests/deployments."""
    return os.getenv("REFUAH_API_BASE", DEFAULT_REFUAH_API_BASE).rstrip("/")


def _request_json(
    method: str,
    path: str,
    *,
    query: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 10,
) -> Any:
    """Call the Refuah FastAPI backend and return decoded JSON."""
    if not path.startswith("/"):
        path = f"/{path}"
    url = f"{_base_url()}{path}"
    if query:
        cleaned = {k: v for k, v in query.items() if v is not None}
        if cleaned:
            url = f"{url}?{urllib.parse.urlencode(cleaned)}"

    body = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=body, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Refuah API HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Refuah API unavailable at {_base_url()}: {exc.reason}") from exc

    if not raw:
        return None
    return json.loads(raw)


def _doctor_index() -> dict[str, dict[str, Any]]:
    doctors = _request_json("GET", "/doctors")
    if not isinstance(doctors, list):
        return {}
    return {doctor.get("id"): doctor for doctor in doctors if doctor.get("id")}


def _doctor_summary(doctor: dict[str, Any] | None) -> dict[str, Any] | None:
    if not doctor:
        return None
    return {
        "id": doctor.get("id"),
        "name": doctor.get("name"),
        "specialty": doctor.get("specialty"),
        "clinic": doctor.get("clinic"),
        "phone": doctor.get("phone"),
    }


def _attach_prescribers(medications: list[dict[str, Any]]) -> list[dict[str, Any]]:
    doctors = _doctor_index()
    enriched: list[dict[str, Any]] = []
    for medication in medications:
        item = dict(medication)
        prescriber_id = item.get("prescribed_by_doctor_id")
        prescriber = doctors.get(prescriber_id) if isinstance(prescriber_id, str) else None
        item["prescriber"] = _doctor_summary(prescriber)
        enriched.append(item)
    return enriched


def _ok(data: Any) -> str:
    return tool_result({"success": True, "data": data})


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _handle_health(args: dict, **kwargs) -> str:
    try:
        return _ok(_request_json("GET", "/health"))
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _handle_dashboard(args: dict, **kwargs) -> str:
    try:
        return _ok(_request_json("GET", "/dashboard"))
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _handle_get_doctors(args: dict, **kwargs) -> str:
    try:
        compact = bool(args.get("compact", True))
        path = "/quick/doctors" if compact else "/doctors"
        return _ok(_request_json("GET", path))
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _handle_get_medications(args: dict, **kwargs) -> str:
    try:
        active = args.get("active", True)
        query = {}
        if active is not None:
            query["active"] = str(bool(active)).lower()
        medications = _request_json("GET", "/medications", query=query)
        if isinstance(medications, list):
            medications = _attach_prescribers(medications)
        return _ok(medications)
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _handle_today(args: dict, **kwargs) -> str:
    try:
        day = args.get("date")
        query = {"date": day} if day else None
        return _ok(_request_json("GET", "/quick/today", query=query))
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _handle_open_items(args: dict, **kwargs) -> str:
    try:
        return _ok(_request_json("GET", "/quick/open-items"))
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _compact_payload(args: dict, allowed_keys: set[str]) -> dict[str, Any]:
    """Return only allowed non-None fields from tool args."""
    return {key: args[key] for key in allowed_keys if key in args and args[key] is not None}


def _handle_add_appointment(args: dict, **kwargs) -> str:
    try:
        required = ["doctor_id", "date"]
        missing = [field for field in required if not args.get(field)]
        if missing:
            return tool_error(f"Missing required field(s): {', '.join(missing)}", success=False)

        payload = _compact_payload(
            args,
            {"doctor_id", "date", "time", "timezone", "reason", "location"},
        )
        appointment = _request_json("POST", "/appointments", payload=payload)
        result: dict[str, Any] = {"appointment": appointment, "reminders": None}

        if args.get("schedule_reminders", True) and isinstance(appointment, dict) and appointment.get("id"):
            result["reminders"] = _request_json(
                "POST",
                "/workflows/schedule-reminders",
                payload={"appointment_id": appointment["id"]},
            )
        return _ok(result)
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _handle_log_vitals(args: dict, **kwargs) -> str:
    try:
        if not args.get("measured_at"):
            return tool_error("Missing required field: measured_at", success=False)

        payload = _compact_payload(
            args,
            {
                "measured_at", "source", "doctor_id", "appointment_id", "report_id",
                "blood_pressure_systolic", "blood_pressure_diastolic", "heart_rate",
                "respiratory_rate", "temperature_f", "oxygen_saturation", "weight_lbs",
                "bmi", "blood_glucose_mgdl", "hba1c", "cholesterol_total",
                "cholesterol_ldl", "cholesterol_hdl", "triglycerides", "other_readings",
                "notes",
            },
        )
        return _ok(_request_json("POST", "/vitals", payload=payload))
    except Exception as exc:
        return tool_error(str(exc), success=False)


def _handle_process_visit_note(args: dict, **kwargs) -> str:
    try:
        required = ["appointment_id", "doctor_id", "visit_date", "raw_note"]
        missing = [field for field in required if not args.get(field)]
        if missing:
            return tool_error(f"Missing required field(s): {', '.join(missing)}", success=False)

        payload = _compact_payload(args, set(required))
        return _ok(_request_json("POST", "/workflows/visit-note", payload=payload, timeout=60))
    except Exception as exc:
        return tool_error(str(exc), success=False)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


REFUAH_HEALTH_SCHEMA = {
    "name": "refuah_health",
    "description": "Check whether the local Refuah FastAPI backend is reachable.",
    "parameters": {"type": "object", "properties": {}, "required": []},
}

REFUAH_GET_DASHBOARD_SCHEMA = {
    "name": "refuah_get_dashboard",
    "description": (
        "Get Refuah's one-call overview: doctors, upcoming appointments, active "
        "medications, open action items, scheduled reminders, and recent reports."
    ),
    "parameters": {"type": "object", "properties": {}, "required": []},
}

REFUAH_GET_DOCTORS_SCHEMA = {
    "name": "refuah_get_doctors",
    "description": "List Jason's doctors from Refuah, compact by default for chat answers.",
    "parameters": {
        "type": "object",
        "properties": {
            "compact": {
                "type": "boolean",
                "description": "When true, use /quick/doctors with id, name, and specialty only. Default true.",
            }
        },
        "required": [],
    },
}

REFUAH_GET_MEDICATIONS_SCHEMA = {
    "name": "refuah_get_medications",
    "description": (
        "List medications from Refuah. Defaults to active medications and resolves "
        "prescribing doctor details when available."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "active": {
                "type": "boolean",
                "description": "When true, return only active medications. Default true. Set false for full history.",
            }
        },
        "required": [],
    },
}

REFUAH_GET_TODAY_SCHEMA = {
    "name": "refuah_get_today",
    "description": "Get appointments, reminders, and open action items for a specific day or today.",
    "parameters": {
        "type": "object",
        "properties": {
            "date": {
                "type": "string",
                "description": "Optional ISO date YYYY-MM-DD. Omit for today's date according to the backend.",
            }
        },
        "required": [],
    },
}

REFUAH_GET_OPEN_ITEMS_SCHEMA = {
    "name": "refuah_get_open_items",
    "description": "Get open Refuah action items and scheduled reminders together.",
    "parameters": {"type": "object", "properties": {}, "required": []},
}


REFUAH_ADD_APPOINTMENT_SCHEMA = {
    "name": "refuah_add_appointment",
    "description": (
        "Create a Refuah appointment linked to an existing doctor. Optionally triggers "
        "the backend reminder workflow for 48-hour and morning-of reminders."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "doctor_id": {"type": "string", "description": "Existing Refuah doctor id."},
            "date": {"type": "string", "description": "Appointment date in ISO YYYY-MM-DD format."},
            "time": {"type": "string", "description": "Optional time in HH:MM 24-hour format."},
            "timezone": {"type": "string", "description": "Timezone, default America/New_York."},
            "reason": {"type": "string", "description": "Optional appointment reason."},
            "location": {"type": "string", "description": "Optional location/clinic address."},
            "schedule_reminders": {
                "type": "boolean",
                "description": "When true/default, call the schedule-reminders workflow after saving.",
            },
        },
        "required": ["doctor_id", "date"],
    },
}

REFUAH_LOG_VITALS_SCHEMA = {
    "name": "refuah_log_vitals",
    "description": "Log vital signs/readings to Refuah, linked to a doctor, appointment, or report when provided.",
    "parameters": {
        "type": "object",
        "properties": {
            "measured_at": {"type": "string", "description": "ISO timestamp or date when measured."},
            "source": {"type": "string", "enum": ["clinic", "home", "lab", "wearable"], "description": "Reading source. Default home."},
            "doctor_id": {"type": "string", "description": "Optional linked doctor id."},
            "appointment_id": {"type": "string", "description": "Optional linked appointment id."},
            "report_id": {"type": "string", "description": "Optional linked report id."},
            "blood_pressure_systolic": {"type": "integer"},
            "blood_pressure_diastolic": {"type": "integer"},
            "heart_rate": {"type": "integer"},
            "respiratory_rate": {"type": "integer"},
            "temperature_f": {"type": "number"},
            "oxygen_saturation": {"type": "integer"},
            "weight_lbs": {"type": "number"},
            "bmi": {"type": "number"},
            "blood_glucose_mgdl": {"type": "integer"},
            "hba1c": {"type": "number"},
            "cholesterol_total": {"type": "integer"},
            "cholesterol_ldl": {"type": "integer"},
            "cholesterol_hdl": {"type": "integer"},
            "triglycerides": {"type": "integer"},
            "other_readings": {"type": "object", "description": "Any additional lab/vital fields."},
            "notes": {"type": "string"},
        },
        "required": ["measured_at"],
    },
}

REFUAH_PROCESS_VISIT_NOTE_SCHEMA = {
    "name": "refuah_process_visit_note",
    "description": (
        "Trigger Refuah's visit-note workflow: save the raw note, extract vitals, "
        "medication changes, tests/follow-ups, action items, reminders, and mark the appointment attended."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "appointment_id": {"type": "string"},
            "doctor_id": {"type": "string"},
            "visit_date": {"type": "string", "description": "ISO date YYYY-MM-DD."},
            "raw_note": {"type": "string", "description": "Free-form post-visit note text."},
        },
        "required": ["appointment_id", "doctor_id", "visit_date", "raw_note"],
    },
}


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


registry.register(
    name="refuah_health",
    toolset="refuah",
    schema=REFUAH_HEALTH_SCHEMA,
    handler=_handle_health,
    emoji="🩺",
)

registry.register(
    name="refuah_get_dashboard",
    toolset="refuah",
    schema=REFUAH_GET_DASHBOARD_SCHEMA,
    handler=_handle_dashboard,
    emoji="🩺",
)

registry.register(
    name="refuah_get_doctors",
    toolset="refuah",
    schema=REFUAH_GET_DOCTORS_SCHEMA,
    handler=_handle_get_doctors,
    emoji="🩺",
)

registry.register(
    name="refuah_get_medications",
    toolset="refuah",
    schema=REFUAH_GET_MEDICATIONS_SCHEMA,
    handler=_handle_get_medications,
    emoji="🩺",
)

registry.register(
    name="refuah_get_today",
    toolset="refuah",
    schema=REFUAH_GET_TODAY_SCHEMA,
    handler=_handle_today,
    emoji="🩺",
)

registry.register(
    name="refuah_get_open_items",
    toolset="refuah",
    schema=REFUAH_GET_OPEN_ITEMS_SCHEMA,
    handler=_handle_open_items,
    emoji="🩺",
)

registry.register(
    name="refuah_add_appointment",
    toolset="refuah",
    schema=REFUAH_ADD_APPOINTMENT_SCHEMA,
    handler=_handle_add_appointment,
    emoji="🩺",
)

registry.register(
    name="refuah_log_vitals",
    toolset="refuah",
    schema=REFUAH_LOG_VITALS_SCHEMA,
    handler=_handle_log_vitals,
    emoji="🩺",
)

registry.register(
    name="refuah_process_visit_note",
    toolset="refuah",
    schema=REFUAH_PROCESS_VISIT_NOTE_SCHEMA,
    handler=_handle_process_visit_note,
    emoji="🩺",
)
