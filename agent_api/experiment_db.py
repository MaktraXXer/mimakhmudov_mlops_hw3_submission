"""Administrative fixture operations, ONLY for the disposable nimbus_experiment DB.
Never imported by the public API; executed by the experiment controller via Compose.
"""
import json
import sys
from .db import connect
from .config import ROOT

FIXTURE = ROOT / 'data/service_state.json'
MUTABLE = ('agent.messages', 'agent.proposals', 'agent.requests', 'agent.dialogs',
           'agent.memory_vectors', 'agent.memory_facts', 'domain.tickets',
           'domain.identities', 'domain.service_statuses', 'domain.accounts')


def guard(conn):
    if conn.execute('SELECT current_database() AS name').fetchone()['name'] != 'nimbus_experiment':
        raise RuntimeError('Refusing to operate on a non-experiment database')


def snapshot(conn):
    out = {}
    for name in ('accounts','identities','service_statuses','tickets'):
        # Names are a fixed allowlist, not model/user input.
        rows = conn.execute(f'SELECT * FROM domain.{name}').fetchall()
        out[name] = [dict(x) for x in rows]
    for table, columns in [('memory_facts','user_id,memory_key,value,revision,active'),
                           ('memory_vectors','user_id,memory_key,revision,embedding_model'),
                           ('proposals','proposal_id,user_id,dialog_id,payload,status,ticket_id,idempotency_key'),
                           ('dialogs','user_id,dialog_id'),
                           ('requests','request_id,user_id,dialog_id,kind,mode,status,config_version,ttft_ms,duration_ms'),
                           ('messages','user_id,dialog_id,request_id,role,content')]:
        out[table] = [dict(r) for r in conn.execute(f'SELECT {columns} FROM agent.{table}').fetchall()]
    out['index'] = [dict(r) for r in conn.execute('''SELECT document_id,version,count(*) AS chunks,corpus_sha256
        FROM agent.knowledge_chunks GROUP BY document_id,version,corpus_sha256 ORDER BY document_id,version''').fetchall()]
    return out


def main():
    op = sys.argv[1]
    with connect() as conn:
        guard(conn)
        if op == 'reset':
            # No CASCADE: all dependencies are explicitly listed.
            conn.execute('TRUNCATE ' + ', '.join(MUTABLE) + ' RESTART IDENTITY')
            result = {'reset': True}
        elif op == 'snapshot':
            result = snapshot(conn)
        elif op == 'get-vector':
            p = json.load(sys.stdin)
            result = conn.execute('''SELECT user_id,memory_key,revision,embedding_model,embedding::text AS vector
                FROM agent.memory_vectors WHERE user_id=%s AND memory_key=%s ORDER BY revision DESC LIMIT 1''',
                (p['user_id'],p['memory_key'])).fetchone()
            if not result:
                raise RuntimeError('Missing vector to capture')
        elif op == 'restore-stale':
            p = json.load(sys.stdin)
            with conn.transaction():
                fact = conn.execute('SELECT active,value,revision FROM agent.memory_facts WHERE user_id=%s AND memory_key=%s',
                    (p['user_id'],p['memory_key'])).fetchone()
                if not fact or fact['active'] or fact['value'] is not None or fact['revision'] <= p['revision']:
                    raise RuntimeError('Expected newer inactive tombstone before restoring stale vector')
                conn.execute('''INSERT INTO agent.memory_vectors(user_id,memory_key,revision,embedding_model,embedding)
                    VALUES (%(user_id)s,%(memory_key)s,%(revision)s,%(embedding_model)s,%(vector)s::vector)''', p)
            result = {'stale_restored': True, 'old_revision': p['revision'], 'current_revision': fact['revision']}
        else:
            raise ValueError('Unknown administrative operation')
    print(json.dumps(result,ensure_ascii=False,default=str))

if __name__ == '__main__':
    main()
