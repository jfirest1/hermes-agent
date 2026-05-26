import json

import tools.refuah_tool as refuah_tool
from tools.registry import registry
from toolsets import resolve_toolset


def _decode(result: str) -> dict:
    return json.loads(result)


def test_refuah_tools_register_and_resolve_from_toolset():
    expected = {
        "refuah_health",
        "refuah_get_dashboard",
        "refuah_get_doctors",
        "refuah_get_medications",
        "refuah_get_today",
        "refuah_get_open_items",
        "refuah_add_appointment",
        "refuah_log_vitals",
        "refuah_process_visit_note",
    }

    assert set(registry.get_tool_names_for_toolset("refuah")) == expected
    assert expected.issubset(set(resolve_toolset("refuah")))


def test_get_medications_resolves_prescribing_doctor(monkeypatch):
    calls = []

    def fake_request(method, path, *, query=None, payload=None, timeout=10):
        calls.append((method, path, query, payload))
        if path == "/medications":
            return [
                {
                    "id": "med_1",
                    "name": "Levoxyl",
                    "prescribed_by_doctor_id": "doc_1",
                    "current_dosage": "112 mcg",
                }
            ]
        if path == "/doctors":
            return [
                {
                    "id": "doc_1",
                    "name": "Esther I. Krug, M.D.",
                    "specialty": "Endocrinology",
                    "clinic": "LifeBridge Health",
                    "phone": "410-601-5961",
                }
            ]
        raise AssertionError(f"unexpected request {method} {path}")

    monkeypatch.setattr(refuah_tool, "_request_json", fake_request)

    result = _decode(refuah_tool._handle_get_medications({"active": True}))

    assert result["success"] is True
    assert calls[0] == ("GET", "/medications", {"active": "true"}, None)
    medication = result["data"][0]
    assert medication["name"] == "Levoxyl"
    assert medication["prescriber"]["name"] == "Esther I. Krug, M.D."
    assert medication["prescriber"]["specialty"] == "Endocrinology"


def test_add_appointment_creates_record_and_schedules_reminders(monkeypatch):
    calls = []

    def fake_request(method, path, *, query=None, payload=None, timeout=10):
        calls.append((method, path, query, payload, timeout))
        if path == "/appointments":
            return {"id": "appt_1", **(payload or {}), "status": "scheduled"}
        if path == "/workflows/schedule-reminders":
            return {"reminders": [{"id": "rem_1"}, {"id": "rem_2"}]}
        raise AssertionError(f"unexpected request {method} {path}")

    monkeypatch.setattr(refuah_tool, "_request_json", fake_request)

    result = _decode(
        refuah_tool._handle_add_appointment(
            {
                "doctor_id": "doc_1",
                "date": "2026-06-01",
                "time": "14:00",
                "reason": "BP follow-up",
                "schedule_reminders": True,
            }
        )
    )

    assert result["success"] is True
    assert calls[0][0:2] == ("POST", "/appointments")
    assert calls[0][3] == {
        "doctor_id": "doc_1",
        "date": "2026-06-01",
        "time": "14:00",
        "reason": "BP follow-up",
    }
    assert calls[1][0:2] == ("POST", "/workflows/schedule-reminders")
    assert calls[1][3] == {"appointment_id": "appt_1"}
    assert len(result["data"]["reminders"]["reminders"]) == 2


def test_log_vitals_posts_only_supplied_fields(monkeypatch):
    calls = []

    def fake_request(method, path, *, query=None, payload=None, timeout=10):
        calls.append((method, path, payload))
        return {"id": "vital_1", **(payload or {})}

    monkeypatch.setattr(refuah_tool, "_request_json", fake_request)

    result = _decode(
        refuah_tool._handle_log_vitals(
            {
                "measured_at": "2026-05-25T08:00:00",
                "source": "home",
                "blood_pressure_systolic": 120,
                "blood_pressure_diastolic": 80,
                "heart_rate": None,
            }
        )
    )

    assert result["success"] is True
    assert calls == [
        (
            "POST",
            "/vitals",
            {
                "measured_at": "2026-05-25T08:00:00",
                "source": "home",
                "blood_pressure_systolic": 120,
                "blood_pressure_diastolic": 80,
            },
        )
    ]


def test_process_visit_note_requires_backend_workflow_payload(monkeypatch):
    calls = []

    def fake_request(method, path, *, query=None, payload=None, timeout=10):
        calls.append((method, path, payload, timeout))
        return {"message": "saved"}

    monkeypatch.setattr(refuah_tool, "_request_json", fake_request)

    result = _decode(
        refuah_tool._handle_process_visit_note(
            {
                "appointment_id": "appt_1",
                "doctor_id": "doc_1",
                "visit_date": "2026-05-25",
                "raw_note": "Doctor said everything looked good.",
            }
        )
    )

    assert result["success"] is True
    assert calls == [
        (
            "POST",
            "/workflows/visit-note",
            {
                "appointment_id": "appt_1",
                "doctor_id": "doc_1",
                "visit_date": "2026-05-25",
                "raw_note": "Doctor said everything looked good.",
            },
            60,
        )
    ]
