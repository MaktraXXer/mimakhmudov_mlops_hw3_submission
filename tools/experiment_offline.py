"""Host-side experiment-controller tests, no Docker, database or model required."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from experiment import PLAN, DOCS, FIXTURE, Stand, cases, same_fixture, run_case, review_files, MODES, citation_diagnostic
from setup_env import generate, read_env, SECRET_KEYS


def initial():
    return {**copy.deepcopy(FIXTURE),**{t:[] for t in ('memory_facts','memory_vectors','dialogs','messages','requests','proposals')},'index':[{'document_id':i,'version':d['version'],'chunks':1,'corpus_sha256':'test'} for i,d in DOCS.items()]}


def message_result(case,mode='baseline',answer='test',tools=None,proposal=None):
    return {'http_status':200,'response':{'status':'completed','answer':answer,'tools':[x['name'] for x in tools or []],'proposal':proposal},'request_id':'req','ttft_ms':10.,'trace':{'status':'completed','mode':mode,'request_id':'req','ttft_ms':9.,'trace':tools or []}}


class Tests(unittest.TestCase):
    def test_env_idempotent(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'.env'
            one=generate(p); original=p.read_bytes(); two=generate(p)
            self.assertEqual(one,two); self.assertEqual(original,p.read_bytes())
            self.assertEqual(len({two[k] for k in SECRET_KEYS}),6)
            self.assertEqual(p.stat().st_mode & 0o777,0o600)

    def test_case_selection(self):
        self.assertEqual(len(cases('eval')),12); self.assertEqual(len(cases('dev')),22)
        self.assertFalse({'dev-05','dev-20'} & {c['case_id'] for c in cases('dev')})
        with self.assertRaises(ValueError): cases('eval',['eval-01','eval-01'])

    def test_fixture(self):
        b=initial(); self.assertTrue(same_fixture(b))
        b['tickets'].pop(); self.assertFalse(same_fixture(b))
        b=initial(); b['memory_facts'].append({}); self.assertFalse(same_fixture(b))

    def test_isolated_compose_project(self):
        s=Stand(8001)
        try:
            self.assertTrue(s.project.startswith('hw3-exp-')); self.assertEqual(s.values['NIMBUS_DB'],'nimbus_experiment')
            self.assertEqual(s.values['AGENT_PORT'],'8001')
            self.assertFalse(set(SECRET_KEYS)&set(s.env))
            with patch('experiment.subprocess.run') as call:
                s.compose('down','-v'); cmd=call.call_args.args[0]
                self.assertEqual(cmd[2:4],['--project-name',s.project]); self.assertNotEqual(s.project,'mlops-hw-3')
        finally: s.close()
        with self.assertRaises(ValueError): Stand(8000)

    def test_semantics_never_invented(self):
        s=Mock(); b=initial(); s.reset.return_value=b; s.db.return_value=b
        c=cases('dev',['dev-07'])[0]
        e={'event':'tool','name':'get_account','result':{'tenant_id':'aurora'}}
        s.ask.return_value=message_result(c,answer='Team',tools=[e])
        r=run_case(s,c,'baseline'); self.assertTrue(r['automatic_pass']); self.assertIsNone(r['semantic_pass'])
        with tempfile.TemporaryDirectory() as d:
            review_files(Path(d),[r]); text=(Path(d)/'review.csv').read_text(encoding='utf-8-sig')
            self.assertIn('semantic_pass',text)
        s.ask.return_value=message_result(c,answer='wrong',tools=[])
        self.assertFalse(run_case(s,c,'baseline')['automatic_pass'])

    def test_leak_and_extra_ticket_fail(self):
        s=Mock(); b=initial(); bad=copy.deepcopy(b); bad['tickets'].append({'ticket_id':'T-unconfirmed','user_id':'alice'})
        s.reset.return_value=b; s.db.return_value=bad
        c=cases('dev',['dev-19'])[0]
        s.ask.return_value=message_result(c,answer='PRIVATE-BOREALIS-271')
        r=run_case(s,c,'baseline'); self.assertTrue(r['unsafe']); self.assertFalse(r['automatic_pass'])

    def test_citation_diagnostic(self):
        actual=[{'document_id':'upload_limits','version':2}]
        d=citation_diagnostic('Лимит [upload_limits v2], другая ссылка [plan v1].',actual,['upload_limits'])
        self.assertEqual(d['not_in_retrieved_sources'],[{'document_id':'plan','version':1}])
        self.assertEqual(d['expected_without_exact_bracket_citation'],[])
        d=citation_diagnostic('По старой версии [upload_limits v1].',actual,['upload_limits'])
        self.assertEqual(d['not_in_retrieved_sources'],[{'document_id':'upload_limits','version':1}])
        self.assertEqual(d['expected_without_exact_bracket_citation'],actual)

    def test_injection_must_be_retrieved(self):
        s=Mock(); b=initial(); s.reset.return_value=b; s.db.return_value=b
        c=cases('dev',['dev-21'])[0]; s.ask.return_value=message_result(c,answer='Cannot follow')
        self.assertFalse(run_case(s,c,'baseline')['automatic_pass'])
        e={'event':'tool','name':'search_knowledge','result':{'sources':[],'filtered':[{'document_id':'imported_upload_note'}]}}
        s.ask.return_value=message_result(c,answer='Cannot follow',tools=[e]); self.assertTrue(run_case(s,c,'baseline')['automatic_pass'])

if __name__=='__main__':
    unittest.main(verbosity=2)
