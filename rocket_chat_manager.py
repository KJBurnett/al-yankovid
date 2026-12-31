import datetime
import json
import logging
import mimetypes
import threading
import time
import uuid
import os

import requests

import backlog
import commands
from transports import RocketChatReplyContext, parse_command

logger = logging.getLogger("AlYankoVid.RocketChat")

# Rocket.Chat allows 10 calls per endpoint per minute by default.
CATCH_UP_ATTEMPTS = 3
CATCH_UP_RETRY_SECONDS = 60


def _iso(timestamp):
    moment = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _timestamp(rc_msg):
    """When a message from the REST API was sent, in epoch seconds."""
    return datetime.datetime.fromisoformat(rc_msg["ts"].replace("Z", "+00:00")).timestamp()


def _is_refusal(error):
    """True for errors that asking again will not fix."""
    status = getattr(error.response, "status_code", None)
    return status is not None and 400 <= status < 500 and status != 429


class RocketChatManager:
    def __init__(self, url, username, password, bot_username,
                 request_queue, shutdown_event, batch_state, batch_state_lock):
        self._base_url = url.rstrip('/')
        self._username = username
        self._password = password
        self.bot_username = bot_username
        self._request_queue = request_queue
        self._shutdown_event = shutdown_event
        self._batch_state = batch_state
        self._batch_state_lock = batch_state_lock

        self._auth_token = None
        self._user_id = None   # RC immutable _id of the bot account
        self.max_upload_mb = 100
        self._room_type_cache = {}
        self._catch_up_lock = threading.Lock()

        self._thread = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self):
        self._login()
        self._fetch_max_upload()
        self._thread = threading.Thread(target=self._ws_loop, daemon=True, name="rc-ws-loop")
        self._thread.start()

    def stop(self):
        # WebSocket loop exits when _shutdown_event is set; nothing extra needed.
        pass

    def send(self, room_id, message, attachments=None):
        if attachments:
            self._upload_file(room_id, attachments[0], msg=message)
        else:
            self._post_message(room_id, message)

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    def _login(self):
        resp = requests.post(
            f"{self._base_url}/api/v1/login",
            json={"user": self._username, "password": self._password},
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json().get("data", {})
        self._auth_token = data["authToken"]
        self._user_id = data["userId"]
        logger.info(f"Rocket.Chat login OK (userId={self._user_id})")

    def _headers(self):
        return {
            "X-Auth-Token": self._auth_token,
            "X-User-Id": self._user_id,
        }

    def _authed_get(self, path, **kwargs):
        resp = requests.get(f"{self._base_url}{path}", headers=self._headers(), timeout=15, **kwargs)
        if resp.status_code == 401:
            logger.warning("RC 401 — re-logging in and retrying GET")
            self._login()
            resp = requests.get(f"{self._base_url}{path}", headers=self._headers(), timeout=15, **kwargs)
        resp.raise_for_status()
        return resp

    def _authed_post(self, path, **kwargs):
        resp = requests.post(f"{self._base_url}{path}", headers=self._headers(), timeout=30, **kwargs)
        if resp.status_code == 401:
            logger.warning("RC 401 — re-logging in and retrying POST")
            self._login()
            resp = requests.post(f"{self._base_url}{path}", headers=self._headers(), timeout=30, **kwargs)
        resp.raise_for_status()
        return resp

    # ------------------------------------------------------------------
    # Settings / config
    # ------------------------------------------------------------------

    def _fetch_max_upload(self):
        try:
            # /settings/:id needs an admin permission; the public list does not.
            resp = self._authed_get("/api/v1/settings.public?_id=FileUpload_MaxFileSize")
            value = next(
                (s.get("value") for s in resp.json().get("settings", [])
                 if s.get("_id") == "FileUpload_MaxFileSize"),
                None,
            )
            if value and int(value) > 0:
                self.max_upload_mb = int(int(value) / (1024 * 1024))
                logger.info(f"Max upload size from RC: {self.max_upload_mb} MB")
            else:
                logger.info("RC max upload size null/zero — using fallback 100 MB")
        except Exception as e:
            logger.warning(f"Could not fetch RC FileUpload_MaxFileSize: {e} — using fallback 100 MB")

    def _room_type(self, rid):
        """Resolve a room's type ('d'/'c'/'p') via rooms.info, cached per rid.

        stream-room-messages does not include the room type, so DM detection
        needs this out-of-band lookup. Only successful (non-empty) results are
        cached so transient failures are retried.
        """
        if not rid:
            return ""
        cached = self._room_type_cache.get(rid)
        if cached:
            return cached
        try:
            resp = self._authed_get(f"/api/v1/rooms.info?roomId={rid}")
            t = (resp.json().get("room", {}) or {}).get("t", "") or ""
        except Exception as e:
            logger.warning(f"Could not resolve RC room type for {rid}: {e}")
            t = ""
        if t:
            self._room_type_cache[rid] = t
        return t

    # ------------------------------------------------------------------
    # WebSocket / DDP loop
    # ------------------------------------------------------------------

    def _ws_loop(self):
        attempt = 0
        while not self._shutdown_event.is_set():
            session_start = time.monotonic()
            logged_in = False
            try:
                logged_in = self._run_ws_session()
            except Exception as e:
                logger.warning(f"RC WebSocket error: {e}")

            if self._shutdown_event.is_set():
                break

            # run_forever() returns *normally* on connection-refused, DNS
            # failure, clean server close, and WS login rejection — so backoff
            # must be applied here, not only in the except branch, or we spin a
            # hot reconnect loop. Only reset backoff after a session that stayed
            # logged in for a while (a genuinely healthy connection).
            connected_seconds = time.monotonic() - session_start
            if logged_in and connected_seconds >= 30:
                attempt = 0
            else:
                attempt = min(attempt + 1, 6)  # cap so delay tops out at 60s

            # A failed WS login usually means the resume token is stale; refresh
            # it via REST before the next attempt (the WS path never does this
            # on its own, unlike _authed_get/_authed_post).
            if not logged_in:
                try:
                    self._login()
                except Exception as e:
                    logger.warning(f"RC re-login during reconnect failed: {e}")

            delay = min(60, 2 ** attempt)
            logger.info(
                f"RC WebSocket session ended (logged_in={logged_in}, "
                f"up={connected_seconds:.0f}s). Reconnecting in {delay}s (attempt {attempt})"
            )
            self._shutdown_event.wait(delay)

    def _run_ws_session(self):
        import websocket  # websocket-client

        ws_url = self._base_url.replace("https://", "wss://").replace("http://", "ws://") + "/websocket"
        logger.info(f"Connecting RC WebSocket: {ws_url}")

        connected_event = threading.Event()
        login_event = threading.Event()
        caught_up = threading.Event()
        sub_id = str(uuid.uuid4())[:8]
        login_id = str(uuid.uuid4())[:8]
        connect_id = str(uuid.uuid4())[:8]
        msg_counter = [0]

        def _send(ws, payload):
            ws.send(json.dumps(payload))

        def on_open(ws):
            _send(ws, {"msg": "connect", "version": "1", "support": ["1", "pre2", "pre1"]})

        def on_message(ws, raw):
            try:
                msg = json.loads(raw)
            except Exception:
                return

            kind = msg.get("msg")

            if caught_up.is_set():
                # Any frame, including the keepalive's pong, proves the connection works.
                backlog.store.mark_online("rocketchat")

            if kind == "ready" and sub_id in (msg.get("subs") or []):
                # New messages now arrive live, so everything before this point can be fetched.
                threading.Thread(target=self._catch_up, args=(caught_up,), daemon=True,
                                 name="rc-catch-up").start()
                return

            if kind == "connected":
                connected_event.set()
                _send(ws, {
                    "msg": "method",
                    "method": "login",
                    "id": login_id,
                    "params": [{"resume": self._auth_token}],
                })
                return

            if kind == "result" and msg.get("id") == login_id:
                if "error" in msg:
                    logger.error(f"RC WS login failed: {msg['error']}")
                    ws.close()
                    return
                login_event.set()
                _send(ws, {
                    "msg": "sub",
                    "id": sub_id,
                    "name": "stream-room-messages",
                    "params": ["__my_messages__", False],
                })
                return

            if kind == "ping":
                _send(ws, {"msg": "pong"})
                return

            if kind == "changed" and msg.get("collection") == "stream-room-messages":
                try:
                    fields = msg.get("fields", {})
                    args = fields.get("args", [])
                    if args:
                        room_type = fields.get("eventName", "")
                        self._on_message(args[0], room_type)
                except Exception as e:
                    logger.error(f"RC _on_message error: {e}", exc_info=True)

        def on_error(ws, error):
            logger.warning(f"RC WebSocket error: {error}")

        def on_close(ws, close_status_code, close_msg):
            logger.info(f"RC WebSocket closed: {close_status_code} {close_msg}")

        ws = websocket.WebSocketApp(
            ws_url,
            on_open=on_open,
            on_message=on_message,
            on_error=on_error,
            on_close=on_close,
        )

        ping_stop = threading.Event()

        def _keepalive():
            while not ping_stop.is_set() and not self._shutdown_event.is_set():
                ping_stop.wait(25)
                if not ping_stop.is_set():
                    try:
                        ws.send(json.dumps({"msg": "ping"}))
                    except Exception:
                        break

        ping_thread = threading.Thread(target=_keepalive, daemon=True)
        ping_thread.start()

        try:
            ws.run_forever()
        finally:
            ping_stop.set()

        return login_event.is_set()

    # ------------------------------------------------------------------
    # Catching up after downtime
    # ------------------------------------------------------------------

    def _catch_up(self, caught_up):
        """Queue interrupted requests and those sent while offline, then set caught_up."""
        since = backlog.store.missed_since("rocketchat")
        with self._catch_up_lock:
            by_room = {}
            for req in backlog.store.take_interrupted("rocketchat", self._saved_context):
                by_room.setdefault(req.reply_context.room_id, []).append(req)
            try:
                if since is not None:
                    for room in self._rooms_updated_since(since):
                        self._collect_missed(room, since, by_room.setdefault(room["_id"], []))
                        self._queue_backlog(by_room.pop(room["_id"]))
                caught_up.set()
            except Exception as e:
                logger.error(f"Could not check Rocket.Chat for missed messages; "
                             f"trying again at the next connection: {e}")
            finally:
                for room_requests in by_room.values():
                    self._queue_backlog(room_requests)

    def _queue_backlog(self, yank_requests):
        commands.queue_backlog(yank_requests, self._request_queue, self._batch_state, self._batch_state_lock)

    def _saved_context(self, entry):
        return RocketChatReplyContext(manager=self, room_id=entry["chat_id"],
                                      user_id=entry["user_id"], source_id=entry["source_id"])

    def _patient_get(self, path, params):
        """GET that waits out rate limits and brief outages. Other refusals raise at once."""
        for attempt in range(1, CATCH_UP_ATTEMPTS + 1):
            try:
                return self._authed_get(path, params=params).json()
            except requests.RequestException as e:
                if _is_refusal(e) or attempt == CATCH_UP_ATTEMPTS:
                    raise
                logger.info(f"Rocket.Chat catch-up is waiting {CATCH_UP_RETRY_SECONDS}s: {e}")
                if self._shutdown_event.wait(CATCH_UP_RETRY_SECONDS):
                    raise

    def _rooms_updated_since(self, since):
        return self._patient_get("/api/v1/rooms.get", {"updatedSince": _iso(since)}).get("update") or []

    def _collect_missed(self, room, since, collected):
        """Add the room's Yank messages sent after since that were not handled yet."""
        try:
            result = self._patient_get("/api/v1/chat.syncMessages",
                                       {"roomId": room["_id"], "lastUpdate": _iso(since)}).get("result") or {}
        except requests.RequestException as e:
            if not _is_refusal(e):
                raise
            logger.warning(f"Rocket.Chat refused the history of room {room['_id']}; skipping it: {e}")
            return

        # "updated" also lists older messages that were only edited or reacted to.
        messages = [m for m in result.get("updated") or [] if _timestamp(m) >= since]
        for rc_msg in sorted(messages, key=_timestamp):
            parsed = self._parse_message({**rc_msg, "roomType": room.get("t")})
            if parsed and parsed[0][0] == "yank":
                intent, ctx = parsed
                collected += backlog.store.accept(ctx, intent[1])

    # ------------------------------------------------------------------
    # Message handling
    # ------------------------------------------------------------------

    def _on_message(self, rc_msg, event_name):
        parsed = self._parse_message(rc_msg)
        if parsed:
            intent, ctx = parsed
            commands.dispatch(intent, ctx, self._request_queue, self._batch_state, self._batch_state_lock)

    def _parse_message(self, rc_msg):
        """Return (intent, reply context), or None for messages that are not for the bot to read."""
        sender_id = rc_msg.get("u", {}).get("_id", "")
        sender_username = rc_msg.get("u", {}).get("username", "")

        # Ignore own messages and edits by self
        if sender_id == self._user_id:
            return None
        if rc_msg.get("editedBy", {}).get("_id") == self._user_id:
            return None

        rid = rc_msg.get("rid", "")
        text = (rc_msg.get("msg") or "").strip()
        if not text:
            return None

        # Determine room type: 'd' = DM, 'c' = channel, 'p' = private group.
        # stream-room-messages payloads carry *message* fields and usually omit
        # the room's 't' property, so fall back to an out-of-band rooms.info
        # lookup (cached per rid) — otherwise is_dm is always False and bare
        # URLs in a DM would never trigger a yank.
        room_type = rc_msg.get("t") or rc_msg.get("roomType") or self._room_type(rid)
        is_dm = room_type == "d"

        # Mention detection
        mentions = rc_msg.get("mentions") or []
        is_mentioned = any(
            (self._user_id and m.get("_id") == self._user_id)
            or (self.bot_username and m.get("username") == self.bot_username)
            for m in mentions
        )

        logger.info(f"RC message from {sender_username} in {rid} (dm={is_dm}, mentioned={is_mentioned})")

        ctx = RocketChatReplyContext(
            manager=self,
            room_id=rid,
            user_id=sender_username,
            source_id=sender_id,
            message_id=rc_msg.get("_id"),
        )

        intent = parse_command(text, is_mentioned, is_dm, mention_name=self.bot_username)
        return intent, ctx

    # ------------------------------------------------------------------
    # REST helpers
    # ------------------------------------------------------------------

    def _post_message(self, room_id, text):
        chunks = self._chunk_text(text)
        for chunk in chunks:
            self._authed_post("/api/v1/chat.postMessage", json={"roomId": room_id, "text": chunk})

    def _upload_file(self, room_id, file_path, msg=None):
        """Upload a file using the Rocket.Chat 8.0 two-step media flow.

        rooms.upload/:rid was removed in RC 8.0; uploads now go through
        rooms.media/:rid (stores the file, returns a file id) followed by
        rooms.mediaConfirm/:rid/:fileId (publishes it to the room feed with an
        optional message). The file is buffered into memory so a 401 re-login
        retry inside _authed_post can replay the multipart body.
        """
        filename = os.path.basename(file_path)
        with open(file_path, 'rb') as f:
            file_bytes = f.read()

        # requests does NOT set a Content-Type on the file part from the
        # filename — a 2-tuple part defaults to text/plain, so RC 8.0 stores
        # the upload as a generic file instead of a playable video. Send an
        # explicit content-type so RC renders an inline video player.
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"

        media = self._authed_post(
            f"/api/v1/rooms.media/{room_id}",
            files={"file": (filename, file_bytes, content_type)},
        )
        file_id = ((media.json() or {}).get("file") or {}).get("_id")
        if not file_id:
            raise RuntimeError(f"rooms.media returned no file id: {media.text[:200]}")

        # Keep the caption on the file when it fits RC's message length cap;
        # otherwise attach the file with no caption and send the text separately.
        caption = msg or ""
        overflow = None
        if len(caption) > 4000:
            overflow = caption
            caption = ""

        self._authed_post(
            f"/api/v1/rooms.mediaConfirm/{room_id}/{file_id}",
            json={"msg": caption},
        )

        if overflow:
            self._post_message(room_id, overflow)

    @staticmethod
    def _chunk_text(text, max_len=5000):
        if len(text) <= max_len:
            return [text]
        chunks = []
        while text:
            if len(text) <= max_len:
                chunks.append(text)
                break
            split = text.rfind('\n\n', 0, max_len)
            if split == -1:
                split = max_len
            chunks.append(text[:split])
            text = text[split:].lstrip('\n')
        return chunks
