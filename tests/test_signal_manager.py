import json
import importlib
import os
import subprocess


def test_send_message_direct_recipient_builds_payload(fake_process):
    import signal_manager
    p = fake_process
    signal_manager.send_message(p, None, '+123', 'hello', attachments=['/tmp/a.mp4'])
    val = p.stdin.getvalue().strip()
    payload = json.loads(val)
    assert payload['method'] == 'send'
    assert payload['params']['message'] == 'hello'
    assert payload['params']['recipient'] == '+123'
    assert payload['params']['attachments'] == ['/tmp/a.mp4']


def test_send_message_group_recipient(fake_process):
    import signal_manager
    p = fake_process
    signal_manager.send_message(p, 'group-id', None, 'hi', attachments=None)
    val = p.stdin.getvalue().strip()
    payload = json.loads(val)
    assert payload['params']['groupId'] == 'group-id'
    assert 'recipient' not in payload['params']


def test_run_signal_daemon_drops_invalid_java_home(monkeypatch):
    signal_manager = importlib.import_module('signal_manager')
    importlib.reload(signal_manager)

    monkeypatch.setattr(signal_manager, 'JAVA_HOME', '/definitely/not/real')
    monkeypatch.setattr(signal_manager.os.path, 'isdir', lambda p: False)
    monkeypatch.setattr(signal_manager, 'SIGNAL_CLI_PATH', 'signal-cli')
    monkeypatch.setattr(signal_manager, 'BOT_NUMBER', '+123')

    captured = {}

    def fake_popen(*args, **kwargs):
        captured['env'] = kwargs.get('env', {})
        class P:
            stdin = None
            stdout = None
            stderr = None
            def poll(self):
                return None
        return P()

    monkeypatch.setattr(signal_manager.subprocess, 'Popen', fake_popen)
    signal_manager.run_signal_daemon()
    assert captured['env'].get('JAVA_HOME') is None


def test_run_signal_daemon_keeps_valid_java_home(monkeypatch):
    signal_manager = importlib.import_module('signal_manager')
    importlib.reload(signal_manager)

    monkeypatch.setattr(signal_manager, 'JAVA_HOME', '/valid/java/home')
    monkeypatch.setattr(signal_manager.os.path, 'isdir', lambda p: p == '/valid/java/home')
    monkeypatch.setattr(signal_manager, 'SIGNAL_CLI_PATH', 'signal-cli')
    monkeypatch.setattr(signal_manager, 'BOT_NUMBER', '+123')

    captured = {}

    def fake_popen(*args, **kwargs):
        captured['env'] = kwargs.get('env', {})
        class P:
            stdin = None
            stdout = None
            stderr = None
            def poll(self):
                return None
        return P()

    monkeypatch.setattr(signal_manager.subprocess, 'Popen', fake_popen)
    signal_manager.run_signal_daemon()
    assert captured['env'].get('JAVA_HOME') == '/valid/java/home'


def test_get_signal_cli_version_returns_first_line(monkeypatch):
    signal_manager = importlib.import_module('signal_manager')
    importlib.reload(signal_manager)

    class R:
        stdout = "signal-cli 0.14.2\nextra line\n"
        stderr = ""

    monkeypatch.setattr(signal_manager.subprocess, 'run', lambda *a, **k: R())
    version = signal_manager._get_signal_cli_version({})
    assert version == "signal-cli 0.14.2"


def test_get_signal_cli_version_returns_none_on_error(monkeypatch):
    signal_manager = importlib.import_module('signal_manager')
    importlib.reload(signal_manager)

    def fake_run(*args, **kwargs):
        raise subprocess.CalledProcessError(1, args[0], output="", stderr="boom")

    monkeypatch.setattr(signal_manager.subprocess, 'run', fake_run)
    version = signal_manager._get_signal_cli_version({})
    assert version is None


def test_select_signal_config_dir_prefers_store_with_uuid_match(tmp_env, tmp_path):
    signal_manager = importlib.import_module('signal_manager')
    importlib.reload(signal_manager)

    base = tmp_path / "data"
    nested = base / "signal-cli"
    (base / "data").mkdir(parents=True, exist_ok=True)
    (nested / "data").mkdir(parents=True, exist_ok=True)

    (base / "data" / "accounts.json").write_text(
        json.dumps(
            {
                "accounts": [
                    {"number": "+16014365901", "uuid": "abc-uuid", "path": "1", "environment": "LIVE"}
                ],
                "version": 2,
            }
        ),
        encoding="utf-8",
    )
    (nested / "data" / "accounts.json").write_text(
        json.dumps(
            {
                "accounts": [
                    {"number": "+16014365901", "uuid": None, "path": "2", "environment": "LIVE"}
                ],
                "version": 2,
            }
        ),
        encoding="utf-8",
    )

    selected = signal_manager._select_signal_config_dir(str(base), "+16014365901")
    assert selected == str(base)


