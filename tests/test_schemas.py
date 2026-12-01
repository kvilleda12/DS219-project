import pytest

from tortuga.schemas import validate_notes


def test_accepts_faithful_notes_in_provider_order(organized_example):
    transcript, output = organized_example
    notes = validate_notes(output, transcript)
    assert [note["category"] for note in notes] == ["Reminder", "Academic", "Idea"]
    assert notes[0]["time_phrase"] == "later today"
    assert notes[1]["description"] == "x² + 2 = 4"
    assert notes[1]["latex"] == "x^2 + 2 = 4"
    assert "might" in notes[2]["description"]
    assert validate_notes({"notes": []}, "Um…") == []


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", " "),
        ("title", "a" * 161),
        ("description", False),
        ("description", "\ud800"),
        ("category", "Math"),
        ("source_excerpt", "Remind me to study Korean later today."),
        ("tags", [""]),
        ("tags", "Japanese"),
        ("time_phrase", "6:00 PM"),
        ("latex", 5),
        ("id", "provider cannot assign identities"),
    ],
)
def test_rejects_invalid_notes(organized_example, field, value):
    transcript, output = organized_example
    output["notes"][0][field] = value
    with pytest.raises(ValueError):
        validate_notes(output, transcript)


@pytest.mark.parametrize("output", [None, [], {"notes": None}, {"notes": [], "extra": True}])
def test_rejects_invalid_response_envelopes(output):
    with pytest.raises(ValueError):
        validate_notes(output, "A transcript.")


def test_recovers_verbatim_excerpt_and_time_from_formatted_model_text(organized_example):
    _, output = organized_example
    reminder = output["notes"][0]
    reminder["source_excerpt"] = "Remind me, to study Japanese later today."
    reminder["time_phrase"] = "Later today."
    notes = validate_notes(
        {"notes": [reminder]},
        "um remind me to study Japanese  later\ntoday and i might build a website",
    )
    assert notes[0]["source_excerpt"] == "remind me to study Japanese  later\ntoday"
    assert notes[0]["time_phrase"] == "later\ntoday"
    assert notes[0]["description"] == "Study Japanese later today."


@pytest.mark.parametrize("changed_quote", [
    "The result is 35.",
    "The result is 3,5.",
    "The result is -3.5.",
    "The result is definitely 3.5.",
])
def test_does_not_ground_edited_numbers_or_added_words(organized_example, changed_quote):
    _, output = organized_example
    note = output["notes"][1]
    note["source_excerpt"] = changed_quote
    with pytest.raises(ValueError):
        validate_notes({"notes": [note]}, "the result is 3.5")
