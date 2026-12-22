import json
import importlib
import logging
import queue
import threading

import pytest

from transports import YankRequest, SignalReplyContext


def test_process_incoming_message_queues_and_handles_yank(tmp_env, fake_process, monkeypatch):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    q = queue.Queue()
    monkeypatch.setattr(bot, 'request_queue', q)

    msg = {
        'method': 'receive',
        'params': {
            'envelope': {
                'dataMessage': {'message': 'Yank http://example.com'},
                'source': {'uuid': 'u-1', 'number': '+100'}
            }
        }
    }
    bot.process_incoming_message(json.dumps(msg), fake_process)
    assert not q.empty()
    req = q.get_nowait()
    assert req.url.startswith('http://')


def test_process_incoming_message_stats_calls_signal(tmp_env, fake_process, monkeypatch):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    msg = {
        'method': 'receive',
        'params': {
            'envelope': {
                'dataMessage': {'message': 'Al, stats'},
                'source': {'uuid': 'user-x', 'number': '+999'}
            }
        }
    }
    sm = importlib.import_module('stats_manager')
    monkeypatch.setattr(sm, 'get_formatted_stats', lambda: ('STATZ', 'user-x'))
    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_top_user_quip', lambda: 'TOPQUIP')

    bot.process_incoming_message(json.dumps(msg), fake_process)
    out = fake_process.stdin.getvalue()
    assert 'STATZ' in out
    assert 'TOPQUIP' in out


def test_handle_video_request_success_path(tmp_env, fake_process, monkeypatch, tmp_path, make_signal_req):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    vh = importlib.import_module('video_handler')
    importlib.reload(vh)
    v = tmp_path / 'video.mp4'
    v.write_text('x')

    def fake_process_video(url, user_id=None, progress_callback=None, retry_callback=None,
                           upload_limit_mb=None, service=None):
        return (str(v), 'T', 'D', None, None, 'YouTube', True)
    monkeypatch.setattr(vh, 'process_video', fake_process_video)

    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_ack', lambda: 'ACK')
    monkeypatch.setattr(pers, 'get_quip', lambda service: 'QUIP')

    sm = importlib.import_module('stats_manager')
    called = {}
    def fake_log_archive(*a, **k):
        called['called'] = True
    monkeypatch.setattr(sm, 'log_archive', fake_log_archive)

    req = make_signal_req('http://x', group_id='g', user_id='u', source_id='+1')
    bot.handle_video_request(req)
    out = fake_process.stdin.getvalue()
    assert 'ACK' in out
    assert 'QUIP' in out
    assert called.get('called', False)


class _FakeTimer:
    """Stands in for threading.Timer: records the delay and job instead of waiting."""
    scheduled = []

    def __init__(self, delay, fn, args=()):
        self.delay, self.fn, self.args = delay, fn, args
        self.daemon = False

    def start(self):
        _FakeTimer.scheduled.append(self)


