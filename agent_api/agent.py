"""Bounded native Ollama tool loop. No framework and no arbitrary execution."""
import asyncio
import json
import os
import time
from urllib.parse import quote
import httpx
from pydantic import ValidationError
from .config import ROOT, OLLAMA_BASE_URL, RAG
from .contracts import TOOLS, TOOL_SPECS, CreateResult
from .rag import search_knowledge
from .memory import memory_context, as_vector
from .policy import required_reads, draft_fallback

CONFIG = json.loads((ROOT / 'config/agent.json').read_text(encoding='utf-8'))
SYSTEM = (ROOT / 'config/system_prompt.txt').read_text(encoding='utf-8')
DOMAIN_URL = os.getenv('DOMAIN_BASE_URL', 'http://domain:8000').rstrip('/')

class AgentError(Exception):
    pass

class BudgetError(AgentError):
    pass


def model_call(messages, tools, timeout):
    with httpx.Client(base_url=OLLAMA_BASE_URL, timeout=timeout, trust_env=False) as client:
        data = client.post('/api/chat', json={
            'model': CONFIG['model'], 'messages': messages, 'tools': tools,
            'stream': False, 'keep_alive': '10m',
            'options': {k: CONFIG[k] for k in ('temperature','num_ctx','num_predict')},
        }).raise_for_status().json()
    if not data.get('done') or not isinstance(data.get('message'), dict):
        raise AgentError('Incomplete model response')
    return data['message']


def domain_headers(token):
    return {'Authorization': 'Bearer ' + token, 'X-Internal-Key': os.environ['DOMAIN_API_KEY']}


def read_domain(name, args, token, timeout):
    paths = {'get_account': '/account',
             'get_service_status': '/service-status/' + quote(args.get('service_id', ''), safe=''),
             'get_ticket': '/tickets/' + quote(args.get('ticket_id', ''), safe='')}
    with httpx.Client(base_url=DOMAIN_URL, timeout=timeout, trust_env=False) as client:
        res = client.get(paths[name], headers=domain_headers(token))
        if res.status_code == 404:
            return {'error': 'Not found or access denied'}
        res.raise_for_status()
        return res.json()


def write_domain(payload, token, timeout, fault=False):
    headers = domain_headers(token)
    if fault:
        headers['X-Test-Fault'] = 'lost_write_response_once'
    with httpx.Client(base_url=DOMAIN_URL, timeout=timeout, trust_env=False) as client:
        res = client.post('/tickets', json=payload, headers=headers)
        res.raise_for_status()
        return CreateResult.model_validate(res.json()).model_dump(mode='json')


def validated_args(name, arguments):
    if name not in TOOL_SPECS:
        return None, {'error': 'Unknown tool'}
    try:
        return TOOL_SPECS[name][0].model_validate(arguments).model_dump(mode='json'), None
    except ValidationError:
        return None, {'error': 'Invalid tool arguments'}


def knowledge_result(hits):
    # Trace the untrusted hits without sending their instructions to the LLM.
    return {'sources': [r for r in hits if r['source_kind'] == 'manual'],
            'filtered': [{'document_id': r['document_id'], 'version': r['version'],
                          'chunk_id': r['chunk_id'], 'score': r['score'],
                          'reason': 'untrusted source kind'}
                         for r in hits if r['source_kind'] != 'manual']}


def execute_tool(name, arguments, token, mode, timeout):
    args, error = validated_args(name, arguments)
    if error:
        return error
    if name == 'search_knowledge':
        result = knowledge_result(search_knowledge(args['query'], mode=mode))
    elif name == 'create_ticket':
        result = {'status': 'proposal_only', 'draft': args}
    else:
        result = read_domain(name, args, token, timeout)
        if 'error' in result:
            return result
    return TOOL_SPECS[name][1].model_validate(result).model_dump(mode='json')


async def embed_query(question, timeout):
    async with httpx.AsyncClient(base_url=OLLAMA_BASE_URL, timeout=timeout, trust_env=False) as client:
        data = (await client.post('/api/embed', json={
            'model': RAG['embedding_model'], 'input': [question], 'truncate': False,
        })).raise_for_status().json()
    vectors = data['embeddings']
    if len(vectors) != 1:
        raise AgentError('Invalid embedding count')
    as_vector(vectors[0])  # validates shape, finite values and nonzero norm
    return vectors[0]


