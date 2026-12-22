"""Carry out a parsed chat command. Shared by every chat front-end."""
import logging
import uuid

import personality
import stats_manager
import version_info
from transports import YankRequest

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
    batch_id = None
    if len(urls) > 1:
        batch_id = str(uuid.uuid4())
        with batch_state_lock:
            batch_state[batch_id] = {
                'total': len(urls),
                'results': [],
                'reply_context': ctx,
                'user_id': ctx.user_id,
            }
        ctx.send(personality.get_batch_ack(len(urls)))
    logger.info(f"Queuing {len(urls)} {ctx.service} URL(s), batch_id={batch_id}")
    for url in urls:
        logger.info(f"  Queuing: {url}")
        request_queue.put(YankRequest(url=url, user_id=ctx.user_id, batch_id=batch_id, reply_context=ctx))