def _upload_failure_setup(monkeypatch, tmp_path, fake_process, fail_rounds):
    """Signal rejects every attachment send for the first fail_rounds rounds."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    vh = importlib.import_module('video_handler')
    importlib.reload(vh)
    sig = importlib.import_module('signal_manager')
    monkeypatch.setattr(sig.time, 'sleep', lambda s: None)
    _FakeTimer.scheduled = []
    monkeypatch.setattr(bot.threading, 'Timer', _FakeTimer)

    v = tmp_path / 'video.mp4'
    v.write_text('x')
    monkeypatch.setattr(vh, 'process_video',
                        lambda url, **k: (str(v), 'T', 'D', None, None, 'Instagram', True))
    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_ack', lambda: 'ACK')
    monkeypatch.setattr(pers, 'get_quip', lambda service: 'QUIP')
    monkeypatch.setattr(pers, 'get_batch_complete', lambda: 'BATCH_DONE')
    sm = importlib.import_module('stats_manager')
    calls = {'archive': 0, 'failure': 0}
    monkeypatch.setattr(sm, 'log_archive', lambda *a, **k: calls.__setitem__('archive', calls['archive'] + 1))
    monkeypatch.setattr(sm, 'log_failure', lambda *a, **k: calls.__setitem__('failure', calls['failure'] + 1))

    upload_attempts = []
    def responder(req):
        if not req['params'].get('attachments'):
            return {'result': {}}
        upload_attempts.append(req)
        rnd = (len(upload_attempts) - 1) // sig.SEND_MAX_ATTEMPTS
        if rnd < fail_rounds:
            return {'error': {'code': -1, 'message': '[500] Bad response: 500'}}
        return {'result': {}}
    fake_process.responder = responder

    batch_id = 'b1'
    ctx = SignalReplyContext(process=fake_process, group_id='g', recipient_number='+1',
                             user_id='u', source_id='+1')
    bot.batch_state[batch_id] = {'total': 1, 'results': [], 'reply_context': ctx, 'user_id': 'u'}
    return bot, sig, calls, upload_attempts, batch_id


def _drain_scheduled_retries(bot):
    """Run scheduled upload retries the way the worker would, including reschedules."""
    delays = []
    while _FakeTimer.scheduled:
        t = _FakeTimer.scheduled.pop(0)
        assert t.daemon is True
        delays.append(t.delay)
        bot.handle_upload_retry(*t.args)
    return delays


def _messages(fake_process):
    return [json.loads(l)['params']['message'] for l in fake_process.stdin.getvalue().splitlines() if l.strip()]


def test_upload_failure_retries_in_background_without_new_yank(tmp_env, fake_process, monkeypatch, tmp_path, make_signal_req):
    """Issue #30: a rejected upload is retried from the archive; the user isn't asked to Yank again."""
    bot, sig, calls, uploads, batch_id = _upload_failure_setup(monkeypatch, tmp_path, fake_process, fail_rounds=2)
    req = make_signal_req('http://x.com', group_id='g', user_id='u', source_id='+1', batch_id=batch_id)
    bot.handle_video_request(req)

    msgs = _messages(fake_process)
    assert bot.UPLOAD_RETRYING_MESSAGE.format(service='Signal') in msgs
    assert 'BATCH_DONE' not in fake_process.stdin.getvalue()  # result waits for the retry
    assert len(_FakeTimer.scheduled) == 1

    delays = _drain_scheduled_retries(bot)
    assert delays == list(bot.UPLOAD_RETRY_DELAYS_SECONDS[:2])
    assert len(uploads) == 2 * sig.SEND_MAX_ATTEMPTS + 1  # two failed rounds, then success
    assert all(u['params']['message'] == uploads[0]['params']['message'] for u in uploads)
    assert bot.UPLOAD_FAILED_MESSAGE.format(service='Signal') not in _messages(fake_process)
    assert calls == {'archive': 1, 'failure': 0}
    assert '\\u2705 http://x.com' in fake_process.stdin.getvalue()  # ✅ JSON-escaped


def test_upload_failure_gives_up_and_blames_signal_upload(tmp_env, fake_process, monkeypatch, tmp_path, make_signal_req, caplog):
    import logging
    bot, sig, calls, uploads, batch_id = _upload_failure_setup(monkeypatch, tmp_path, fake_process, fail_rounds=99)
    req = make_signal_req('http://x.com', group_id='g', user_id='u', source_id='+1', batch_id=batch_id)
    with caplog.at_level(logging.INFO):
        bot.handle_video_request(req)
        delays = _drain_scheduled_retries(bot)

    rounds = len(bot.UPLOAD_RETRY_DELAYS_SECONDS)
    assert delays == list(bot.UPLOAD_RETRY_DELAYS_SECONDS)
    assert len(uploads) == (rounds + 1) * sig.SEND_MAX_ATTEMPTS
    msgs = _messages(fake_process)
    assert msgs.count(bot.UPLOAD_RETRYING_MESSAGE.format(service='Signal')) == 1
    failed = bot.UPLOAD_FAILED_MESSAGE.format(service='Signal')
    assert msgs.count(failed) == 1
    assert 'Signal upload process' in failed
    assert calls == {'archive': 1, 'failure': 1}
    assert '\\u274c http://x.com' in fake_process.stdin.getvalue()  # ❌ JSON-escaped
    assert 'Yank failed: stage=upload' in caplog.text
    assert 'Signal upload process looks broken' in caplog.text


