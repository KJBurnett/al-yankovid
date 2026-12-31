import asyncio
import json
import queue
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
import requests

import backlog
import bot
import commands
import discord_manager
import personality
import rocket_chat_manager
from transports import RocketChatReplyContext

URL = "https://example.com/v"
HOUR = 3600


@pytest.fixture(autouse=True)
def joke(monkeypatch):
    monkeypatch.setattr(personality, "AL_BACK_ONLINE_QUIPS", ["I'M ALIVE!"])


def restart(monkeypatch, store):
    """Load what the store saved, as a new process would."""
    new = backlog.BacklogStore(store._path)
    monkeypatch.setattr(backlog, "store", new)
    return new


def was_online(store, service, ago=HOUR):
    then = time.time() - ago
    store._services[service] = {"first": then - 24 * HOUR, "last": then}


def rc_context(manager, room="room", message_id=None):
    return RocketChatReplyContext(manager, room, "kyler", "uid", message_id=message_id)


def drain(q):
    return [q.get_nowait() for _ in range(q.qsize())]


# ---------------------------------------------------------------------------
# Store and announcement
# ---------------------------------------------------------------------------

def test_only_unfinished_requests_survive_a_restart(monkeypatch, backlog_store):
    done, waiting = backlog_store.accept(rc_context(None), [URL + "1", URL + "2"])
    backlog_store.finish(done.job_id)
    store = restart(monkeypatch, backlog_store)

    assert store.take_interrupted("discord", lambda e: None) == []
    [req] = store.take_interrupted("rocketchat", lambda e: e["chat_id"])
    assert (req.url, req.reply_context, req.job_id) == (URL + "2", "room", waiting.job_id)
    assert store.take_interrupted("rocketchat", lambda e: None) == []


def test_request_that_keeps_stopping_the_bot_is_dropped(monkeypatch, backlog_store):
    [req] = backlog_store.accept(rc_context(None), [URL])
    for _ in range(backlog.MAX_STARTS):
        backlog_store.mark_started(req.job_id)
    assert restart(monkeypatch, backlog_store).take_interrupted("rocketchat", lambda e: None) == []
    assert restart(monkeypatch, backlog_store)._pending == {}


def test_a_message_is_accepted_once_unless_its_urls_change(monkeypatch, backlog_store):
    ctx = rc_context(None, message_id="m1")
    assert backlog_store.accept(ctx, [URL])
    store = restart(monkeypatch, backlog_store)
    assert store.accept(ctx, [URL]) == []
    assert store.accept(ctx, [URL + "2"])


def test_damaged_file_starts_empty(tmp_path):
    path = tmp_path / "b.json"
    path.write_text("{oops")
    assert backlog.BacklogStore(str(path)).missed_since("discord") is None


def test_missed_time_overlaps_but_never_predates_the_first_start(backlog_store):
    backlog_store._services["x"] = {"first": 1000, "last": 1100}
    assert backlog_store.missed_since("x") == 1000
    backlog_store._services["x"]["last"] = 9000
    assert backlog_store.missed_since("x") == 9000 - backlog.OVERLAP_SECONDS


def test_each_chat_with_a_backlog_gets_one_announcement(backlog_store):
    manager, q, batches = MagicMock(), queue.Queue(), {}
    reqs = backlog_store.accept(rc_context(manager, "a", "1"), [URL + "1", URL + "2"])
    reqs += backlog_store.accept(rc_context(manager, "a", "2"), [URL + "1"])
    reqs += backlog_store.accept(rc_context(manager, "b", "3"), [URL + "3"])
    commands.queue_backlog(reqs, q, batches, threading.Lock())

    (room_a, text_a, _), (room_b, text_b, _) = [c.args for c in manager.send.call_args_list]
    assert (room_a, room_b) == ("a", "b")
    assert text_a.startswith("I'M ALIVE!") and "2 links" in text_a
    assert text_a.count(URL + "1") == 1 and URL + "2" in text_a and URL + "3" not in text_a
    assert URL + "3" in text_b
    queued = drain(q)
    assert [r.url for r in queued] == [URL + "1", URL + "2", URL + "3"]
    assert queued[0].batch_id == queued[1].batch_id in batches and queued[2].batch_id is None
    assert len(backlog_store._pending) == 3


def test_empty_backlog_is_silent_and_failed_announcement_still_yanks(backlog_store):
    manager, q = MagicMock(), queue.Queue()
    commands.queue_backlog([], q, {}, threading.Lock())
    manager.send.assert_not_called()
    assert q.empty()

    manager.send.side_effect = RuntimeError("down")
    commands.queue_backlog(backlog_store.accept(rc_context(manager), [URL]), q, {}, threading.Lock())
    assert q.qsize() == 1


