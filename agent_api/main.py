"""Stage 6: authenticated chat, bounded tools and explicitly confirmed writes."""
import asyncio
import os
import secrets
import time
from contextlib import asynccontextmanager
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .db import connect, initialize
from .contracts import ChatRequest, ConfirmRequest, DraftArgs, MemoryKey, MemoryWrite
from .agent import write_domain, AgentError, CONFIG
from .memory import save_fact, delete_fact, list_facts
from .state import dialog_lock, start_request, finish_request, hash_payload
from .streaming import ChatStream, run_chat

USERS = ('alice','anton','olga','boris')
BEARER = HTTPBearer(auto_error=False)

@asynccontextmanager
async def lifespan(app):
    keys = [os.environ[f'TOKEN_{u.upper()}'] for u in USERS] + [os.environ['DOMAIN_API_KEY']]
    if len(set(keys)) != len(keys) or any(len(k)<24 for k in keys):
        raise RuntimeError('Invalid local tokens')
    initialize()
    # A previous interrupted process cannot have a completed response.
    with connect() as conn:
        conn.execute("UPDATE agent.requests SET status='cancelled',error='Service restarted' WHERE status='running'")
    yield

app = FastAPI(title='NimbusDesk Agent API', version='0.5.0', lifespan=lifespan)


def identity(credentials: HTTPAuthorizationCredentials | None = Depends(BEARER)):
    if credentials is None:
        raise HTTPException(401,'Authentication required')
    token = credentials.credentials
    user = next((u for u in USERS if secrets.compare_digest(token.encode(), os.environ[f'TOKEN_{u.upper()}'].encode())),None)
    if user is None:
        raise HTTPException(401,'Invalid token')
    return user,token


@app.get('/health')
def health():
    with connect() as conn:
        conn.execute('SELECT 1 FROM agent.knowledge_chunks LIMIT 1').fetchone()
    return {'status':'ok'}


@app.get('/memory')
def memory_list(auth=Depends(identity)):
    with connect() as conn:
        return {'facts':list_facts(conn,auth[0])}


@app.put('/memory/{memory_key}')
def remember(memory_key: MemoryKey, body: MemoryWrite, auth=Depends(identity)):
    try:
        with connect() as conn:
            return save_fact(conn,auth[0],memory_key,body.value)
    except httpx.TimeoutException:
        raise HTTPException(504,'Memory embedding timed out') from None
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503,'Memory embedding failed') from None


@app.delete('/memory/{memory_key}')
def forget(memory_key: MemoryKey, auth=Depends(identity)):
    with connect() as conn:
        return delete_fact(conn,auth[0],memory_key)


@app.post('/chat')
async def chat(body: ChatRequest, request: Request, auth=Depends(identity)):
    # Compatibility for the previous CLI and tests. The same agent loop runs here.
    with dialog_lock(auth[0],body.dialog_id) as conn:
        started = time.monotonic()
        rid = start_request(conn,auth[0],body.dialog_id,'chat',body.mode)
        async def watch():
            while (await request.receive())['type'] != 'http.disconnect':
                pass
        worker = asyncio.create_task(run_chat(conn,body,auth,rid,started))
        watcher = asyncio.create_task(watch())
        try:
            done,_ = await asyncio.wait([worker,watcher],return_when=asyncio.FIRST_COMPLETED)
            if worker not in done:
                raise HTTPException(499,'Client disconnected')
            result = worker.result()
        finally:
            for task in (worker,watcher):
                if not task.done():
                    task.cancel()
            await asyncio.gather(worker,watcher,return_exceptions=True)
            conn.execute("UPDATE agent.requests SET status='cancelled',duration_ms=%s,error='Client disconnected' WHERE request_id=%s AND status='running'",
                         (round((time.monotonic()-started)*1000,3),rid))
    if result['status'] != 'completed':
        raise HTTPException(504 if result['status']=='timeout' else 503,result)
    return result


@app.post('/chat/stream', response_class=ChatStream)
async def chat_stream(body: ChatRequest, auth=Depends(identity)):
    return ChatStream(body, auth)


@app.post('/confirm')
def confirm(body: ConfirmRequest, auth=Depends(identity), x_test_fault: str = Header(default='')):
    user,token = auth
    if x_test_fault not in ('','lost_write_response_once'):
        raise HTTPException(400,'Unknown test fault')
    with dialog_lock(user,body.dialog_id) as conn:
        row = conn.execute('''SELECT * FROM agent.proposals WHERE proposal_id=%s AND user_id=%s AND dialog_id=%s''',
                           (body.proposal_id,user,body.dialog_id)).fetchone()
        if not row:
            raise HTTPException(404,'Proposal not found')
        if row['status']=='superseded':
            raise HTTPException(409,'Proposal superseded; confirm the new proposal')
        if row['idempotency_key'] not in (None,body.idempotency_key):
            raise HTTPException(409,'Repeat confirmation with the original idempotency key')
        if hash_payload(row['payload'])!=row['content_hash']:
            raise HTTPException(409,'Proposal content changed')
        # Persist the key before contacting the domain; retries survive agent restarts.
        conn.execute('UPDATE agent.proposals SET idempotency_key=%s WHERE proposal_id=%s', (body.idempotency_key,body.proposal_id))
        started = time.monotonic()
        source_mode = conn.execute('SELECT mode FROM agent.requests WHERE request_id=%s', (row['request_id'],)).fetchone()['mode']
        rid = start_request(conn,user,body.dialog_id,'confirm',source_mode)
        trace = []
        payload = {**row['payload'],'proposal_id':body.proposal_id,'idempotency_key':body.idempotency_key}
        try:
            for attempt in (1,2):
                try:
                    result = write_domain(payload,token,30,fault=bool(x_test_fault) and attempt==1)
                    trace.append({'event':'tool','name':'create_ticket','attempt':attempt,'proposal_id':body.proposal_id,'result':result})
                    break
                except httpx.TransportError as exc:
                    trace.append({'event':'tool','name':'create_ticket','attempt':attempt,'proposal_id':body.proposal_id,'error':type(exc).__name__})
                    if attempt==2:
                        raise
            if result['ticket']['user_id'] != user:
                raise AgentError('Unexpected ticket owner')
            with conn.transaction():
                conn.execute("UPDATE agent.proposals SET status='confirmed',ticket_id=%s WHERE proposal_id=%s",(result['ticket']['ticket_id'],body.proposal_id))
                finish_request(conn,rid,'completed',trace,started)
            return {'request_id':rid,'status':'completed',**result}
        except Exception:
            finish_request(conn,rid,'error',trace,started,'Write result uncertain; repeat with the same key')
            raise HTTPException(503,{'request_id':rid,'error':'Write result uncertain; repeat with the same key'}) from None


@app.get('/requests/{request_id}')
def request_trace(request_id: str, auth=Depends(identity)):
    with connect() as conn:
        row = conn.execute('''SELECT request_id,dialog_id,kind,mode,status,config_version,trace,duration_ms,ttft_ms,error
                              FROM agent.requests WHERE request_id=%s AND user_id=%s''',(request_id,auth[0])).fetchone()
    if not row:
        raise HTTPException(404,'Request not found')
    return row