def test_upload_retry_with_missing_archive_file_reports_failure(tmp_env, fake_process, monkeypatch, tmp_path):
    bot, sig, calls, uploads, batch_id = _upload_failure_setup(monkeypatch, tmp_path, fake_process, fail_rounds=0)
    ctx = SignalReplyContext(process=fake_process, group_id='g', recipient_number='+1',
                             user_id='u', source_id='+1')
    from transports import UploadRetry
    bot.handle_upload_retry(UploadRetry(url='http://x.com', user_id='u', batch_id=batch_id, reply_context=ctx,
                                        message='M', video_path=str(tmp_path / 'gone.mp4'), attempt=1))
    assert uploads == []
    assert calls['failure'] == 1
    assert '\\u274c http://x.com' in fake_process.stdin.getvalue()


def test_worker_dispatches_upload_retries(tmp_env, monkeypatch):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    from transports import UploadRetry
    seen = []
    monkeypatch.setattr(bot, 'handle_upload_retry', lambda job: (seen.append(job), bot.shutdown_event.set()))
    q = queue.Queue()
    monkeypatch.setattr(bot, 'request_queue', q)
    job = UploadRetry(url='u', user_id='x', batch_id=None, reply_context=None, message='m', video_path='p', attempt=1)
    q.put(job)
    try:
        bot.worker_thread()
    finally:
        bot.shutdown_event.clear()
    assert seen == [job]


def test_process_incoming_message_routes_rpc_responses(tmp_env, fake_process, monkeypatch):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    sig = importlib.import_module('signal_manager')
    seen = []
    monkeypatch.setattr(sig, 'handle_rpc_response', lambda m: seen.append(m) or True)
    bot.process_incoming_message(json.dumps({'jsonrpc': '2.0', 'id': 7, 'result': {}}), fake_process)
    assert seen and seen[0]['id'] == 7


def test_handle_video_request_mentions_silent_video(tmp_env, fake_process, monkeypatch, tmp_path, make_signal_req):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    vh = importlib.import_module('video_handler')
    importlib.reload(vh)
    v = tmp_path / 'video.mp4'
    v.write_text('x')

    def fake_process_video(url, user_id=None, progress_callback=None, retry_callback=None,
                           upload_limit_mb=None, service=None):
        return (str(v), 'T', 'D', None, None, 'TikTok', False)
    monkeypatch.setattr(vh, 'process_video', fake_process_video)

    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_ack', lambda: 'ACK')
    monkeypatch.setattr(pers, 'get_quip', lambda service: 'QUIP')

    sm = importlib.import_module('stats_manager')
    monkeypatch.setattr(sm, 'log_archive', lambda *a, **k: None)

    req = make_signal_req('http://x', group_id='g', user_id='u', source_id='+1')
    bot.handle_video_request(req)
    out = fake_process.stdin.getvalue()
    assert 'came through without an audio stream' in out


