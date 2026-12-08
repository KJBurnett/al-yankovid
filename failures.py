"""Classify yank failures by stage and reason, for chat replies and logs.

Chat replies say which stage failed and why, in Weird Al's voice, without raw
tool output, URLs, or credentials. The underlying error goes to the server log,
redacted. Failed metadata/download steps are retried once automatically, except for
login and unsupported-site failures, which a second try cannot fix. A yt-dlp
update runs before that retry only when the cause is unknown, since login,
rate-limit, TLS and unsupported-site failures are not fixed by updating.
"""
import random
import re

# Stages of a yank, in order.
STAGE_METADATA = "metadata"
STAGE_DOWNLOAD = "download"
STAGE_PROCESSING = "processing"
STAGE_UPLOAD = "upload"

# Reasons.
LOGIN_REQUIRED = "login_required"
RATE_LIMITED = "rate_limited"
TLS_FAILURE = "tls_failure"
UNSUPPORTED_URL = "unsupported_url"
UNKNOWN = "unknown"

# Checked in order; the first match wins. Patterns are matched against the
# error lines only, never yt-dlp's warnings or generic hints (Instagram's
# "empty media response" mentions cookies but is ambiguous, so it stays unknown).
_PATTERNS = [
    (TLS_FAILURE, (
        "certificate verify failed", "certificate_verify_failed", "sslcertverificationerror",
        "ssl: ", "sslerror", "ssl handshake", "tlsv1 alert", "tls handshake",
    )),
    (RATE_LIMITED, (
        "http error 429", "too many requests", "rate-limit", "rate limit", "ratelimit",
    )),
    (UNSUPPORTED_URL, (
        "unsupported url",
    )),
    (LOGIN_REQUIRED, (
        "authentication is required", "login required", "login_required",
        "sign in to confirm", "requires authentication", "you need to log in",
        "only available for registered users", "this video is private",
        "private video", "account is private", "this content isn't available",
    )),
]

_STAGE_PHRASES = {
    STAGE_METADATA: "while scoping out the video",
    STAGE_DOWNLOAD: "while downloading the video",
    STAGE_PROCESSING: "while converting the video",
    STAGE_UPLOAD: "while uploading the video to chat",
}

_REASONS = {
    LOGIN_REQUIRED: "It's behind a login (private, or needs cookies set up on my end). 🔒",
    RATE_LIMITED: "The site is rate-limiting me. Too many polkas! ⏳ Give it a few minutes and try again.",
    TLS_FAILURE: "I couldn't make a secure connection (TLS/certificate problem). 🔐 That's on my end, not the link.",
    UNSUPPORTED_URL: "My downloader doesn't support that site. That URL is as unsupported as an accordion in a library!",
    UNKNOWN: "I couldn't tell why. 🪗💥 The details are in my logs.",
}

_URL_QUERY = re.compile(r"(https?://[^\s?#'\"]+)[?#][^\s'\"]*")
_SECRET = re.compile(
    r"(?i)\b(cookie|set-cookie|authorization|x-auth-token|access_token|token|password|passwd|"
    r"secret|api[_-]?key|sessionid|csrftoken)(\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&]+)"
)


def error_lines(stderr):
    """Lines of tool stderr that describe the failure, skipping warnings."""
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    errors = [line for line in lines if line.startswith("ERROR:")]
    if errors:
        return errors
    return [line for line in lines if not line.startswith(("WARNING:", "Deprecated Feature:"))]


def summarize(stderr, max_len=300):
    """The single most relevant error line, redacted, for the server log."""
    lines = error_lines(stderr)
    if not lines:
        return "no error output"
    summary = lines[-1]
    if summary.startswith("ERROR:"):
        summary = summary[len("ERROR:"):].strip()
    summary = redact(summary)
    if len(summary) > max_len:
        summary = summary[:max_len - 1].rstrip() + "…"
    return summary


def classify(stderr):
    """Return the failure reason for tool stderr (one of the reason constants)."""
    text = "\n".join(error_lines(stderr)).lower()
    for category, needles in _PATTERNS:
        if any(n in text for n in needles):
            return category
    return UNKNOWN


def should_retry(category):
    """Retry once unless a second try cannot succeed (login wall or unsupported site)."""
    return category not in (LOGIN_REQUIRED, UNSUPPORTED_URL)


def should_update_ytdlp(category):
    """Only an unexplained yt-dlp failure might be fixed by a newer yt-dlp."""
    return category == UNKNOWN


def redact(text):
    """Strip URL query strings and credential-like values from log text."""
    text = _URL_QUERY.sub(r"\1?<redacted>", text or "")
    return _SECRET.sub(r"\1\2<redacted>", text)


def chat_message(stage, category):
    """Weird Al's reply for a failure: the stage and the reason, nothing raw."""
    phrase = _STAGE_PHRASES.get(stage, "on my end")
    reason = _REASONS.get(category, _REASONS[UNKNOWN])
    message = f"Yikes, I hit a snag {phrase}! {reason}"
    if category == UNKNOWN and random.randrange(4) == 0:
        message += " The accordion has declined to comment."
    return message


def retry_message(stage, category=UNKNOWN):
    """Reply sent before the automatic second try."""
    phrase = _STAGE_PHRASES.get(stage, "on my end")
    if should_update_ytdlp(category):
        return (f"Hmm, I hit a snag {phrase}. Let me check for a yt-dlp update and "
                "try again in a few seconds... 🪗🔧")
    return f"Hmm, I hit a snag {phrase}. Trying again in a few seconds... 🪗🔧"
