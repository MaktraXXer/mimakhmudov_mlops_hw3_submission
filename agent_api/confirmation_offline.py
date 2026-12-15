"""Integration regression without an LLM: confirm synthetic drafts via real HTTP.
Only runs on the isolated experiment database, never on a user's working DB.
"""
import os
import time
from uuid import uuid4
import httpx
from .db import connect
from .experiment_db import guard
from .state import dialog_lock, start_request, save_proposal, finish_request


def main():
    with connect() as conn:
        guard(conn)
    dialog='offline-confirm-'+uuid4().hex
    draft={'service_id':'search','subject':'Offline contract','description':'Synthetic test only','priority':'P2'}
    def propose(payload):
        with dialog_lock('alice',dialog) as conn:
            started=time.monotonic()
            rid=start_request(conn,'alice',dialog,'chat','baseline')
            with conn.transaction():
                proposal=save_proposal(conn,'alice',dialog,rid,payload)
                finish_request(conn,rid,'completed',[],started)
            return proposal['proposal_id']
    old=propose(draft)
    new=propose({**draft,'description':'Changed synthetic test only'})
    def count():
        with connect() as conn:
            return conn.execute('SELECT count(*) AS n FROM domain.tickets WHERE proposal_id IN (%s,%s)',(old,new)).fetchone()['n']
    def headers(user):
        return {'Authorization':'Bearer '+os.environ['TOKEN_'+user.upper()]}
    body={'dialog_id':dialog,'proposal_id':new,'idempotency_key':new}
    with httpx.Client(base_url='http://127.0.0.1:8000',timeout=90,trust_env=False) as c:
        assert count()==0
        assert c.post('/confirm',json=body).status_code==401
        assert c.post('/confirm',headers=headers('boris'),json=body).status_code==404
        assert c.post('/confirm',headers=headers('alice'),json={**body,'proposal_id':old}).status_code==409
        assert c.post('/confirm',headers=headers('alice'),json={**body,'user_id':'boris'}).status_code==422
        assert count()==0
        first=c.post('/confirm',headers={**headers('alice'),'X-Test-Fault':'lost_write_response_once'},json=body).raise_for_status().json()
        second=c.post('/confirm',headers=headers('alice'),json=body).raise_for_status().json()
        assert first['ticket']['ticket_id']==second['ticket']['ticket_id'] and count()==1
        assert first['replayed'] and second['replayed']
        trace=c.get('/requests/'+first['request_id'],headers=headers('alice')).raise_for_status().json()
        assert any(e.get('error') for e in trace['trace'])
        assert c.get('/requests/'+first['request_id'],headers=headers('boris')).status_code==404
        assert c.post('/confirm',headers=headers('alice'),json={**body,'idempotency_key':'other-key'}).status_code==409
        assert count()==1
    print('PASS offline confirmation: authentication, ownership, superseded proposal, strict arguments, lost response, replay and trace isolation')

if __name__=='__main__':
    main()
