import os
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from tortuga.organizer import DEFAULT_MODEL, OpenAIOrganizer, Organizer, OrganizerError
from tortuga.schemas import MAX_TRANSCRIPT_LENGTH, SourceTextError, valid_text, validate_notes
from tortuga.storage import Database


def capture_times(data: dict) -> tuple[str, str] | None:
    if "started_at" not in data and "ended_at" not in data:
        return None

    def parse(field: str) -> datetime:
        value = data.get(field)
        if not isinstance(value, str) or len(value) > 40:
            raise ValueError("Invalid capture timestamp")
        timestamp = datetime.fromisoformat(value)
        if timestamp.tzinfo is None:
            raise ValueError("Capture timestamp needs an offset")
        return timestamp.astimezone(UTC)

    started_at, ended_at = parse("started_at"), parse("ended_at")
    if started_at > ended_at:
        raise ValueError("Capture ended before it started")
    return started_at.isoformat(), ended_at.isoformat()


def create_app(test_config: dict | None = None, *, organizer: Organizer | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=Path(app.instance_path) / "tortuga.sqlite3",
        MAX_CONTENT_LENGTH=160 * 1024,
        TRUSTED_HOSTS=["127.0.0.1", "localhost", "[::1]"],
    )
    if test_config is not None:
        app.config.update(test_config)
    else:
        load_dotenv(Path(app.root_path) / ".env")

    database = Database(Path(app.config["DATABASE"]))
    database.initialize()
    if organizer is None:
        organizer = OpenAIOrganizer(
            api_key=os.environ.get("OPENAI_API_KEY", "").strip(),
            model=os.environ.get("OPENAI_MODEL", "").strip() or DEFAULT_MODEL,
        )

    @app.before_request
    def allow_same_origin_mutations():
        if request.method in {"GET", "HEAD", "OPTIONS"}:
            return
        origin = request.headers.get("Origin")
        if (origin is not None and origin != request.host_url.rstrip("/")) or (
            request.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none")
        ):
            abort(403, description="Use Tortuga from its own page.")
        if not request.is_json:
            abort(415, description="Send a JSON request.")

    @app.after_request
    def prevent_caching(response):
        if request.path == "/" or request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return jsonify(error=error.description), error.code
        return error

    @app.errorhandler(sqlite3.Error)
    def database_error(_error):
        message = "The database is unavailable. Keep your draft and try again."
        if request.path.startswith("/api/"):
            return jsonify(error=message), 503
        return message, 503

    @app.get("/")
    def dashboard():
        return render_template(
            "index.html",
            notes=database.list_notes(),
            sessions=database.unfinished_sessions(),
            limit=MAX_TRANSCRIPT_LENGTH,
        )

    @app.get("/api/notes")
    def notes():
        return jsonify(notes=database.list_notes())

    @app.get("/api/sessions/<uuid:session_id>")
    def session_details(session_id):
        session = database.get_session(str(session_id))
        if session is None:
            abort(404, description="Session not found.")
        return jsonify(session=session)

    def process(session, attempt: int | None, success_code: int = 200):
        if attempt is None:
            return jsonify(session=session), 202 if session["status"] == "processing" else 200

        notes = []
        error_message = None
        try:
            notes = validate_notes(organizer.organize(session["transcript"]), session["transcript"])
        except OrganizerError as error:
            error_message = str(error)
            success_code = error.status_code
        except SourceTextError:
            error_message = "OpenAI returned a quote or time phrase that did not match the saved transcript. Retry organization."
            success_code = 502
        except ValueError:
            error_message = "The organizer returned invalid notes. Try again."
            success_code = 502
        except Exception:
            # Provider errors may contain submitted text or credentials.
            error_message = "Could not organize this transcript. Try again."
            success_code = 502

        saved = database.finish(session["id"], attempt, notes, error_message)
        session = database.get_session(session["id"])
        if not saved:
            return process(session, None)
        return jsonify(session=session), success_code

    @app.post("/api/sessions")
    def submit_session():
        data = request.get_json()
        if not isinstance(data, dict) or data.keys() - {
            "id", "transcript", "timezone", "started_at", "ended_at",
        }:
            abort(400, description="Send a session ID and a transcript.")
        try:
            session_id = str(UUID(data.get("id", "")))
        except (TypeError, AttributeError, ValueError):
            abort(400, description="Use a valid UUID for the session ID.")
        transcript = data.get("transcript")
        if not valid_text(transcript, MAX_TRANSCRIPT_LENGTH):
            abort(400, description=f"Enter a transcript of up to {MAX_TRANSCRIPT_LENGTH:,} characters.")
        timezone = data.get("timezone")
        if timezone is not None and (
            not isinstance(timezone, str) or not re.fullmatch(r"[A-Za-z0-9_+\-/]{1,100}", timezone)
        ):
            abort(400, description="Use a valid capture timezone.")
        try:
            capture_period = capture_times(data)
        except (ValueError, OverflowError):
            abort(400, description="Use two capture timestamps with timezones, in start and end order.")

        session, attempt = database.submit(session_id, transcript, timezone, capture_period)
        if session["transcript"] != transcript:
            abort(409, description="This session ID is already assigned to a different transcript.")
        return process(session, attempt, success_code=201)

    @app.post("/api/sessions/<uuid:session_id>/retry")
    def retry_session(session_id):
        if request.get_json() != {}:
            abort(400, description="Send an empty JSON object to retry.")
        session, attempt = database.claim_retry(str(session_id))
        if session is None:
            abort(404, description="Session not found.")
        return process(session, attempt)

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=5050)
