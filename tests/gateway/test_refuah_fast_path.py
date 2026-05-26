import pytest

from gateway import refuah_fast_path


class Event:
    def __init__(self, text):
        self.text = text


def test_is_refuah_medication_query_matches_common_phrases():
    assert refuah_fast_path.is_refuah_medication_query("what meds am I on")
    assert refuah_fast_path.is_refuah_medication_query("What medications do I take?")
    assert refuah_fast_path.is_refuah_medication_query("what am i taking")
    assert refuah_fast_path.is_refuah_medication_query("list my medicines")


def test_is_refuah_medication_query_ignores_commands_and_unrelated_text():
    assert not refuah_fast_path.is_refuah_medication_query("/help what meds am I on")
    assert not refuah_fast_path.is_refuah_medication_query("what doctors do I have")
    assert not refuah_fast_path.is_refuah_medication_query("")


@pytest.mark.asyncio
async def test_maybe_handle_refuah_fast_path_formats_active_medications(monkeypatch):
    def fake_request(path, *, query=None, timeout=5):
        if path == "/medications":
            assert query == {"active": "true"}
            return [
                {
                    "name": "Levoxyl",
                    "current_dosage": "112 mcg tablet",
                    "instructions": "Take 1 tablet every morning before food",
                    "prescribed_by_doctor_id": "doc_1",
                }
            ]
        if path == "/doctors":
            return [
                {
                    "id": "doc_1",
                    "name": "Esther I. Krug, M.D.",
                    "specialty": "Endocrinology",
                }
            ]
        raise AssertionError(f"unexpected request {path}")

    monkeypatch.setattr(refuah_fast_path, "_request_json", fake_request)

    reply = await refuah_fast_path.maybe_handle_refuah_fast_path(Event("what meds am I on"))

    assert reply is not None
    assert "Fast Refuah lookup" in reply
    assert "Levoxyl" in reply
    assert "112 mcg tablet" in reply
    assert "Esther I. Krug, M.D." in reply


@pytest.mark.asyncio
async def test_maybe_handle_refuah_fast_path_falls_through_for_unrelated_text(monkeypatch):
    def fail_request(*args, **kwargs):
        raise AssertionError("should not call backend")

    monkeypatch.setattr(refuah_fast_path, "_request_json", fail_request)

    assert await refuah_fast_path.maybe_handle_refuah_fast_path(Event("who are my doctors")) is None
