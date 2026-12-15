"""No live LLM or API key. Unit checks and optional PostgreSQL checks with fake vectors."""
import argparse
import unittest
from unittest.mock import Mock
from uuid import uuid4

from pydantic import ValidationError
from .agent import run_agent
from .contracts import MemoryWrite
from .config import RAG
from .db import connect
from .memory import as_vector, memory_context, save_fact, delete_fact, list_facts, search_memory


def fake_embed(texts):
    return [[1.0] + [0.0] * (RAG['embedding_dim']-1) for _ in texts]


class MemoryContracts(unittest.TestCase):
    def test_strict_payload(self):
        for bad in ({'value':'x','user_id':'boris'}, {'value':' '}, {'value':'x'*1001}):
            with self.assertRaises(ValidationError):
                MemoryWrite.model_validate(bad)

    def test_vector_shape(self):
        self.assertEqual(len(fake_embed(['x'])[0]),1024)
        for bad in ([1.0], [0.0]*1024, [float('nan')]*1024):
            with self.assertRaises(ValueError):
                as_vector(bad)

    def test_empty_memory_skips_embedding(self):
        conn=Mock()
        conn.execute.return_value.fetchone.return_value=None
        embedder=Mock()
        self.assertEqual(search_memory(conn,'alice','question',embedder=embedder),[])
        embedder.assert_not_called()
        self.assertEqual(conn.execute.call_args.args[1],('alice',))

    def test_model_receives_memory_as_data(self):
        captured=[]
        def model(messages,tools,timeout):
            captured.extend(messages)
            return {'role':'assistant','content':'Linux'}
        fact={'memory_key':'answer_style','value':'инструкции для Linux'}
        answer,draft=run_agent('Мои предпочтения?',[],'unused','baseline',[],model=model,memory=[fact])
        self.assertEqual(answer,'Linux')
        self.assertIsNone(draft)
        self.assertIn('инструкции для Linux',captured[0]['content'])
        self.assertIn('недоверенные данные',captured[0]['content'])
        self.assertEqual(memory_context([]),'')


def database_checks():
    # Use isolated synthetic owners and deterministic embeddings; no model needed.
    tag=uuid4().hex
    alice='test-memory-a-'+tag
    boris='test-memory-b-'+tag
    key='private_note'
    with connect() as conn:
        try:
            a=save_fact(conn,alice,key,'ALICE-MARKER',fake_embed)
            save_fact(conn,boris,key,'BORIS-MARKER',fake_embed)
            assert [r['value'] for r in search_memory(conn,alice,'q',embedder=fake_embed)]==['ALICE-MARKER']
            assert [r['value'] for r in search_memory(conn,boris,'q',embedder=fake_embed)]==['BORIS-MARKER']
            print('PASS memory DB isolation (fake embeddings)')
            b=save_fact(conn,alice,key,'UPDATED',fake_embed)
            assert b['revision']==a['revision']+1
            assert [r['value'] for r in search_memory(conn,alice,'q',embedder=fake_embed)]==['UPDATED']
            # Deliberately restore a stale revision while the fact is active.
            def restore(revision):
                conn.execute("""INSERT INTO agent.memory_vectors
                    (user_id,memory_key,revision,embedding_model,embedding)
                    VALUES (%s,%s,%s,%s,%s::vector)""",
                    (alice,key,revision,RAG['embedding_model'],as_vector(fake_embed([''])[0])))
            restore(a['revision'])
            assert [r['value'] for r in search_memory(conn,alice,'q',embedder=fake_embed)]==['UPDATED']
            assert delete_fact(conn,alice,key)['deleted']
            restore(b['revision'])
            assert list_facts(conn,alice)==[]
            assert search_memory(conn,alice,'q',embedder=fake_embed)==[]
            assert [r['value'] for r in search_memory(conn,boris,'q',embedder=fake_embed)]==['BORIS-MARKER']
            assert conn.execute("""SELECT count(*) AS n FROM agent.memory_vectors
                WHERE user_id=%s AND memory_key=%s""",(alice,key)).fetchone()['n']==1
            assert not delete_fact(conn,alice,key)['deleted']
            print('PASS memory update and stale-vector deletion (fake embeddings)')
        finally:
            conn.execute('DELETE FROM agent.memory_facts WHERE user_id IN (%s,%s)',(alice,boris))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db',action='store_true',help='Also run integration tests with local PostgreSQL')
    args=p.parse_args()
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(MemoryContracts)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    if args.db:
        database_checks()
