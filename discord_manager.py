"""Discord front-end: server mentions, bot DMs, and a /yank command usable anywhere.

discord.py runs on its own event loop in a background thread. The rest of the
bot is synchronous, so send() is a blocking call made from other threads, and
handlers hand blocking work to a thread to keep the event loop free.
"""
import asyncio
import concurrent.futures
import datetime
import logging
import re
import threading
from dataclasses import dataclass

import aiohttp
import discord
from discord import app_commands

import backlog
import commands
from transports import DiscordReplyContext, UploadTooLargeError, parse_command

logger = logging.getLogger("AlYankoVid.Discord")

# Discord's limit without boosts. discord.py may still assume an older, lower one.
DEFAULT_UPLOAD_LIMIT_MB = 20
MAX_MESSAGE_CHARS = 2000
TEXT_TIMEOUT_SECONDS = 60
UPLOAD_TIMEOUT_SECONDS = 300
RECONNECT_DELAYS_SECONDS = (10, 30, 60, 300)
HEARTBEAT_SECONDS = 30

_ENTITY_TOO_LARGE = 40005
_EXPIRED_INTERACTION_CODES = (10015, 50027)  # unknown webhook, invalid webhook token

NOT_ALLOWED_MESSAGE = "Sorry, my accordion only plays for people my owner has approved. 🪗"
ONE_URL_MESSAGE = "Give me exactly one video link, starting with http:// or https://."
NO_DELETE_MESSAGE = "I can't delete archived videos from Discord."


@dataclass
class ChannelTarget:
    channel_id: int


@dataclass
class InteractionTarget:
    """A /yank call. Its single reply is edited in place as the job progresses."""
    interaction: discord.Interaction
    channel_id: int


def parse_ids(value, setting):
    ids = set()
    for item in value.split(","):
        item = item.strip()
        if item.isdecimal():
            ids.add(int(item))
        elif item:
            logger.warning(f"Ignoring an entry in {setting} that is not a numeric ID.")
    return ids


def split_message(text, limit=MAX_MESSAGE_CHARS):
    """Split text into chunks Discord accepts, at line breaks where possible."""
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 1, limit + 1)
        if cut == -1:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


def shorten(text, limit=MAX_MESSAGE_CHARS):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def hide_link_previews(text):
    return re.sub(r"(?<!<)https?://[^\s<>]+", r"<\g<0>>", text)


def unwrap_links(text):
    """Remove the <link> and ||spoiler|| wrappers people put around URLs."""
    return re.sub(r"<(https?://[^\s<>]+)>", r"\1", text).replace("||", " ")


