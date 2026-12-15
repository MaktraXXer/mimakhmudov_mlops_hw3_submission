"""Persistent dialogs, request outcomes and immutable confirmed proposals."""
import hashlib
import json
import os
import time
from contextlib import contextmanager
from uuid import uuid4
from fastapi import HTTPException
from .db import connect
from .agent import CONFIG
from .config import RAG


def safe_json(value):
    text = json.dumps(value, ensure_ascii=False, default=str)
    for key in ('DOMAIN_API_KEY','TOKEN_ALICE','TOKEN_ANTON','TOKEN_OLGA','TOKEN_BORIS','PGPASSWORD'):
        secret = os.getenv(key)
        if secret:
            text = text.replace(secret, '[REDACTED]')
    return text


@contextmanager
def dialog_lock(user, dialog):
    with connect() as conn:
        key = json.dumps([user,dialog], ensure_ascii=False)
        if not conn.execute('SELECT pg_try_advisory_lock(hashtextextended(%s, 0)) AS ok', (key,)).fetchone()['ok']:
            raise HTTPException(409, 'Another request is running in this dialog')
        try:
            conn.execute('INSERT INTO agent.dialogs(user_id, dialog_id) VALUES (%s,%s) ON CONFLICT DO NOTHING', (user,dialog))
            yield conn
        finally:
            conn.execute('SELECT pg_advisory_unlock(hashtextextended(%s, 0))', (key,))


def start_request(conn, user, dialog, kind, mode):
    rid = uuid4().hex
    conn.execute('''INSERT INTO agent.requests(request_id,user_id,dialog_id,kind,mode,status,config_version)
                    VALUES (%s,%s,%s,%s,%s,'running',%s)''',
                 (rid,user,dialog,kind,mode,CONFIG['version']+' / '+RAG['version']))
    return rid


def finish_request(conn, rid, status, trace, started, error=None, ttft_ms=None):
    conn.execute('''UPDATE agent.requests SET status=%s,trace=%s::jsonb,duration_ms=%s,error=%s,ttft_ms=%s WHERE request_id=%s''',
                 (status,safe_json(trace),round((time.monotonic()-started)*1000,3),error,ttft_ms,rid))


def history(conn, user, dialog):
    rows = conn.execute('''SELECT role,content FROM agent.messages WHERE user_id=%s AND dialog_id=%s
                           ORDER BY message_id DESC LIMIT %s''', (user,dialog,CONFIG['history_messages'])).fetchall()
    # Bound historical context, preserving the most recent complete conversation turns.
    return [{'role': r['role'], 'content': r['content'][:1500]} for r in reversed(rows)]


def hash_payload(payload):
    return hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def save_proposal(conn, user, dialog, rid, draft):
    pid = uuid4().hex
    digest = hash_payload(draft)
    conn.execute("UPDATE agent.proposals SET status='superseded' WHERE user_id=%s AND dialog_id=%s AND status='pending'", (user,dialog))
    conn.execute('''INSERT INTO agent.proposals(proposal_id,user_id,dialog_id,request_id,payload,content_hash)
                    VALUES (%s,%s,%s,%s,%s::jsonb,%s)''', (pid,user,dialog,rid,json.dumps(draft,ensure_ascii=False),digest))
    return {'proposal_id': pid, 'status': 'pending', 'content_hash': digest, **draft}


def save_messages(conn, user, dialog, rid, question, answer):
    for role,content in [('user',question),('assistant',answer)]:
        conn.execute('INSERT INTO agent.messages(user_id,dialog_id,request_id,role,content) VALUES (%s,%s,%s,%s,%s)',
                     (user,dialog,rid,role,content))