@pytest.mark.parametrize("stopping, kept", [(False, 0), (True, 1)])
def test_failed_yank_is_kept_only_when_the_bot_is_stopping(monkeypatch, backlog_store, stopping, kept):
    [req] = backlog_store.accept(rc_context(MagicMock(max_upload_mb=100)), [URL])
    event = threading.Event()
    monkeypatch.setattr(bot, "shutdown_event", event)
    monkeypatch.setattr(bot.stats_manager, "log_failure", lambda *a, **k: None)

    def process_video(*args, **kwargs):
        if stopping:
            event.set()
        raise RuntimeError("killed")
    monkeypatch.setattr(bot.video_handler, "process_video", process_video)
    bot.handle_video_request(req)
    assert len(backlog_store._pending) == kept


# ---------------------------------------------------------------------------
# Signal
# ---------------------------------------------------------------------------

def signal_line(text, sent_at, group="g"):
    ms = int(sent_at * 1000)
    data = {"message": text}
    if group:
        data["groupInfo"] = {"groupId": group}
    return json.dumps({"method": "receive", "params": {"envelope": {
        "source": "u1", "timestamp": ms, "serverReceivedTimestamp": ms, "dataMessage": data}}})


def test_signal_holds_missed_requests_until_quiet(monkeypatch, fake_process, backlog_store):
    q = queue.Queue()
    collector = backlog.SignalCollector()
    monkeypatch.setattr(bot, "request_queue", q)
    monkeypatch.setattr(bot, "signal_backlog", collector)
    clock = [100.0]
    monkeypatch.setattr(backlog.time, "monotonic", lambda: clock[0])
    collector.begin_session()
    now = collector.connected_at

    for _ in range(2):  # signal-cli may deliver a message again
        bot.process_incoming_message(signal_line(f"Yank {URL}", now - HOUR), fake_process)
    bot.process_incoming_message(signal_line(f"look: {URL}", now - HOUR + 1), fake_process)
    assert q.empty() and collector.take_ready() == []

    bot.process_incoming_message(signal_line(f"Yank {URL}live", now + 1), fake_process)
    assert [r.url for r in drain(q)] == [URL + "live"]

    clock[0] += collector.STARTUP_SECONDS
    [req] = collector.take_ready()
    assert (req.url, req.reply_context.group_id) == (URL, "g")
    assert collector.take_ready() == []


@pytest.mark.parametrize("group, target", [("g=:1", {"groupId": "g=:1"}), (None, {"recipient": "u1"})])
def test_signal_chat_survives_a_restart(monkeypatch, fake_process, backlog_store, group, target):
    monkeypatch.setattr(bot, "request_queue", queue.Queue())
    bot.process_incoming_message(signal_line(f"Yank {URL}", time.time() + 5, group), fake_process)
    [req] = restart(monkeypatch, backlog_store).take_interrupted(
        "signal", lambda e: bot._saved_signal_context(e, fake_process))
    req.reply_context.send("hi")
    assert target.items() <= json.loads(fake_process.stdin.getvalue())["params"].items()


def test_run_signal_announces_interrupted_requests(monkeypatch, fake_process, backlog_store):
    monkeypatch.setattr(bot, "request_queue", queue.Queue())
    bot.process_incoming_message(signal_line(f"Yank {URL}", time.time() + 5), fake_process)
    restart(monkeypatch, backlog_store)

    q, event = queue.Queue(), threading.Event()
    collector = backlog.SignalCollector()
    collector.STARTUP_SECONDS = collector.QUIET_SECONDS = 0
    monkeypatch.setattr(bot, "request_queue", q)
    monkeypatch.setattr(bot, "signal_backlog", collector)
    monkeypatch.setattr(bot, "shutdown_event", event)
    monkeypatch.setattr(bot.signal_manager, "run_signal_daemon", lambda: fake_process)
    monkeypatch.setattr(bot.time, "sleep", lambda s: event.set())
    # An open pipe with nothing to read yet
    fake_process.stdout = SimpleNamespace(readline=lambda: event.wait(5) and "")
    fake_process.terminate = lambda: None
    bot.run_signal()
    assert "I'M ALIVE!" in fake_process.stdin.getvalue()
    assert q.get_nowait().url == URL


# ---------------------------------------------------------------------------
# Rocket.Chat
# ---------------------------------------------------------------------------

def iso(ts):
    return rocket_chat_manager._iso(ts)


def rc_message(message_id, text, ago=60, user="uid"):
    return {"_id": message_id, "rid": "room", "msg": text, "ts": iso(time.time() - ago),
            "u": {"_id": user, "username": "kyler"}}


