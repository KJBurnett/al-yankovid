import subprocess
import json
import time
import os
import itertools
import logging
import threading
from config import JAVA_HOME, SIGNAL_CLI_PATH, BOT_NUMBER

logger = logging.getLogger("AlYankoVid.SignalManager")
LAST_SIGNAL_CONFIG_DIR = None
ACTIVE_SIGNAL_CLI_VERSION = None
CURRENT_PROCESS = None  # latest signal-cli daemon, so delayed retries survive a restart

# Attachment sends wait for signal-cli's JSON-RPC response so upload failures
# (e.g. Signal CDN returning HTTP 500) are detected and retried.
SEND_MAX_ATTEMPTS = 3
SEND_RETRY_DELAY_SECONDS = 5
SEND_RESPONSE_TIMEOUT_SECONDS = 180

_request_ids = itertools.count(int(time.time() * 1000))
_pending_responses = {}
_pending_lock = threading.Lock()
_write_lock = threading.Lock()

def _build_signal_env():
    env = os.environ.copy()
    java_home = (JAVA_HOME or "").strip()
    if not java_home:
        return env
    if os.path.isdir(java_home):
        env['JAVA_HOME'] = java_home
    else:
        # Do not force an invalid JAVA_HOME into signal-cli; allow java from PATH.
        env.pop('JAVA_HOME', None)
        logger.warning(f"Ignoring invalid JAVA_HOME path: {java_home}")
    return env

def _get_signal_cli_version(env):
    try:
        result = subprocess.run(
            [SIGNAL_CLI_PATH, '--version'],
            capture_output=True,
            text=True,
            check=True,
            encoding='utf-8',
            errors='replace',
            env=env,
            timeout=10
        )
        output = (result.stdout or "").strip()
        if not output:
            output = (result.stderr or "").strip()
        if not output:
            return None
        return output.splitlines()[0].strip()
    except Exception as e:
        logger.warning(f"Could not determine signal-cli version: {e}")
        return None

def _read_accounts(config_dir):
    accounts_path = os.path.join(config_dir, 'data', 'accounts.json')
    if not os.path.exists(accounts_path):
        return []
    try:
        with open(accounts_path, 'r', encoding='utf-8') as f:
            payload = json.load(f)
        return payload.get('accounts', []) or []
    except Exception:
        return []

def _score_config_dir(config_dir, bot_number):
    accounts = _read_accounts(config_dir)
    matched = [a for a in accounts if a.get('number') == bot_number]
    matched_with_uuid = [a for a in matched if a.get('uuid')]
    return {
        "config_dir": config_dir,
        "accounts": accounts,
        "matched": matched,
        "matched_with_uuid": matched_with_uuid,
    }

def _select_signal_config_dir(base_config_dir, bot_number):
    candidates = [base_config_dir]
    nested = os.path.join(base_config_dir, 'signal-cli')
    if os.path.isdir(nested):
        candidates.append(nested)

    scored = [_score_config_dir(c, bot_number) for c in candidates]
    for s in scored:
        logger.info(
            "Signal config candidate: %s (accounts=%d, matched=%d, matched_with_uuid=%d)",
            s["config_dir"],
            len(s["accounts"]),
            len(s["matched"]),
            len(s["matched_with_uuid"]),
        )

    def sort_key(item):
        return (
            len(item["matched_with_uuid"]),
            len(item["matched"]),
            len(item["accounts"]),
        )

    selected = sorted(scored, key=sort_key, reverse=True)[0]
    logger.info("Selected Signal config directory: %s", selected["config_dir"])
    return selected["config_dir"]

def get_last_signal_config_dir():
    return LAST_SIGNAL_CONFIG_DIR

def run_signal_daemon():
    """Runs signal-cli in json-rpc mode."""
    env = _build_signal_env()
    global ACTIVE_SIGNAL_CLI_VERSION
    signal_version = _get_signal_cli_version(env)
    ACTIVE_SIGNAL_CLI_VERSION = signal_version
    if signal_version:
        logger.info(f"Using signal-cli version: {signal_version}")

    # Determine config directory for signal-cli. Prefer SIGNAL_CLI_CONFIG_DIR env var.
    base_config_dir = env.get('SIGNAL_CLI_CONFIG_DIR', '/app/data')
    config_dir = _select_signal_config_dir(base_config_dir, BOT_NUMBER)
    global LAST_SIGNAL_CONFIG_DIR
    LAST_SIGNAL_CONFIG_DIR = config_dir

    command = [SIGNAL_CLI_PATH, '--config', config_dir, '-u', BOT_NUMBER, 'jsonRpc']

    creationflags = 0
    if os.name == 'nt':
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

    process = subprocess.Popen(
        command, 
        stdin=subprocess.PIPE, 
        stdout=subprocess.PIPE, 
        stderr=subprocess.PIPE,
        text=True, 
        encoding='utf-8',
        env=env,
        bufsize=1,
        creationflags=creationflags
    )
    global CURRENT_PROCESS
    CURRENT_PROCESS = process
    return process

