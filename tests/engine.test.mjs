import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { validateBars, features, samples, trainModel, predict, backtest, optimize } from '../lib/engine.ts';

const real = JSON.parse(fs.readFileSync(new URL('../public/seed/sh600519.json', import.meta.url),'utf8')).bars;
const cfg = { strategy:'ma',start:real[500].date,end:real.at(-1).date,capital:100000,fee:.001,slippage:.0005,short:5,long:15,entry:20,exit:10,stop:2,threshold:.005 };
const small = (n=420) => Array.from({length:n},(_,i)=>{const date=new Date(Date.UTC(2020,0,1+i)).toISOString().slice(0,10),c=100+0.03*i+8*Math.sin(i*.12);return {date,open:c*.998,close:c,high:c*1.01,low:c*.99,volume:1000};});
test('reject missing data, duplicate dates, malformed calendar dates and inverted prices',()=>{
 const data=small();
 for(const change of [{volume:null},{date:'2020-02-30'},{high:1},{close:NaN},{open:''}])assert.throws(()=>validateBars([{...data[0],...change},data[1]]));
 assert.throws(()=>validateBars([data[0],data[0]]));
 assert.equal(validateBars([...data].reverse())[0].date,data[0].date);
});
test('factors and labels are causal and match the executable next-open target',()=>{
 const prefix=real.slice(0,700);assert.deepEqual(features(real).slice(0,700),features(prefix));
 const rows=samples(prefix,5);assert.equal(rows[0].y,prefix[65].close/prefix[61].open-1);
 assert.equal(rows.at(-1).end,699);assert.equal(features(prefix).at(-1).length,12);
});
test('all estimators train deterministically, serialize and strictly purge label overlap',()=>{
 const bars=small();
 for(const algorithm of ['ridge','tree','forest']){
  const config={algorithm,horizon:5,trees:10,depth:3,seed:42};
  const a=trainModel(bars,config),b=trainModel(bars,config);
  assert.deepEqual(a,b);assert.ok(a.result.split.latestTrainingLabel<a.result.split.validation[0]);assert.ok(a.result.split.latestValidationLabel<a.result.split.test[0]);
  for(const f of a.result.folds)assert.ok(f.trainEnd<f.validationStart);
  const restored=JSON.parse(JSON.stringify(a.estimator));assert.equal(predict(restored,features(bars).at(-1)),a.result.forecast.value);
  const cut=bars.findIndex(b=>b.date===a.result.split.test[0]);const altered=bars.map((b,i)=>i>=cut?{...b,open:b.open*3,high:b.high*3,low:b.low*3,close:b.close*3}:b);
  const after=trainModel(altered,config);assert.deepEqual(a.estimator,after.estimator);assert.deepEqual(a.result.metrics.validation,after.result.metrics.validation);
 }
});
test('signals never fill on the same day, and zero-volume bars cannot execute',()=>{
 const data=small(120),config={...cfg,start:data[20].date,end:data.at(-1).date};
 const before=backtest(data,config);assert.ok(before.trades.length>0);
 for(const t of before.trades)assert.ok(t.signalDate<t.date);
 const first=before.trades[0].date,idx=data.findIndex(b=>b.date===first);data[idx].volume=0;
 const after=backtest(data,config);assert.ok(after.trades[0].date>first);assert.equal(after.trades[0].signalDate,before.trades[0].signalDate);
});
test('fees and slippage produce the exact cash/share ledger and include initial losses in drawdown',()=>{
 const data=Array.from({length:50},(_,i)=>{const c=100+i;return {date:new Date(Date.UTC(2020,0,1+i)).toISOString().slice(0,10),open:c,high:c+1,low:c-1,close:c,volume:100};});
 const c={...cfg,start:data[20].date,end:data.at(-1).date,short:2,long:5};const result=backtest(data,c),trade=result.trades[0];
 assert.equal(result.trades.length,1);assert.equal(trade.date,data[21].date);
 const units=c.capital/(data[21].open*(1+c.slippage)*(1+c.fee));assert.ok(Math.abs(units-trade.units)<1e-10);
 assert.ok(Math.abs(result.metrics.finalEquity-units*data.at(-1).close)<1e-7);
 assert.ok(Math.abs(trade.fee-c.capital*c.fee/(1+c.fee))<1e-10);
 assert.ok(result.metrics.maxDrawdown>0);
 assert.equal(result.metrics.winRate,null);
});
test('no-trade cash strategy has zero returns and undefined Sharpe/win rate',()=>{
 const flat=small(100).map(b=>({...b,open:100,close:100,high:101,low:99}));const result=backtest(flat,{...cfg,start:flat[20].date,end:flat.at(-1).date});
 assert.equal(result.metrics.totalReturn,0);assert.equal(result.metrics.maxDrawdown,0);assert.equal(result.metrics.sharpe,null);assert.equal(result.metrics.winRate,null);
});
test('parameter selection cannot see the held-out test prices',()=>{
 const data=small(500),c={...cfg,start:data[70].date,end:data.at(-1).date};const a=optimize(data,c);const cut=a.ranges.test[0];
 const revised=data.map(b=>b.date>=cut?{...b,open:b.open*2,close:b.close*2,high:b.high*2,low:b.low*2}:b);const b=optimize(revised,c);
 assert.deepEqual(a.chosen,b.chosen);assert.deepEqual(a.candidates,b.candidates);
 for(const strategy of ['ma','turtle','rsi']){const r=backtest(real,{...cfg,strategy});assert.ok(Number.isFinite(r.metrics.totalReturn));assert.ok(r.equity.every(e=>Number.isFinite(e.strategy)&&e.drawdown>=0));}
});