class DiscordManager:
    def __init__(self, token, allowed_user_ids, allowed_server_ids, message_content,
                 request_queue, shutdown_event, batch_state, batch_state_lock):
        self._token = token
        self._allowed_user_ids = parse_ids(allowed_user_ids, "DISCORD_ALLOWED_USER_IDS")
        self._allowed_server_ids = parse_ids(allowed_server_ids, "DISCORD_ALLOWED_SERVER_IDS")
        self._message_content = message_content
        self._request_queue = request_queue
        self._shutdown_event = shutdown_event
        self._batch_state = batch_state
        self._batch_state_lock = batch_state_lock
        self._client = None
        self._loop = None
        self._connected = False
        self._session = 0        # counts fresh sessions; a resumed one is not new
        self._caught_up = False  # no missed messages left to look for in this session
        self._catch_up_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self):
        if not self._token:
            raise ValueError("DISCORD_ENABLED is on but DISCORD_BOT_TOKEN is empty")
        if not self._allowed_user_ids and not self._allowed_server_ids:
            logger.warning("DISCORD_ALLOWED_USER_IDS and DISCORD_ALLOWED_SERVER_IDS are both empty, so nobody "
                           "can use the bot on Discord. Message or mention it to see your user ID in this log.")
        threading.Thread(target=lambda: asyncio.run(self._run()), daemon=True, name="discord").start()

    def stop(self):
        client, loop = self._client, self._loop
        if client is None or loop is None or not loop.is_running():
            return
        try:
            asyncio.run_coroutine_threadsafe(client.close(), loop).result(timeout=5)
        except Exception as e:
            logger.warning(f"Discord did not close cleanly: {type(e).__name__}")

    async def _run(self):
        self._loop = asyncio.get_running_loop()
        failures = 0
        while not self._shutdown_event.is_set():
            self._client = self._build_client()
            try:
                async with self._client:
                    await self._client.start(self._token)
                return  # closed on purpose
            except discord.LoginFailure:
                logger.error("Discord rejected DISCORD_BOT_TOKEN. Reset the token in the Developer Portal, "
                             "update the setting, and restart. Discord stays off until then.")
                return
            except discord.PrivilegedIntentsRequired:
                logger.error("DISCORD_MESSAGE_CONTENT is on, but Message Content Intent is off on the Bot page "
                             "of the Developer Portal. Turn it on there, or turn the setting off, and restart. "
                             "Discord stays off until then.")
                return
            except Exception as e:
                delay = RECONNECT_DELAYS_SECONDS[min(failures, len(RECONNECT_DELAYS_SECONDS) - 1)]
                failures += 1
                logger.error(f"Discord connection failed ({type(e).__name__}: {e}); retrying in {delay}s.")
                await asyncio.sleep(delay)

    def _build_client(self):
        intents = discord.Intents.none()
        intents.guilds = True
        intents.guild_messages = True
        intents.dm_messages = True
        intents.message_content = self._message_content
        client = discord.Client(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        tree = app_commands.CommandTree(client)

        @tree.command(name="yank", description="Download a video and post it here")
        @app_commands.describe(url="Link to the video")
        @app_commands.allowed_installs(guilds=True, users=True)
        @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
        async def yank(interaction: discord.Interaction, url: str):
            await self._on_yank_command(interaction, url)

        @client.event
        async def setup_hook():
            self._heartbeat_task = asyncio.create_task(self._heartbeat(client))
            try:
                await tree.sync()
            except discord.HTTPException as e:
                logger.error(f"Could not register /yank with Discord: {e}")

        @client.event
        async def on_ready():
            servers = ", ".join(f"{g.name} ({g.id})" for g in client.guilds) or "none"
            logger.info(f"Discord connected as {client.user}. Servers: {servers}")
            await self._catch_up()

        @client.event
        async def on_disconnect():
            self._connected = False

        @client.event
        async def on_resumed():
            self._connected = True  # Discord has replayed what was missed

        @client.event
        async def on_message(message):
            await self._on_message(message)

        return client

    # ------------------------------------------------------------------
    # Catching up after downtime
    # ------------------------------------------------------------------

    async def _heartbeat(self, client):
        while not client.is_closed():
            if self._connected and self._caught_up:
                await asyncio.to_thread(backlog.store.mark_online, "discord")
            await asyncio.sleep(HEARTBEAT_SECONDS)

    async def _catch_up(self):
        """Queue interrupted requests and those sent while offline."""
        self._connected = True
        self._caught_up = False
        self._session += 1
        session = self._session
        since = backlog.store.missed_since("discord")
        async with self._catch_up_lock:
            by_chat = {}
            for req in backlog.store.take_interrupted("discord", self._saved_context):
                by_chat.setdefault(req.reply_context.chat_id, []).append(req)
            try:
                if since is not None:
                    since = datetime.datetime.fromtimestamp(since, datetime.timezone.utc)
                    for channel in await self._channels_active_since(since):
                        chat_id = str(channel.id)
                        await self._collect_missed(channel, since, by_chat.setdefault(chat_id, []))
                        await self._queue_backlog(by_chat.pop(chat_id))
                if session == self._session:
                    self._caught_up = True
            except Exception as e:
                logger.error("Could not check Discord for missed messages; trying again at the next "
                             f"connection: {type(e).__name__}: {e}")
            finally:
                for requests in by_chat.values():
                    await self._queue_backlog(requests)

    async def _queue_backlog(self, requests):
        await asyncio.to_thread(commands.queue_backlog, requests, self._request_queue,
                                self._batch_state, self._batch_state_lock)

    def _saved_context(self, entry):
        # A saved /yank can no longer edit its own reply, so it goes to the channel instead.
        channel_id = int(entry["chat_id"])
        channel = self._client.get_channel(channel_id)
        return DiscordReplyContext(
            manager=self, target=ChannelTarget(channel_id), user_id=entry["user_id"],
            source_id=entry["source_id"], limit_mb=self._limit_mb(getattr(channel, "guild", None)),
            default_limit_mb=DEFAULT_UPLOAD_LIMIT_MB,
        )

    async def _channels_active_since(self, since):
        channels = []
        for guild in self._client.guilds:
            for channel in [*guild.text_channels, *guild.voice_channels, *guild.stage_channels, *guild.threads]:
                last_id = channel.last_message_id
                if last_id and discord.utils.snowflake_time(last_id) > since:
                    channels.append(channel)
        # Discord does not list a bot's DMs, but opening one again returns the same channel.
        for user_id in self._allowed_user_ids:
            try:
                channels.append(await self._client.create_dm(discord.Object(user_id)))
            except (discord.Forbidden, discord.NotFound) as e:
                logger.info(f"Could not open a DM with Discord user {user_id}: {e}")
            except discord.HTTPException as e:
                if e.status >= 500 or e.status == 429:
                    raise
                logger.info(f"Could not open a DM with Discord user {user_id}: {e}")
        return channels

    async def _collect_missed(self, channel, since, collected):
        """Add the channel's Yank messages sent after since that were not handled yet."""
        try:
            async for message in channel.history(after=since, limit=None, oldest_first=True):
                parsed = self._parse_message(message)
                if parsed and parsed[0][0] == "yank":
                    intent, ctx = parsed
                    collected += backlog.store.accept(ctx, intent[1])
        except (discord.Forbidden, discord.NotFound):
            logger.warning(f"Discord did not allow reading missed messages in channel {channel.id}. "
                           "Give the bot the Read Message History permission there.")

    # ------------------------------------------------------------------
    # Incoming
    # ------------------------------------------------------------------

    def _is_allowed(self, user_id, server_id):
        """Approved users may use the bot anywhere; everyone may in an approved server."""
        return user_id in self._allowed_user_ids or server_id in self._allowed_server_ids

    def _normalize(self, message):
        """Return (text, mentioned), with mentions of the bot written as "@Al YankoVid"."""
        bot_mentions = [f"<@{self._client.user.id}>", f"<@!{self._client.user.id}>"]
        if message.guild is not None and message.guild.self_role is not None:
            # Discord's picker offers the bot's own role under the same name.
            bot_mentions.append(message.guild.self_role.mention)
        pattern = "|".join(re.escape(m) for m in bot_mentions)
        # Checked in the text because message.mentions also includes replies to the bot.
        text, count = re.subn(pattern, "@Al YankoVid ", message.content)
        return unwrap_links(text).strip(), count > 0

    @staticmethod
    def _limit_mb(guild):
        if guild is None:
            return DEFAULT_UPLOAD_LIMIT_MB
        return max(DEFAULT_UPLOAD_LIMIT_MB, guild.filesize_limit / (1024 * 1024))

    def _parse_message(self, message):
        """Return (intent, reply context), or None for messages that Al must not react to."""
        if message.author.bot or message.webhook_id:
            return None
        text, mentioned = self._normalize(message)
        is_dm = message.guild is None
        intent = parse_command(text, mentioned, is_dm)

        if not self._is_allowed(message.author.id, None if is_dm else message.guild.id):
            if mentioned or is_dm:
                logger.info(f"Ignoring Discord user {message.author.id}: neither the user nor the server is allowed.")
            return None
        if intent[0] == "ignore" or (intent[0] == "delete" and not (mentioned or is_dm)):
            return None

        ctx = self._context(ChannelTarget(message.channel.id), message.author, self._limit_mb(message.guild))
        ctx.message_id = str(message.id)
        return intent, ctx

    async def _on_message(self, message):
        parsed = self._parse_message(message)
        if parsed is None:
            return
        intent, ctx = parsed
        if intent[0] == "delete":
            await asyncio.to_thread(ctx.send, NO_DELETE_MESSAGE)
            return
        await self._dispatch(intent, ctx)

    async def _on_yank_command(self, interaction, url):
        if not self._is_allowed(interaction.user.id, interaction.guild_id):
            logger.info(f"Refusing /yank from Discord user {interaction.user.id}: "
                        "neither the user nor the server is allowed.")
            await interaction.response.send_message(NOT_ALLOWED_MESSAGE, ephemeral=True)
            return
        intent = parse_command("Yank " + unwrap_links(url), False, False)
        if intent[0] != "yank" or len(intent[1]) != 1:
            await interaction.response.send_message(ONE_URL_MESSAGE, ephemeral=True)
            return
        await interaction.response.defer()
        ctx = self._context(InteractionTarget(interaction, interaction.channel_id), interaction.user,
                            interaction.filesize_limit / (1024 * 1024))
        await self._dispatch(intent, ctx)

    def _context(self, target, user, limit_mb):
        return DiscordReplyContext(
            manager=self, target=target, user_id=f"discord-{user.id}", source_id=user.name,
            limit_mb=limit_mb, default_limit_mb=DEFAULT_UPLOAD_LIMIT_MB,
        )

    async def _dispatch(self, intent, ctx):
        # ctx.send() blocks on this event loop, so it must run in another thread.
        await asyncio.to_thread(commands.dispatch, intent, ctx, self._request_queue,
                                self._batch_state, self._batch_state_lock)

    # ------------------------------------------------------------------
    # Outgoing (called from other threads)
    # ------------------------------------------------------------------

    def send(self, target, message, attachments=None):
        """Send text or one file and wait for the result.

        Text never raises. For a file, returns True when delivered and False
        when a later retry may work; raises UploadTooLargeError when Discord
        refuses its size, or the original error when a retry would not help.
        """
        path = attachments[0] if attachments else None
        timeout = UPLOAD_TIMEOUT_SECONDS if path else TEXT_TIMEOUT_SECONDS
        try:
            future = asyncio.run_coroutine_threadsafe(self._deliver(target, message, path), self._loop)
            try:
                future.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                future.cancel()
                raise
            return True
        except Exception as e:
            logger.warning(f"Discord {'upload' if path else 'message'} failed: {type(e).__name__}: {e}")
            if not path:
                return False
            if isinstance(e, discord.HTTPException):
                if e.status == 413 or e.code == _ENTITY_TOO_LARGE:
                    raise UploadTooLargeError(str(e)) from e
                if e.status >= 500 or e.status == 429:
                    return False
                raise
            # Timeouts are OSError subclasses on current Python versions.
            if isinstance(e, (aiohttp.ClientError, OSError, concurrent.futures.TimeoutError)) \
                    and not isinstance(e, FileNotFoundError):
                return False
            raise

    async def _deliver(self, target, message, path):
        text = hide_link_previews(message)
        if isinstance(target, InteractionTarget) and not target.interaction.is_expired():
            try:
                await target.interaction.edit_original_response(
                    content=shorten(text), attachments=[discord.File(path)] if path else [])
                return
            except discord.HTTPException as e:
                if e.code not in _EXPIRED_INTERACTION_CODES:
                    raise
        # Discord stops accepting /yank replies after 15 minutes. The channel still
        # works if the bot is a member there, but not in DMs between other people.
        channel = self._client.get_partial_messageable(target.channel_id)
        if path:
            await channel.send(shorten(text), file=discord.File(path))
            return
        for chunk in split_message(text):
            await channel.send(chunk)
