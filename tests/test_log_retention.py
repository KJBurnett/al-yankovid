import datetime
import logging
import os
import time

import log_retention


def _touch(path, age_days):
    path.write_text("x")
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))


def test_prune_removes_only_expired_bot_logs(tmp_path):
    old = tmp_path / "alyankovid_20260101_000000.log"
    recent = tmp_path / "alyankovid_20260201_000000.log"
    other = tmp_path / "notes.log"
    _touch(old, 31)
    _touch(recent, 29)
    _touch(other, 90)

    log_retention.prune_logs(str(tmp_path))

    assert not old.exists()
    assert recent.exists() and other.exists()


def test_handler_starts_new_file_each_day_and_prunes(tmp_path, monkeypatch):
    clock = [datetime.datetime(2026, 12, 8, 23, 59, 0)]

    class _Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(log_retention.datetime, "datetime", _Clock)
    handler = log_retention.DailyLogHandler(str(tmp_path))
    record = logging.makeLogRecord({"msg": "first"})
    handler.emit(record)
    expired = tmp_path / "alyankovid_20260101_000000.log"
    _touch(expired, 31)

    clock[0] = datetime.datetime(2026, 12, 9, 0, 1, 0)
    handler.emit(logging.makeLogRecord({"msg": "second"}))
    handler.close()

    assert (tmp_path / "alyankovid_20261208_235900.log").read_text().strip() == "first"
    assert (tmp_path / "alyankovid_20261209_000100.log").read_text().strip() == "second"
    assert not expired.exists()
