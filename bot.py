import dataclasses
import json
import threading
import time
import os
import sys
import re
import logging
import signal
import random
import subprocess
import queue

import backlog
import commands
import delivery
import failures
import video_handler
import signal_manager
import personality
import stats_manager
from config import BOT_NUMBER, BOT_UUID, LOGS_DIR
from log_retention import DailyLogHandler
from transports import SignalReplyContext, UploadRetry, UploadTooLargeError, parse_command, service_label

# Ensure logs directory exists
os.makedirs(LOGS_DIR, exist_ok=True)

# Logging Setup
# One file per day; files expire after log_retention.RETENTION_DAYS.
file_handler = DailyLogHandler(LOGS_DIR)

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        file_handler
    ]
)
logger = logging.getLogger("AlYankoVid")
logger.info(f"Logging to {file_handler.baseFilename}")

# Global shutdown event
shutdown_event = threading.Event()

# Request Queue for Sequential Processing
request_queue = queue.Queue()

# Batch State Tracking: {batch_id: {total, results, reply_context, user_id}}
batch_state = {}
batch_state_lock = threading.Lock()

# Signal requests that arrived while the bot was offline
signal_backlog = backlog.SignalCollector()

# --- Exception Handling Hooks ---
def handle_uncaught_exception(exc_type, exc_value, exc_traceback):
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return
    logger.critical("Uncaught exception:", exc_info=(exc_type, exc_value, exc_traceback))

sys.excepthook = handle_uncaught_exception

def handle_thread_exception(args):
    """Capture unhandled exceptions in threads (like subprocess readers)."""
    logger.critical(f"Uncaught exception in thread {args.thread.name}:",
                    exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

threading.excepthook = handle_thread_exception
# -------------------------------

def signal_handler(sig, frame):
    logger.info("Shutdown signal received (Ctrl+C)...")
    shutdown_event.set()

signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)

# After the immediate send attempts fail, the saved video is re-sent in the
# background after each of these delays (each round makes the same attempts).
UPLOAD_RETRY_DELAYS_SECONDS = (30, 120, 300)

UPLOAD_RETRYING_MESSAGE = (
    "I yanked the video, but {service} won't take the upload right now. 🪗 "
    "I saved it and I'll keep trying for the next few minutes. No need to Yank it again!"
)
UPLOAD_FAILED_MESSAGE = (
    "I tried for several minutes and {service} kept rejecting the upload, so something is wrong "
    "with my {service} upload process, not the video. 🪗💥 I saved it in my archive; once my "
    "upload process is fixed, a Yank will send the saved copy."
)

def _log_yank_failure(url, stage, category, detail):
    """One greppable line per failed yank: which stage, why, and the underlying error."""
    logger.error(f"Yank failed: stage={stage or 'unknown'} reason={category} "
                 f"url={failures.redact(url)} error={detail or 'n/a'}")

def worker_thread():
    """Worker thread that processes video requests sequentially."""
    logger.info("Worker thread started, waiting for jobs...")
    while not shutdown_event.is_set():
        try:
            req = request_queue.get(timeout=1.0)
            if isinstance(req, UploadRetry):
                handle_upload_retry(req)
            else:
                logger.info(f"Worker picked up job: {req.url} for {req.user_id}")
                handle_video_request(req)
            request_queue.task_done()
        except queue.Empty:
            continue
        except Exception as e:
            logger.error(f"Worker thread error: {e}", exc_info=True)

def _record_batch_result(batch_id, url, success):
    """Record the result of one URL in a batch and send the summary if all are done."""
    with batch_state_lock:
        state = batch_state.get(batch_id)
        if state is None:
            return
        state['results'].append((url, success))
        if len(state['results']) < state['total']:
            return
        results = state['results']
        reply_context = state['reply_context']
        del batch_state[batch_id]

    header = personality.get_batch_complete()
    lines = [f"{'✅' if ok else '❌'} {u}" for u, ok in results]
    msg = header + "\n" + "\n".join(lines)
    logger.info(f"Batch {batch_id} complete, sending summary.")
    reply_context.send(msg)

