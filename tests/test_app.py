import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from uuid import uuid4

import pytest

from app import create_app
from tortuga.storage import PROCESSING_LEASE, Database


@pytest.fixture
def config(tmp_path):
    return {"TESTING": True, "DATABASE": tmp_path / "test.sqlite3"}


def test_saves_original_transcript_before_call_and_persists_order(
    config, fake_organizer, organized_example, monkeypatch
):
    transcript, expected = organized_example
    transcript = "  " + transcript + "\n"
    session_id = str(uuid4())
    app = create_app(config, organizer=fake_organizer)
    storage = Database(config["DATABASE"])
    organize = fake_organizer.organize

    def inspect_storage(text):
        with storage.connection() as database:
            row = database.execute("SELECT transcript, status FROM sessions").fetchone()
            assert tuple(row) == (text, "processing")
            # A separate connection can write while the provider is running.
            database.execute("UPDATE sessions SET timezone = timezone WHERE id = ?", (session_id,))
        assert storage.list_notes() == []
        return organize(text)

    monkeypatch.setattr(fake_organizer, "organize", inspect_storage)
    with app.test_client() as client:
        assert client.get("/").status_code == 200
        payload = {"id": session_id, "transcript": transcript, "timezone": "America/New_York"}
        response = client.post("/api/sessions", json=payload)
        assert response.status_code == 201
        assert response.json["session"]["status"] == "completed"
        assert client.post("/api/sessions", json=payload).status_code == 200
        assert client.post(f"/api/sessions/{session_id}/retry", json={}).status_code == 200
        assert client.post("/api/sessions", json={**payload, "transcript": "Different"}).status_code == 409
    assert fake_organizer.calls == [transcript]

    with create_app(config, organizer=fake_organizer).test_client() as client:
        session = client.get(f"/api/sessions/{session_id}").json["session"]
        assert session["transcript"] == transcript
        assert session["timezone"] == "America/New_York"
        assert session["started_at"].endswith("+00:00")
        notes = client.get("/api/notes").json["notes"]
        assert [note["position"] for note in notes] == [0, 1, 2]
        for note, expected_note in zip(notes, expected["notes"], strict=True):
            assert {field: note[field] for field in expected_note} == expected_note
        assert b"Algebra formula" in client.get("/").data


def test_invalid_output_saves_no_partial_notes_and_retries(config, fake_organizer, organized_example):
    transcript, expected = organized_example
    session_id = str(uuid4())
    fake_organizer.output["notes"][-1]["source_excerpt"] = "Not said by the user."
    payload = {"id": session_id, "transcript": transcript}
    with create_app(config, organizer=fake_organizer).test_client() as client:
        response = client.post("/api/sessions", json=payload)
        assert response.status_code == 502
        assert response.json["session"]["status"] == "failed"
        assert client.get("/api/notes").json["notes"] == []
        assert client.get(f"/api/sessions/{session_id}").json["session"]["transcript"] == transcript
        assert b"did not match the saved transcript" in client.get("/").data
        assert client.post("/api/sessions", json=payload).json["session"]["status"] == "failed"
        assert fake_organizer.calls == [transcript]

    fake_organizer.output = expected
    with create_app(config, organizer=fake_organizer).test_client() as client:
        response = client.post(f"/api/sessions/{session_id}/retry", json={})
        assert response.status_code == 200
        assert response.json["session"]["status"] == "completed"
        assert len(client.get("/api/notes").json["notes"]) == 3
    assert fake_organizer.calls == [transcript, transcript]


@pytest.mark.parametrize("retry", [False, True])
def test_concurrent_requests_only_organize_once(
    config, fake_organizer, organized_example, monkeypatch, retry
):
    session_id = str(uuid4())
    payload = {"id": session_id, "transcript": organized_example[0]}
    app = create_app(config, organizer=fake_organizer)
    entered_provider = Event()
    release_provider = Event()
    organize = fake_organizer.organize

    if retry:
        fake_organizer.output = ValueError("provider failed")
        with app.test_client() as client:
            assert client.post("/api/sessions", json=payload).status_code == 502
        fake_organizer.output = organized_example[1]
        fake_organizer.calls.clear()

    def blocking_provider(text):
        entered_provider.set()
        if not release_provider.wait(10):
            raise RuntimeError("Test did not release provider")
        return organize(text)

    monkeypatch.setattr(fake_organizer, "organize", blocking_provider)

    def post():
        with app.test_client() as client:
            if retry:
                return client.post(f"/api/sessions/{session_id}/retry", json={})
            return client.post("/api/sessions", json=payload)

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(post)
        try:
            assert entered_provider.wait(3)
            duplicate = post()
            assert duplicate.status_code == 202
            assert duplicate.json["session"]["status"] == "processing"
        finally:
            release_provider.set()
        assert first.result(timeout=3).status_code == (200 if retry else 201)
    assert len(Database(config["DATABASE"]).list_notes()) == 3
    assert fake_organizer.calls == [payload["transcript"]]


