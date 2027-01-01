import asyncio
import logging
import queue
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import discord_manager as dm
from transports import UploadTooLargeError

BOT_ID, USER_ID, STRANGER_ID, CHANNEL_ID = 999, 42, 13, 7
SERVER_ID, OPEN_SERVER_ID = 100, 200
URL = "https://example.com/v"
MB = 1024 * 1024


@pytest.fixture
def manager():
    m = dm.DiscordManager("token", str(USER_ID), str(OPEN_SERVER_ID), True, queue.Queue(), threading.Event(), {}, threading.Lock())
    m.channel = SimpleNamespace(send=AsyncMock())
    m._client = SimpleNamespace(user=SimpleNamespace(id=BOT_ID),
                                get_partial_messageable=lambda channel_id: m.channel)
    m._loop = asyncio.new_event_loop()
    thread = threading.Thread(target=m._loop.run_forever)
    thread.start()
    yield m
    m._loop.call_soon_threadsafe(m._loop.stop)
    thread.join()
    m._loop.close()


def run(manager, coro):
    return asyncio.run_coroutine_threadsafe(coro, manager._loop).result(timeout=5)


def make_message(content, author_id=USER_ID, in_server=True, limit_mb=10, bot=False,
                 server_id=SERVER_ID):
    guild = SimpleNamespace(id=server_id, filesize_limit=limit_mb * MB,
                            self_role=SimpleNamespace(mention="<@&555>")) if in_server else None
    return SimpleNamespace(content=content, guild=guild, webhook_id=None,
                           author=SimpleNamespace(id=author_id, name="kyler", bot=bot),
                           channel=SimpleNamespace(id=CHANNEL_ID))


def make_interaction(user_id=USER_ID, expired=False, server_id=None):
    return SimpleNamespace(
        user=SimpleNamespace(id=user_id, name="kyler"), channel_id=CHANNEL_ID, guild_id=server_id,
        filesize_limit=20 * MB,
        response=SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock()),
        edit_original_response=AsyncMock(), is_expired=lambda: expired)


def http_error(status, code=0):
    return discord.HTTPException(MagicMock(status=status, reason=""), {"code": code, "message": "no"})


@pytest.mark.parametrize("content, in_server", [
    (f"<@{BOT_ID}> {URL}", True),
    (f"<@!{BOT_ID}> <{URL}>", True),
    (f"<@&555> ||{URL}||", True),
    (f"Yank {URL}", True),
    (URL, False),
])
def test_messages_that_queue_a_yank(manager, content, in_server):
    run(manager, manager._on_message(make_message(content, in_server=in_server)))
    req = manager._request_queue.get_nowait()
    assert req.url == URL
    assert (req.user_id, req.reply_context.source_id) == ("discord-42", "kyler")
    assert req.reply_context.upload_limit_mb() == 20


@pytest.mark.parametrize("message", [
    make_message(f"look at {URL}"),
    make_message(f"<@{BOT_ID}> {URL}", bot=True),
    make_message(f"<@{BOT_ID}> {URL}", author_id=STRANGER_ID),
    make_message(URL, author_id=STRANGER_ID, in_server=False),
])
def test_messages_that_are_ignored(manager, message):
    run(manager, manager._on_message(message))
    assert manager._request_queue.empty()
    manager.channel.send.assert_not_called()


def test_everyone_can_use_the_bot_in_an_allowed_server(manager):
    run(manager, manager._on_message(
        make_message(f"Yank {URL}", author_id=STRANGER_ID, server_id=OPEN_SERVER_ID)))
    run(manager, manager._on_yank_command(make_interaction(STRANGER_ID, server_id=OPEN_SERVER_ID), URL))
    assert manager._request_queue.qsize() == 2


def test_boosted_server_raises_the_limit(manager):
    run(manager, manager._on_message(make_message(f"Yank {URL}", limit_mb=50)))
    assert manager._request_queue.get_nowait().reply_context.upload_limit_mb() == 50


def test_mentioned_help_describes_discord_commands(manager):
    run(manager, manager._on_message(make_message(f"<@{BOT_ID}> help")))
    text = manager.channel.send.call_args.args[0]
    assert "/yank" in text and "delete" not in text


def test_delete_is_refused(manager, monkeypatch):
    delete = MagicMock()
    monkeypatch.setattr("stats_manager.delete_archive", delete)
    run(manager, manager._on_message(make_message(f"<@{BOT_ID}> delete {URL}")))
    delete.assert_not_called()
    assert manager.channel.send.call_args.args[0] == dm.NO_DELETE_MESSAGE


