"""One chat execution for JSON and SSE. Cancellation closes upstream HTTP streams."""
import asyncio
import json
import time

import httpx
from starlette.responses import Response

from .agent import CONFIG, AgentError, run_agent_async, embed_query
from .config import RAG
from .contracts import DraftArgs
from .memory import search_memory
from .state import (dialog_lock, start_request, finish_request, history,
                    save_proposal, save_messages)


async def discard(event, data):
    pass


def sse(event, data):
    return (f'event: {event}\ndata: ' + json.dumps(data, ensure_ascii=False,
            separators=(',', ':')) + '\n\n').encode('utf-8')


async def run_chat(conn, body, auth, rid, started, emit=None):
    """Persist only completed answers. A cancelled request retains its trace, not a reply."""
    user, token = auth
    streaming = emit is not None
    output = emit or discard
    trace = []
    ttft = None

    async def event(name, payload):
        nonlocal ttft
        if streaming and name == 'token' and payload['text'].strip() and ttft is None:
            ttft = round((time.monotonic()-started)*1000,3)
        await output(name, {'request_id':rid, **payload})

    try:
        async with asyncio.timeout(CONFIG['request_timeout_seconds']):
            await event('start', {'status':'running','dialog_id':body.dialog_id,'mode':body.mode})
            corpus = conn.execute('SELECT DISTINCT corpus_sha256 FROM agent.knowledge_chunks ORDER BY corpus_sha256').fetchall()
            trace.append({'event':'config','agent_version':CONFIG['version'],'rag_version':RAG['version'],
                          'mode':body.mode,'model':CONFIG['model'],'model_digest':CONFIG['model_digest'],
                          'embedding_digest':CONFIG['embedding_digest'],
                          'corpus_sha256':[r['corpus_sha256'] for r in corpus]})
            facts = []
            if conn.execute('SELECT 1 FROM agent.memory_vectors WHERE user_id=%s LIMIT 1',(user,)).fetchone():
                vector = await embed_query(body.message, min(90, CONFIG['request_timeout_seconds']))
                facts = search_memory(conn,user,body.message,limit=CONFIG['memory_top_k'],embedder=lambda _: [vector])
            trace.append({'event':'memory','selected':[
                {'memory_key':f['memory_key'],'revision':f['revision'],'score':f['score']} for f in facts]})
            answer,draft = await run_agent_async(body.message,history(conn,user,body.dialog_id),token,body.mode,
                                                trace,event,memory=facts)
            proposal = None
            with conn.transaction():
                if draft is not None:
                    proposal = save_proposal(conn,user,body.dialog_id,rid,DraftArgs.model_validate(draft).model_dump(mode='json'))
                    suffix = ('\n\nЧерновик обращения (не создано): '+proposal['subject']+'; '+proposal['description']+'; '+
                              proposal['priority']+'. Для отправки требуется отдельное подтверждение.')
                    answer += suffix
                    # It is server-generated metadata, not simulated model tokens.
                    # No await while a database transaction is open.
                else:
                    suffix = ''
                save_messages(conn,user,body.dialog_id,rid,body.message,answer)
                if streaming and suffix and ttft is None:
                    ttft = round((time.monotonic()-started)*1000,3)
                finish_request(conn,rid,'completed',trace,started,ttft_ms=ttft)
            result = {'request_id':rid,'status':'completed','dialog_id':body.dialog_id,'answer':answer,
                      'proposal':proposal,'tools':[e['name'] for e in trace if e['event']=='tool']}
        # The completed state is committed before the final event.
        if suffix:
            await event('token', {'text':suffix,'source':'server'})
        await event('done',result)
        return result
    except asyncio.CancelledError:
        # All network calls in the chat loop are asynchronous and cancelled here.
        # Never turn a partial answer into a completed history entry.
        conn.execute("UPDATE agent.requests SET status='cancelled',trace=%s::jsonb,duration_ms=%s,ttft_ms=%s,error='Client disconnected' WHERE request_id=%s AND status='running'",
                     (redacted(trace),round((time.monotonic()-started)*1000,3),ttft,rid))
        raise
    except Exception as exc:
        status = 'timeout' if isinstance(exc,(TimeoutError,httpx.TimeoutException)) else 'error'
        detail = ('Request time budget exceeded' if status=='timeout' else
                  str(exc) if isinstance(exc,AgentError) else 'Dependency or model error')
        # Preserve a completed request if the final network send itself fails.
        current = conn.execute('SELECT status FROM agent.requests WHERE request_id=%s',(rid,)).fetchone()
        if current and current['status']=='running':
            finish_request(conn,rid,status,trace,started,detail,ttft_ms=ttft)
        result = {'request_id':rid,'status':status,'error':detail}
        await event('error', result)
        return result


def redacted(trace):
    from .state import safe_json
    return safe_json(trace)


class ChatStream(Response):
    """SSE with a disconnect listener even while the model has emitted no text.

    The dialog lock lives for the entire ASGI response. An early conflict is HTTP 409.
    The bounded queue links generation and network sends without unbounded buffering.
    """
    media_type = 'text/event-stream'

    def __init__(self, body, auth):
        super().__init__(content=b'',media_type=self.media_type,
                         headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})
        if 'content-length' in self.headers:
            del self.headers['content-length']
        self.chat_body = body
        self.auth = auth

    async def __call__(self, scope, receive, send):
        body, auth = self.chat_body, self.auth
        with dialog_lock(auth[0],body.dialog_id) as conn:
            started = time.monotonic()
            rid = start_request(conn,auth[0],body.dialog_id,'chat',body.mode)
            tasks = []
            queue = asyncio.Queue(maxsize=32)

            async def emit(name, data):
                await queue.put(sse(name,data))

            async def produce():
                await run_chat(conn,body,auth,rid,started,emit)
                await queue.put(None)

            async def write():
                while True:
                    part = await queue.get()
                    if part is None:
                        await send({'type':'http.response.body','body':b'','more_body':False})
                        return
                    await send({'type':'http.response.body','body':part,'more_body':True})

            async def watch():
                while (await receive())['type'] != 'http.disconnect':
                    pass

            try:
                await send({'type':'http.response.start','status':200,'headers':self.raw_headers})
                worker = asyncio.create_task(produce())
                writer = asyncio.create_task(write())
                watcher = asyncio.create_task(watch())
                tasks = [worker,writer,watcher]
                done,_ = await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                if worker in done:
                    worker.result()  # fail fast if a persistence error escaped
                    done,_ = await asyncio.wait([writer,watcher],return_when=asyncio.FIRST_COMPLETED)
                if writer in done:
                    writer.result()
            except OSError:
                # ASGI server may signal a disconnect through send rather than receive.
                pass
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                if tasks:
                    await asyncio.gather(*tasks,return_exceptions=True)
                # Also covers disconnect before the producer started.
                conn.execute("UPDATE agent.requests SET status='cancelled',duration_ms=%s,error='Stream interrupted' WHERE request_id=%s AND status='running'",
                             (round((time.monotonic()-started)*1000,3),rid))