def _finish_job(job, success):
    if job.batch_id is not None:
        _record_batch_result(job.batch_id, job.url, success)
    # Stopping the bot can also kill the download. Keep that request for the next start.
    if success or not shutdown_event.is_set():
        backlog.store.finish(job.job_id)

def _schedule_upload_retry(job):
    """Queue job after its round's delay, so the worker keeps serving other requests meanwhile."""
    delay = UPLOAD_RETRY_DELAYS_SECONDS[job.attempt - 1]
    logger.warning(f"Upload failed for {job.url}; retrying upload "
                   f"{job.attempt}/{len(UPLOAD_RETRY_DELAYS_SECONDS)} in {delay}s from the archive.")
    timer = threading.Timer(delay, request_queue.put, args=(job,))
    timer.daemon = True
    timer.start()

def handle_upload_retry(job):
    """Re-send an archived video whose upload failed; reschedule or give up."""
    rounds = len(UPLOAD_RETRY_DELAYS_SECONDS)
    ctx = job.reply_context
    service_name = service_label(ctx.service)
    success = False
    finished = True
    try:
        if not os.path.exists(job.video_path):
            _log_yank_failure(job.url, failures.STAGE_UPLOAD, failures.UNKNOWN,
                              "archived file disappeared before the upload retry")
            ctx.send(failures.chat_message(failures.STAGE_UPLOAD, failures.UNKNOWN))
            stats_manager.log_failure(job.user_id, ctx.source_id, job.url,
                                      f"{failures.STAGE_UPLOAD}/{failures.UNKNOWN}", service=ctx.service)
            return

        logger.info(f"Upload retry {job.attempt}/{rounds} for {job.url}.")
        sent = ctx.send(job.message, [job.video_path])
        if sent is not False:
            logger.info(f"Upload for {job.url} succeeded on retry {job.attempt}/{rounds}.")
            success = True
        elif job.attempt < rounds:
            _schedule_upload_retry(dataclasses.replace(job, attempt=job.attempt + 1))
            finished = False
        else:
            _log_yank_failure(job.url, failures.STAGE_UPLOAD, failures.UNKNOWN,
                              f"{service_name} rejected the upload in all {rounds + 1} rounds (see warnings above)")
            hint = " and the signal-cli version" if ctx.service == "signal" else ""
            logger.error(f"{service_name} upload process looks broken: every send attempt for this video was "
                         f"rejected. Check the errors above{hint}.")
            ctx.send(UPLOAD_FAILED_MESSAGE.format(service=service_name))
            stats_manager.log_failure(job.user_id, ctx.source_id, job.url,
                                      f"{failures.STAGE_UPLOAD}/{failures.UNKNOWN}", service=ctx.service)
    except Exception as e:
        logger.error(f"Upload retry for {job.url} crashed: {failures.redact(str(e))}", exc_info=True)
    finally:
        if finished:
            _finish_job(job, success)

def _send_video(ctx, message, video_path, url, on_encode):
    """Send the archived video, or a smaller copy that fits this chat. Returns (sent, path sent)."""
    while True:
        limit_mb = ctx.upload_limit_mb()
        path = delivery.get_deliverable(video_path, limit_mb, url=url, on_encode=on_encode)
        try:
            return ctx.send(message, [path]), path
        except UploadTooLargeError as e:
            # The chat may enforce less than it advertised; ctx then reports a lower limit.
            if ctx.upload_limit_mb() >= limit_mb:
                raise video_handler.FileTooLargeError(
                    f"{ctx.service} refused a file under its {limit_mb:g} MB limit") from e
            logger.warning(f"{ctx.service} refused {os.path.basename(path)}; "
                           f"trying again under {ctx.upload_limit_mb():g} MB.")

def _no_video_message(reason):
    """A joke, then the real reason. Only for failures where no video was saved."""
    return f"{personality.get_error()}\n\n{reason}"

