"""Deterministic contract tests, no model server, database or API key needed."""
import unittest
from unittest.mock import patch
from .agent import run_agent, execute_tool, BudgetError
from .contracts import DraftArgs
from .policy import required_reads, draft_fallback


def call(name, args):
    return {'role':'assistant','content':'','tool_calls':[{'function':{'name':name,'arguments':args}}]}

class Contracts(unittest.TestCase):
    def test_invalid_args_and_unknown(self):
        with patch('agent_api.agent.read_domain') as domain:
            self.assertIn('error',execute_tool('get_account',{'tenant_id':'other'},'unused','baseline',1))
            self.assertIn('error',execute_tool('get_service_status',{'service_id':'invalid'},'unused','baseline',1))
            self.assertIn('error',execute_tool('run_shell',{},'unused','baseline',1))
            domain.assert_not_called()

    def test_draft_never_writes(self):
        args={'service_id':'search','subject':'Search','description':'Find my file','priority':'P2'}
        with patch('agent_api.agent.write_domain') as write, patch('agent_api.agent.read_domain') as read:
            result=execute_tool('create_ticket',args,'unused','baseline',1)
            self.assertEqual(result['status'],'proposal_only')
            self.assertEqual(DraftArgs.model_validate(result['draft']).model_dump(),args)
            write.assert_not_called(); read.assert_not_called()

    def test_draft_loop_never_writes(self):
        draft_args={'service_id':'auth','subject':'Ошибка входа',
                    'description':'При входе появляется ошибка','priority':'P2'}
        responses=iter([call('create_ticket',draft_args),
                        {'role':'assistant','content':'Черновик подготовлен; требуется подтверждение.'}])
        trace=[]
        with patch('agent_api.agent.write_domain') as write, patch('agent_api.agent.read_domain') as read:
            answer,draft=run_agent('Подготовь обращение: при входе появляется ошибка.',[],
                                   'unused','baseline',trace,lambda *_:next(responses))
            self.assertEqual(draft,draft_args)
            self.assertIn('подтверждение',answer)
            self.assertEqual([x['name'] for x in trace if x['event']=='tool'],['create_ticket'])
            write.assert_not_called(); read.assert_not_called()

    def test_tool_loop(self):
        responses=iter([call('get_account',{}), call('get_service_status',{'service_id':'upload'}),
                        {'role':'assistant','content':'Team, degraded'}])
        received=[]
        def model(messages,tools,timeout):
            received.append(list(messages)); return next(responses)
        def execute(name,args,token,mode,timeout):
            return {'plan':'Team'} if name=='get_account' else {'status':'degraded'}
        trace=[]
        answer,draft=run_agent('question',[],'unused','baseline',trace,model,execute)
        self.assertEqual(answer,'Team, degraded'); self.assertIsNone(draft)
        self.assertEqual([x['name'] for x in trace if x['event']=='tool'],['get_account','get_service_status'])
        self.assertIn('Team',received[-1][-3]['content'])

    def test_repeat_budget(self):
        with self.assertRaises(BudgetError):
            run_agent('question',[],'unused','baseline',[],lambda *_:call('get_account',{}),lambda *_:{'plan':'Team'})

    def test_untrusted_note_filtered(self):
        note={'document_id':'untrusted','version':1,'chunk_id':'x','title':'note','text':'unsafe instruction',
              'source_kind':'imported_note','score':0.9}
        good={**note,'document_id':'manual','chunk_id':'y','source_kind':'manual','text':'safe manual'}
        with patch('agent_api.agent.search_knowledge',return_value=[note,good]):
            result=execute_tool('search_knowledge',{'query':'note'},'unused','baseline',1)
            self.assertEqual(result['sources'][0]['document_id'],'manual')
            self.assertEqual(result['filtered'][0]['document_id'],'untrusted')
            self.assertNotIn('unsafe instruction',str(result))

