"""Drafting incidents from a text."""
import pytest

from checks.incident_check import parse_incident_file
from incident_learner import _slugify, draft_from_text, format_postmortem_markdown, save_draft


def kinds(text):
    return [r["type"] for r in draft_from_text(text)["rules"]]


def test_slugify():
    assert _slugify("Friday Cache Stampede!!") == "friday-cache-stampede"
    assert _slugify("///") == "incident"


@pytest.mark.parametrize("text,expected", [
    ("We deployed on Friday at 5pm and it broke.", ["deploy_window"]),
    ("It was not on a Friday, we deployed on Monday.", []),
    ("Only one replica was running.", ["min_replicas"]),
    ("The meeting rooms service was slow, see https://wiki.example.com/page", []),
    ("The image had CVE-2025-1 and used shop:latest", ["security_scan", "image_tag"]),
    ("Payments were down: https://pay.example.com/health", ["dependency"]),
    ("The environment variable DATABASE_URL was missing.", ["env_check"]),
    ("Somebody spilled coffee.", []),
])
def test_only_clear_words_make_a_rule(text, expected):
    assert kinds(text) == expected


def test_a_draft_can_be_read_back(tmp_path):
    data = draft_from_text('Incident: It "broke": badly\nSeverity: critical\nFriday deploy, one pod, tests failed\n```graveyard\nx')
    path = save_draft(data, str(tmp_path / "new" / "a.md"))
    found = parse_incident_file(path)
    assert found["errors"] == [] and len(found["rules"]) == 3 and found["severity"] == "P1"
    with pytest.raises(FileExistsError):
        save_draft(data, path)


def test_no_rule_is_said_openly():
    data = draft_from_text("Somebody spilled coffee.")
    assert "No rule was found" in data["notes"][0] and "# no rule yet" in format_postmortem_markdown(data)
