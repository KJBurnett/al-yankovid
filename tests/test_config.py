import os
import runpy
import sys

import pytest


def test_defaults_when_env_missing(monkeypatch, tmp_path):
    # Ensure current working directory is tmp_path so defaults use tmp_path
    monkeypatch.chdir(tmp_path)
    # Remove environment variables that config might use
    monkeypatch.delenv('BOT_NUMBER', raising=False)
    monkeypatch.delenv('JAVA_HOME', raising=False)
    monkeypatch.delenv('SIGNAL_CLI_CONFIG_DIR', raising=False)
    # Reload config fresh
    if 'config' in sys.modules:
        del sys.modules['config']
    import importlib
    cfg = importlib.import_module('config')
    importlib.reload(cfg)
    assert os.path.isabs(cfg.ARCHIVE_ROOT)
    assert os.path.exists(cfg.DATA_DIR)
    assert os.path.exists(cfg.LOGS_DIR)
    assert isinstance(cfg.BOT_NUMBER, str)


@pytest.mark.parametrize("value, enabled", [
    (None, True), ("", True), ("true", True), ("ture", True),
    ("false", False), (" FALSE ", False), ("0", False), ("no", False), ("off", False),
])
def test_signal_stays_on_unless_explicitly_disabled(monkeypatch, tmp_path, value, enabled):
    monkeypatch.chdir(tmp_path)
    if value is None:
        monkeypatch.delenv("SIGNAL_ENABLED", raising=False)
    else:
        monkeypatch.setenv("SIGNAL_ENABLED", value)
    # Run the file directly so the shared config module is left alone.
    path = os.path.join(os.path.dirname(__file__), "..", "config.py")
    assert runpy.run_path(path)["SIGNAL_ENABLED"] is enabled