def test_handle_video_request_failure_paths(tmp_env, fake_process, monkeypatch, make_signal_req):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    vh = importlib.import_module('video_handler')
    importlib.reload(vh)

    def raise_download(url, user_id=None, progress_callback=None, retry_callback=None,
                       upload_limit_mb=None, service=None):
        raise vh.DownloadError('download failed')
    monkeypatch.setattr(vh, 'process_video', raise_download)
    monkeypatch.setattr(importlib.import_module('personality'), 'get_error', lambda: 'JOKE')
    sm = importlib.import_module('stats_manager')
    called = {}
    def fake_log_failure(*a, **k):
        called['failure'] = True
    monkeypatch.setattr(sm, 'log_failure', fake_log_failure)

    req = make_signal_req('http://x', group_id='g', user_id='u', source_id='+1')
    bot.handle_video_request(req)
    out = fake_process.stdin.getvalue()
    assert r'JOKE\n\ndownload failed' in out  # newlines are JSON-escaped
    assert called.get('failure')

    # No error, but no video either
    fake_process.stdin = type(fake_process.stdin)()
    monkeypatch.setattr(vh, 'process_video', lambda url, **k: (None,) * 6 + (True,))
    bot.handle_video_request(make_signal_req('http://x', group_id='g', user_id='u', source_id='+1'))
    assert r'JOKE\n\nYikes, I hit a snag' in fake_process.stdin.getvalue()

    # Test FileTooLargeError
    fake_process.stdin = type(fake_process.stdin)()  # reset buffer
    def raise_large(url, user_id=None, progress_callback=None, retry_callback=None,
                    upload_limit_mb=None, service=None):
        raise vh.FileTooLargeError('too big')
    monkeypatch.setattr(vh, 'process_video', raise_large)
    req2 = make_signal_req('http://x', group_id='g', user_id='u', source_id='+1')
    bot.handle_video_request(req2)
    out2 = fake_process.stdin.getvalue()
    assert 'Accordion' in out2 or 'too big' in out2


# --- Multi-URL / Batch Tests ---

def test_single_url_queues_with_no_batch_id(tmp_env, fake_process, monkeypatch):
    """Single URL is queued as a YankRequest with batch_id=None."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    q = queue.Queue()
    monkeypatch.setattr(bot, 'request_queue', q)

    msg = {
        'method': 'receive',
        'params': {'envelope': {
            'dataMessage': {'message': 'Yank http://example.com'},
            'source': {'uuid': 'u-1', 'number': '+100'}
        }}
    }
    bot.process_incoming_message(json.dumps(msg), fake_process)

    req = q.get_nowait()
    assert req.url == 'http://example.com'
    assert req.batch_id is None


def test_multi_url_inline_spaces_queues_batch(tmp_env, fake_process, monkeypatch):
    """Space-separated URLs in a yank command are queued as a batch."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    q = queue.Queue()
    monkeypatch.setattr(bot, 'request_queue', q)
    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_batch_ack', lambda count: f'BATCH_ACK_{count}')

    msg = {
        'method': 'receive',
        'params': {'envelope': {
            'dataMessage': {'message': 'Yank http://a.com http://b.com http://c.com'},
            'source': {'uuid': 'u-1', 'number': '+100'}
        }}
    }
    bot.process_incoming_message(json.dumps(msg), fake_process)

    assert q.qsize() == 3
    items = [q.get_nowait() for _ in range(3)]
    assert {i.url for i in items} == {'http://a.com', 'http://b.com', 'http://c.com'}
    batch_ids = [i.batch_id for i in items]
    assert batch_ids[0] == batch_ids[1] == batch_ids[2]
    assert batch_ids[0] is not None
    assert 'BATCH_ACK_3' in fake_process.stdin.getvalue()


def test_multi_url_commas_queues_batch(tmp_env, fake_process, monkeypatch):
    """Comma-separated URLs are extracted and queued as a batch."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    q = queue.Queue()
    monkeypatch.setattr(bot, 'request_queue', q)
    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_batch_ack', lambda count: f'BATCH_ACK_{count}')

    msg = {
        'method': 'receive',
        'params': {'envelope': {
            'dataMessage': {'message': 'Yank http://a.com,http://b.com'},
            'source': {'uuid': 'u-1', 'number': '+100'}
        }}
    }
    bot.process_incoming_message(json.dumps(msg), fake_process)

    assert q.qsize() == 2
    items = [q.get_nowait() for _ in range(2)]
    assert {i.url for i in items} == {'http://a.com', 'http://b.com'}
    assert 'BATCH_ACK_2' in fake_process.stdin.getvalue()


def test_multi_url_newlines_queues_batch(tmp_env, fake_process, monkeypatch):
    """Newline-separated URLs are extracted and queued as a batch."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    q = queue.Queue()
    monkeypatch.setattr(bot, 'request_queue', q)
    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_batch_ack', lambda count: f'BATCH_ACK_{count}')

    msg = {
        'method': 'receive',
        'params': {'envelope': {
            'dataMessage': {'message': 'Yank\nhttp://a.com\nhttp://b.com'},
            'source': {'uuid': 'u-1', 'number': '+100'}
        }}
    }
    bot.process_incoming_message(json.dumps(msg), fake_process)

    assert q.qsize() == 2
    assert 'BATCH_ACK_2' in fake_process.stdin.getvalue()


