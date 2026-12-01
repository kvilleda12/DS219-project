import re
from typing import TypedDict

CATEGORIES = ("Academic", "Reminder", "Idea", "Personal", "Other")
MAX_TRANSCRIPT_LENGTH = 12_000
# Ignore ordinary sentence punctuation in the fallback, while retaining
# separators within words and numbers, plus characters such as minus signs.
SOURCE_TOKEN = re.compile(r"\w+|(?<=\w)[,.:](?=\w)|[^\s,.:;!?]")


class SourceTextError(ValueError):
    pass


class Note(TypedDict):
    title: str
    description: str
    category: str
    tags: list[str]
    source_excerpt: str
    latex: str | None
    time_phrase: str | None


NOTE_PROPERTIES = {
    "title": {"type": "string"},
    "description": {"type": "string"},
    "category": {"type": "string", "enum": list(CATEGORIES)},
    "tags": {"type": "array", "items": {"type": "string"}},
    "source_excerpt": {
        "type": "string",
        "description": "One contiguous quote copied verbatim from the raw transcript.",
    },
    "latex": {"type": ["string", "null"]},
    "time_phrase": {
        "type": ["string", "null"],
        "description": "The exact time phrase from the transcript for a reminder, or null.",
    },
}
ORGANIZER_SCHEMA = {
    "type": "object",
    "properties": {
        "notes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": NOTE_PROPERTIES,
                "required": list(NOTE_PROPERTIES),
                "additionalProperties": False,
            },
        },
    },
    "required": ["notes"],
    "additionalProperties": False,
}


def valid_text(value: object, limit: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= limit
        and bool(value.strip())
        and "\0" not in value
        and not any(0xD800 <= ord(character) <= 0xDFFF for character in value)
    )


def verbatim_span(text: str, transcript: str) -> str:
    if text in transcript:
        return text

    # Models sometimes punctuate or capitalize speech when quoting it.
    # Match the same contiguous tokens and take the actual slice from the transcript.
    quote = [token.casefold() for token in SOURCE_TOKEN.findall(text)]
    if not quote:
        raise SourceTextError
    spans = list(SOURCE_TOKEN.finditer(transcript))
    original = [span.group().casefold() for span in spans]
    for start, token in enumerate(original):
        if token == quote[0] and original[start:start + len(quote)] == quote:
            end = start + len(quote) - 1
            return transcript[spans[start].start():spans[end].end()]
    raise SourceTextError


def validate_notes(output: object, transcript: str) -> list[Note]:
    if not isinstance(output, dict) or output.keys() != {"notes"}:
        raise ValueError("Invalid organizer response")
    notes = output["notes"]
    if not isinstance(notes, list) or len(notes) > 50:
        raise ValueError("Invalid notes array")

    validated = []
    for note in notes:
        if not isinstance(note, dict) or note.keys() != NOTE_PROPERTIES.keys():
            raise ValueError("Invalid note fields")
        if note["category"] not in CATEGORIES:
            raise ValueError("Invalid category")
        for field, limit in (
            ("title", 160),
            ("description", 4_000),
            ("source_excerpt", MAX_TRANSCRIPT_LENGTH),
        ):
            if not valid_text(note[field], limit):
                raise ValueError("Invalid note text")
        excerpt = verbatim_span(note["source_excerpt"], transcript)
        tags = note["tags"]
        if not isinstance(tags, list) or len(tags) > 12 or not all(
            valid_text(tag, 60) for tag in tags
        ):
            raise ValueError("Invalid tags")
        if note["latex"] is not None and not valid_text(note["latex"], 1_000):
            raise ValueError("Invalid formula")
        phrase = note["time_phrase"]
        if phrase is not None:
            if not valid_text(phrase, 240) or note["category"] != "Reminder":
                raise ValueError("Invalid time phrase")
            phrase = verbatim_span(phrase, transcript)
            if len(phrase) > 240:
                raise ValueError("Invalid time phrase")
        validated.append({**note, "source_excerpt": excerpt, "time_phrase": phrase})
    return validated