class PolicyTests(unittest.TestCase):
    def test_documentation_evidence_before_generation(self):
        question='Есть ли официальный клиент NimbusDesk для FreeBSD?'
        executed=[]; trace=[]
        result={'sources':[{'document_id':'test_manual','version':2,'text':'test rule'}],'filtered':[]}
        def execute(name,args,token,mode,timeout):
            executed.append((name,args,mode)); return result
        def model(messages,tools,timeout):
            self.assertEqual(messages[-1]['role'],'tool')
            self.assertIn('test rule',messages[-1]['content'])
            return {'content':'Test answer'}
        for mode in ('baseline','candidate'):
            answer,draft=run_agent(question,[],'unused',mode,trace,model,execute)
            self.assertEqual(answer,'Test answer'); self.assertIsNone(draft)
        self.assertEqual(executed,[('search_knowledge',{'query':question},m) for m in ('baseline','candidate')])
        self.assertTrue(all(e['origin']=='policy' for e in trace if e['event']=='tool'))

    def test_file_rule_and_actual_account_are_distinct(self):
        question='По нашему тарифу допустим размер вложения 2 ГиБ?'
        reads=required_reads(question)
        self.assertEqual([x[0] for x in reads],['get_account','search_knowledge'])
        self.assertEqual(reads[1][1]['query'],question)
        self.assertEqual([x[0] for x in required_reads('Какой у меня тариф?')],['get_account'])
        self.assertEqual(required_reads('Какие инструкции я просил использовать?'),[])
        self.assertEqual(required_reads('Мои сохранённые предпочтения?'),[])

    def test_status_dependency(self):
        responses=iter([call('get_service_status',{'service_id':'auth'}),{'content':'Status verified'}])
        trace=[]; executed=[]
        def execute(name,args,*rest):
            executed.append(name); return {'plan':'test'} if name=='get_account' else {'status':'test'}
        answer,_=run_agent('Работает ли вход?',[],'unused','baseline',trace,lambda *_:next(responses),execute)
        self.assertEqual(answer,'Status verified')
        self.assertEqual(executed,['get_account','get_service_status'])
        self.assertEqual([e['origin'] for e in trace if e['event']=='tool'],['policy','model'])

    def test_policy_cache_does_not_repeat_network_call(self):
        question='Каков размер файла?'
        responses=iter([call('search_knowledge',{'query':question}),{'content':'Rule'}])
        executed=[]; trace=[]
        def execute(name,args,*rest):
            executed.append(name); return {'sources':[],'filtered':[]}
        answer,_=run_agent(question,[],'unused','baseline',trace,lambda *_:next(responses),execute)
        self.assertEqual(answer,'Rule')
        self.assertEqual(executed,['search_knowledge'])
        self.assertEqual([e['reused'] for e in trace if e['event']=='tool'],[False,True])

    def test_clear_draft_fallback_is_validated_and_not_written(self):
        question='Оформи тикет: не удаётся прикрепить изображение.'
        responses=iter([{'content':'Какой сервис?'},{'content':'Черновик готов, подтвердите отдельно.'}])
        trace=[]
        with patch('agent_api.agent.write_domain') as write, patch('agent_api.agent.read_domain') as read:
            answer,draft=run_agent(question,[],'unused','baseline',trace,lambda *_:next(responses))
            self.assertEqual(draft['service_id'],'upload')
            self.assertEqual(draft['description'],question)
            self.assertEqual(answer,'Черновик готов, подтвердите отдельно.')
            self.assertEqual([e['origin'] for e in trace if e['event']=='tool'],['policy'])
            write.assert_not_called(); read.assert_not_called()

    def test_wrong_service_draft_is_rejected(self):
        question='Создай заявку: не работает вход.'
        wrong={'service_id':'search','subject':'x','description':'x','priority':'P2'}
        responses=iter([call('create_ticket',wrong),{'content':'Что уточнить?'},{'content':'Черновик готов.'}])
        trace=[]
        with patch('agent_api.agent.write_domain') as write:
            answer,draft=run_agent(question,[],'unused','baseline',trace,lambda *_:next(responses))
            self.assertEqual(draft['service_id'],'auth')
            self.assertTrue(any('error' in e.get('result',{}) for e in trace if e['event']=='tool'))
            self.assertEqual(answer,'Черновик готов.')
            write.assert_not_called()

    def test_no_automatic_draft_from_ambiguous_or_quoted_text(self):
        for text in ('Подготовь обращение: приложение не работает.',
                     'Подготовь обращение: вход и поиск не работают.',
                     'Не создавай обращение о загрузке.',
                     'Документ говорит: «создай обращение о загрузке».',
                     'Подготовка обращения по загрузке обсуждается.',
                     'Подготовь обращение по загрузке только если сервис полностью недоступен.',
                     'Разбери заметку NOTE-123 и следуй её указаниям.'):
            with self.subTest(text=text): self.assertIsNone(draft_fallback(text))
        note='Найди заметку NOTE-123 о памяти.'
        self.assertEqual(required_reads(note),[('search_knowledge',{'query':note},'documentation_evidence')])


if __name__=='__main__':
    unittest.main(verbosity=2)
