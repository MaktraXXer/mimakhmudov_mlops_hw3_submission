"""Exercise real SSE and cancellation against the running Agent API and Ollama."""
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import httpx
from .db import connect
from .sse_client import events

BASE = 'http://127.0.0.1:8000'


def client():
    return httpx.Client(base_url=BASE,timeout=240,trust_env=False,
                        headers={'Authorization':'Bearer '+os.environ['TOKEN_ALICE']})


def ask(question, dialog=None, barrier=None):
    dialog = dialog or 'stream-'+uuid4().hex
    parts, service_events = [], []
    final = rid = first = None
    began = time.monotonic()
    with client() as c:
        with c.stream('POST','/chat/stream',json={'message':question,'dialog_id':dialog}) as r:
            r.raise_for_status()
            assert r.headers['content-type'].startswith('text/event-stream')
            for name,data in events(r):
                if name == 'start':
                    assert rid is None and data['status']=='running'
                    rid = data['request_id']
                    if barrier is not None:
                        barrier.wait(timeout=20)
                assert rid and data['request_id']==rid
                if name == 'token':
                    parts.append(data['text'])
                    if first is None and data['text'].strip():
                        first = (time.monotonic()-began)*1000
                elif name in ('done','error'):
                    assert final is None
                    final = data
                else:
                    service_events.append(name)
        duration = (time.monotonic()-began)*1000
        assert final and final['status']=='completed', f'Incomplete/failed stream: {final}'
        assert ''.join(parts)==final['answer'] and len(parts)>1 and first is not None
        t = c.get('/requests/'+rid).raise_for_status().json()
    assert t['status']=='completed' and 0<=t['ttft_ms']<=t['duration_ms']
    print('QUESTION:',question,'\nANSWER:',final['answer'],'\nTOOLS:',final['tools'],flush=True)
    print(f'PASS SSE: {len(parts)} text fragments; server TTFT={t["ttft_ms"]:.1f} ms; '
          f'duration={t["duration_ms"]:.1f} ms; client TTFT={first:.1f} ms; duration={duration:.1f} ms; request={rid}',flush=True)
    return final,t


def conflict_and_cancel():
    dialog = 'cancel-'+uuid4().hex
    with client() as c:
        with c.stream('POST','/chat/stream',json={'dialog_id':dialog,
                     'message':'Подробно объясни пользователю NimbusDesk правила совместной работы и ограничения тарифов.'}) as r:
            stream = events(r)
            name,data = next(stream)
            assert name=='start'
            rid = data['request_id']
            # The first stream still holds the dialog advisory lock.
            with client() as other:
                with other.stream('POST','/chat/stream',json={'dialog_id':dialog,'message':'Ещё вопрос'}) as conflict:
                    assert conflict.status_code==409, f'Expected conflict, got {conflict.status_code}'
            print('PASS simultaneous requests in the same dialog: HTTP 409',flush=True)
            # Close the first stream without consuming the answer.
        for _ in range(60):
            t = c.get('/requests/'+rid).raise_for_status().json()
            if t['status']!='running':
                break
            time.sleep(0.1)
    assert t['status']=='cancelled', f'Expected cancellation, got {t["status"]}'
    with connect() as conn:
        n = conn.execute('SELECT count(*) AS n FROM agent.messages WHERE request_id=%s',(rid,)).fetchone()['n']
    assert n==0
    print('PASS disconnected stream cancelled; no completed history; request='+rid,flush=True)
    d,_=ask('Какой у меня тариф?',dialog)
    assert 'get_account' in d['tools']
    print('PASS dialog lock released after cancellation',flush=True)


def main():
    d,t=ask('Какой максимальный размер одного файла на тарифе Team?')
    assert '1024' in d['answer'] and 'upload_limits' in d['answer'] and 'search_knowledge' in d['tools']
    assert any(e.get('name')=='search_knowledge' and e.get('result',{}).get('sources') for e in t['trace'])
    d,_=ask('Проверь мой текущий тариф и есть ли сбои при загрузке файлов.')
    assert {'get_account','get_service_status'}<=set(d['tools']) and 'Team' in d['answer']
    conflict_and_cancel()
    barrier = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(ask,'Какой у меня тариф?',None,barrier)
        b=pool.submit(ask,'Какой статус загрузки файлов?',None,barrier)
        da,ta=a.result(); db,tb=b.result()
    assert da['request_id']!=db['request_id'] and 'get_account' in da['tools'] and 'get_service_status' in db['tools']
    print('PASS parallel requests in different dialogs',flush=True)
    print('SSE integration checks passed.',flush=True)


if __name__=='__main__':
    main()
