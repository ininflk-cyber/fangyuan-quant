"""Local end-to-end API checks; never connects to production or to a broker."""
import argparse, json, pathlib, urllib.request, urllib.error
ROOT = pathlib.Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--port", type=int, default=5173)
BASE = f"http://127.0.0.1:{parser.parse_args().port}/api/"
def request(path, payload=None):
    req=urllib.request.Request(BASE+path, data=json.dumps(payload).encode() if payload is not None else None, headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=100) as response:
            return response.status, response.read().decode('utf-8-sig')
    except urllib.error.HTTPError as e:
        return e.code,e.read().decode()
def ok(path,payload=None):
    status,text=request(path,payload)
    assert status==200,(path,status,text[:500])
    return json.loads(text)
results={}
assert ok('health')['ok']
seed=json.loads((ROOT/'public/seed/sh600036.json').read_text(encoding='utf-8'))
stock=ok('data/import',{**seed,'source':'project'})
details=ok('data?symbol=sh600036')
assert details['meta']['version']==stock['version']
assert details['bars']==seed['bars']
catalog=ok('catalog')
assert catalog['snapshotCount']>=60 and len(catalog['stocks'])>=catalog['snapshotCount']
assert next(x for x in catalog['stocks'] if x['symbol']=='sh600036')['close']==seed['bars'][-1]['close']
assert ok('health')['rows']>=len(seed['bars'])
models={}
for algorithm in ['ridge','tree','forest']:
    exp=ok('models/train',dict(symbol='sh600036',algorithm=algorithm,horizon=5,trees=10,depth=3))
    models[algorithm]=exp
    assert exp['result']['split']['latestTrainingLabel']<exp['result']['split']['validation'][0]
    prediction=ok('models/'+exp['id']+'/predict',{})
    assert prediction['value']==exp['result']['forecast']['value']
    assert 'artifact' not in ok('experiments/'+exp['id'])
    results[algorithm]=exp['result']['metrics']['test']
backtests={}
common=dict(symbol='sh600036',start='2020-01-01',end=seed['bars'][-1]['date'],capital=100000,fee=.001,slippage=.0005,short=5,long=15,entry=20,exit=10,stop=2)
for strategy in ['ma','turtle','rsi','model']:
    exp=ok('backtests/run',{**common,'strategy':strategy,'modelId':models['forest']['id']})
    assert all(t['signalDate']<t['date'] for t in exp['result']['trades'])
    if strategy=='model':assert exp['result']['start']>=models['forest']['result']['split']['test'][0]
    backtests[strategy]=exp['result']['metrics']
optimized=ok('backtests/optimize',{**common,'strategy':'ma'})
assert len(optimized['result']['candidates'])==6
assert len(ok('experiments'))>=8
status,csv=request('export?symbol=sh600036')
assert status==200 and csv.startswith('日期,') and len(csv.splitlines())==len(seed['bars'])+1
bad={**seed,'bars':[dict(seed['bars'][0],volume=None),seed['bars'][1]]}
assert request('data/import',bad)[0]==400
assert ok('data?symbol=sh600036')['meta']['version']==stock['version']
assert request('models/train',dict(symbol='sh600036',algorithm='bad'))[0]==400
assert request('experiments/not-a-real-id')[0]==400
assert request('no-such-path')[0]==404
results['backtests']=backtests
results['optimized']=optimized['result']['chosen']
results['checks']='passed: persistent import/read, catalog, 3 model training/validation/prediction, 4 strategy backtests, holdout optimization, exports, input rejection, saved experiment reopen'
(ROOT/'outputs').mkdir(exist_ok=True)
(ROOT/'outputs/api-verification.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(results,ensure_ascii=False,indent=2))