def handle_video_request(req):
    """Handles a single video archival request."""
    url = req.url
    user_id = req.user_id
    ctx = req.reply_context
    logger.info(f"Processing request for {url} from {user_id}")
    success = False
    upload_retry_scheduled = False
    backlog.store.mark_started(req.job_id)

    # 1. Acknowledge with a whacky ACK quip
    ctx.send(personality.get_ack())

    # 2. Process
    try:
        def notify_heavy_compression():
            quip = personality.get_heavy_compression_quip()
            logger.info(f"File too large, sending heavy compression notification: {quip}")
            ctx.send(quip)

        def notify_retry(error=None):
            stage = getattr(error, 'stage', None)
            category = getattr(error, 'category', failures.UNKNOWN)
            logger.info(f"Notifying chat of automatic retry after {stage or 'unknown'} failure ({category}).")
            ctx.send(failures.retry_message(stage, category))

        video_data = video_handler.process_video(
            url, user_id=user_id,
            progress_callback=notify_heavy_compression,
            retry_callback=notify_retry,
            upload_limit_mb=ctx.upload_limit_mb(),
            service=ctx.service,
        )
        video_path, title, description, metadata_path, sub_path, extractor_service, has_audio = video_data

        if video_path and os.path.exists(video_path):
            quip = personality.get_quip(service_label(ctx.service))
            msg_parts = [quip]

            if extractor_service == 'TikTok':
                caption = title if title else description
                display_caption = caption.strip() if caption and caption.strip() else "N/A"
                msg_parts.append(f"== Caption ==\n{display_caption}")
            else:
                display_title = title.strip() if title and title.strip() else "N/A"
                display_description = description.strip() if description and description.strip() else "N/A"
                msg_parts.append(f"== Title ==\n{display_title}")
                msg_parts.append(f"== Description ==\n{display_description}")

            if not has_audio:
                msg_parts.append("Accordion autopsy: this version of the video came through without an audio stream, so it'll play silent.")

            final_message = "\n\n".join(msg_parts)

            size_mb = os.path.getsize(video_path) / (1024 * 1024)
            logger.info(f"Processed {url}; archived {size_mb:.2f} MB, sending to {ctx.service}.")

            def record_archive():
                stats_manager.log_archive(user_id, ctx.source_id, url, video_path,
                                          metadata_path=metadata_path, subtitle_path=sub_path,
                                          service=ctx.service)

            try:
                sent, sent_path = _send_video(ctx, final_message, video_path, url, notify_heavy_compression)
            except Exception:
                record_archive()  # the full version is saved even though nothing was sent
                raise
            if sent is True:
                logger.info(f"Upload confirmed for {url}.")
            elif sent is None:
                logger.info(f"Upload for {url} sent; no delivery confirmation available.")

            # 3. Log Stats (also indexes the archive, so a re-Yank only retries the upload)
            record_archive()
            if sent is False:
                ctx.send(UPLOAD_RETRYING_MESSAGE.format(service=service_label(ctx.service)))
                _schedule_upload_retry(UploadRetry(
                    url=url, user_id=user_id, batch_id=req.batch_id, reply_context=ctx,
                    message=final_message, video_path=sent_path, attempt=1,
                    job_id=req.job_id,
                ))
                upload_retry_scheduled = True
            else:
                success = True
        else:
            logger.warning(f"Failed to process {url}")
            ctx.send(_no_video_message(failures.chat_message(failures.STAGE_DOWNLOAD, failures.UNKNOWN)))
            stats_manager.log_failure(user_id, ctx.source_id, url, "Unknown failure (no video path)",
                                      service=ctx.service)

    except video_handler.TooLongToShrinkError as e:
        _log_yank_failure(url, failures.STAGE_PROCESSING, "too_long", str(e))
        ctx.send(e.chat_message(service_label(ctx.service)))
        stats_manager.log_failure(user_id, ctx.source_id, url, "Too long to shrink", service=ctx.service)
    except video_handler.FileTooLargeError as e:
        _log_yank_failure(url, failures.STAGE_PROCESSING, "too_large", str(e))
        ctx.send(f"This video is too massive for {service_label(ctx.service)}! "
                 "It's bigger than my Accordion collection!")
        stats_manager.log_failure(user_id, ctx.source_id, url, "File too large", service=ctx.service)
    except video_handler.VideoHandlerError as e:
        # Unsupported URL, metadata or download failure: str(e) is the chat-safe reply.
        _log_yank_failure(url, e.stage, e.category, e.detail)
        ctx.send(_no_video_message(str(e)))
        stats_manager.log_failure(user_id, ctx.source_id, url, f"{e.stage}/{e.category}",
                                  service=ctx.service)
    except Exception as e:
        logger.error(f"Unexpected error processing {url}: {failures.redact(str(e))}", exc_info=True)
        _log_yank_failure(url, None, failures.UNKNOWN, failures.redact(str(e)))
        ctx.send(failures.chat_message(None, failures.UNKNOWN))
        stats_manager.log_failure(user_id, ctx.source_id, url, f"unknown/{failures.UNKNOWN}",
                                  service=ctx.service)
    finally:
        # A scheduled upload retry finishes the job itself.
        if not upload_retry_scheduled:
            _finish_job(req, success)