def test_multi_url_mixed_separators_queues_batch(tmp_env, fake_process, monkeypatch):
    """Mixed separators (comma, space, newline) all parsed correctly."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    q = queue.Queue()
    monkeypatch.setattr(bot, 'request_queue', q)
    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_batch_ack', lambda count: f'BATCH_ACK_{count}')

    msg = {
        'method': 'receive',
        'params': {'envelope': {
            'dataMessage': {'message': 'Yank http://a.com,  http://b.com\nhttp://c.com'},
            'source': {'uuid': 'u-1', 'number': '+100'}
        }}
    }
    bot.process_incoming_message(json.dumps(msg), fake_process)

    assert q.qsize() == 3
    assert 'BATCH_ACK_3' in fake_process.stdin.getvalue()


def test_record_batch_result_no_summary_until_last(tmp_env, fake_process, monkeypatch, make_signal_req):
    """Summary message is not sent until every URL in the batch has a result."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_batch_complete', lambda: 'BATCH_DONE')

    batch_id = 'test-batch-abc'
    ctx = SignalReplyContext(
        process=fake_process, group_id='g', recipient_number='+1',
        user_id='u', source_id='+1',
    )
    bot.batch_state[batch_id] = {
        'total': 3,
        'results': [],
        'reply_context': ctx,
        'user_id': 'u',
    }

    bot._record_batch_result(batch_id, 'http://a.com', True)
    assert 'BATCH_DONE' not in fake_process.stdin.getvalue()

    bot._record_batch_result(batch_id, 'http://b.com', False)
    assert 'BATCH_DONE' not in fake_process.stdin.getvalue()

    bot._record_batch_result(batch_id, 'http://c.com', True)
    out = fake_process.stdin.getvalue()
    assert 'BATCH_DONE' in out
    assert '\\u2705 http://a.com' in out  # ✅
    assert '\\u274c http://b.com' in out  # ❌
    assert '\\u2705 http://c.com' in out  # ✅
    assert batch_id not in bot.batch_state  # cleaned up


