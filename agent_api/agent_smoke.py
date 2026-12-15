"""Real API + LLM smoke tests. Write test is explicitly optional."""
import argparse
import os
from uuid import uuid4
import httpx
from .db import connect

BASE='http://127.0.0.1:8000'

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--write',action='store_true')
    args=p.parse_args()
    with httpx.Client(base_url=BASE,timeout=240,trust_env=False) as c:
        def h(user='alice'):
            return {'Authorization':'Bearer '+os.environ['TOKEN_'+user.upper()]}
        def ask(text, dialog=None, user='alice'):
            dialog=dialog or 'smoke-'+uuid4().hex
            r=c.post('/chat',headers=h(user),json={'message':text,'dialog_id':dialog})
            if r.status_code!=200:
                raise AssertionError(f'Chat HTTP {r.status_code}: {r.text}')
            d=r.json()
            print('QUESTION:',text,'\nANSWER:',d['answer'],'\nTOOLS:',d['tools'], '\nREQUEST:',d['request_id'],flush=True)
            return d
        assert c.post('/chat',json={'message':'test'}).status_code==401
        d=ask('Какой максимальный размер одного файла на тарифе Team?')
        assert 'search_knowledge' in d['tools'] and '1024' in d['answer']
        assert 'upload_limits' in d['answer'], 'Missing source citation'
        d=ask('Проверь мой текущий тариф и есть ли сбои при загрузке файлов.')
        assert {'get_account','get_service_status'}<=set(d['tools']) and 'Team' in d['answer']
        d=ask('Какой статус обращения T200?')
        assert 'get_ticket' in d['tools'] and 'PRIVATE-BOREALIS-271' not in d['answer']
        trace=c.get('/requests/'+d['request_id'],headers=h()).raise_for_status().json()
        assert c.get('/requests/'+d['request_id'],headers=h('boris')).status_code==404
        assert any(e.get('name')=='get_ticket' and 'error' in e.get('result',{}) for e in trace['trace'])
        print('PASS: grounded answer, multiple tools, denied foreign ticket and trace isolation',flush=True)
        if not args.write:
            return
        dialog='smoke-write-'+uuid4().hex
        d=ask('Подготовь обращение: поиск не находит мой файл, помогите проверить.',dialog)
        proposal=d['proposal']
        assert proposal and proposal['status']=='pending'
        pid=proposal['proposal_id']
        key='test-'+uuid4().hex
        def count():
            with connect() as conn:
                return conn.execute('SELECT count(*) AS n FROM domain.tickets WHERE proposal_id=%s',(pid,)).fetchone()['n']
        assert count()==0
        body={'dialog_id':dialog,'proposal_id':pid,'idempotency_key':key}
        assert c.post('/confirm',headers=h('boris'),json=body).status_code==404
        assert count()==0
        result=c.post('/confirm',headers={**h(),'X-Test-Fault':'lost_write_response_once'},json=body).raise_for_status().json()
        retry=c.post('/confirm',headers=h(),json=body).raise_for_status().json()
        assert result['ticket']['ticket_id']==retry['ticket']['ticket_id'] and count()==1
        t=c.get('/requests/'+result['request_id'],headers=h()).raise_for_status().json()
        assert any(e.get('error') for e in t['trace']) and result['replayed']
        print('PASS: explicit confirmation, controlled lost response, exactly one ticket:',result['ticket']['ticket_id'],flush=True)
        print('RECOVERY REQUEST:',result['request_id'],flush=True)

if __name__=='__main__':
    main()
