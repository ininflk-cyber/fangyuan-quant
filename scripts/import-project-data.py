"""将已验证的工作坊行情打包成首次初始化数据，不包含个人材料。"""
from pathlib import Path
import pandas as pd
import json

root=Path(__file__).resolve().parent.parent
source=root.parent/'任务五六_AI量化'/'data'
out=root/'public'/'seed';out.mkdir(parents=True,exist_ok=True)
universe=pd.read_csv(source/'universe.csv')
catalog=[]
for row in universe.itertuples(index=False):
    d=pd.read_csv(source/f'{row.symbol}.csv')
    bars=d.to_dict('records')
    (out/f'{row.symbol}.json').write_text(json.dumps({'symbol':row.symbol,'name':row.name,'bars':bars},ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    latest=d.iloc[-1];previous=d.iloc[-2]
    catalog.append({'symbol':row.symbol,'name':row.name,'rows':len(d),'start':d.date.min(),'end':d.date.max(),
                    'close':float(latest.close),'change':float(latest.close/previous.close-1),'seed':True})
(root/'lib').mkdir(exist_ok=True)
(root/'lib'/'catalog.json').write_text(json.dumps(catalog,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
print('Prepared',len(catalog),'stocks,',sum(c['rows'] for c in catalog),'bars')