def http_error(status):
    return requests.HTTPError(str(status), response=SimpleNamespace(status_code=status))


@pytest.fixture
def rc(monkeypatch):
    m = rocket_chat_manager.RocketChatManager("https://rc", "al", "p", "al", queue.Queue(),
                                              threading.Event(), {}, threading.Lock())
    m._user_id = "bot"
    m.sent, m.calls, m.messages, m.errors = [], [], [], []
    m.send = lambda room, text, attachments=None: m.sent.append((room, text))

    def get(path, params=None):
        m.calls.append((path, params))
        if m.errors and "syncMessages" in path:
            raise m.errors.pop(0)
        body = {"update": [{"_id": "room", "t": "c"}]} if "rooms.get" in path \
            else {"result": {"updated": m.messages}}
        return SimpleNamespace(json=lambda: body)
    m._authed_get = get
    monkeypatch.setattr(rocket_chat_manager, "CATCH_UP_RETRY_SECONDS", 0)
    return m


def catch_up(m):
    done = threading.Event()
    m._catch_up(done)
    return done.is_set()


def test_rocket_chat_first_start_reads_no_history(rc):
    assert catch_up(rc)
    assert rc.calls == [] and rc.sent == []


def test_rocket_chat_finds_missed_requests(rc, backlog_store):
    was_online(backlog_store, "rocketchat")
    rc.messages = [
        rc_message("2", f"Yank {URL}2", ago=30),
        rc_message("1", f"Yank {URL}1"),
        rc_message("3", f"just a link {URL}3"),
        rc_message("4", f"Yank {URL}4", ago=2 * HOUR),  # old, only edited since
        rc_message("5", f"Yank {URL}5", user="bot"),
    ]
    assert catch_up(rc)
    assert [r.url for r in drain(rc._request_queue)] == [URL + "1", URL + "2"]
    [(room, text)] = rc.sent
    assert room == "room" and text.startswith("I'M ALIVE!")

    # The same messages again, live or from another scan, change nothing.
    rc._on_message({**rc.messages[0], "t": "c"}, "")
    assert catch_up(rc)
    assert rc._request_queue.empty() and len(rc.sent) == 1


def test_rocket_chat_is_silent_without_missed_requests(rc, backlog_store):
    was_online(backlog_store, "rocketchat")
    rc.messages = [rc_message("1", "where is Al?"), rc_message("2", URL)]
    assert catch_up(rc)
    assert rc.sent == [] and rc._request_queue.empty()


@pytest.mark.parametrize("errors, caught_up, found", [
    ([429, 429], True, 1),        # rate limited: waits
    ([403], True, 0),             # refused: skips the room
    ([500, 500, 500], False, 0),  # broken: looks again at the next connection
])
def test_rocket_chat_history_errors(rc, monkeypatch, backlog_store, errors, caught_up, found):
    backlog_store.accept(rc_context(rc), [URL + "interrupted"])
    store = restart(monkeypatch, backlog_store)
    was_online(store, "rocketchat")
    rc.messages = [rc_message("1", f"Yank {URL}")]
    rc.errors = [http_error(s) for s in errors]
    assert catch_up(rc) is caught_up
    assert len(drain(rc._request_queue)) == 1 + found
    assert len(rc.sent) == 1


def test_rocket_chat_catches_up_once_subscribed_then_marks_online(rc, monkeypatch, backlog_store):
    import websocket
    started = threading.Event()

    def fake_catch_up(caught_up):
        caught_up.set()
        started.set()
    monkeypatch.setattr(rc, "_catch_up", fake_catch_up)

    class App:
        def __init__(self, url, on_message, **kwargs):
            self.on_message, self.sent = on_message, []

        def send(self, raw):
            self.sent.append(json.loads(raw))

        def run_forever(self):
            self.on_message(self, json.dumps({"msg": "connected"}))
            self.on_message(self, json.dumps({"msg": "result", "id": self.sent[-1]["id"]}))
            sub = self.sent[-1]
            assert sub["msg"] == "sub" and not started.is_set()
            self.on_message(self, json.dumps({"msg": "ready", "subs": [sub["id"]]}))
            assert started.wait(5)
            assert backlog_store.missed_since("rocketchat") is None
            self.on_message(self, json.dumps({"msg": "pong"}))
            assert backlog_store.missed_since("rocketchat") is not None
    monkeypatch.setattr(websocket, "WebSocketApp", App)
    assert rc._run_ws_session() is True


# ---------------------------------------------------------------------------
# Discord
# ---------------------------------------------------------------------------

def snowflake(ago):
    return discord.utils.time_snowflake(discord.utils.utcnow() - discord.utils.datetime.timedelta(seconds=ago))


