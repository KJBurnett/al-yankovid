"""Remember Yank requests across downtime, and catch up on them afterwards.

A backlog has two sources: requests that were accepted but not finished when the
bot stopped, and messages people sent while it was offline. Both are only known
per chat service, so each front-end collects its own and hands it to
commands.queue_backlog.
"""
import hashlib
import json
import logging
import os
import threading
import time
import uuid

import config
from transports import YankRequest

logger = logging.getLogger("AlYankoVid.Backlog")

# Look back a little further than the last sign of life: a dead connection is
# noticed late, and clocks differ. Handled messages are remembered, so the
# overlap never Yanks anything twice.
OVERLAP_SECONDS = 300
ONLINE_SAVE_SECONDS = 30
HANDLED_KEEP_SECONDS = 24 * 3600
# A request that was being worked on this many times when the bot stopped is
# probably what stops it.
MAX_STARTS = 3


class BacklogStore:
    def __init__(self, path):
        self._path = path
        self._lock = threading.RLock()
        data = self._load()
        self._pending = data.get("pending", {})    # job id -> request details
        self._services = data.get("services", {})  # service -> first/last time online
        self._handled = data.get("handled", {})    # service -> {message key: time}
        self._interrupted = dict(self._pending)    # left over from the previous run

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            logger.error(f"Could not read the backlog, starting with an empty one: {e}")
            return {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp_path = self._path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"pending": self._pending, "services": self._services,
                           "handled": self._handled}, f, indent=2)
            os.replace(tmp_path, self._path)
        except OSError as e:
            logger.error(f"Could not save the backlog: {e}")

    # ------------------------------------------------------------------
    # Requests
    # ------------------------------------------------------------------

    def accept(self, ctx, urls):
        """Record a Yank message and return its requests, or [] if it was already handled."""
        now = time.time()
        with self._lock:
            if ctx.message_id is not None:
                digest = hashlib.sha256(" ".join(urls).encode()).hexdigest()[:16]
                key = f"{ctx.message_id}:{digest}"  # an edited message may ask for a new URL
                handled = self._handled.setdefault(ctx.service, {})
                if key in handled:
                    return []
                handled[key] = now
                self._prune_handled(ctx.service, now)
            requests = []
            for url in urls:
                job_id = str(uuid.uuid4())
                self._pending[job_id] = {
                    "service": ctx.service, "chat_id": ctx.chat_id, "user_id": ctx.user_id,
                    "source_id": ctx.source_id, "url": url, "starts": 0,
                }
                requests.append(YankRequest(url=url, user_id=ctx.user_id, batch_id=None,
                                            reply_context=ctx, job_id=job_id))
            self._save()
            return requests

    def _prune_handled(self, service, now):
        # Nothing older than the last time online is ever looked at again.
        cutoff = self._services.get(service, {}).get("last", now) - HANDLED_KEEP_SECONDS
        self._handled[service] = {k: t for k, t in self._handled[service].items() if t >= cutoff}

    def mark_started(self, job_id):
        with self._lock:
            if job_id in self._pending:
                self._pending[job_id]["starts"] += 1
                self._save()

    def finish(self, job_id):
        with self._lock:
            if self._pending.pop(job_id, None) is not None:
                self._save()

    def take_interrupted(self, service, make_context):
        """Return the service's requests left over from the previous run. Only the first call finds any.

        make_context(entry) builds the reply context for one saved request.
        """
        requests = []
        with self._lock:
            for job_id, entry in list(self._interrupted.items()):
                if entry["service"] != service:
                    continue
                del self._interrupted[job_id]
                if entry["starts"] >= MAX_STARTS:
                    logger.error(f"Dropping {entry['url']}: the bot stopped {entry['starts']} times "
                                 "while working on it.")
                    self.finish(job_id)
                    continue
                requests.append(YankRequest(url=entry["url"], user_id=entry["user_id"], batch_id=None,
                                            reply_context=make_context(entry), job_id=job_id))
        return requests

    # ------------------------------------------------------------------
    # Time online
    # ------------------------------------------------------------------

    def mark_online(self, service):
        """Note that every message sent to this service until now has been seen."""
        now = time.time()
        with self._lock:
            seen = self._services.get(service)
            if seen is None:
                self._services[service] = {"first": now, "last": now}
            elif now - seen["last"] >= ONLINE_SAVE_SECONDS:
                seen["last"] = now
            else:
                return
            self._save()

    def missed_since(self, service):
        """The time from which messages may have been missed, or None if never online before."""
        with self._lock:
            seen = self._services.get(service)
            return max(seen["first"], seen["last"] - OVERLAP_SECONDS) if seen else None


class SignalCollector:
    """Holds back Signal requests sent while offline until Signal has delivered them all.

    signal-cli hands over missed messages one by one after connecting, without
    saying when it is done, so they count as complete after a quiet moment.
    """
    STARTUP_SECONDS = 30
    QUIET_SECONDS = 10

    def __init__(self):
        self._lock = threading.Lock()
        self._requests = []
        self._due = 0
        self.connected_at = 0

    def begin_session(self):
        with self._lock:
            self.connected_at = time.time()
            self._due = time.monotonic() + self.STARTUP_SECONDS

    def add(self, requests):
        with self._lock:
            self._requests += requests
            self._due = max(self._due, time.monotonic() + self.QUIET_SECONDS)

    def take_ready(self):
        with self._lock:
            if not self._requests or time.monotonic() < self._due:
                return []
            requests, self._requests = self._requests, []
            return requests


store = BacklogStore(config.BACKLOG_FILE)