def test_select_signal_config_dir_uses_nested_when_base_has_no_match(tmp_env, tmp_path):
    signal_manager = importlib.import_module('signal_manager')
    importlib.reload(signal_manager)

    base = tmp_path / "data"
    nested = base / "signal-cli"
    (base / "data").mkdir(parents=True, exist_ok=True)
    (nested / "data").mkdir(parents=True, exist_ok=True)

    (base / "data" / "accounts.json").write_text(
        json.dumps(
            {
                "accounts": [
                    {"number": "+19999999999", "uuid": "old", "path": "9", "environment": "LIVE"}
                ],
                "version": 2,
            }
        ),
        encoding="utf-8",
    )
    (nested / "data" / "accounts.json").write_text(
        json.dumps(
            {
                "accounts": [
                    {"number": "+16014365901", "uuid": "new", "path": "10", "environment": "LIVE"}
                ],
                "version": 2,
            }
        ),
        encoding="utf-8",
    )

    selected = signal_manager._select_signal_config_dir(str(base), "+16014365901")
    assert selected == str(nested)


# --- send result handling / upload retry ---------------------------------

def _sent_payloads(p):
    return [json.loads(line) for line in p.stdin.getvalue().splitlines() if line.strip()]


def _no_sleep(monkeypatch):
    import signal_manager
    sleeps = []
    monkeypatch.setattr(signal_manager.time, 'sleep', lambda s: sleeps.append(s))
    return sleeps


def test_attachment_send_returns_true_on_success(fake_process, monkeypatch):
    import signal_manager
    _no_sleep(monkeypatch)
    assert signal_manager.send_message(fake_process, 'g', None, 'hi', attachments=['/a.mp4']) is True
    assert len(_sent_payloads(fake_process)) == 1


def test_attachment_send_retries_after_upload_error(fake_process, monkeypatch):
    """Signal answered 500 once (as in issue #30); the retry should succeed."""
    import signal_manager
    sleeps = _no_sleep(monkeypatch)
    answers = iter([
        {'error': {'code': -1, 'message': 'Failed to send message: /a.mp4: [500] Bad response: 500'}},
        {'result': {'timestamp': 2}},
    ])
    fake_process.responder = lambda req: next(answers)

    assert signal_manager.send_message(fake_process, 'g', None, 'hi', attachments=['/a.mp4']) is True
    payloads = _sent_payloads(fake_process)
    assert len(payloads) == 2
    assert payloads[0]['id'] != payloads[1]['id']
    assert payloads[1]['params']['attachments'] == ['/a.mp4']
    assert sleeps == [signal_manager.SEND_RETRY_DELAY_SECONDS]


def test_attachment_send_gives_up_after_max_attempts(fake_process, monkeypatch):
    import signal_manager
    sleeps = _no_sleep(monkeypatch)
    fake_process.responder = lambda req: {'error': {'code': -1, 'message': 'boom'}}

    assert signal_manager.send_message(fake_process, 'g', None, 'hi', attachments=['/a.mp4']) is False
    assert len(_sent_payloads(fake_process)) == signal_manager.SEND_MAX_ATTEMPTS
    assert len(sleeps) == signal_manager.SEND_MAX_ATTEMPTS - 1


def test_attachment_send_without_response_is_not_retried(fake_process, monkeypatch):
    """A missing reply may still mean delivery, so don't risk a duplicate."""
    import signal_manager
    _no_sleep(monkeypatch)
    fake_process.responder = lambda req: None

    result = signal_manager.send_message(fake_process, 'g', None, 'hi', attachments=['/a.mp4'], timeout=0.05)
    assert result is None
    assert len(_sent_payloads(fake_process)) == 1
    assert signal_manager._pending_responses == {}


def test_text_send_does_not_wait_for_response(fake_process):
    import signal_manager
    fake_process.responder = lambda req: None
    assert signal_manager.send_message(fake_process, 'g', None, 'hi') is True


def test_send_returns_false_when_daemon_not_running():
    import signal_manager

    class Dead:
        def poll(self):
            return 1

    assert signal_manager.send_message(Dead(), 'g', None, 'hi', attachments=['/a.mp4']) is False


def test_handle_rpc_response_ignores_incoming_messages():
    import signal_manager
    assert signal_manager.handle_rpc_response({'jsonrpc': '2.0', 'method': 'receive', 'params': {}}) is False
    assert signal_manager.handle_rpc_response({'jsonrpc': '2.0', 'id': 123, 'result': {}}) is True


def test_send_uses_restarted_daemon_when_original_is_dead(fake_process, monkeypatch):
    """Delayed upload retries hold the old process; they should go through the new one."""
    import signal_manager
    _no_sleep(monkeypatch)

    class Dead:
        def poll(self):
            return 1

    monkeypatch.setattr(signal_manager, 'CURRENT_PROCESS', fake_process)
    assert signal_manager.send_message(Dead(), 'g', None, 'hi', attachments=['/a.mp4']) is True
    assert len(_sent_payloads(fake_process)) == 1
