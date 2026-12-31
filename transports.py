import re
from dataclasses import dataclass, field
from typing import Optional, Any

import signal_manager
import config

_SERVICE_LABELS = {"signal": "Signal", "rocketchat": "Rocket.Chat", "discord": "Discord"}


def service_label(service):
    return _SERVICE_LABELS.get(service, service)


class UploadTooLargeError(Exception):
    """Raised by a reply context when the chat refuses a file for its size."""


@dataclass
class YankRequest:
    url: str
    user_id: str
    batch_id: Optional[str]
    reply_context: Any  # SignalReplyContext | RocketChatReplyContext | DiscordReplyContext
    job_id: Optional[str] = None  # key in backlog.store


@dataclass
class UploadRetry:
    """Resend an already-archived video whose upload failed. No download or conversion."""
    url: str
    user_id: str
    batch_id: Optional[str]
    reply_context: Any
    message: str
    video_path: str
    attempt: int  # 1-based round of delayed retries
    job_id: Optional[str] = None


@dataclass
class SignalReplyContext:
    process: Any
    group_id: Optional[str]
    recipient_number: Optional[str]
    user_id: str
    source_id: str
    service: str = "signal"
    message_id: Optional[str] = None

    @property
    def chat_id(self) -> str:
        return f"group:{self.group_id}" if self.group_id else f"user:{self.user_id}"

    def send(self, message, attachments=None):
        return signal_manager.send_message(self.process, self.group_id, self.user_id, message, attachments)

    def upload_limit_mb(self) -> int:
        return config.UPLOAD_LIMIT_MB


@dataclass
class RocketChatReplyContext:
    manager: Any  # RocketChatManager
    room_id: str
    user_id: str    # RC username (folder/stats key)
    source_id: str  # RC immutable _id
    service: str = "rocketchat"
    message_id: Optional[str] = None

    @property
    def chat_id(self) -> str:
        return self.room_id

    def send(self, message, attachments=None):
        return self.manager.send(self.room_id, message, attachments)

    def upload_limit_mb(self) -> int:
        return self.manager.max_upload_mb


@dataclass
class DiscordReplyContext:
    manager: Any  # DiscordManager
    target: Any     # where replies go: a channel or a /yank interaction
    user_id: str    # "discord-<id>" (folder/stats key)
    source_id: str  # Discord username, shown in stats
    limit_mb: float
    default_limit_mb: float
    service: str = "discord"
    message_id: Optional[str] = None

    @property
    def chat_id(self) -> str:
        return str(self.target.channel_id)

    def send(self, message, attachments=None):
        try:
            return self.manager.send(self.target, message, attachments)
        except UploadTooLargeError:
            self.limit_mb = min(self.limit_mb, self.default_limit_mb)
            raise

    def upload_limit_mb(self) -> float:
        return self.limit_mb


def parse_command(message_text, is_mentioned, is_dm, *, mention_name=None):
    """Classify an incoming message into a CommandIntent tuple.

    Returns one of:
      ('delete', url)
      ('yank', [urls])
      ('stats',)
      ('conversational',)
      ('greeting',)
      ('sites',)
      ('version',)
      ('help',)
      ('ignore',)
    """
    # Delete
    delete_match = re.search(r'(?:Al\s+delete|delete)\s+(https?://\S+)', message_text, re.IGNORECASE)
    if delete_match:
        return ('delete', delete_match.group(1))

    # URL extraction
    tokens = re.split(r'[\s,]+', message_text)
    urls = [t.strip('.,;') for t in tokens if re.match(r'https?://', t)]
    is_yank = bool(re.search(r'\b(?:Yank|Yoink)\b', message_text, re.IGNORECASE))

    if (is_yank or is_mentioned or is_dm) and urls:
        return ('yank', urls)

    # Treat help and version aliases as commands, not words in normal chatter.
    if is_mentioned or is_dm:
        command = message_text.strip()
        if is_mentioned:
            # Signal represents a native mention with U+FFFC; Rocket.Chat
            # includes its configured @username in the text.
            mention = (
                r"@(?:" + re.escape(mention_name) + r"|Al YankoVid)"
                if mention_name else r"@Al YankoVid"
            )
            command = re.sub(
                rf"^(?:\ufffc|{mention})(?=[\s,:]|$)[\s,:]*",
                "", command, count=1, flags=re.IGNORECASE,
            )
        match = re.fullmatch(r"(about|version|help)[!?]?", command, re.IGNORECASE)
        if match:
            return ('help',) if match.group(1).lower() == "help" else ('version',)

    # Stats
    if re.search(r'\b(Al,?\s+stats|stats,?\s+Al)\b', message_text, re.IGNORECASE) or \
       (is_mentioned and re.search(r'\bstats\b', message_text, re.IGNORECASE)):
        return ('stats',)

    # Conversational
    if re.search(r"\bAl,?\s+(how\s+are\s+you|how's\s+it\s+going|what's\s+up|howdy)\b", message_text, re.IGNORECASE) or \
       re.search(r"\b(how\s+are\s+you|how's\s+it\s+going|what's\s+up|howdy),?\s+Al\b", message_text, re.IGNORECASE) or \
       (is_mentioned and re.search(r"\b(how\s+are\s+you|how's\s+it\s+going|what's\s+up|howdy)\b", message_text, re.IGNORECASE)):
        return ('conversational',)

    # Greeting
    if re.search(r'\b(Al,?\s+(hi|hello|hey|yo|howdy)|(hi|hello|hey|yo|howdy)\s+,?Al)\b', message_text, re.IGNORECASE) or \
       (is_mentioned and re.search(r'\b(hi|hello|hey|yo|howdy)\b', message_text, re.IGNORECASE)):
        return ('greeting',)

    # Sites
    if re.search(r'\b(Al,?\s+sites|sites,?\s+Al)\b', message_text, re.IGNORECASE) or \
       (is_mentioned and re.search(r'\bsites\b', message_text, re.IGNORECASE)):
        return ('sites',)

    return ('ignore',)
