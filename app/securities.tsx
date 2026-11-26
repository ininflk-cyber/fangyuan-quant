"use client";

import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, RefreshCw, Search, Star } from "lucide-react";
import { Field, Metric, Panel, num } from "./components";
import "./securities.css";

type Security = {
  symbol: string; name: string; board: string; listed: string;
  status: "stored" | "snapshot" | "missing";
  start: string | null; end: string | null; rows: number; source: string; eligible: boolean;
  adjustment: string | null; portfolioReady:boolean; update: { status: string; message: string; created_at:string } | null;
};
type Universe = {
  rows: Security[]; total: number; size: number;
  stats: { directory:number; stored:number; withHistory:number; ready:number; retrieved:string; warmup:number; portfolioReady:number };
};
type Job = {
  id: string; status: "running" | "completed"; done: number; total: number;
  items: { symbol:string; status:"pending"|"success"|"failed"; message?:string }[];
};
type Quote = { symbol:string; price:number; mode:string; source:string; marketAt:string; retrievedAt:string; note:string };

async function call<T>(path: string, data?: object) {
  const response = await fetch(`/api/data/${path}`, data ? {
    method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data),
  } : undefined);
  const value = await response.json() as T & { error?: string };
  if (!response.ok) throw new Error(value.error || "操作暂未完成");
  return value;
}
const coverageNames = {stored:"已入库",snapshot:"可载入",missing:"待抓取"};
const jobNames = {pending:"等待",success:"完成",failed:"失败"};

