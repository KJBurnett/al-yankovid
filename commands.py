"""Carry out a parsed chat command. Shared by every chat front-end."""
import logging
import uuid

import backlog
import failures
import personality
import stats_manager
import version_info

logger = logging.getLogger("AlYankoVid.Commands")


def dispatch(intent, ctx, request_queue, batch_state, batch_state_lock):
    """Reply to, or queue, one intent from transports.parse_command."""
    kind = intent[0]

    reply = version_info.command_reply(kind, ctx.service)
    if reply is not None:
        ctx.send(reply)
    elif kind == 'delete':
        logger.info(f"Processing {ctx.service} delete request: {intent[1]}")
        stats_manager.delete_archive(intent[1])
        ctx.send("Consider it gone! I've scrubbed that video from my digital accordion. 🪗🧹")
    elif kind == 'yank':
        _queue_yank(intent[1], ctx, request_queue, batch_state, batch_state_lock)
    elif kind == 'stats':
        stats_msg, top_user = stats_manager.get_formatted_stats()
        if top_user and top_user == ctx.user_id:
            stats_msg += f"\n\n{personality.get_top_user_quip()}"
        ctx.send(stats_msg)
    elif kind == 'conversational':
        ctx.send(personality.get_conversational())
    elif kind == 'greeting':
        ctx.send(personality.get_greeting())
    elif kind == 'sites':
        ctx.send(personality.get_sites_quip())


def _queue_yank(urls, ctx, request_queue, batch_state, batch_state_lock):
    requests = backlog.store.accept(ctx, urls)
    if not requests:
        logger.info(f"Skipping a {ctx.service} message that was already handled.")
        return
    if len(requests) > 1:
        _start_batch(requests, ctx, batch_state, batch_state_lock)
        ctx.send(personality.get_batch_ack(len(requests)))
    _enqueue(requests, request_queue)


def queue_backlog(requests, request_queue, batch_state, batch_state_lock):
    """Announce Al's return in each chat that has unanswered requests, then queue them.

    Chats without any get no message. Takes requests from backlog.store.
    """
    chats = {}
    for req in requests:
        by_url = chats.setdefault(req.reply_context.chat_id, {})
        if req.url in by_url:
            backlog.store.finish(req.job_id)  # people repeat themselves when nobody answers
        else:
            by_url[req.url] = req

    for by_url in chats.values():
        chat_requests = list(by_url.values())
        ctx = chat_requests[0].reply_context
        logger.info(f"Back online: {len(chat_requests)} backlogged URL(s) in one {ctx.service} chat.")
        try:
            ctx.send(personality.get_back_online(list(by_url)))
        except Exception as e:
            logger.warning(f"Could not announce the {ctx.service} backlog: {failures.redact(str(e))}")
        if len(chat_requests) > 1:
            _start_batch(chat_requests, ctx, batch_state, batch_state_lock)
        _enqueue(chat_requests, request_queue)


def _start_batch(requests, ctx, batch_state, batch_state_lock):
    batch_id = str(uuid.uuid4())
    with batch_state_lock:
        batch_state[batch_id] = {
            'total': len(requests),
            'results': [],
            'reply_context': ctx,
            'user_id': ctx.user_id,
        }
    for req in requests:
        req.batch_id = batch_id


def _enqueue(requests, request_queue):
    for req in requests:
        logger.info(f"Queuing {req.reply_context.service} URL (batch_id={req.batch_id}): {req.url}")
        request_queue.put(req)
