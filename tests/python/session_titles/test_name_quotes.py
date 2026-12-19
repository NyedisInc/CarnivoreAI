
from __future__ import annotations

import pytest

from src.core.session_label import strip_wrapping_quotes, validate_label


@pytest.mark.parametrize("raw, expected", [
    ('"Media Compression"', "Media Compression"),
    ("'Media'", "Media"),
    ("“Curly”", "Curly"),
    ('" spaced "', "spaced"),
    ('"\'nested\'"', "nested"),
    ('Say "hi"', 'Say "hi"'),
    ('"a" and "b"', '"a" and "b"'),
    ('""', '""'),
    ("plain", "plain"),
])
def test_only_a_pair_around_the_whole_name_is_removed(raw, expected):
    assert strip_wrapping_quotes(raw) == expected


def test_a_sidebar_rename_stores_the_name_without_its_quotes():
    assert validate_label('  "Media Compression" ') == "Media Compression"


def test_a_quoted_rename_typed_in_the_pane_reads_back_without_quotes(tmp_path):
    import json

    from src.core.claude_title_sync import read_newest_custom_title

    transcript = tmp_path / "t.jsonl"
    transcript.write_text(json.dumps({"type": "custom-title", "customTitle": '"Media Compression"',
                                      "sessionId": "s"}) + "\n")
    assert read_newest_custom_title(str(transcript)).title == "Media Compression"
