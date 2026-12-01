import json
import logging
from uuid import uuid4

import httpx
import pytest
from openai import OpenAI

from app import create_app
from tortuga.organizer import DEFAULT_MODEL, SYSTEM_PROMPT


@pytest.fixture
def config(tmp_path, monkeypatch):
    def unexpected_dotenv(*args, **kwargs):
        pytest.fail("Tests must bypass the developer's .env")

    monkeypatch.setattr("app.load_dotenv", unexpected_dotenv)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    return {"TESTING": True, "DATABASE": tmp_path / "openai.sqlite3"}


@pytest.mark.parametrize("key", [None, "   "])
def test_missing_key_keeps_saved_transcript(config, monkeypatch, key):
    def unexpected_client(*args, **kwargs):
        pytest.fail("Missing credentials should bypass the SDK")

    monkeypatch.setattr("tortuga.organizer.OpenAI", unexpected_client)
    if key is not None:
        monkeypatch.setenv("OPENAI_API_KEY", key)
    session_id = str(uuid4())
    transcript = "A thought to keep."
    with create_app(config).test_client() as client:
        response = client.post("/api/sessions", json={"id": session_id, "transcript": transcript})
        assert response.status_code == 503
        assert response.json["session"]["status"] == "failed"
        assert "OPENAI_API_KEY" in response.json["session"]["error_message"]
        assert client.get(f"/api/sessions/{session_id}").json["session"]["transcript"] == transcript
        assert client.get("/api/notes").json == {"notes": []}


def mock_sdk(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    http_client = httpx.Client(transport=transport)

    def make_client(**kwargs):
        assert kwargs["max_retries"] == 0
        assert kwargs["timeout"] == 30.0
        http_client.timeout = httpx.Timeout(kwargs["timeout"])
        return OpenAI(http_client=http_client, **kwargs)

    monkeypatch.setattr("tortuga.organizer.OpenAI", make_client)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-fake-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://elsewhere.example")
    return http_client


@pytest.mark.parametrize(
    ("upstream_status", "http_status", "message"),
    [(401, 502, "API key"), (429, 502, "API billing"), (None, 504, "too long")],
)
def test_openai_failures_are_sanitized_and_retry_succeeds(
    config, organized_example, monkeypatch, caplog, upstream_status, http_status, message
):
    transcript, expected = organized_example
    session_id = str(uuid4())
    calls = []
    raw_error = "synthetic-private-provider-error"
    caplog.set_level(logging.DEBUG)

    def fake_openai(request):
        calls.append(request)
        if len(calls) == 1:
            if upstream_status is None:
                raise httpx.ReadTimeout(raw_error, request=request)
            return httpx.Response(upstream_status, json={"error": {"message": raw_error}})
        return httpx.Response(
            200,
            json={
                "id": "fake-completion",
                "object": "chat.completion",
                "created": 123,
                "model": DEFAULT_MODEL,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": json.dumps(expected)},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    with mock_sdk(monkeypatch, fake_openai):
        with create_app(config).test_client() as client:
            response = client.post("/api/sessions", json={"id": session_id, "transcript": transcript})
            assert response.status_code == http_status
            session = response.json["session"]
            assert session["status"] == "failed"
            assert message in session["error_message"]
            assert session["transcript"] == transcript
            assert client.get("/api/notes").json["notes"] == []
            assert client.post(f"/api/sessions/{session_id}/retry", json={}).status_code == 200
            assert len(client.get("/api/notes").json["notes"]) == 3

    assert len(calls) == 2
    for request in calls:
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-only-fake-key"
        body = json.loads(request.content)
        assert body["model"] == DEFAULT_MODEL
        assert body["store"] is False
        assert "tools" not in body
        assert body["messages"] == [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": transcript},
        ]
        assert body["response_format"]["json_schema"]["strict"] is True
    assert transcript not in caplog.text
    for private_value in (raw_error, "test-only-fake-key"):
        assert private_value not in response.get_data(as_text=True)
        assert private_value not in caplog.text