def test_handle_video_request_records_success_in_batch(tmp_env, fake_process, monkeypatch, tmp_path, make_signal_req):
    """Successful video request with batch_id sends ✅ in final summary."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    vh = importlib.import_module('video_handler')
    importlib.reload(vh)
    v = tmp_path / 'video.mp4'
    v.write_text('x')

    def fake_process_video(url, user_id=None, progress_callback=None, retry_callback=None,
                           upload_limit_mb=None, service=None):
        return (str(v), 'T', 'D', None, None, 'YouTube', True)
    monkeypatch.setattr(vh, 'process_video', fake_process_video)

    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_ack', lambda: 'ACK')
    monkeypatch.setattr(pers, 'get_quip', lambda service: 'QUIP')
    monkeypatch.setattr(pers, 'get_batch_complete', lambda: 'BATCH_DONE')
    sm = importlib.import_module('stats_manager')
    monkeypatch.setattr(sm, 'log_archive', lambda *a, **k: None)

    batch_id = 'success-batch'
    ctx = SignalReplyContext(
        process=fake_process, group_id='g', recipient_number='+1',
        user_id='u', source_id='+1',
    )
    bot.batch_state[batch_id] = {
        'total': 1, 'results': [], 'reply_context': ctx, 'user_id': 'u',
    }

    req = make_signal_req('http://x.com', group_id='g', user_id='u', source_id='+1', batch_id=batch_id)
    bot.handle_video_request(req)

    out = fake_process.stdin.getvalue()
    assert 'BATCH_DONE' in out
    assert '\\u2705 http://x.com' in out  # ✅ JSON-escaped


def test_handle_video_request_records_failure_in_batch(tmp_env, fake_process, monkeypatch, make_signal_req):
    """Failed video request with batch_id sends ❌ in final summary."""
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    vh = importlib.import_module('video_handler')
    importlib.reload(vh)

    def raise_download(url, user_id=None, progress_callback=None, retry_callback=None,
                       upload_limit_mb=None, service=None):
        raise vh.DownloadError('oops')
    monkeypatch.setattr(vh, 'process_video', raise_download)

    pers = importlib.import_module('personality')
    monkeypatch.setattr(pers, 'get_ack', lambda: 'ACK')
    monkeypatch.setattr(pers, 'get_batch_complete', lambda: 'BATCH_DONE')
    sm = importlib.import_module('stats_manager')
    monkeypatch.setattr(sm, 'log_failure', lambda *a, **k: None)

    batch_id = 'failure-batch'
    ctx = SignalReplyContext(
        process=fake_process, group_id='g', recipient_number='+1',
        user_id='u', source_id='+1',
    )
    bot.batch_state[batch_id] = {
        'total': 1, 'results': [], 'reply_context': ctx, 'user_id': 'u',
    }

    req = make_signal_req('http://x.com', group_id='g', user_id='u', source_id='+1', batch_id=batch_id)
    bot.handle_video_request(req)

    out = fake_process.stdin.getvalue()
    assert 'BATCH_DONE' in out
    assert '\\u274c http://x.com' in out  # ❌ JSON-escaped


def test_classify_signal_error_detects_compatibility(tmp_env):
    bot = importlib.import_module('bot')
    importlib.reload(bot)

    is_account_fatal, is_compat_issue = bot._classify_signal_error(
        "java.lang.NoSuchMethodError: something changed"
    )
    assert not is_account_fatal
    assert is_compat_issue


def test_monitor_stderr_logs_update_guidance_once_per_cycle(tmp_env, monkeypatch):
    bot = importlib.import_module('bot')
    importlib.reload(bot)

    bot.shutdown_event = threading.Event()
    daemon_shutdown = threading.Event()

    class FakeProc:
        stderr = [
            "java.lang.NoSuchMethodError: foo\n",
            "Unknown version response\n",
        ]

    called = {"count": 0}
    monkeypatch.setattr(bot, "_log_signal_cli_update_guidance", lambda: called.__setitem__("count", called["count"] + 1))

    bot.monitor_stderr(FakeProc(), daemon_shutdown)
    assert called["count"] == 1
    assert daemon_shutdown.is_set()
    assert bot.shutdown_event.is_set()


def test_group_message_log_omits_chat_text(tmp_env, fake_process, caplog):
    bot = importlib.import_module('bot')
    importlib.reload(bot)
    msg = {
        'method': 'receive',
        'params': {'envelope': {
            'source': {'uuid': 'u-1', 'number': '+100'},
            'dataMessage': {
                'message': 'private family chatter',
                'groupInfo': {'groupId': 'g-1'},
                'mentions': [{'uuid': 'someone-else'}],
            },
        }},
    }
    with caplog.at_level(logging.DEBUG):
        bot.process_incoming_message(json.dumps(msg), fake_process)
    assert 'Group message received. mentioned=False' in caplog.text
    assert 'private family chatter' not in caplog.text
    assert 'BOT_UUID' not in caplog.text


def _small_limit_job(monkeypatch, tmp_path, send):
    """Run one yank for a Discord-like chat whose real limit is lower than it advertises."""
    import delivery
    import stats_manager
    import video_handler
    from transports import DiscordReplyContext

    bot = importlib.reload(importlib.import_module('bot'))
    video = tmp_path / 'main.mp4'
    video.write_bytes(b'v')
    monkeypatch.setattr(video_handler, 'process_video',
                        lambda *a, **k: (str(video), 'T', 'D', None, None, 'YouTube', True))
    archived = []
    monkeypatch.setattr(stats_manager, 'log_archive', lambda *a, **k: archived.append(a[3]))
    monkeypatch.setattr(stats_manager, 'log_failure', lambda *a, **k: None)
    messages = []

    class Manager:
        def send(self, target, message, attachments=None):
            messages.append(message)
            return send(attachments[0]) if attachments else True

    ctx = DiscordReplyContext(Manager(), None, 'discord-1', 'kyler', limit_mb=50, default_limit_mb=20)
    return bot, delivery, YankRequest('http://x', 'discord-1', None, ctx), str(video), archived, messages


def test_refused_upload_is_resent_as_a_smaller_copy(tmp_env, monkeypatch, tmp_path):
    from transports import UploadTooLargeError
    sent = []

    def send(path):
        sent.append(path)
        if path == 'copy-50':
            raise UploadTooLargeError()
        return True

    bot, delivery, req, video, archived, _ = _small_limit_job(monkeypatch, tmp_path, send)
    monkeypatch.setattr(delivery, 'get_deliverable', lambda path, limit, **k: f'copy-{limit}')
    bot.handle_video_request(req)
    assert sent == ['copy-50', 'copy-20']
    assert archived == [video]


def test_video_too_long_for_chat_is_still_archived(tmp_env, monkeypatch, tmp_path):
    import video_handler
    bot, delivery, req, video, archived, messages = _small_limit_job(monkeypatch, tmp_path, lambda path: True)

    def too_long(*a, **k):
        raise video_handler.TooLongToShrinkError(1200, 20)

    monkeypatch.setattr(delivery, 'get_deliverable', too_long)
    bot.handle_video_request(req)
    assert archived == [video]
    assert "Discord's 20 MB limit" in messages[-1]


def _start_main(monkeypatch, signal=False, discord=False, discord_error=None):
    """Prepare main() with fake chats; returns the bot module and a list of what starts."""
    import sys
    import types
    import config

    bot = importlib.reload(importlib.import_module('bot'))
    started = []

    class FakeDiscord:
        def __init__(self, **kwargs):
            pass

        def start(self):
            if discord_error:
                raise discord_error
            started.append('discord')
            bot.shutdown_event.set()

        def stop(self):
            started.append('discord stopped')

    monkeypatch.setitem(sys.modules, 'discord_manager', types.SimpleNamespace(DiscordManager=FakeDiscord))
    monkeypatch.setattr(config, 'SIGNAL_ENABLED', signal)
    monkeypatch.setattr(config, 'ROCKETCHAT_ENABLED', False)
    monkeypatch.setattr(config, 'DISCORD_ENABLED', discord)
    monkeypatch.setattr(bot, 'worker_thread', lambda: None)
    monkeypatch.setattr(bot, 'run_signal', lambda: started.append('signal'))
    monkeypatch.setattr(bot.video_handler, '_ytdlp_version', lambda *a, **k: '1')
    monkeypatch.setattr(bot.video_handler, 'resolve_ytdlp_cmd', lambda: ['yt-dlp'])
    return bot, started


def test_main_runs_discord_without_signal(tmp_env, monkeypatch):
    bot, started = _start_main(monkeypatch, discord=True)
    bot.main()
    assert started == ['discord', 'discord stopped']


def test_main_keeps_signal_running_when_discord_fails(tmp_env, monkeypatch):
    bot, started = _start_main(monkeypatch, signal=True, discord=True, discord_error=ValueError('no token'))
    bot.main()
    assert started == ['signal']


@pytest.mark.parametrize('discord', [False, True])
def test_main_exits_when_no_chat_can_run(tmp_env, monkeypatch, discord):
    bot, started = _start_main(monkeypatch, discord=discord, discord_error=ValueError('no token'))
    with pytest.raises(SystemExit) as error:
        bot.main()
    assert error.value.code == 1
    assert started == []