def test_yank_command_queues_and_edits_its_own_reply(manager, tmp_path):
    interaction = make_interaction()
    run(manager, manager._on_yank_command(interaction, f"<{URL}>"))
    interaction.response.defer.assert_awaited_once()
    ctx = manager._request_queue.get_nowait().reply_context

    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    assert ctx.send("working") is True
    assert ctx.send("x" * 3000, [str(video)]) is True
    final = interaction.edit_original_response.call_args.kwargs
    assert len(final["content"]) == 2000
    assert len(final["attachments"]) == 1
    manager.channel.send.assert_not_called()


@pytest.mark.parametrize("user_id, url, reply", [
    (STRANGER_ID, URL, dm.NOT_ALLOWED_MESSAGE),
    (USER_ID, "not a link", dm.ONE_URL_MESSAGE),
    (USER_ID, f"{URL} {URL}2", dm.ONE_URL_MESSAGE),
])
def test_yank_command_refusals_are_private(manager, user_id, url, reply):
    interaction = make_interaction(user_id)
    run(manager, manager._on_yank_command(interaction, url))
    interaction.response.send_message.assert_awaited_once_with(reply, ephemeral=True)
    assert manager._request_queue.empty()


@pytest.mark.parametrize("expired, error", [(True, None), (False, http_error(401, 50027))])
def test_expired_yank_command_falls_back_to_the_channel(manager, expired, error):
    interaction = make_interaction(expired=expired)
    interaction.edit_original_response.side_effect = error
    assert manager.send(dm.InteractionTarget(interaction, CHANNEL_ID), "done") is True
    manager.channel.send.assert_awaited_once()


@pytest.mark.parametrize("error, outcome", [
    (http_error(413), UploadTooLargeError),
    (http_error(400, 40005), UploadTooLargeError),
    (http_error(403, 50013), discord.HTTPException),
    (http_error(503), False),
    (ConnectionResetError(), False),
])
def test_upload_failures(manager, tmp_path, error, outcome):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    manager.channel.send.side_effect = error
    target = dm.ChannelTarget(CHANNEL_ID)
    if outcome is False:
        assert manager.send(target, "m", [str(video)]) is False
    else:
        with pytest.raises(outcome):
            manager.send(target, "m", [str(video)])
    assert manager.send(target, "text only") is False


def test_long_text_is_split_and_links_have_no_preview(manager):
    assert manager.send(dm.ChannelTarget(CHANNEL_ID), f"{URL}\n" + "line\n" * 600) is True
    chunks = [call.args[0] for call in manager.channel.send.call_args_list]
    assert len(chunks) == 2 and all(len(c) <= 2000 for c in chunks)
    assert chunks[0].startswith(f"<{URL}>\n")


def test_bad_allowlist_entries_are_skipped():
    assert dm.parse_ids("42, kyler,,7 ", "SETTING") == {42, 7}


@pytest.mark.parametrize("error, setting", [
    (discord.LoginFailure("bad"), "DISCORD_BOT_TOKEN"),
    (discord.PrivilegedIntentsRequired(None), "DISCORD_MESSAGE_CONTENT"),
])
def test_setup_mistakes_stop_only_discord(caplog, error, setting):
    shutdown = threading.Event()
    m = dm.DiscordManager("secret-token", "42", "", True, queue.Queue(), shutdown, {}, threading.Lock())
    client = MagicMock()
    client.__aenter__ = AsyncMock()
    client.__aexit__ = AsyncMock(return_value=False)
    client.start = AsyncMock(side_effect=error)
    m._build_client = lambda: client
    with caplog.at_level(logging.INFO):
        asyncio.run(m._run())
    assert setting in caplog.text
    assert "secret-token" not in caplog.text
    assert not shutdown.is_set()


def test_yank_command_works_in_servers_and_private_chats():
    m = dm.DiscordManager("t", "42", "", False, queue.Queue(), threading.Event(), {}, threading.Lock())

    async def payload():
        client = m._build_client()
        assert not client.intents.message_content
        return client._connection._command_tree.get_command("yank").to_dict(client._connection._command_tree)

    data = asyncio.run(payload())
    assert sorted(data["contexts"]) == [0, 1, 2]
    assert sorted(data["integration_types"]) == [0, 1]


@pytest.mark.parametrize("command", ["about", "version"])
def test_mentioned_version_aliases_reply_in_discord(manager, monkeypatch, command):
    monkeypatch.setattr("version_info.version_reply", lambda: "Al YankoVid test build")
    run(manager, manager._on_message(make_message(f"<@{BOT_ID}> {command}")))
    assert manager.channel.send.call_args.args[0] == "Al YankoVid test build"
    assert manager._request_queue.empty()

    manager.channel.send.reset_mock()
    run(manager, manager._on_message(make_message(command)))
    manager.channel.send.assert_not_called()
