import json, urllib.request, urllib.error
payload={'symbol':'sh600036'}
def run(payload):
    req=urllib.request.Request('http://127.0.0.1:5173/api/data/sync',json.dumps(payload).encode(),{'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=180) as r:return r.status,json.load(r)
    except urllib.error.HTTPError as e:return e.code,json.load(e)
status,result=run(payload)
print('incremental:',status,json.dumps(result,ensure_ascii=False))
if status!=200 and '修订' in result.get('error',''):
    status,result=run({'symbol':'sh600036','full':True,'start':'2013-01-01'})
    print('full:',status,json.dumps(result,ensure_ascii=False))
assert status==200,result
assert result['rows']>1000 and result['end']>='2026-01-15'
