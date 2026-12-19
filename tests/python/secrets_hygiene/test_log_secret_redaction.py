
import pytest

from src.core.message_model_secrets import DETECTOR_CMCP_TOKEN, scan_text
from src.core.stream_redactor import redact_whole

FAKE_VALUE = "q7Zr9" + "Km2Xw4P"

LEAKS = [
    ("clone https://joe:Xk9pQ2mZvL@host.example/a.git failed", "Xk9pQ2mZvL"),
    ("API_TOKEN=" + FAKE_VALUE, FAKE_VALUE),
    ("export DB_PASSWORD='hunter2hunter2' && run", "hunter2hunter2"),
    ("password=hunter22", "hunter22"),
    ("GET https://x.example/y?api_key=" + FAKE_VALUE + "&z=1", FAKE_VALUE),
    ("GET /cb?code=1&access_token=zzTop9876xx", "zzTop9876xx"),
    ("hook https://hooks.slack.com/services/T0123ABCD/B0123ABCD/qZr7TmK2vXw9PjL4nB8sYd x",
     "qZr7TmK2vXw9PjL4nB8sYd"),
    ("https://discord.com/api/webhooks/123456789012345678/vQz7TmK2_vXw9PjL-4nB8",
     "vQz7TmK2_vXw9PjL-4nB8"),
    ("auth cmcp_" + "aB3_xY9-" * 5 + "abc", "aB3_xY9-aB3_xY9-"),
]

CLEAN = [
    "ssh://git@github.com/owner/repo.git",
    "https://github.com/owner/repo",
    "https://example.com/path?page=2&sort=name",
    "KEYBOARD_LAYOUT=us",
    "PASSWORD_PROMPT_TEXT=enter your name please",
    "API_TOKEN=${API_TOKEN}",
    "API_TOKEN=op:" "//Claude/x/y",
    "tokens=5",
    "pwd=/Users/alice/work",
    "the password field is required",
    "https://hooks.slack.com/",
]


@pytest.mark.parametrize("text,secret", LEAKS)
def test_unprefixed_secret_is_masked(text, secret):
    assert secret not in redact_whole(text)


@pytest.mark.parametrize("text", CLEAN)
def test_clean_text_stays_clean(text):
    assert redact_whole(text) == text


def test_redaction_keeps_length_and_context():
    text = "clone https://joe:Xk9pQ2mZvL@host.example/a.git failed"
    out = redact_whole(text)
    assert len(out) == len(text)
    assert out.startswith("clone https://joe:") and out.endswith("@host.example/a.git failed")


def test_cmcp_token_has_its_own_detector():
    token = "cmcp_" + "aB3_xY9-" * 5 + "abc"
    assert [f.detector for f in scan_text(token, trust_vendor_marker=True)] == [DETECTOR_CMCP_TOKEN]
