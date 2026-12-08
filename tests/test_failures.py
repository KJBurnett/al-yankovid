"""Tests for failures.py: stage/reason classification, redaction, chat text (issue #31)."""
import pytest

import failures


@pytest.mark.parametrize('stderr, category', [
    ("ERROR: [youtube] x: Sign in to confirm you're not a bot. Use --cookies-from-browser", failures.LOGIN_REQUIRED),
    ("ERROR: [instagram] x: Requested content is not available, login required", failures.LOGIN_REQUIRED),
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", failures.LOGIN_REQUIRED),
    ("ERROR: [tiktok] x: HTTP Error 429: Too Many Requests", failures.RATE_LIMITED),
    ("ERROR: [instagram] x: Rate-limit reached or login required", failures.RATE_LIMITED),
    ("ERROR: Unable to download webpage: <urlopen error [SSL: CERTIFICATE_VERIFY_FAILED] "
     "certificate verify failed: unable to get local issuer certificate (_ssl.c:1006)>", failures.TLS_FAILURE),
    ("ERROR: Unsupported URL: https://example.com/page", failures.UNSUPPORTED_URL),
    ("ERROR: [Instagram] x: Instagram sent an empty media response. ... use --cookies for the authentication",
     failures.UNKNOWN),
    ("ERROR: [generic] x: Unable to extract video data", failures.UNKNOWN),
    ("", failures.UNKNOWN),
])
def test_classify(stderr, category):
    assert failures.classify(stderr) == category


def test_classify_ignores_warnings():
    stderr = ("WARNING: [youtube] login required for some formats, using cookies may help\n"
              "ERROR: [youtube] x: Unable to extract player response")
    assert failures.classify(stderr) == failures.UNKNOWN


@pytest.mark.parametrize('category, expected', [
    (failures.UNKNOWN, True),
    (failures.LOGIN_REQUIRED, False),
    (failures.RATE_LIMITED, False),
    (failures.TLS_FAILURE, False),
    (failures.UNSUPPORTED_URL, False),
])
def test_should_update_ytdlp_only_for_unknown(category, expected):
    assert failures.should_update_ytdlp(category) is expected


def test_summarize_skips_deprecation_and_redacts():
    stderr = ("Deprecated Feature: Support for Python version 3.10 has been deprecated.\n"
              "ERROR: [Instagram] x: failed for https://cdn.example/v.mp4?oh=SIGNED&oe=1 token=abc123\n")
    out = failures.summarize(stderr)
    assert out.startswith("[Instagram] x: failed for https://cdn.example/v.mp4?<redacted>")
    assert 'SIGNED' not in out and 'abc123' not in out
    assert 'Deprecated' not in out


def test_summarize_truncates_and_handles_empty():
    assert failures.summarize("") == "no error output"
    assert len(failures.summarize("ERROR: " + "x" * 1000, max_len=50)) == 50


def test_redact_credentials():
    text = 'Cookie: sessionid=xyz; Authorization: Bearer-abc password="hunter2"'
    out = failures.redact(text)
    for secret in ('xyz', 'Bearer-abc', 'hunter2'):
        assert secret not in out


@pytest.mark.parametrize('stage', [failures.STAGE_METADATA, failures.STAGE_DOWNLOAD,
                                   failures.STAGE_PROCESSING, failures.STAGE_UPLOAD, None])
@pytest.mark.parametrize('category', [failures.LOGIN_REQUIRED, failures.RATE_LIMITED, failures.TLS_FAILURE,
                                      failures.UNSUPPORTED_URL, failures.UNKNOWN])
def test_chat_message_names_stage_and_reason_without_raw_output(stage, category):
    msg = failures.chat_message(stage, category)
    assert msg.startswith("Yikes, I hit a snag")
    assert 'http' not in msg and 'ERROR' not in msg


@pytest.mark.parametrize('category, expected', [
    (failures.UNKNOWN, True),
    (failures.RATE_LIMITED, True),
    (failures.TLS_FAILURE, True),
    (failures.LOGIN_REQUIRED, False),
    (failures.UNSUPPORTED_URL, False),
])
def test_should_retry_skips_only_hopeless_causes(category, expected):
    assert failures.should_retry(category) is expected


def test_chat_message_does_not_suggest_update_for_known_causes():
    for category in (failures.LOGIN_REQUIRED, failures.RATE_LIMITED, failures.TLS_FAILURE,
                     failures.UNSUPPORTED_URL, failures.UNKNOWN):
        assert 'update' not in failures.chat_message(failures.STAGE_DOWNLOAD, category).lower()
    assert 'yt-dlp update' in failures.retry_message(failures.STAGE_DOWNLOAD, failures.UNKNOWN)
    assert 'update' not in failures.retry_message(failures.STAGE_DOWNLOAD, failures.RATE_LIMITED)


def test_optional_error_quip_keeps_reason_first(monkeypatch):
    quip = 'The accordion has declined to comment.'
    monkeypatch.setattr(failures.random, 'randrange', lambda n: 1)
    base = failures.chat_message(failures.STAGE_DOWNLOAD, failures.UNKNOWN)
    assert quip not in base
    monkeypatch.setattr(failures.random, 'randrange', lambda n: 0)
    assert failures.chat_message(failures.STAGE_DOWNLOAD, failures.UNKNOWN) == f'{base} {quip}'
    assert quip not in failures.chat_message(failures.STAGE_DOWNLOAD, failures.LOGIN_REQUIRED)
    assert quip not in failures.retry_message(failures.STAGE_DOWNLOAD, failures.UNKNOWN)