def process_incoming_message(line, process):
    try:
        msg = json.loads(line)
        if signal_manager.handle_rpc_response(msg):
            return
        if 'method' in msg and msg['method'] == 'receive':
            envelope = msg.get('params', {}).get('envelope', {})
            data_message = envelope.get('dataMessage')

            if data_message:
                message_text = (data_message.get('message') or '').strip()
                source = envelope.get('source')
                if message_text:
                    user_id = source if isinstance(source, str) else (source.get('uuid') or source.get('number') or 'Unknown')
                    source_number = source if isinstance(source, str) else (source.get('number') or source.get('uuid') or 'Unknown')

                    group_info = data_message.get('groupInfo')
                    group_id = group_info.get('groupId') if group_info else None

                    mentions = data_message.get('mentions', [])
                    body_ranges = data_message.get('bodyRanges', [])
                    is_mentioned = False

                    for mention in mentions:
                        if (BOT_NUMBER and mention.get('number') == BOT_NUMBER) or (BOT_UUID and mention.get('uuid') == BOT_UUID):
                            is_mentioned = True
                            break

                    if not is_mentioned:
                        for r in body_ranges:
                            mention_uuid = r.get('mentionUuid') or r.get('uuid')
                            if (BOT_UUID and mention_uuid == BOT_UUID) or (BOT_NUMBER and r.get('number') == BOT_NUMBER):
                                is_mentioned = True
                                break

                    if group_id:
                        # Never log chat text: most group messages are not for the bot.
                        logger.info(f"Group message received. mentioned={is_mentioned}")

                    is_dm = group_id is None
                    intent = parse_command(message_text, is_mentioned, is_dm)
                    ctx = SignalReplyContext(
                        process=process,
                        group_id=group_id,
                        recipient_number=source_number,
                        user_id=user_id,
                        source_id=source_number,
                    )
                    sent_ms = envelope.get('serverReceivedTimestamp') or envelope.get('timestamp')
                    if envelope.get('timestamp'):
                        ctx.message_id = f"{user_id}:{envelope['timestamp']}"

                    if intent[0] == 'yank' and sent_ms and sent_ms / 1000 < signal_backlog.connected_at:
                        logger.info("Holding a Signal request that was sent while offline.")
                        signal_backlog.add(backlog.store.accept(ctx, intent[1]))
                        return

                    commands.dispatch(intent, ctx, request_queue, batch_state, batch_state_lock)

    except json.JSONDecodeError:
        pass
    except Exception as e:
        logger.error(f"Error processing line: {e}")

FATAL_SIGNAL_ERRORS = [
    "is not registered",
    "Invalid account",
]