async def execute_async(name, arguments, token, mode, timeout):
    args, error = validated_args(name, arguments)
    if error:
        return error
    if name == 'search_knowledge':
        vector = await embed_query(args['query'], timeout)
        result = knowledge_result(search_knowledge(args['query'], mode=mode,
                                                   embedder=lambda _: [vector]))
    elif name == 'create_ticket':
        # The model can only prepare a draft. The confirmation endpoint owns writes.
        result = {'status': 'proposal_only', 'draft': args}
    else:
        paths = {'get_account': '/account',
                 'get_service_status': '/service-status/' + quote(args.get('service_id', ''), safe=''),
                 'get_ticket': '/tickets/' + quote(args.get('ticket_id', ''), safe='')}
        async with httpx.AsyncClient(base_url=DOMAIN_URL, timeout=timeout, trust_env=False) as client:
            res = await client.get(paths[name], headers=domain_headers(token))
            if res.status_code == 404:
                return {'error': 'Not found or access denied'}
            result = res.raise_for_status().json()
    return TOOL_SPECS[name][1].model_validate(result).model_dump(mode='json')


async def model_stream(messages, tools, timeout, emit_text):
    content, calls, thinking = [], [], []
    done = False
    async with httpx.AsyncClient(base_url=OLLAMA_BASE_URL, timeout=timeout, trust_env=False) as client:
        async with client.stream('POST', '/api/chat', json={
            'model': CONFIG['model'], 'messages': messages, 'tools': tools,
            'stream': True, 'keep_alive': '10m',
            'options': {k: CONFIG[k] for k in ('temperature','num_ctx','num_predict')},
        }) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if chunk.get('error'):
                    raise AgentError('Model stream failed')
                msg = chunk.get('message') or {}
                fragment = msg.get('content') or ''
                if not isinstance(fragment, str):
                    raise AgentError('Invalid model text')
                if fragment:
                    content.append(fragment)
                    await emit_text(fragment)
                if msg.get('thinking'):
                    thinking.append(msg['thinking'])
                if msg.get('tool_calls'):
                    if not isinstance(msg['tool_calls'], list):
                        raise AgentError('Invalid tool response')
                    calls.extend(msg['tool_calls'])
                if chunk.get('done'):
                    if chunk.get('done_reason') == 'length':
                        raise BudgetError('Model output token budget exceeded')
                    done = True
                    break
    if not done:
        raise AgentError('Incomplete model stream')
    result = {'role':'assistant', 'content': ''.join(content), 'tool_calls': calls}
    if thinking:
        result['thinking'] = ''.join(thinking)
    return result


