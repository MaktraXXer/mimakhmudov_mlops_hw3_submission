"""Minimal CLI; credentials stay in the container environment."""
import argparse
import json
import os
import sys
from urllib.parse import quote
import httpx
from .sse_client import events


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--user',choices=['alice','anton','olga','boris'],default='alice')
    p.add_argument('--dialog',default='default')
    p.add_argument('--mode',choices=['baseline','candidate'],default='baseline')
    s=p.add_subparsers(dest='operation',required=True)
    s.add_parser('ask').add_argument('message')
    s.add_parser('stream',help='Receive real SSE text fragments').add_argument('message')
    c=s.add_parser('confirm')
    c.add_argument('proposal_id')
    c.add_argument('--key')
    s.add_parser('trace').add_argument('request_id')
    m=s.add_parser('remember',help='Explicitly save or update a memory fact')
    m.add_argument('memory_key')
    m.add_argument('value')
    s.add_parser('memory',help='List own active memory')
    s.add_parser('forget',help='Delete an own memory fact').add_argument('memory_key')
    args=p.parse_args()
    with httpx.Client(base_url='http://127.0.0.1:8000',timeout=240,trust_env=False,
                      headers={'Authorization':'Bearer '+os.environ['TOKEN_'+args.user.upper()]}) as client:
        if args.operation=='ask':
            r=client.post('/chat',json={'message':args.message,'dialog_id':args.dialog,'mode':args.mode})
        elif args.operation=='stream':
            final = None
            with client.stream('POST','/chat/stream',json={'message':args.message,'dialog_id':args.dialog,'mode':args.mode}) as response:
                for name,data in events(response):
                    if name=='token':
                        print(data['text'],end='',flush=True)
                    elif name=='tool':
                        print(f"[tool: {data['name']}]",file=sys.stderr,flush=True)
                    elif name in ('done','error'):
                        final = data
            print()
            if final is None:
                raise SystemExit('Incomplete stream')
            print(json.dumps({k:v for k,v in final.items() if k!='answer'},ensure_ascii=False,indent=2))
            if final['status']!='completed':
                raise SystemExit(1)
            return
        elif args.operation=='confirm':
            r=client.post('/confirm',json={'proposal_id':args.proposal_id,'dialog_id':args.dialog,'idempotency_key':args.key or args.proposal_id})
        elif args.operation=='trace':
            r=client.get('/requests/'+args.request_id)
        elif args.operation=='remember':
            r=client.put('/memory/'+quote(args.memory_key,safe=''),json={'value':args.value})
        elif args.operation=='memory':
            r=client.get('/memory')
        else:
            r=client.delete('/memory/'+quote(args.memory_key,safe=''))
        print(json.dumps(r.json(),indent=2,ensure_ascii=False))
        r.raise_for_status()

if __name__=='__main__':
    main()
