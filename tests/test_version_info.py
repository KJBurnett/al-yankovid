import json
import queue
import threading

import pytest

import version_info
from transports import parse_command


@pytest.fixture
def public_build(monkeypatch):
    sha = "4634b4b" + "0" * 33
    monkeypatch.setenv("YANKOVID_BUILD_SHA", sha)
    monkeypatch.setenv("YANKOVID_BUILD_RUN_ID", "123456")
    monkeypatch.setenv("YANKOVID_BUILD_RUN_ATTEMPT", "2")
    monkeypatch.setattr(version_info.video_handler, "_ytdlp_version", lambda **_: "2026.11.23")
    monkeypatch.setattr(version_info.signal_manager, "ACTIVE_SIGNAL_CLI_VERSION", "signal-cli 0.14.1")
    return sha


def test_version_reply_points_to_exact_build_and_notes(public_build):
    reply = version_info.version_reply()
    assert reply.startswith(f"Al YankoVid {version_info._VERSION_FILE.read_text().strip()}\n")
    assert "Commit: 4634b4b" in reply
    assert "Build (attempt 2): https://github.com/KJBurnett/al-yankovid/actions/runs/123456" in reply
    assert "yt-dlp: 2026.11.23" in reply
    assert "signal-cli: 0.14.1" in reply
    assert f"/blob/{public_build}/CHANGELOG.md" in reply


def test_version_reply_hides_invalid_metadata_and_handles_local_build(monkeypatch):
    monkeypatch.setenv("YANKOVID_BUILD_SHA", "private-host")
    monkeypatch.setenv("YANKOVID_BUILD_RUN_ID", "123456")
    monkeypatch.setattr(version_info.video_handler, "_ytdlp_version", lambda **_: "private path")
    monkeypatch.setattr(version_info.signal_manager, "ACTIVE_SIGNAL_CLI_VERSION", None)
    reply = version_info.version_reply()
    assert "Build: local or unavailable" in reply
    assert "private" not in reply
    assert "/actions/runs/" not in reply
    assert "/blob/main/CHANGELOG.md" in reply


@pytest.mark.parametrize(("message", "mentioned", "dm", "expected"), [
    ("version", False, True, "version"),
    ("ABOUT?", False, True, "version"),
    ("help", False, True, "help"),
    ("\ufffc about", True, False, "version"),
    ("@al-yankovid: VERSION", True, False, "version"),
    ("@Al YankoVid help", True, False, "help"),
    ("@al-yankovid version", False, False, "ignore"),
    ("version", False, False, "ignore"),
    ("what version of this should I try", True, False, "ignore"),
    ("@al-yankovid version https://example.com", True, False, "yank"),
])
def test_parse_metadata_commands(message, mentioned, dm, expected):
    assert parse_command(message, mentioned, dm, mention_name="al-yankovid")[0] == expected


@pytest.mark.parametrize("command", ["about", "version", "help"])
def test_signal_replies_to_native_mention(command, public_build, fake_process, tmp_env, monkeypatch):
    import bot

    monkeypatch.setattr(bot, "BOT_UUID", "bot-test-uuid")
    request_queue = queue.Queue()
    monkeypatch.setattr(bot, "request_queue", request_queue)
    bot.process_incoming_message(json.dumps({
        "method": "receive",
        "params": {"envelope": {
            "source": {"number": "+100", "uuid": "sender-uuid"},
            "dataMessage": {
                "message": f"\ufffc {command}",
                "groupInfo": {"groupId": "test-group"},
                "bodyRanges": [{"mentionUuid": "bot-test-uuid"}],
            },
        }},
    }), fake_process)
    reply = json.loads(fake_process.stdin.getvalue())
    assert reply["method"] == "send"
    expected = version_info.command_reply("help" if command == "help" else "version")
    assert reply["params"]["message"] == expected
    assert request_queue.empty()


def test_signal_non_mention_body_range_does_not_trigger_version(fake_process, tmp_env, monkeypatch):
    import bot

    monkeypatch.setattr(bot, "BOT_UUID", None)
    bot.process_incoming_message(json.dumps({
        "method": "receive", "params": {"envelope": {
            "source": "+100",
            "dataMessage": {
                "message": "version",
                "groupInfo": {"groupId": "test-group"},
                "bodyRanges": [{"style": "BOLD", "start": 0, "length": 7}],
            },
        }},
    }), fake_process)
    assert not fake_process.stdin.getvalue()


@pytest.mark.parametrize("command", ["about", "version", "help"])
def test_rocket_chat_replies_to_native_mention(command, public_build, tmp_env, monkeypatch):
    from rocket_chat_manager import RocketChatManager

    request_queue = queue.Queue()
    mgr = RocketChatManager("https://example.com", "bot", "", "al-yankovid",
                            request_queue, threading.Event(), {}, threading.Lock())
    mgr._user_id = "bot-id"
    messages = []
    monkeypatch.setattr(mgr, "send", lambda room, msg, attachments: messages.append((room, msg)))
    message = {
        "u": {"_id": "user-id", "username": "alice"},
        "rid": "room-id", "t": "c",
        "msg": f"@al-yankovid {command}",
    }
    mgr._on_message(message, "room-id")
    assert not messages
    message["mentions"] = [{"_id": "bot-id", "username": "al-yankovid"}]
    mgr._on_message(message, "room-id")
    expected = version_info.command_reply("help" if command == "help" else "version")
    assert messages == [("room-id", expected)]
    assert request_queue.empty()


def test_help_lists_both_aliases():
    assert "about / version" in version_info.command_reply("help")


def test_version_has_matching_release_notes():
    version = version_info._VERSION_FILE.read_text().strip()
    notes = version_info._VERSION_FILE.with_name("CHANGELOG.md").read_text()
    assert f"## {version}\n" in notes