def test_stale_attempt_is_reclaimed_and_cannot_publish(config, fake_organizer, organized_example):
    transcript, output = organized_example
    session_id = str(uuid4())
    app = create_app(config, organizer=fake_organizer)
    storage = Database(config["DATABASE"])
    _, previous_attempt = storage.submit(session_id, transcript, None)
    past = (datetime.now(UTC) - PROCESSING_LEASE * 2).isoformat()
    with storage.connection() as database:
        database.execute("UPDATE sessions SET processing_since = ? WHERE id = ?", (past, session_id))
    with app.test_client() as client:
        assert client.post("/api/sessions", json={"id": session_id, "transcript": transcript}).status_code == 202
        assert fake_organizer.calls == []
        response = client.post(f"/api/sessions/{session_id}/retry", json={})
        assert response.json["session"]["status"] == "completed"
    assert not storage.finish(session_id, previous_attempt, output["notes"], None)
    assert len(storage.list_notes()) == 3


def test_notes_and_session_status_roll_back_together(config, fake_organizer, organized_example):
    transcript, output = organized_example
    create_app(config, organizer=fake_organizer)
    storage = Database(config["DATABASE"])
    session_id = str(uuid4())
    _, attempt = storage.submit(session_id, transcript, None)
    with storage.connection() as database:
        database.execute(
            """CREATE TRIGGER reject_second_note BEFORE INSERT ON notes
               WHEN NEW.position = 1 BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError):
        storage.finish(session_id, attempt, output["notes"], None)
    assert storage.get_session(session_id)["status"] == "processing"
    assert storage.list_notes() == []


def test_rejects_bad_input_and_cross_origin_mutations(config, fake_organizer):
    with create_app(config, organizer=fake_organizer).test_client() as client:
        session_id = str(uuid4())
        url = "/api/sessions"
        valid = {"id": session_id, "transcript": "A thought"}
        for invalid in (
            None, [], {}, {**valid, "id": "wrong"}, {**valid, "transcript": "  \n"},
            {**valid, "transcript": 42}, {**valid, "transcript": "a" * 12_001},
            {**valid, "transcript": "\ud800"}, {**valid, "timezone": 10}, {**valid, "status": "completed"},
        ):
            if invalid is None:
                assert client.post(url, data="null", content_type="application/json").status_code == 400
            else:
                assert client.post(url, json=invalid).status_code == 400
        assert client.post(url, data="&", content_type="application/json").status_code == 400
        assert client.post(url, data="x" * 170_000, content_type="application/json").status_code == 413
        assert client.post(url, data=valid).status_code == 415
        assert client.post(url, json=valid, headers={"Origin": "https://elsewhere.example"}).status_code == 403
        assert client.post(url, json=valid, headers={"Sec-Fetch-Site": "same-site"}).status_code == 403
        assert client.post(url, json=valid, base_url="http://elsewhere.example").status_code == 400
        assert client.get(f"{url}/{session_id}").status_code == 404
        assert client.post(f"{url}/{session_id}/retry", json={}).status_code == 404
        assert fake_organizer.calls == []


def test_empty_note_array_completes_session(config, fake_organizer):
    fake_organizer.output = {"notes": []}
    with create_app(config, organizer=fake_organizer).test_client() as client:
        response = client.post(
            "/api/sessions",
            json={"id": str(uuid4()), "transcript": "Um…"},
            headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"},
        )
        assert response.status_code == 201
        assert response.json["session"]["status"] == "completed"
        assert client.get("/api/notes").json["notes"] == []


def test_voice_capture_times_are_persisted_in_utc_and_preserved_on_replay(config, fake_organizer):
    fake_organizer.output = {"notes": []}
    payload = {
        "id": str(uuid4()),
        "transcript": "A completed voice transcript.",
        "started_at": "2026-11-30T10:00:00-05:00",
        "ended_at": "2026-11-30T15:00:30Z",
    }
    with create_app(config, organizer=fake_organizer).test_client() as client:
        saved = client.post("/api/sessions", json=payload)
        assert saved.status_code == 201
        session = saved.json["session"]
        assert session["started_at"] == "2026-11-30T15:00:00+00:00"
        assert session["ended_at"] == "2026-11-30T15:00:30+00:00"
        replay = client.post("/api/sessions", json={**payload, "ended_at": "2026-11-30T15:02:00Z"})
        assert replay.status_code == 200
        assert replay.json["session"] == session
    assert fake_organizer.calls == [payload["transcript"]]


@pytest.mark.parametrize("times", [
    {"started_at": "2026-11-30T15:00:00Z"},
    {"started_at": "2026-11-30T15:00:00", "ended_at": "2026-11-30T15:01:00Z"},
    {"started_at": "2026-11-30T15:01:00Z", "ended_at": "2026-11-30T15:00:00Z"},
    {"started_at": "0001-01-01T00:00:00+01:00", "ended_at": "2026-11-30T15:00:00Z"},
])
def test_invalid_voice_capture_times_do_not_submit(config, fake_organizer, times):
    payload = {"id": str(uuid4()), "transcript": "A thought.", **times}
    with create_app(config, organizer=fake_organizer).test_client() as client:
        assert client.post("/api/sessions", json=payload).status_code == 400
        assert client.get(f"/api/sessions/{payload['id']}").status_code == 404
    assert fake_organizer.calls == []
