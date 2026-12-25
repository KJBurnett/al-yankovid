"""Public build information shared by every chat transport."""
import os
from pathlib import Path
import re

import signal_manager
import video_handler

PROJECT_URL = "https://github.com/KJBurnett/al-yankovid"
_VERSION_FILE = Path(__file__).with_name("VERSION")
_VERSION = r"[0-9]+\.[0-9]+\.[0-9]+"
_DEP_VERSION = r"[0-9]+(?:\.[0-9]+){2,3}(?:[a-zA-Z0-9.+-]*)"


def _public_dependency_version(value, prefix=""):
    if not value:
        return None
    match = re.fullmatch(prefix + r"(" + _DEP_VERSION + r")", value.strip())
    return match.group(1) if match else None


def version_reply():
    version = _VERSION_FILE.read_text(encoding="utf-8").strip()
    revision = os.getenv("YANKOVID_BUILD_SHA", "")
    valid_sha = re.fullmatch(r"[0-9a-f]{40}", revision)
    notes_ref = revision if valid_sha else "main"
    lines = [f"Al YankoVid {version if re.fullmatch(_VERSION, version) else 'version unknown'}"]
    if valid_sha:
        lines.append(f"Commit: {revision[:7]}")
    run_id = os.getenv("YANKOVID_BUILD_RUN_ID", "")
    attempt = os.getenv("YANKOVID_BUILD_RUN_ATTEMPT", "")
    if valid_sha and re.fullmatch(r"[0-9]+", run_id):
        suffix = f" (attempt {attempt})" if re.fullmatch(r"[0-9]+", attempt) else ""
        lines.append(f"Build{suffix}: {PROJECT_URL}/actions/runs/{run_id}")
    else:
        lines.append("Build: local or unavailable")
    downloader = _public_dependency_version(video_handler._ytdlp_version(timeout=4))
    if downloader:
        lines.append(f"yt-dlp: {downloader}")
    signal_cli = _public_dependency_version(
        signal_manager.ACTIVE_SIGNAL_CLI_VERSION, prefix=r"(?:signal-cli\s+)?"
    )
    if signal_cli:
        lines.append(f"signal-cli: {signal_cli}")
    lines.append(f"Release notes: {PROJECT_URL}/blob/{notes_ref}/CHANGELOG.md")
    return "\n".join(lines)


def command_reply(intent, service=None):
    if intent == "version":
        return version_reply()
    if intent == "help" and service == "discord":
        return (
            "Al YankoVid commands\n"
            "/yank <URL> — download a video, in servers or any DM\n"
            "@mention me with one or more URLs — same thing, in servers I've joined\n"
            "In servers, @mention me with: stats, sites, about, version, or help.\n"
            "In my DMs, just send a URL, about, version, or help."
        )
    if intent == "help":
        return (
            "Al YankoVid commands\n"
            "Yank <URL> — download a video\n"
            "about / version — show the running build and release notes\n"
            "help — show this list\n"
            "Al stats — show download stats\n"
            "Al sites — show supported sites\n"
            "Al delete <URL> — remove an archived download\n"
            "In groups, @mention me for help, about, or version. In DMs, just send the command."
        )
    return None
