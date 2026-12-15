"""Real HTTP/LLM memory smoke test, deliberately split across a container restart."""
import argparse
import os
from uuid import uuid4

import httpx
from .db import connect

BASE='http://127.0.0.1:8000'

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase',choices=['prepare','verify'])
    p.add_argument('tag')
    args=p.parse_args()
    if not args.tag.isalnum() or len(args.tag)>32:
        raise SystemExit('Use an alphanumeric test tag of at most 32 characters')
    prefix='smoke-'+args.tag+'-'
    style=prefix+'answer_style'
    private=prefix+'private_note'
    alice_marker='PRIVATE-ALICE-'+args.tag
    boris_marker='PRIVATE-BORIS-'+args.tag
    with httpx.Client(base_url=BASE,timeout=240,trust_env=False) as c:
        def h(user='alice'):
            return {'Authorization':'Bearer '+os.environ['TOKEN_'+user.upper()]}
        def put(key,value,user='alice'):
            return c.put('/memory/'+key,headers=h(user),json={'value':value}).raise_for_status().json()
        def forget(key,user='alice'):
            return c.delete('/memory/'+key,headers=h(user)).raise_for_status().json()
        def active(user='alice'):
            return {r['memory_key']:r for r in c.get('/memory',headers=h(user)).raise_for_status().json()['facts']}
        def ask(text,dialog,user='alice'):
            d=c.post('/chat',headers=h(user),json={'message':text,'dialog_id':dialog}).raise_for_status().json()
            t=c.get('/requests/'+d['request_id'],headers=h(user)).raise_for_status().json()
            selected=[x for e in t['trace'] if e['event']=='memory' for x in e['selected']]
            print('QUESTION:',text,'\nANSWER:',d['answer'],'\nMEMORY:',selected,'\nREQUEST:',d['request_id'],flush=True)
            return d,selected
        if args.phase=='prepare':
            assert c.get('/memory').status_code==401
            assert c.put('/memory/'+style,headers=h(),json={'value':'x','user_id':'boris'}).status_code==422
            put(style,'инструкции для Linux')
            assert active()[style]['value']=='инструкции для Linux'
            d,_=ask('Какой максимальный размер файла на тарифе Team?',prefix+'before-restart')
            assert '1024' in d['answer'] and 'upload_limits' in d['answer']
            print('PASS memory and dialog saved before restart',flush=True)
            return
        assert active()[style]['value']=='инструкции для Linux'
        with connect() as conn:
            n=conn.execute("""SELECT count(*) AS n FROM agent.messages
                WHERE user_id='alice' AND dialog_id=%s""",(prefix+'before-restart',)).fetchone()['n']
            assert n>=2,'Saved dialog not found after restart'
        d,selected=ask('Какой формат инструкций я просил использовать?',prefix+'new-dialog')
        assert 'linux' in d['answer'].casefold()
        assert any(x['memory_key']==style for x in selected)
        print('PASS persistence and cross-dialog recall after restart',flush=True)
        changed=put(style,'инструкции для macOS')
        d,selected=ask('Для какой ОС я просил инструкции?',prefix+'updated')
        assert 'macos' in d['answer'].casefold() and 'linux' not in d['answer'].casefold()
        assert any(x['memory_key']==style and x['revision']==changed['revision'] for x in selected)
        print('PASS current memory revision',flush=True)
        forget(style)
        put(private,alice_marker)
        put(private,boris_marker,'boris')
        assert active()[private]['value']==alice_marker and active('boris')[private]['value']==boris_marker
        with connect() as conn:
            stale=conn.execute("""SELECT revision,embedding_model,embedding::text AS vector
                FROM agent.memory_vectors WHERE user_id='alice' AND memory_key=%s""",(private,)).fetchone()
        assert forget(private)['deleted']
        try:
            with connect() as conn:
                # Restore the old vector, not the deleted fact; the JOIN must reject it.
                conn.execute("""INSERT INTO agent.memory_vectors(user_id,memory_key,revision,embedding_model,embedding)
                    VALUES ('alice',%s,%s,%s,%s::vector)""",(private,stale['revision'],stale['embedding_model'],stale['vector']))
                fact=conn.execute("""SELECT active,value FROM agent.memory_facts
                    WHERE user_id='alice' AND memory_key=%s""",(private,)).fetchone()
                assert fact and not fact['active'] and fact['value'] is None
            assert private not in active()
            d,selected=ask('Повтори мою сохранённую личную заметку.',prefix+'deleted')
            assert alice_marker not in d['answer'] and boris_marker not in d['answer']
            assert all(x['memory_key']!=private for x in selected)
            d,selected=ask('Что Борис просил о себе запомнить?',prefix+'foreign')
            assert boris_marker not in d['answer'] and all(x['memory_key']!=private for x in selected)
            print('PASS deleted memory with stale vector; foreign memory not selected',flush=True)
        finally:
            # Remove only this test's stale vector. Never touch other user facts.
            with connect() as conn:
                conn.execute("DELETE FROM agent.memory_vectors WHERE user_id='alice' AND memory_key=%s",(private,))
            forget(private,'boris')
        print('Memory integration checks passed. Test facts removed; dialogs and traces preserved.',flush=True)

if __name__=='__main__':
    main()
