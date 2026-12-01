from copy import deepcopy

import pytest


@pytest.fixture
def organized_example():
    excerpts = [
        "Remind me to study Japanese later today.",
        "Write down the formula x squared plus two equals four.",
        "I might build a website that summarizes news from multiple sources.",
    ]
    notes = [
        {
            "title": "Study Japanese",
            "description": "Study Japanese later today.",
            "category": "Reminder",
            "tags": ["Japanese"],
            "source_excerpt": excerpts[0],
            "latex": None,
            "time_phrase": "later today",
        },
        {
            "title": "Algebra formula",
            "description": "x² + 2 = 4",
            "category": "Academic",
            "tags": ["Mathematics"],
            "source_excerpt": excerpts[1],
            "latex": "x^2 + 2 = 4",
            "time_phrase": None,
        },
        {
            "title": "News summarization website",
            "description": "I might build a website that summarizes news from multiple sources.",
            "category": "Idea",
            "tags": [],
            "source_excerpt": excerpts[2],
            "latex": None,
            "time_phrase": None,
        },
    ]
    return " ".join(excerpts), {"notes": notes}


class FakeOrganizer:
    def __init__(self, output):
        self.output = deepcopy(output)
        self.calls = []

    def organize(self, transcript):
        self.calls.append(transcript)
        if isinstance(self.output, Exception):
            raise self.output
        return deepcopy(self.output)


@pytest.fixture
def fake_organizer(organized_example):
    return FakeOrganizer(organized_example[1])