class Channel:
    def __init__(self, channel_id, contents=(), last_ago=60, error=None):
        self.id, self.guild, self.error = channel_id, None, error
        self.last_message_id = snowflake(last_ago)
        self.reads = 0
        self.messages = [
            SimpleNamespace(id=channel_id * 100 + i, content=c, guild=None, webhook_id=None, channel=self,
                            author=SimpleNamespace(id=42, name="kyler", bot=False))
            for i, c in enumerate(contents)]

    async def history(self, after, limit, oldest_first):
        self.reads += 1
        for message in self.messages:
            yield message
        if self.error:
            raise self.error


def forbidden():
    return discord.Forbidden(MagicMock(status=403, reason=""), {"code": 50001, "message": "no"})


def make_discord(channels, dm):
    m = discord_manager.DiscordManager("t", "42", "", True, queue.Queue(), threading.Event(), {}, threading.Lock())
    guild = SimpleNamespace(id=1, filesize_limit=50 * 1024 * 1024, self_role=None, text_channels=channels,
                            voice_channels=[], stage_channels=[], threads=[])
    for channel in channels:
        channel.guild = guild
        for message in channel.messages:
            message.guild = guild
    m._client = SimpleNamespace(user=SimpleNamespace(id=999), guilds=[guild],
                                get_channel=lambda i: next((c for c in channels if c.id == i), None),
                                create_dm=AsyncMock(return_value=dm))
    m.sent = []
    m.send = lambda target, text, attachments=None: m.sent.append((target.channel_id, text))
    return m


def test_discord_finds_missed_requests(backlog_store):
    was_online(backlog_store, "discord")
    busy = Channel(1, [f"Yank {URL}1", f"look {URL}2"])
    idle = Channel(2, [f"Yank {URL}old"], last_ago=2 * HOUR)
    locked = Channel(3, error=forbidden())
    m = make_discord([busy, idle, locked], dm=Channel(4, [URL + "dm"]))
    asyncio.run(m._catch_up())

    assert [(r.url, r.reply_context.chat_id) for r in drain(m._request_queue)] == [
        (URL + "1", "1"), (URL + "dm", "4")]
    assert [chat for chat, _ in m.sent] == [1, 4]
    assert idle.reads == 0
    assert m._caught_up

    asyncio.run(m._on_message(busy.messages[0]))
    assert m._request_queue.empty()


def test_discord_resumes_interrupted_requests_in_one_message(monkeypatch, backlog_store):
    channel = Channel(1, [f"Yank {URL}missed"], error=ConnectionResetError())
    m = make_discord([channel], dm=Channel(4))
    ctx = m._context(discord_manager.ChannelTarget(1), SimpleNamespace(id=42, name="kyler"), 20)
    backlog_store.accept(ctx, [URL])
    was_online(restart(monkeypatch, backlog_store), "discord")
    asyncio.run(m._catch_up())

    # Even though reading the history broke off, nothing found so far is lost.
    queued = drain(m._request_queue)
    assert [r.url for r in queued] == [URL, URL + "missed"]
    assert queued[0].reply_context.upload_limit_mb() == 50
    assert len(m.sent) == 1
    assert not m._caught_up


def test_discord_is_silent_on_first_start_and_without_missed_requests(backlog_store):
    channel = Channel(1, [f"Yank {URL}"])
    m = make_discord([channel], dm=Channel(4))
    asyncio.run(m._catch_up())
    assert channel.reads == 0 and m._caught_up

    was_online(backlog_store, "discord")
    m = make_discord([Channel(1, ["hi Al"])], dm=Channel(4))
    asyncio.run(m._catch_up())
    assert m.sent == [] and m._request_queue.empty()


def test_discord_marks_online_only_while_connected_and_caught_up(monkeypatch, backlog_store):
    m = make_discord([], dm=Channel(4))
    monkeypatch.setattr(discord_manager, "HEARTBEAT_SECONDS", 0)

    async def beat(connected, caught_up):
        m._connected, m._caught_up = connected, caught_up
        closed = iter([False, True])
        await m._heartbeat(SimpleNamespace(is_closed=lambda: next(closed)))
        return backlog_store.missed_since("discord") is not None

    async def scenario():
        return [await beat(False, True), await beat(True, False), await beat(True, True)]
    assert asyncio.run(scenario()) == [False, False, True]


def test_discord_connection_events_track_the_connection():
    async def scenario():
        m = make_discord([], dm=Channel(4))
        client = m._build_client()
        m._catch_up = AsyncMock()
        m._connected = True
        await client.on_disconnect()
        dropped = m._connected
        await client.on_resumed()
        return dropped, m._connected, m._catch_up.await_count
    assert asyncio.run(scenario()) == (False, True, 0)
