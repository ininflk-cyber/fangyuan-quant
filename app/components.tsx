"use client";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Area, AreaChart, Line, LineChart, ResponsiveContainer, CartesianGrid, XAxis, YAxis, Tooltip, ReferenceLine, ReferenceDot } from "recharts";
import { Database, ChevronDown } from "lucide-react";

export const pct = (n: number | null | undefined, digits = 2) => n == null || !Number.isFinite(n) ? "—" : `${(n * 100).toFixed(digits)}%`;
export const num = (n: number | null | undefined, digits = 2) => n == null || !Number.isFinite(n) ? "—" : n.toLocaleString("zh-CN", { minimumFractionDigits: digits, maximumFractionDigits: digits });
export const signed = (n: number | null | undefined) => n == null ? "—" : `${n > 0 ? "+" : ""}${pct(n)}`;
export const tone = (n: number | null | undefined) => n == null || n === 0 ? "" : n > 0 ? "positive" : "negative";
export const algoNames: Record<string,string> = { ridge:"岭回归", tree:"决策树", forest:"随机森林" };
export const strategyNames: Record<string,string> = { ma:"双均线", turtle:"海龟突破", rsi:"强弱反转", model:"模型信号" };
export const timeText = (v: string) => new Date(v).toLocaleString("zh-CN", { month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",hour12:false });
export function Panel({ title, sub, right, children, className="" }: {title?: ReactNode;sub?:string;right?:ReactNode;children:ReactNode;className?:string}) { return <section className={`panel ${className}`}>{title && <div className="panel-header"><div><div className="panel-title">{title}</div>{sub && <div className="panel-subtitle">{sub}</div>}</div>{right}</div>}{children}</section>; }
export function Field({label,children,full=false,hint}:{label:string;children:ReactNode;full?:boolean;hint?:string}) { return <label className={`field ${full?"full":""}`}><span>{label}</span>{children}{hint&&<small>{hint}</small>}</label>; }
export function Metric({label,value,note,color}:{label:string;value:string;note?:string;color?:string}) {return <div className="metric"><span>{label}</span><strong className={color}>{value}</strong>{note&&<small>{note}</small>}</div>;}
export function Empty({title,text,action,icon}:{title:string;text:string;action?:ReactNode;icon?:ReactNode}) {return <div className="empty"><div className="empty-icon">{icon||<Database size={29}/>}</div><h3>{title}</h3><p>{text}</p>{action}</div>;}
export function StockPicker({stock,onClick}:{stock:any;onClick:()=>void}) {return <button className="stock-picker" onClick={onClick}><div><b>{stock?.name||"选择研究股票"}</b><small>{stock?.symbol?.toUpperCase()||"沪深 A 股"}</small></div><ChevronDown size={14}/></button>;}

const axis = { axisLine:false,tickLine:false,tick:{fill:"#a2adb8",fontSize:9},minTickGap:45 };
function Tip({active,payload,label,percentage=false}:{active?:boolean;payload?:any[];label?:string;percentage?:boolean}) {if(!active||!payload?.length)return null;return <div style={{background:"#fffffff5",border:"1px solid #e5ecef",borderRadius:6,padding:"10px 13px",fontSize:10,color:"#758797",boxShadow:"0 4px 12px #1233"}}><b style={{color:"#526b7c",fontWeight:500}}>{label}</b>{payload.map((p:any)=><div key={p.dataKey} style={{marginTop:5,color:p.color}}>{p.name}：{percentage?pct(p.value):num(p.value)}</div>)}</div>;}
export function PriceChart({data,large=false,bands=false}:{data:any[];large?:boolean;bands?:boolean}) {return <div className={`chart ${large?"large":""}`}><ResponsiveContainer width="100%" height="100%"><LineChart data={data} margin={{top:12,right:17,left:8,bottom:4}}><CartesianGrid stroke="#edf1f4" vertical={false}/><XAxis dataKey="date" {...axis} tickFormatter={v=>String(v).slice(5)}/><YAxis {...axis} width={54} domain={["auto","auto"]} tickFormatter={v=>num(v,0)}/><Tooltip content={<Tip/>}/><Line dataKey="close" name="后复权收盘" stroke="#299c82" strokeWidth={1.8} dot={false} isAnimationActive={false}/><Line dataKey="ma20" name="二十日均线" stroke="#d5b270" strokeWidth={1.15} dot={false} isAnimationActive={false}/><Line dataKey="ma60" name="六十日均线" stroke="#8d9dce" strokeWidth={1.15} dot={false} isAnimationActive={false}/>{bands&&<><Line dataKey="upper" name="布林上轨" stroke="#a8bed5" dot={false} strokeDasharray="3 3"/><Line dataKey="lower" name="布林下轨" stroke="#a8bed5" dot={false} strokeDasharray="3 3"/></>}</LineChart></ResponsiveContainer></div>;}
export function CandleChart({data}:{data:any[]}) {
 const [hover,setHover]=useState<number|null>(null),[size,setSize]=useState({width:1000,height:310});const container=useRef<HTMLDivElement>(null);
 useEffect(()=>{if(!container.current)return;const observer=new ResizeObserver(([entry])=>{setSize({width:Math.max(190,entry.contentRect.width),height:entry.contentRect.height});setHover(null);});observer.observe(container.current);return()=>observer.disconnect();},[]);
 const width=size.width,height=size.height,rows=data.slice(-Math.max(20,Math.min(140,Math.floor(width/6)))),left=width<400?43:64,right=16,top=17,bottom=35,volHeight=40,plotHeight=height-top-bottom-volHeight-17;
 if(!rows.length)return null;const min=Math.min(...rows.map(d=>d.low))*.995,max=Math.max(...rows.map(d=>d.high))*1.005,range=max-min||1;
 const y=(v:number)=>top+(max-v)/range*plotHeight,step=(width-left-right)/rows.length,x=(i:number)=>left+step*(i+.5),volMax=Math.max(1,...rows.map(d=>d.volume));const selected=hover===null?null:rows[hover];
 return <div className="candle" ref={container}><svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="后复权日线蜡烛图和成交量" onMouseLeave={()=>setHover(null)}>{[0,1,2,3,4].map(i=>{const value=max-range*i/4;return <g key={i}><line x1={left} x2={width-right} y1={y(value)} y2={y(value)} stroke="#edf1f4"/><text x={left-10} y={y(value)+3} textAnchor="end" fill="#9eabb7" fontSize={10}>{num(value,0)}</text></g>;})}{rows.map((d,i)=>{const color=d.close>=d.open?"#d97373":"#43a38b";return <g key={d.date} onMouseMove={()=>setHover(i)}><rect x={x(i)-step/2} y={top} width={step} height={height-top-bottom} fill="transparent"/><line x1={x(i)} x2={x(i)} y1={y(d.high)} y2={y(d.low)} stroke={color}/><rect x={x(i)-step*.29} y={y(Math.max(d.open,d.close))} width={Math.max(1,step*.58)} height={Math.max(.8,Math.abs(y(d.open)-y(d.close)))} fill={color}/><rect x={x(i)-step*.29} y={height-bottom-d.volume/volMax*volHeight} width={Math.max(1,step*.58)} height={d.volume/volMax*volHeight} fill={color} opacity={.35}/>{i%Math.max(1,Math.floor(rows.length/6))===0&&<text x={x(i)} y={height-20} textAnchor="middle" fontSize={10} fill="#9eabb7">{d.date.slice(5)}</text>}</g>;})}<polyline points={rows.map((d,i)=>d.ma20==null?"":`${x(i)},${y(d.ma20)}`).filter(Boolean).join(" ")} fill="none" stroke="#c4a765" strokeWidth={1.1}/>{hover!==null&&<line x1={x(hover)} x2={x(hover)} y1={top} y2={height-bottom} stroke="#7b9c95" strokeDasharray="3 3"/>}<text x={left} y={height-bottom-volHeight+8} fill="#a4afb7" fontSize={9}>成交量（源口径）</text></svg>{selected&&<div className="candle-tooltip">{selected.date}　开 {num(selected.open)}　高 {num(selected.high)}　低 {num(selected.low)}　收 {num(selected.close)}</div>}</div>;
}
export function EquityChart({ data, drawdown = false, benchmarkLabel = "买入持有净值" }: {
  data: { date: string; strategy?: number | null; benchmark?: number | null; drawdown?: number | null }[];
  drawdown?: boolean;
  benchmarkLabel?: string;
}) {
  return <div className="chart large">
    <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 800, height: 300 }}>
      <AreaChart data={data} margin={{ top: 15, right: 20, left: 5, bottom: 3 }}>
        <defs>
          <linearGradient id="equityFade" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={drawdown ? "#d49a8e" : "#5aac94"} stopOpacity={.14}/>
            <stop offset="100%" stopColor="#fff" stopOpacity={0}/>
          </linearGradient>
        </defs>
        <CartesianGrid vertical={false} stroke="#edf1f4"/>
        <XAxis dataKey="date" {...axis} tickFormatter={v => String(v).slice(2)}/>
        <YAxis {...axis} width={54} domain={drawdown ? [0,"auto"] : ["auto","auto"]}
          tickFormatter={v => drawdown ? pct(v,0) : num(v,2)}/>
        <Tooltip content={<Tip percentage={drawdown}/>}/>
        {drawdown
          ? <Area dataKey="drawdown" name="历史峰值回撤" stroke="#c38c80" fill="url(#equityFade)" strokeWidth={1.6} isAnimationActive={false}/>
          : <>
            <ReferenceLine y={1} stroke="#dce5e5" strokeDasharray="3 3"/>
            <Area dataKey="benchmark" name={benchmarkLabel} stroke="#9cacc3" strokeWidth={1.4} fill="transparent" isAnimationActive={false}/>
            <Area dataKey="strategy" name="策略净值" stroke="#2e9b80" fill="url(#equityFade)" strokeWidth={1.9} isAnimationActive={false}/>
          </>}
      </AreaChart>
    </ResponsiveContainer>
  </div>;
}
export function PredictionChart({data}:{data:any[]}) {return <div className="chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={data.filter((_,i)=>i%Math.max(1,Math.floor(data.length/220))===0)} margin={{top:12,right:16,left:5,bottom:3}}><CartesianGrid stroke="#edf1f4" vertical={false}/><XAxis dataKey="date" {...axis} tickFormatter={v=>String(v).slice(2)}/><YAxis {...axis} width={50} tickFormatter={v=>pct(v,0)}/><Tooltip content={<Tip percentage/>}/><ReferenceLine y={0} stroke="#dce5e5"/><Line dataKey="actual" name="实际持有期收益" stroke="#b2c0ce" strokeWidth={1.1} dot={false} isAnimationActive={false}/><Line dataKey="predicted" name="模型预测收益" stroke="#399e84" dot={false} strokeWidth={1.4} isAnimationActive={false}/></LineChart></ResponsiveContainer></div>;}
export function SignalChart({bars,result}:{bars:any[];result:any}) {
 const cfg=result.config;const from=bars.findIndex(b=>b.date>=result.start),to=bars.findLastIndex(b=>b.date<=result.end);const raw=bars.slice(Math.max(0,from),to+1);
 const data=raw.map((b,j)=>{const i=from+j;const mean=(n:number)=>i>=n-1?bars.slice(i-n+1,i+1).reduce((s,x)=>s+x.close,0)/n:null;return {...b,short:cfg.strategy==="ma"?mean(cfg.short):null,long:cfg.strategy==="ma"?mean(cfg.long):null,upper:cfg.strategy==="turtle"&&i>=cfg.entry?Math.max(...bars.slice(i-cfg.entry,i).map(x=>x.high)):null,lower:cfg.strategy==="turtle"&&i>=cfg.exit?Math.min(...bars.slice(i-cfg.exit,i).map(x=>x.low)):null};});
 return <div className="chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={data} margin={{top:13,right:22,left:5,bottom:3}}><CartesianGrid stroke="#edf1f4" vertical={false}/><XAxis dataKey="date" {...axis} tickFormatter={v=>String(v).slice(2)}/><YAxis {...axis} width={55} domain={["auto","auto"]} tickFormatter={v=>num(v,0)}/><Tooltip content={<Tip/>}/><Line dataKey="close" name="后复权收盘" stroke="#91a6b4" dot={false} strokeWidth={1.1} isAnimationActive={false}/>{(cfg.strategy==="ma"?[{key:"short",name:"短均线",color:"#c1a35f"},{key:"long",name:"长均线",color:"#9d9ccc"}]:cfg.strategy==="turtle"?[{key:"upper",name:"此前高点通道",color:"#c1a35f"},{key:"lower",name:"此前低点通道",color:"#9d9ccc"}]:[]).map(l=><Line key={l.key} dataKey={l.key} name={l.name} stroke={l.color} dot={false} strokeWidth={1.1} isAnimationActive={false}/>)}{result.trades.map((t:any,i:number)=><ReferenceDot key={i} x={t.date} y={t.price} r={3.5} fill={t.side==="buy"?"#d67774":"#359f86"} stroke="white" strokeWidth={1}/>)}</LineChart></ResponsiveContainer></div>;
}