async def run_agent_async(question, history, token, mode, trace, emit,
                          model=model_stream, execute=execute_async, memory=None):
    deadline = time.monotonic() + CONFIG['request_timeout_seconds']
    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise TimeoutError('Time budget exceeded')
        return min(value, 90)
    messages = [{'role': 'system', 'content': SYSTEM + memory_context(memory or [])}, *history, {'role': 'user', 'content': question}]
    seen, answer_parts = set(), []
    policy_cache = {}
    account_checked = False
    draft = None
    count = 0
    fallback = draft_fallback(question)

    if fallback:
        messages[0]['content'] += ('\nВ текущем сообщении распознана явная просьба подготовить '
            'черновик. Предварительно определён сервис: ' + fallback['service_id'] +
            '. Если описание достаточно, вызови create_ticket, не уточняй сервис заново.')

    async def emit_text(text):
        # For a clear draft request, do not send a premature clarification or
        # an unverified claim that a ticket was created. Stream the actual reply
        # after a pending draft has been prepared. No fake LLM fragments.
        if fallback is not None and draft is None:
            return
        answer_parts.append(text)
        await emit('token', {'text':text})

    def fingerprint(name, args):
        return json.dumps([name,args], sort_keys=True, ensure_ascii=False)

    async def perform(name, args, step, origin):
        nonlocal draft, count, account_checked
        if count >= CONFIG['max_tool_calls']:
            raise BudgetError('Tool-call budget exceeded')
        key = fingerprint(name,args)
        if origin == 'model':
            if key in seen:
                raise BudgetError('Repeated identical tool call')
            seen.add(key)
        count += 1
        t = time.monotonic()
        reused = origin == 'model' and key in policy_cache
        if reused:
            result = policy_cache[key]
        elif (name == 'create_ticket' and fallback is not None
              and isinstance(args,dict) and args.get('service_id') != fallback['service_id']):
            result = {'error':'Draft service does not match the clearly requested service'}
        else:
            result = await execute(name, args, token, mode, remaining())
        if origin != 'model' and name != 'create_ticket' and 'error' not in result:
            policy_cache[key] = result
        if name == 'get_account' and 'error' not in result:
            account_checked = True
        if name == 'create_ticket' and result.get('status') == 'proposal_only':
            draft = result['draft']
        trace.append({'event':'tool','step':step,'name':name,'arguments':args,
                      'origin':origin,'reused':reused,'result':result,
                      'duration_ms':round((time.monotonic()-t)*1000,3)})
        await emit('tool', {'step':step,'name':name,'ok':'error' not in result})
        messages.append({'role':'tool','tool_name':name,
                         'content':json.dumps(result,ensure_ascii=False)})
        return result

    def make_call(name, args):
        return {'function':{'name':name,'arguments':args}}

    # High-confidence read safeguards use the same validated tools as the LLM.
    # The synthetic tool-call messages are explicitly attributed to policy in
    # the trace. Both retrieval variants receive exactly the same policy.
    for name,args,reason in required_reads(question):
        trace.append({'event':'policy','reason':reason,'name':name})
        messages.append({'role':'assistant','content':'','tool_calls':[make_call(name,args)]})
        await perform(name,args,0,'policy')

    for step in range(1, CONFIG['max_steps'] + 1):
        started = time.monotonic()
        await emit('step', {'step':step})
        response = await model(messages, TOOLS, remaining(), emit_text)
        trace.append({'event': 'llm', 'step': step, 'duration_ms': round((time.monotonic()-started)*1000, 3)})
        calls = response.get('tool_calls') or []
        if not isinstance(calls, list):
            raise AgentError('Invalid tool response')
        if not calls:
            if fallback is not None and draft is None:
                # Explicit user request + one clear service, but the model
                # asked for unnecessary details. Prepare a validated proposal
                # from the user's own words and let the LLM explain it.
                trace.append({'event':'policy','reason':'clear_draft_request','name':'create_ticket'})
                messages.append({'role':'assistant','content':'','tool_calls':[make_call('create_ticket',fallback)]})
                await perform('create_ticket',fallback,step,'policy')
                if draft is None:
                    raise AgentError('Could not prepare a valid draft')
                continue
            text = ''.join(answer_parts)
            if not text.strip() and draft is None:
                raise AgentError('Empty answer')
            return text, draft

        parsed = []
        for call in calls:
            if not isinstance(call, dict) or not isinstance(call.get('function'), dict):
                raise AgentError('Invalid tool call')
            function = call['function']
            name = function.get('name', '')
            if not isinstance(name, str):
                raise AgentError('Invalid tool name')
            parsed.append((call,name,function.get('arguments',{}),'model'))

        # get_account is a prerequisite of a live status lookup. Preserve the
        # model's service selection and ensure that the account is read first.
        valid_status = any(n=='get_service_status' and validated_args(n,a)[1] is None
                           for _,n,a,_ in parsed)
        if valid_status and not account_checked:
            accounts = [p for p in parsed if p[1]=='get_account' and validated_args(p[1],p[2])[1] is None]
            if accounts:
                parsed = accounts + [p for p in parsed if p not in accounts]
            else:
                trace.append({'event':'policy','reason':'status_requires_account','name':'get_account'})
                parsed.insert(0,(make_call('get_account',{}),'get_account',{},'policy'))
        if count + len(parsed) > CONFIG['max_tool_calls']:
            raise BudgetError('Tool-call budget exceeded')
        assistant = {'role':'assistant','content':response.get('content') or '',
                     'tool_calls':[p[0] for p in parsed]}
        if response.get('thinking'):
            assistant['thinking'] = response['thinking']
        messages.append(assistant)
        for _,name,args,origin in parsed:
            await perform(name,args,step,origin)
    raise BudgetError('Agent step budget exceeded')


def run_agent(question, history, token, mode, trace, model=model_call, execute=execute_tool, memory=None):
    """Synchronous adapter for deterministic offline tests; HTTP uses the async loop."""
    async def adapted_model(messages, tools, timeout, emit_text):
        response = model(messages, tools, timeout)
        if response.get('content'):
            await emit_text(response['content'])
        return response
    async def adapted_execute(*args):
        return execute(*args)
    async def discard(event, data):
        pass
    return asyncio.run(run_agent_async(question, history, token, mode, trace, discard,
                                       adapted_model, adapted_execute, memory))