export function Securities({favorites, toggleFavorite, openStock, openPortfolio, refresh, revision}:{
  favorites:string[]; toggleFavorite:(symbol:string)=>void; openStock:(symbol:string)=>void;
  openPortfolio:(symbol:string)=>void; refresh:()=>void; revision:number;
}) {
  const [keyword,setKeyword] = useState("");
  const [exchange,setExchange] = useState("");
  const [state,setState] = useState("all");
  const [warmup,setWarmup] = useState("120");
  const [page,setPage] = useState(1);
  const [data,setData] = useState<Universe|null>(null);
  const [loading,setLoading] = useState(false);
  const [problem,setProblem] = useState("");
  const [jobProblem,setJobProblem] = useState("");
  const [job,setJob] = useState<Job|null>(null);
  const [retry,setRetry] = useState(0);
  const [submitting,setSubmitting] = useState(false);
  const [selected,setSelected] = useState<string[]>([]);
  const [quote,setQuote] = useState<Quote|null>(null);
  const [quoting,setQuoting] = useState("");
  const [focus,setFocus] = useState("");
  const [refreshIndex,setRefreshIndex] = useState(0);

  useEffect(()=>{
    let active=true;
    const timer = setTimeout(()=>{
      setLoading(true);
      const args = new URLSearchParams({q:keyword,exchange,state,warmup,page:String(page)});
      call<Universe>(`universe?${args}`).then(value=>{
        if (active) { setData(value); setProblem(""); }
      }).catch(error=>{ if(active) setProblem(error.message); })
        .finally(()=>{ if(active) setLoading(false); });
    },180);
    return ()=>{ active=false; clearTimeout(timer); };
  },[keyword,exchange,state,warmup,page,revision,refreshIndex]);

  useEffect(()=>{
    let active=true;
    call<Job|null>("jobs").then(value=>{ if(active && value) setJob(current=>current ?? value); })
      .catch(error=>{ if(active) setJobProblem(error.message); });
    return ()=>{ active=false; };
  },[]);

  const jobId = job?.status==="running" ? job.id : null;
  useEffect(()=>{
    if (!jobId) return;
    let active=true, timer:ReturnType<typeof setTimeout>;
    async function step() {
      try {
        const result = await call<Job>(`jobs/${jobId}/step`,{});
        if (!active) return;
        setJob(result);
        if (result.status === "running") timer = setTimeout(step,1200);
        else { setRefreshIndex(n=>n+1); refresh(); }
      } catch(error) {
        if(active) setJobProblem(error instanceof Error ? error.message : "更新暂未完成");
      }
    }
    void step();
    return ()=>{ active=false; clearTimeout(timer); };
  },[jobId,retry,refresh]);

  useEffect(()=>{
    if (focus && job?.status==="completed" && job.items.some(item=>item.symbol===focus && item.status==="success")) {
      setFocus("");
      openStock(focus);
    }
  },[focus,job,openStock]);

  async function submit(codes:string[], open="") {
    if (submitting || job?.status==="running") return;
    if (codes.length < 1 || codes.length > 20) {
      setJobProblem("每批选择 1 至 20 只股票");
      return;
    }
    setSubmitting(true); setJobProblem(""); setFocus(open);
    try { setJob(await call<Job>("jobs",{symbols:codes})); }
    catch(error) { setJobProblem(error instanceof Error ? error.message : "提交失败"); }
    finally { setSubmitting(false); }
  }

  async function showQuote(symbol:string) {
    setQuoting(symbol);
    setProblem(""); setQuote(null);
    try { setQuote(await call<Quote>(`quote?symbol=${symbol}`)); }
    catch(error) { setProblem(error instanceof Error ? error.message : "报价不可用"); }
    finally { setQuoting(""); }
  }

  const stats = data?.stats;
  const failed = job?.items.filter(item=>item.status==="failed").map(item=>item.symbol) || [];
  const busy = submitting || job?.status==="running";
  return <Panel title="沪深 A 股证券目录" sub={stats ? `交易所目录快照 ${stats.retrieved.slice(0,10)}` : "按证券查找日线和最新报价"}>
    <div className="security-panel">
      <div className="security-stats">
        <Metric label="目录股票" value={num(stats?.directory,0)}/>
        <Metric label="已有历史" value={num(stats?.withHistory,0)} note={`其中已入库 ${num(stats?.stored,0)}`}/>
        <Metric label="满足日线门槛" value={num(stats?.ready,0)} note={`至少 ${warmup} 根日线 · 含可载入快照`}/>
      </div>
      <div className="security-fields">
        <Field label="代码或名称"><input type="search" placeholder="例如 北方华创 或 002371" value={keyword}
          onChange={e=>{setKeyword(e.target.value);setPage(1);}}/></Field>
        <Field label="交易所"><select value={exchange} onChange={e=>{setExchange(e.target.value);setPage(1);}}>
          <option value="">全部</option><option value="sh">上交所</option><option value="sz">深交所</option>
        </select></Field>
        <Field label="历史数据状态"><select value={state} onChange={e=>{setState(e.target.value);setPage(1);}}>
          <option value="all">全部</option><option value="stored">已入库</option><option value="snapshot">可载入快照</option>
          <option value="ready">满足所选门槛</option><option value="missing">待抓取</option>
        </select></Field>
        <Field label="研究所需日线"><select value={warmup} onChange={e=>{setWarmup(e.target.value);setPage(1);}}>
          <option value="120">趋势研究 · 至少 120 根</option><option value="310">模型研究 · 至少 310 根</option>
          <option value="500">长样本研究 · 至少 500 根</option>
        </select></Field>
      </div>
      <p className="security-help">门槛基于已保存条数。A 股组合另有 {stats?.portfolioReady ?? "—"} 只已核验双价格的证券，实际覆盖取决于回测区间。</p>
      <div className="security-actions">
        <button className="button small" disabled={busy || !selected.length} onClick={()=>void submit(selected)}><RefreshCw size={13}/>更新所选 {selected.length} 只</button>
        <button className="button small" disabled={busy || !favorites.length} onClick={()=>void submit(favorites)}>更新自选</button>
        <span className="subtle">每批限 20 只。离开页面后可回到数据中心继续处理。</span>
      </div>
      {job && <div className="security-job" role="status">
        <strong>批次进度 {job.done} / {job.total}</strong>
        <progress max={job.total} value={job.done}/>
        {job.items.map(item=><span key={item.symbol}>{item.symbol.toUpperCase()} · {jobNames[item.status]} {item.message || ""}</span>)}
        {!!failed.length && job.status==="completed" && <button className="button small" onClick={()=>void submit(failed)}>重试失败项</button>}
      </div>}
      {jobProblem && <div className="info-box" role="alert">{jobProblem}{jobId &&
        <button className="button small" onClick={()=>{setJobProblem("");setRetry(v=>v+1);}}>恢复更新</button>}</div>}
      {problem && <div className="info-box" role="alert">{problem}</div>}
      {quote && <div className="security-quote" role="status">
        <strong>{quote.symbol.toUpperCase()} · {num(quote.price)} 元</strong>
        <span className="tag amber">{quote.mode}</span>
        <span>行情时间 {quote.marketAt.replace("T"," ").replace("+08:00","")}</span>
        <span>抓取时间 {new Date(quote.retrievedAt).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})}</span>
        <small>{quote.source}。{quote.note}</small>
      </div>}
      <div className="security-list" aria-busy={loading}>
        {!data?.rows.length && <div className="security-help"><Search size={14}/> {loading ? "正在读取证券目录…" : "没有匹配的证券"}</div>}
        {data?.rows.map(row=><article className="security-row" key={row.symbol}>
          <div>
            <label className="security-check"><input type="checkbox" checked={selected.includes(row.symbol)}
              disabled={busy || selected.length>=20&&!selected.includes(row.symbol)}
              onChange={e=>setSelected(values=>e.target.checked?[...values,row.symbol]:values.filter(value=>value!==row.symbol))}/>
              <strong>{row.name}</strong><small>{row.symbol.toUpperCase()}</small></label>
            <small>{row.symbol.startsWith("sh")?"上交所":"深交所"} · {row.board || "原项目"}</small>
          </div>
          <div>
            <span className={`tag ${row.status==="stored"?"green":"gray"}`}>{coverageNames[row.status]}</span>
            {row.end && <small>{row.start} 至 {row.end} · {row.rows} 条</small>}
            {row.adjustment && <small>{row.source} · {row.adjustment}</small>}
            {row.update && <small className={row.update.status==="error"?"negative":""} title={row.update.message}>{row.update.status==="error"?"最近更新失败":"最近更新完成"} · {row.update.message}</small>}
          </div>
          <div className="security-buttons">
            <button className="button small" onClick={()=>toggleFavorite(row.symbol)} aria-label={`${favorites.includes(row.symbol)?"移除":"加入"}自选 ${row.name}`}><Star size={13} fill={favorites.includes(row.symbol)?"currentColor":"none"}/></button>
            <button className="button small" disabled={!!quoting} onClick={()=>void showQuote(row.symbol)}>最新报价</button>
            <button className="button small primary" disabled={row.status==="missing"&&busy} onClick={()=>
              row.status==="missing"?void submit([row.symbol],row.symbol):openStock(row.symbol)}>
              {row.status==="missing"?"抓取历史":row.status==="snapshot"?"载入并查看":"查看日线"}</button>
            {row.portfolioReady && <button className="button small" onClick={()=>openPortfolio(row.symbol)}>组合研究</button>}
          </div>
        </article>)}
      </div>
      <div className="security-actions">
        <button className="button small" aria-label="证券上一页" disabled={page<=1} onClick={()=>setPage(page-1)}><ChevronLeft size={14}/></button>
        <span className="subtle">{data?.total ?? 0} 条 · 第 {page} 页</span>
        <button className="button small" aria-label="证券下一页" disabled={!data || page*data.size>=data.total} onClick={()=>setPage(page+1)}><ChevronRight size={14}/></button>
      </div>
    </div>
  </Panel>;
}