def handle_rpc_response(msg):
    """Route a JSON-RPC response from signal-cli to the sender waiting on it.

    Returns True when msg is a response (it has an id and no method), so the
    caller can stop treating it as an incoming message.
    """
    if not isinstance(msg, dict) or 'method' in msg or 'id' not in msg:
        return False
    with _pending_lock:
        waiter = _pending_responses.get(msg['id'])
    if waiter is not None:
        waiter['response'] = msg
        waiter['event'].set()
    elif 'error' in msg:
        logger.warning(f"signal-cli request {msg['id']} failed: {_describe_rpc_error(msg['error'])}")
    return True

def _describe_rpc_error(error):
    if isinstance(error, dict):
        text = error.get('message') or json.dumps(error)
    else:
        text = str(error)
    return text[:500]

def _wait_for_response(process, waiter, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if waiter['event'].wait(min(1.0, max(0.0, deadline - time.monotonic()))):
            return waiter['response']
        if process.poll() is not None:
            return None
    return None

def _live_process(process):
    """The given daemon if it is running, else the current one (after a restart), else None."""
    if process is not None and process.poll() is None:
        return process
    current = CURRENT_PROCESS
    if current is not None and current is not process and current.poll() is None:
        logger.info("Signal daemon was restarted; sending through the new one.")
        return current
    return None

def _build_send_payload(request_id, recipient_group, recipient_number, message, attachments):
    payload = {
        "jsonrpc": "2.0",
        "method": "send",
        "params": {
            "message": message,
        },
        "id": request_id
    }

    if recipient_group:
        payload["params"]["groupId"] = recipient_group
    elif recipient_number:
        payload["params"]["recipient"] = recipient_number

    if attachments:
        payload["params"]["attachments"] = attachments
    return payload

def send_message(process, recipient_group, recipient_number, message, attachments=None, wait=None,
                 max_attempts=None, retry_delay=None, timeout=None):
    """Sends a message via JSON-RPC.

    With wait=True (the default when attachments are given) this blocks until
    signal-cli answers, retrying failed sends, and returns True on success or
    False on failure. It returns None when no answer came in time; that send is
    not retried because it may still have been delivered.

    Text-only sends default to fire-and-forget (returns True once written):
    some are made from the thread that reads signal-cli's stdout, which must
    not block waiting for its own response.
    """
    if wait is None:
        wait = bool(attachments)
    attempts = max(1, max_attempts or SEND_MAX_ATTEMPTS) if wait else 1
    delay = SEND_RETRY_DELAY_SECONDS if retry_delay is None else retry_delay
    timeout = SEND_RESPONSE_TIMEOUT_SECONDS if timeout is None else timeout

    for attempt in range(1, attempts + 1):
        process = _live_process(process)
        if not process:
            logger.error("Cannot send message: Signal daemon is not running.")
            return False

        request_id = next(_request_ids)
        payload = _build_send_payload(request_id, recipient_group, recipient_number, message, attachments)
        waiter = {'event': threading.Event(), 'response': None} if wait else None
        if waiter:
            with _pending_lock:
                _pending_responses[request_id] = waiter

        try:
            try:
                with _write_lock:
                    process.stdin.write(json.dumps(payload) + "\n")
                    process.stdin.flush()
            except Exception as e:
                logger.error(f"Failed to send message: {e}")
                return False

            if not wait:
                return True

            response = _wait_for_response(process, waiter, timeout)
        finally:
            if waiter:
                with _pending_lock:
                    _pending_responses.pop(request_id, None)

        if response is None:
            logger.warning(
                f"No response from signal-cli for send {request_id} within {timeout}s; "
                "not retrying in case it was delivered."
            )
            return None

        if 'error' not in response:
            if attempt > 1:
                logger.info(f"Signal send succeeded on attempt {attempt}/{attempts}.")
            return True

        logger.warning(
            f"Signal send failed (attempt {attempt}/{attempts}): {_describe_rpc_error(response['error'])}"
        )
        if attempt < attempts:
            time.sleep(delay)

    logger.error(f"Giving up on Signal send after {attempts} attempts.")
    return False