SIGNAL_CLI_COMPAT_ERRORS = [
    "Unsupported protocol",
    "Unknown version",
    "NoSuchMethodError",
    "NoSuchFieldError",
    "IncompatibleClassChangeError",
    "Error while parsing incoming websocket message",
    "HTTP 426",
]

def _classify_signal_error(clean_line):
    lower_line = clean_line.lower()
    is_account_fatal = any(err.lower() in lower_line for err in FATAL_SIGNAL_ERRORS)
    is_compat_issue = any(err.lower() in lower_line for err in SIGNAL_CLI_COMPAT_ERRORS)
    return is_account_fatal, is_compat_issue

def _log_signal_cli_update_guidance():
    logger.error("Likely signal-cli compatibility failure detected.")
    logger.error("Refresh the container image to update signal-cli, then recreate the container.")
    logger.error("Suggested commands:")
    logger.error("  docker compose pull")
    logger.error("  docker compose up -d --force-recreate")
    logger.error("If you build locally instead of pulling:")
    logger.error("  docker compose build --no-cache")
    logger.error("  docker compose up -d --force-recreate")

def _log_signal_registration_guidance():
    config_dir = signal_manager.get_last_signal_config_dir() or "/app/data"
    logger.error("Signal account is not registered for configured BOT_NUMBER.")
    logger.error("Run these steps from the unRAID server terminal:")
    logger.error(f"  1) docker exec -it al-yankovid signal-cli --config {config_dir} listAccounts")
    logger.error(f"  2) docker exec -it al-yankovid signal-cli --config {config_dir} -u {BOT_NUMBER} register")
    logger.error(f"  3) docker exec -it al-yankovid signal-cli --config {config_dir} -u {BOT_NUMBER} verify <CODE>")
    logger.error("  4) docker restart al-yankovid")

def monitor_stderr(process, daemon_shutdown):
    """Monitor stderr in a separate thread."""
    update_guidance_logged = False
    registration_guidance_logged = False
    for line in process.stderr:
        if shutdown_event.is_set():
            break
        clean_line = line.strip()
        if clean_line:
            if "INFO" in clean_line:
                logger.info(f"Signal-cli: {clean_line}")
            else:
                logger.warning(f"Signal-cli Stderr: {clean_line}")
                is_account_fatal, is_compat_issue = _classify_signal_error(clean_line)
                if is_compat_issue and not update_guidance_logged:
                    _log_signal_cli_update_guidance()
                    update_guidance_logged = True
                if is_account_fatal and not registration_guidance_logged:
                    _log_signal_registration_guidance()
                    registration_guidance_logged = True
                if is_account_fatal or is_compat_issue:
                    logger.error(f"Fatal signal-cli error — shutting down to prevent restart loop: {clean_line}")
                    daemon_shutdown.set()
                    shutdown_event.set()
                    break

def _saved_signal_context(entry, process):
    kind, _, chat = entry["chat_id"].partition(":")
    return SignalReplyContext(
        process=process,
        group_id=chat if kind == "group" else None,
        recipient_number=entry["source_id"],
        user_id=entry["user_id"],
        source_id=entry["source_id"],
    )

