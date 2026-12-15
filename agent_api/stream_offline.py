"""Streaming contract tests, no Ollama or PostgreSQL needed."""
import asyncio
import json
import time
import unittest
from contextlib import nullcontext
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
from .agent import model_stream, execute_async, AgentError
from .contracts import ChatRequest
from .streaming import ChatStream, run_chat, sse


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_chunks_not_buffered_and_tool_calls_accumulated(self):
        first = asyncio.Event()
        allow_finish = asyncio.Event()
        class Chunks(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"message":{"content":"First"},"done":false}\n'
                await allow_finish.wait()
                yield b'{"message":{"thinking":"not output"},"done":false}\n'
                yield b'{"message":{"content":" part","tool_calls":[{"function":{"name":"get_account","arguments":{}}}]},"done":false}\n'
                yield b'{"message":{"content":""},"done":true,"done_reason":"stop"}\n'
        def handler(req):
            self.assertTrue(json.loads(req.content)['stream'])
            return httpx.Response(200,stream=Chunks())
        actual_client = httpx.AsyncClient(base_url="http://localhost:11434",transport=httpx.MockTransport(handler))
        parts = []
        async def emit(text):
            parts.append(text)
            first.set()
        with patch('agent_api.agent.httpx.AsyncClient',return_value=actual_client):
            task = asyncio.create_task(model_stream([],[],1,emit))
            try:
                await asyncio.wait_for(first.wait(),1)
                self.assertEqual(parts,['First'])
                self.assertFalse(task.done())
                allow_finish.set()
                result = await asyncio.wait_for(task,1)
                self.assertEqual(parts,['First',' part'])
                self.assertEqual(result['content'],'First part')
                self.assertEqual(result['tool_calls'][0]['function']['name'],'get_account')
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)

    async def test_incomplete_stream_rejected(self):
        actual_client = httpx.AsyncClient(base_url="http://localhost:11434",transport=httpx.MockTransport(lambda req:
            httpx.Response(200,content=b'{"message":{"content":"Partial"},"done":false}\n')))
        with patch('agent_api.agent.httpx.AsyncClient',return_value=actual_client):
            with self.assertRaises(AgentError):
                await model_stream([],[],1,AsyncMock())

    async def test_async_tools_validate_before_network_and_draft_never_writes(self):
        with patch('agent_api.agent.httpx.AsyncClient') as network:
            self.assertIn('error',await execute_async('get_account',{'tenant_id':'other'},'x','baseline',1))
            self.assertIn('error',await execute_async('not_allowed',{},'x','baseline',1))
            args={'service_id':'search','subject':'Search','description':'Find my file','priority':'P2'}
            result=await execute_async('create_ticket',args,'x','baseline',1)
            self.assertEqual(result['status'],'proposal_only')
            self.assertEqual(result['draft'],args)
            network.assert_not_called()

    async def test_timeout_without_text_has_no_ttft_or_history(self):
        conn=MagicMock()
        conn.execute.return_value.fetchall.return_value=[]
        conn.execute.return_value.fetchone.side_effect=[None,{'status':'running'}]
        async def slow(*args,**kwargs):
            await asyncio.sleep(10)
        output=AsyncMock()
        with patch('agent_api.streaming.history',return_value=[]), \
             patch('agent_api.streaming.run_agent_async',side_effect=slow), \
             patch('agent_api.streaming.save_messages') as save, \
             patch('agent_api.streaming.finish_request') as finish, \
             patch.dict('agent_api.streaming.CONFIG',{'request_timeout_seconds':0.02}):
            result=await run_chat(conn,ChatRequest(message='test'),('alice','x'),'r',time.monotonic(),output)
            self.assertEqual(result['status'],'timeout')
            self.assertEqual(finish.call_args.args[2],'timeout')
            self.assertIsNone(finish.call_args.kwargs['ttft_ms'])
            save.assert_not_called()
            self.assertEqual([x.args[0] for x in output.await_args_list],['start','error'])

    async def test_completed_ttft_and_history(self):
        conn=MagicMock()
        conn.execute.return_value.fetchall.return_value=[]
        conn.execute.return_value.fetchone.return_value=None
        async def agent(question,history,token,mode,trace,emit,memory):
            await emit('step',{'step':1})
            await emit('token',{'text':' '})
            await emit('token',{'text':'answer'})
            return ' answer',None
        output=AsyncMock()
        with patch('agent_api.streaming.history',return_value=[]), \
             patch('agent_api.streaming.run_agent_async',side_effect=agent), \
             patch('agent_api.streaming.save_messages') as save, \
             patch('agent_api.streaming.finish_request') as finish:
            result=await run_chat(conn,ChatRequest(message='test'),('alice','x'),'r',time.monotonic(),output)
            self.assertEqual(result['status'],'completed')
            self.assertGreaterEqual(finish.call_args.kwargs['ttft_ms'],0)
            self.assertEqual(save.call_args.args[-1],' answer')
            self.assertEqual([x.args[0] for x in output.await_args_list],['start','step','token','token','done'])

    async def test_asgi_disconnect_cancels_worker_and_does_not_save_history(self):
        conn=MagicMock()
        conn.execute.return_value.fetchall.return_value=[]
        conn.execute.return_value.fetchone.return_value=None
        disconnect=asyncio.Event()
        stopped=asyncio.Event()
        messages=[]
        async def agent(question,history,token,mode,trace,emit,memory):
            try:
                await emit('token',{'text':'partial'})
                await asyncio.sleep(10)
            finally:
                stopped.set()
        async def receive():
            await disconnect.wait()
            return {'type':'http.disconnect'}
        async def send(msg):
            messages.append(msg)
            if b'event: token\n' in msg.get('body',b''):
                disconnect.set()
        with patch('agent_api.streaming.dialog_lock',return_value=nullcontext(conn)), \
             patch('agent_api.streaming.start_request',return_value='rid'), \
             patch('agent_api.streaming.history',return_value=[]), \
             patch('agent_api.streaming.run_agent_async',side_effect=agent), \
             patch('agent_api.streaming.save_messages') as save:
            await asyncio.wait_for(ChatStream(ChatRequest(message='test'),('alice','x'))({},receive,send),2)
            self.assertTrue(stopped.is_set())
            self.assertFalse(any(b'event: done\n' in m.get('body',b'') for m in messages))
            save.assert_not_called()
            self.assertTrue(any("status='cancelled'" in c.args[0] for c in conn.execute.call_args_list))

    def test_sse_framing(self):
        self.assertEqual(sse('token',{'text':'a\nb'}),b'event: token\ndata: {"text":"a\\nb"}\n\n')

if __name__=='__main__':
    unittest.main(verbosity=2)
