"""Daily log files that expire after a rolling retention window."""
import datetime
import logging
import os
import re
import time

RETENTION_DAYS = 30
_LOG_NAME = re.compile(r"^alyankovid_\d{8}_\d{6}\.log$")


def prune_logs(logs_dir, retention_days=RETENTION_DAYS, now=None):
    """Delete bot log files last written more than retention_days ago."""
    cutoff = (time.time() if now is None else now) - retention_days * 86400
    for name in os.listdir(logs_dir):
        if not _LOG_NAME.match(name):
            continue
        path = os.path.join(logs_dir, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass  # Never let cleanup stop the bot from logging.


class DailyLogHandler(logging.FileHandler):
    """Write to a new file each day and prune expired ones."""

    def __init__(self, logs_dir):
        self.logs_dir = logs_dir
        now = datetime.datetime.now()
        self._day = now.date()
        super().__init__(self._path(now), encoding="utf-8")
        prune_logs(logs_dir)

    def _path(self, now):
        return os.path.join(self.logs_dir, f"alyankovid_{now:%Y%m%d_%H%M%S}.log")

    def emit(self, record):
        now = datetime.datetime.now()
        if now.date() != self._day:
            self._day = now.date()
            self.close()
            self.baseFilename = os.path.abspath(self._path(now))
            self.stream = self._open()
            prune_logs(self.logs_dir)
        super().emit(record)