def run_signal():
    """Keep the Signal daemon running and handle its messages until shutdown."""
    while not shutdown_event.is_set():
        logger.info("Starting Al YankoVid...")
        signal_backlog.begin_session()
        process = signal_manager.run_signal_daemon()
        interrupted = backlog.store.take_interrupted(
            "signal", lambda entry: _saved_signal_context(entry, process))
        if interrupted:
            signal_backlog.add(interrupted)

        daemon_shutdown = threading.Event()

        def monitor_wrapper(proc, event):
            while not event.is_set() and not shutdown_event.is_set():
                line = proc.stdout.readline()
                if not line:
                    event.set()
                    break
                process_incoming_message(line, proc)

        t_stdout = threading.Thread(target=monitor_wrapper, args=(process, daemon_shutdown), daemon=True)
        t_stderr = threading.Thread(target=monitor_stderr, args=(process, daemon_shutdown), daemon=True)
        t_stdout.start()
        t_stderr.start()

        logger.info("Signal-cli daemon started, waiting for messages...")

        try:
            while not shutdown_event.is_set() and not daemon_shutdown.is_set():
                if process.poll() is not None:
                    logger.error("Signal daemon process terminated.")
                    daemon_shutdown.set()
                    break
                missed = signal_backlog.take_ready()
                if missed:
                    commands.queue_backlog(missed, request_queue, batch_state, batch_state_lock)
                time.sleep(0.1)

        except KeyboardInterrupt:
            shutdown_event.set()
        finally:
            logger.info("Cleaning up Signal daemon...")
            daemon_shutdown.set()
            if process and process.poll() is None:
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/F', '/T', '/PID', str(process.pid)], capture_output=True)
                else:
                    process.terminate()

        if shutdown_event.is_set():
            break
        logger.info("Daemon crashed or exited. Restarting in 5 seconds...")
        time.sleep(5)

def main():
    import config as _config

    if not (_config.SIGNAL_ENABLED or _config.ROCKETCHAT_ENABLED or _config.DISCORD_ENABLED):
        logger.error("No chat is enabled. Set at least one of SIGNAL_ENABLED, ROCKETCHAT_ENABLED, "
                     "or DISCORD_ENABLED to true.")
        sys.exit(1)

    # Worker thread is started once; it no longer holds a reference to the Signal process
    t_worker = threading.Thread(target=worker_thread, daemon=True)
    t_worker.start()

    # Start Rocket.Chat manager if enabled
    rc_manager = None
    if _config.ROCKETCHAT_ENABLED:
        try:
            from rocket_chat_manager import RocketChatManager
            rc_manager = RocketChatManager(
                url=_config.ROCKETCHAT_URL,
                username=_config.ROCKETCHAT_USERNAME,
                password=_config.ROCKETCHAT_PASSWORD,
                bot_username=_config.ROCKETCHAT_BOT_USERNAME,
                request_queue=request_queue,
                shutdown_event=shutdown_event,
                batch_state=batch_state,
                batch_state_lock=batch_state_lock,
            )
            rc_manager.start()
            logger.info("Rocket.Chat manager started.")
        except Exception as e:
            logger.error(f"Rocket.Chat startup failed (other chats continue): {e}", exc_info=True)
            rc_manager = None

    # Start Discord manager if enabled
    discord_manager = None
    if _config.DISCORD_ENABLED:
        try:
            from discord_manager import DiscordManager
            discord_manager = DiscordManager(
                token=_config.DISCORD_BOT_TOKEN,
                allowed_user_ids=_config.DISCORD_ALLOWED_USER_IDS,
                allowed_server_ids=_config.DISCORD_ALLOWED_SERVER_IDS,
                message_content=_config.DISCORD_MESSAGE_CONTENT,
                request_queue=request_queue,
                shutdown_event=shutdown_event,
                batch_state=batch_state,
                batch_state_lock=batch_state_lock,
            )
            discord_manager.start()
        except Exception as e:
            logger.error(f"Discord startup failed (other chats continue): {e}", exc_info=True)
            discord_manager = None

    logger.info(f"Python {sys.version.split()[0]}; yt-dlp {video_handler._ytdlp_version() or '(version unknown)'} "
                f"via {video_handler.resolve_ytdlp_cmd()}")

    if _config.SIGNAL_ENABLED:
        run_signal()
    elif rc_manager or discord_manager:
        logger.info("Signal is off (SIGNAL_ENABLED=false).")
        while not shutdown_event.wait(1):
            pass
    else:
        logger.error("Signal is off and no other chat could start. See the errors above.")
        sys.exit(1)

    if rc_manager:
        rc_manager.stop()
    if discord_manager:
        discord_manager.stop()

    logger.info("Shutdown complete.")

if __name__ == "__main__":
    main()
