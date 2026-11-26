"use client";
import { useEffect, useState } from "react";
import { History } from "lucide-react";
import { Empty, Panel, pct, signed, timeText, tone } from "./components";

const kinds = {all:"全部实验",model:"模型训练",backtest:"策略回测",optimize:"参数寻优",research:"多资产回测"};
type Kind = Exclude<keyof typeof kinds, "all">;
type Row = {
  id:string; name:string; kind:Kind; symbol:string; dataset_version:string; created_at:string;
  config:{horizon?:number}; result:{status?:string; metrics?:{totalReturn:number; maxDrawdown:number; test?:{rmse:number}}};
};
type Cursor = {after:string; id:string};
type Page = {rows:Row[]; next:Cursor|null};

export function ExperimentArchive({open, busy, start}:{open:(id:string)=>void; busy:boolean; start:()=>void}) {
  const [q,setQuery] = useState("");
  const [kind,setKind] = useState("all");
  const [pages,setPages] = useState<(Cursor|null)[]>([null]);
  const [page,setPage] = useState<Page|null>(null);
  const [error,setError] = useState("");
  const [retry,setRetry] = useState(0);
  const cursor = pages.at(-1);
  useEffect(()=>{
    const controller = new AbortController();
    setPage(null);
    setError("");
    const timer = setTimeout(async()=>{
      try {
        const args = new URLSearchParams({q,kind,...cursor});
        const response = await fetch("/api/experiments/archive?" + args,{signal:controller.signal});
        const value = await response.json() as Page & {error?:string};
        if (!response.ok) throw new Error(value.error || "暂时无法读取实验");
        if (!controller.signal.aborted) setPage(value);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "读取失败");
      }
    },150);
    return ()=>{clearTimeout(timer);controller.abort();};
  },[q, kind, cursor, retry]);
  const filtered = !!q || kind !== "all";
  return <Panel title={<><History size={15}/>个人实验档案</>} sub="按保存时间倒序排列，可检索全部历史实验">
    <div className="archive-controls">
      <label>查找实验<input className="input" type="search" maxLength={100} value={q} placeholder="实验名称、证券代码或实验编号"
        onChange={e=>{setQuery(e.target.value);setPages([null]);}}/></label>
      <label>实验类型<select value={kind} onChange={e=>{setKind(e.target.value);setPages([null]);}}>
        {Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}
      </select></label>
    </div>
    {error ? <div className="archive-status" role="alert">{error} <button className="button small" onClick={()=>setRetry(n=>n+1)}>重试</button></div>
      : !page ? <div className="archive-status" role="status">正在读取实验…</div>
      : !page.rows.length ? <Empty title={filtered ? "没有匹配的实验" : "你的第一份研究档案"}
          text={filtered ? "可以缩短关键词或调整实验类型。" : "训练模型或完成回测后，结果会自动保存在这里。"}
          action={<button className="button" onClick={()=>{if(filtered){setQuery("");setKind("all");setPages([null]);}else start();}}>
            {filtered ? "清除筛选" : "开始模型实验"}</button>}/>
      : <div className="table-wrap"><table><thead><tr>{["实验名称","类型","关键结果","数据版本","保存时间","操作"].map(s=><th key={s}>{s}</th>)}</tr></thead>
        <tbody>{page.rows.map(r=>{
          const metrics = r.result.metrics;
          return <tr key={r.id}><td><strong>{r.name}</strong><div className="stock-code">{r.symbol.toUpperCase()} · {r.id.slice(0,8)}</div></td>
            <td>{kinds[r.kind]}</td><td>{r.kind==="model" && metrics?.test ? <>测试误差 {pct(metrics.test.rmse)}</>
              : metrics ? <><span className={tone(metrics.totalReturn)}>收益 {signed(metrics.totalReturn)}</span>
                <div className="subtle">最大回撤 {pct(metrics.maxDrawdown)}</div></>
              : r.result.status==="failed" ? "运行失败" : "打开查看进度"}</td>
            <td className="stock-code">{r.dataset_version.slice(0,10)}</td><td>{timeText(r.created_at)}</td>
            <td><button className="table-link" disabled={busy} onClick={()=>open(r.id)}>打开实验</button></td></tr>;
        })}</tbody></table></div>}
    <div className="archive-pager">
      <button className="button small" disabled={pages.length===1} onClick={()=>setPages(p=>p.slice(0,-1))}>上一页</button>
      <span aria-live="polite">第 {pages.length} 页{page ? ` · 本页 ${page.rows.length} 条` : ""}</span>
      <button className="button small" disabled={!page?.next} onClick={()=>{if(page?.next)setPages([...pages,page.next]);}}>下一页</button>
    </div>
  </Panel>;
}
