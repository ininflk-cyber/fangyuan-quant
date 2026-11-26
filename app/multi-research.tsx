"use client";
import { useEffect, useState } from "react";
import { ChevronLeft, ChevronRight, Download, FlaskConical, Info, Loader2, Play } from "lucide-react";
import type { ResearchConfig, Strategy } from "../lib/research";
import { Empty, EquityChart, Field, Metric, Panel, num, pct, signed, tone } from "./components";
import "./multi-research.css";

type Cell = string | number | boolean | null;
type Row = Record<string, Cell>;
type Section = { name: string; rows: number; pages: number; columns: string[] };
type Metrics = { endNav: number; totalReturn: number; annualReturn: number; annualVol: number | null;
  sharpe: number | null; maxDrawdown: number; totalCost: number; count: number; peakMargin: number | null; turnover?: number | null };
type BacktestResult = {
  status: "completed"; strategyName: string; versionName: string; versionState: string; engineVersion: string;
  period: string[]; dataset: { version: string; coverage: string; files: Record<string, string> };
  benchmark: string; assumptions: string[];
  curve: { date: string; strategy: number; benchmark: number | null; drawdown: number }[];
  countLabel: string; metrics: Metrics;
  comparisons: (Metrics & { name: string })[]; sections?: Section[];
};
type RunInfo = { status: "queued" | "running" | "failed"; progress: number; message: string };
type MultiExperiment = { id: string; config: ResearchConfig; result: BacktestResult | RunInfo };
type Evidence = {
  status: string; evidence: string; protocolSha256: string; nFamilies: number; nVariants: number; nSimulationRuns: number; nFolds: number;
  protocol: { candidates: { id: string; name: string; formula: string; clock: string; expected: string; baseline: string }[]; promotion: string };
  futureValidation?: { gate: string; candidates: (Row & { 因子: string; 锁定档位: number })[] };
  tables: Record<string, Row[]>;
};

const labels: Record<string, string> = {
  date: "日期", signal_date: "信号日", nav: "净值", ret: "日收益", pnl: "毛损益（元）",
  long_pnl: "多头损益（元）", short_pnl: "空头损益（元）", cost: "费用（元）",
  turnover: "双边换手", gross: "总仓位", net: "净仓位", margin: "保证金占比", trades: "成交笔数",
  blocked: "受阻数", missing_mark: "缺结算数", missing: "缺期权结算数", missing_hedge: "缺期货结算数",
  delivery_month_positions: "交割月持仓", product: "品种", contract: "合约", lots: "带符号手数",
  open_price: "开盘价", notional: "名义金额（元）", reason: "原因", settle: "结算价",
  old: "旧合约", new: "新合约", gross_pnl: "毛损益（元）", option: "期权合约", price: "价格",
  settlement: "估值价", mark_adjustment: "开盘到估值修正（元）", delta: "方向敏感度",
  gamma: "方向敏感度变化", vega: "波动率敏感度", option_pnl: "期权损益（元）", hedge_pnl: "期货损益（元）",
  option_cost: "期权费（元）", hedge_cost: "期货费（元）", asset: "资产", margin_cny: "保证金估算（元）",
  future: "标的期货", iv: "隐含波动率", forecast: "预测波动率", edge: "波动差", allowed: "准入",
  traded: "成交额（元）", weight: "权重", target_cash: "现金目标", units: "带符号份额",
  first: "首日", last: "末日", rows: "数据行数", contracts: "合约数", eligible_days: "可选合约天数",
  missing_signal_days: "缺信号天数",
  side:"方向",shares:"成交股数或份额",commission:"佣金（元）",slippage:"滑点（元）",stamp_tax:"印花税（元）",
  cash:"现金（元）",cash_weight:"现金权重",reference_units:"复权参考份额",market_value:"市值（元）",
  carried_mark:"沿用估值",calendar_days:"区间参考交易日",
};
const ratioColumns = new Set([
  "ret", "turnover", "gross", "net", "margin", "iv", "forecast", "edge", "weight", "target_cash",
  "价格变动", "波动变动", "有效覆盖", "覆盖", "五减一", "净收益", "扣费累计超额", "扣费年化超额", "算术年化收益差",
  "年化波动", "最大回撤", "回撤增加", "平均名义敞口", "相对旧候选扣费年化超额", "贡献前三绝对值占比",
  "95%下限", "95%上限", "多重比较参考下限", "多重比较参考上限", "6基点年化超额", "延迟年化超额",
  "封板年化超额", "旧候选净收益", "年化截距", "解释度", "相对归因参照年化扣费差", "相对归因参照年化毛收益差",
  "相对归因参照年化节省费率", "第1组", "第2组", "第3组", "第4组", "第5组", "顺信号平均收益",
  "正信号平均收益", "负信号平均收益",
  "cash_weight","累计收益","年化收益","年化主动收益差","平均现金",
]);
const statuses = { queued: "等待执行", running: "运行中", completed: "已保存", failed: "运行失败" };

async function request<T>(path: string, body?: ResearchConfig) {
  const response = await fetch(`/api/research/${path}`, body ? {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  } : undefined);
  const data = await response.json() as T & { error?: string };
  if (!response.ok) throw new Error(data.error || "研究请求失败");
  return data;
}

function message(error: unknown) {
  return error instanceof Error ? error.message : "研究请求失败";
}

function downloadJson(name: string, content: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(content, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function format(key: string, value: Cell, section?: string) {
  if (value == null) return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "string") return value.replace(/T00:00:00(?:\.000)?$/, "");
  if (ratioColumns.has(key) ||
      (section === "配置目标" && key !== "date") ||
      (["实际配置", "共同估值日子策略收益"].includes(section || "") && key !== "date")) return pct(value);
  if (["nav", "gamma", "delta"].includes(key)) return num(value, 4);
  if (Number.isInteger(value) && key !== "参数") return num(value, 0);
  return num(value, Math.abs(value) < .1 ? 4 : 2);
}

function DataGrid({ columns, data, section }: { columns: string[]; data: Row[]; section?: string }) {
  return <div className="table-wrap multi-table"><table>
    <thead><tr>{columns.map(key => <th key={key} scope="col">{labels[key] || key}</th>)}</tr></thead>
    <tbody>{data.map((row, i) => <tr key={i}>{columns.map(key =>
      <td key={key} className={key === "原因" ? "research-reason" : undefined}>{format(key, row[key], section)}</td>)}</tr>)}</tbody>
  </table>{!data.length && <p className="helper research-message">这个区间没有对应记录。</p>}</div>;
}

function Details({ id, sections }: { id: string; sections: Section[] }) {
  const [section, setSection] = useState(sections[0]?.name || "");
  const [page, setPage] = useState(0);
  const [detail, setDetail] = useState<(Section & { page: number; data: Row[] }) | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!section) return;
    let active = true;
    request<Section & { page: number; data: Row[] }>(`runs/${id}/details?${new URLSearchParams({ section, page: String(page) })}`)
      .then(value => { if (active) { setDetail(value); setError(""); } })
      .catch(e => { if (active) setError(message(e)); });
    return () => { active = false; };
  }, [id, section, page]);
  if (!sections.length) return null;
  const current = sections.find(s => s.name === section);
  return <Panel title="逐日与逐笔明细" sub="每页 100 条。CSV 包含当前明细表全部记录。"
    right={<a className="button small" href={`/api/research/runs/${id}/export?${new URLSearchParams({ section })}`}>
      <Download size={13}/>导出明细 CSV</a>}>
    <div className="research-tools">
      <Field label="明细类型"><select value={section} onChange={e => {
        setSection(e.target.value); setPage(0); setDetail(null); setError("");
      }}>{sections.map(s => <option key={s.name}>{s.name}</option>)}</select></Field>
      <div className="research-pages">
        <button className="button small" aria-label="上一页" disabled={!page} onClick={() => { setPage(page - 1); setError(""); }}><ChevronLeft size={14}/></button>
        <span>{current?.rows.toLocaleString("zh-CN")} 条 · {page + 1} / {Math.max(1, current?.pages || 1)}</span>
        <button className="button small" aria-label="下一页" disabled={page + 1 >= (current?.pages || 0)} onClick={() => { setPage(page + 1); setError(""); }}><ChevronRight size={14}/></button>
      </div>
    </div>
    {error ? <div className="info-box" role="alert">{error}</div> : detail?.name === section && detail.page === page
      ? <DataGrid columns={detail.columns} data={detail.data} section={section}/>
      : <div className="research-message subtle" role="status">正在读取明细…</div>}
  </Panel>;
}

function Result({ result, exp }: { result: BacktestResult; exp: MultiExperiment | null }) {
  const [drawdown, setDrawdown] = useState(false);
  const m = result.metrics;
  return <div className="research-stack">
    <Panel title={result.versionName} sub={`${result.period.join(" 至 ")} · ${result.versionState}`}
      right={<button className="button small" onClick={() => downloadJson(
        `${exp ? `方圆量化_${exp.id.slice(0, 8)}` : "方圆量化_历史快照"}.json`, exp || { mode: "历史快照", result },
      )}><Download size={13}/>导出结果 JSON</button>}>
      <div className="research-metrics">
        <Metric label="扣费累计收益" value={signed(m.totalReturn)} color={tone(m.totalReturn)} note={`期末净值 ${num(m.endNav, 4)}`}/>
        <Metric label="最大回撤" value={pct(m.maxDrawdown)} note={`年化波动 ${pct(m.annualVol)}`}/>
        <Metric label="夏普比率" value={num(m.sharpe)} note="无风险利率按零计"/>
        <Metric label="累计费用（元）" value={num(m.totalCost)} note={`${result.countLabel} ${m.count}`}/>
      </div>
      <div className="chart-toolbar">
        <div className="segmented">
          <button className={!drawdown ? "selected" : ""} onClick={() => setDrawdown(false)}>净值对照</button>
          <button className={drawdown ? "selected" : ""} onClick={() => setDrawdown(true)}>回撤</button>
        </div>
        <span className="subtle">基准 · {result.benchmark}</span>
      </div>
      <EquityChart data={result.curve} drawdown={drawdown} benchmarkLabel={result.benchmark}/>
    </Panel>
    <Panel title="基准对照" sub="采用相同观察区间及对应成本。净值从 1 开始。">
      <DataGrid columns={["版本", "期末净值", "累计收益", "最大回撤", "夏普", "费用（元）", "笔数"]}
        data={[{ ...m, name: result.versionName }, ...result.comparisons].map(x => ({
          "版本": x.name, "期末净值": num(x.endNav, 4), "累计收益": signed(x.totalReturn),
          "最大回撤": pct(x.maxDrawdown), "夏普": num(x.sharpe), "费用（元）": num(x.totalCost), "笔数": x.count,
        }))}/>
    </Panel>
    {exp && <ExperimentComparison current={exp}/>}
    {!!exp && result.sections && <Details key={exp.id} id={exp.id} sections={result.sections}/>}
    <Panel title="数据版本与成交口径" sub={`${result.engineVersion} · 行情 ${result.dataset.version.slice(0, 12)}`}>
      <div className="research-note">
        <ul>{result.assumptions.map(line => <li key={line}>{line}</li>)}</ul>
        <details><summary>查看数据文件与 SHA-256</summary><dl>{Object.entries(result.dataset.files).map(([name, hash]) =>
          <div key={name}><dt>{name}</dt><dd>{hash}</dd></div>)}</dl></details>
      </div>
    </Panel>
  </div>;
}

function ExperimentComparison({current}: {current:MultiExperiment}) {
  const [peers,setPeers]=useState<{id:string;name:string;created_at:string}[]>([]);
  const [peer,setPeer]=useState<MultiExperiment|null>(null);
  const [selected,setSelected]=useState("");
  const [error,setError]=useState("");
  useEffect(()=>{
    let active=true;
    fetch("/api/experiments").then(response=>response.json()).then(value=>{
      if (active && Array.isArray(value)) {
        setPeers(value.filter(e=>e.kind==="research" && e.id!==current.id &&
          e.config.strategy===current.config.strategy && e.result.status==="completed"));
      }
    }).catch(()=>{if(active)setError("暂时无法读取历史实验");});
    return ()=>{active=false;};
  },[current.id,current.config.strategy]);
  useEffect(()=>{
    if(!selected) return;
    let active=true;
    request<MultiExperiment>(`runs/${selected}`).then(value=>{if(active)setPeer(value);})
      .catch(e=>{if(active)setError(message(e));});
    return ()=>{active=false;};
  },[selected]);
  if(!peers.length && !error) return null;
  const a=current.result.status==="completed"?current.result:null;
  const b=peer?.result.status==="completed"?peer.result:null;
  const sameSample = a && b && a.dataset.version===b.dataset.version &&
    a.period.join()===b.period.join() && current.config.pool?.join()===peer?.config.pool?.join();
  function row(name:string, result:BacktestResult, exp:MultiExperiment): Row {
    return {"实验":name,"版本":result.versionName,"区间":result.period.join(" 至 "),
      "数据指纹":result.dataset.version.slice(0,12),"股票池":exp.config.pool?.join("、") || "内置策略池",
      "参数":JSON.stringify(exp.config.params),"累计收益":result.metrics.totalReturn,
      "最大回撤":result.metrics.maxDrawdown,"费用（元）":result.metrics.totalCost};
  }
  return <Panel title="比较历史实验">
    <div className="research-tools">
      <Field label="同策略历史实验"><select value={selected} onChange={e=>{setSelected(e.target.value);setPeer(null);setError("");}}>
        <option value="">选择要比较的实验</option>
        {peers.map(p=><option key={p.id} value={p.id}>{p.name} · {new Date(p.created_at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})} · {p.id.slice(0,6)}</option>)}
      </select></Field>
      {sameSample === false && <span className="tag amber">区间、数据指纹或资产池有差异</span>}
    </div>
    {error && <div className="info-box" role="alert">{error}</div>}
    {a && b && peer && <DataGrid columns={["实验","版本","区间","数据指纹","股票池","参数","累计收益","最大回撤","费用（元）"]}
      data={[row("当前",a,current),row("对照",b,peer)]}/>}
  </Panel>;
}

function defaults(s: Strategy): ResearchConfig {
  return { strategy: s.id, version: s.versions[0].id, start: s.start, end: s.end, params: {}, ...(s.pool?{pool:s.pool}:{}) };
}

export function MultiAssetResearch({ opened, onSaved, picked }: { opened: string | null; onSaved: () => void; picked?:string }) {
  const [catalog, setCatalog] = useState<{ mode: "local" | "snapshot"; strategies: Strategy[] } | null>(null);
  const [form, setForm] = useState<ResearchConfig | null>(null);
  const [exp, setExp] = useState<MultiExperiment | null>(null);
  const [snapshot, setSnapshot] = useState<BacktestResult | null>(null);
  const [runId, setRunId] = useState(opened);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(!!opened);
  const [pending, setPending] = useState<RunInfo | null>(null);
  useEffect(() => {
    let active = true;
    request<{ mode: "local" | "snapshot"; strategies: Strategy[] }>("catalog").then(value => {
      if (!active) return;
      setCatalog(value);
      const requested = value.strategies.find(s=>picked && s.id==="stock-trend" && s.pool?.includes(picked));
      setForm(prev => prev || defaults(requested ?? value.strategies[0]));
    }).catch(e => { if (active) setError(message(e)); });
    return () => { active = false; };
  }, [picked]);
  useEffect(() => { if (opened) { setRunId(opened); setBusy(true); } }, [opened]);
  useEffect(() => {
    if (!runId) return;
    let active = true, timer: ReturnType<typeof setTimeout>;
    const read = async () => {
      try {
        const value = await request<MultiExperiment>(`runs/${runId}`);
        if (!active) return;
        if (value.result.status === "completed" || value.result.status === "failed") {
          setExp(value);
          setForm(value.config);
          setBusy(false);
          setPending(null);
          onSaved();
        } else {
          setPending(value.result);
          timer = setTimeout(read, 1100);
        }
      } catch (e) {
        if (active) { setError(message(e)); setBusy(false); setPending(null); }
      }
    };
    void read();
    return () => { active = false; clearTimeout(timer); };
  }, [runId, onSaved]);
  const selected = catalog?.strategies.find(s => s.id === form?.strategy);
  const snapKey = catalog?.mode === "snapshot" && !runId ? selected?.id : null;
  useEffect(() => {
    if (!snapKey) return;
    let active = true;
    request<BacktestResult>(`snapshots/${snapKey}`).then(value => {
      if (active) setSnapshot(value);
    }).catch(e => { if (active) setError(message(e)); });
    return () => { active = false; };
  }, [snapKey]);
  const outcome = exp?.result.status === "completed" && exp.result ||
    (snapKey && snapshot?.strategyName === selected?.name ? snapshot : null);

  async function submit() {
    if (!form || busy) return;
    setBusy(true); setRunId(null); setError(""); setExp(null);
    setPending({ status: "queued", progress: 0, message: "正在提交本机任务" });
    try {
      const job = await request<{ id: string }>("runs", form);
      setRunId(job.id);
    } catch (e) {
      setError(message(e)); setPending(null); setBusy(false);
    }
  }

  const isLocal = catalog?.mode === "local";
  return <div className="research-stack">
    {error && <div className="info-box research-alert" role="alert"><Info size={15}/>{error}
      {runId && <button className="button small" onClick={() => {
        setRunId(null); setTimeout(() => setRunId(runId), 0); setError(""); setBusy(true);
      }}>重新读取</button>}
    </div>}
    {catalog && selected && form ? <>
      <Panel title="选择策略与观察区间" sub={selected.description}
        right={<span className={`tag ${isLocal ? "green" : "amber"}`}>{isLocal ? "本地实时重算" : "历史快照"}</span>}>
        <form className="research-form" onSubmit={e => { e.preventDefault(); void submit(); }}>
          <div className="research-fields">
            <Field label="多资产策略"><select value={selected.id} disabled={busy} onChange={e => {
              const next = catalog.strategies.find(s => s.id === e.target.value);
              if (next) { setForm(defaults(next)); setRunId(null); setExp(null); setError(""); }
            }}>{catalog.strategies.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
            {isLocal && <>
              <Field label="策略版本"><select value={form.version} disabled={busy} onChange={e => {
                setForm({ ...form, version: e.target.value, params: {} }); setExp(null);
              }}>{selected.versions.map(v => <option value={v.id} key={v.id}>{v.name} · {v.state}</option>)}</select></Field>
              <Field label="开始日期"><input type="date" required min={selected.minStart} max={form.end}
                value={form.start} disabled={busy} onChange={e => setForm({ ...form, start: e.target.value })}/></Field>
              <Field label="结束日期"><input type="date" required min={form.start} max={selected.end}
                value={form.end} disabled={busy} onChange={e => setForm({ ...form, end: e.target.value })}/></Field>
              {selected.parameters.filter(p => !p.versions || p.versions.includes(form.version)).map(p => {
                const value = form.params[p.id] ?? p.value;
                const setValue = (n: number) => setForm({ ...form, params: { ...form.params, [p.id]: n } });
                return <Field key={p.id} label={p.label}>{p.choices
                  ? <select value={value} disabled={busy} onChange={e => setValue(Number(e.target.value))}>
                    {p.choices.map((choice, index) => <option key={choice} value={choice}>{p.choiceLabels?.[index] || choice}</option>)}
                  </select>
                  : <input type="number" required min={p.min} max={p.max} step={p.step}
                    value={Number.isFinite(value) ? value : ""} disabled={busy} onChange={e => setValue(e.target.valueAsNumber)}/>}
                </Field>;
              })}
            </>}
          </div>
          {isLocal && selected.pool && <details className="portfolio-pool">
            <summary>资产池 · 已选 {form.pool?.length ?? selected.pool.length} 只{picked && form.pool?.includes(picked)?` · 含 ${picked.toUpperCase()}`:""}</summary>
            <div className="portfolio-pool-options">
              {selected.pool.map(code=>{
                const current=form.pool ?? selected.pool!;
                return <label key={code}><input type="checkbox" disabled={busy || (current.length===2 && current.includes(code))}
                  checked={current.includes(code)} onChange={e=>setForm({...form,pool:e.target.checked?[...current,code]:current.filter(s=>s!==code)})}/>
                  {code.toUpperCase()}</label>;
              })}
            </div>
          </details>}
          <div className="research-launch">
            <p><strong>数据覆盖</strong> {selected.coverage}{!isLocal && "。启动本机研究服务可修改参数并重跑。"}</p>
            {isLocal && <button type="submit" className="button primary" disabled={busy}><Play size={14}/>运行并保存实验</button>}
          </div>
        </form>
      </Panel>
      {busy && <div className="busy-line research-progress" role="status"><Loader2 className="spin" size={15}/>
        {pending ? `${statuses[pending.status]} · ${pending.progress}% · ${pending.message}` : "正在读取实验进度…"}</div>}
      {exp?.result.status === "failed" && <div className="info-box research-alert" role="alert">
        <Info size={15}/>运行失败 · {exp.result.message}</div>}
      {outcome ? <Result key={exp?.id || snapKey || "result"} result={outcome} exp={exp}/>
        : !busy && exp?.result.status !== "failed" && <Panel><Empty icon={<FlaskConical size={24}/>}
          title={isLocal ? "选择一个版本开始回测" : "正在加载历史快照"}
          text={isLocal ? "回测完成后会保存参数、数据版本、基准、净值和可导出的明细。" : selected.name}/></Panel>}
    </> : !error && <div className="loading"><Loader2 className="spin" size={16}/>正在载入策略目录…</div>}
  </div>;
}

const decisionColumns = ["因子", "有效覆盖", "与基线相关", "因子证据", "扣费年化超额",
  "相对旧候选扣费年化超额", "95%下限", "95%上限", "状态", "原因"];

export function FactorResearch() {
  const [study, setStudy] = useState<Evidence | null>(null);
  const [error, setError] = useState("");
  const [table, setTable] = useState("分期绩效");
  const [idea, setIdea] = useState("trend-strength");
  const [page, setPage] = useState(0);
  useEffect(() => {
    let active = true;
    request<Evidence>("factors").then(value => { if (active) setStudy(value); })
      .catch(e => { if (active) setError(message(e)); });
    return () => { active = false; };
  }, []);
  if (error) return <div className="info-box research-alert" role="alert">{error}</div>;
  if (!study) return <div className="loading" role="status"><Loader2 className="spin" size={16}/>正在读取可复现研究证据…</div>;
  const candidate = study.protocol.candidates.find(item => item.id === idea)!;
  const frozen = study.futureValidation?.candidates.find(row => row["因子"] === idea);
  const rows = study.tables[table] || [];
  const candidates = study.protocol.candidates;
  const withNames = (row: Row) => ({ ...row, "因子": candidates.find(item => item.id === row["因子"])?.name || row["因子"] });
  const row = rows.slice(page * 20, (page + 1) * 20);
  const columns = [...new Set(rows.flatMap(Object.keys))];
  return <div className="research-stack">
    <Panel title="商品 CTA 因子研究" sub={`2022—2026 · ${study.nFolds} 个扩展验证窗 · ${study.nVariants} 个预登记档位 · ${study.nSimulationRuns} 次撮合`}
      right={<button className="button small" onClick={() => downloadJson("方圆量化_CTA因子研究.json", study)}><Download size={13}/>导出研究证据</button>}>
      <div className="research-note"><span className="tag amber">{study.status}</span><p>{study.evidence}</p>
        <p>因子证据为时序按品种相关的中位数，或截面按日板块去均值后的排序相关均值。超额按扣费年化收益差计算。</p></div>
      <DataGrid columns={decisionColumns} data={study.tables["判断"]}/>
    </Panel>
    <Panel title="预登记假设" sub={`协议指纹 ${study.protocolSha256.slice(0, 12)}`}>
      <div className="research-tools">
        <Field label="候选因子"><select value={idea} onChange={e => setIdea(e.target.value)}>
          {candidates.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select></Field>
      </div>
      <div className="research-note"><p>{candidate.formula}</p><p>{candidate.clock}</p>
        <p><strong>预期</strong> {candidate.expected}</p><p><strong>基准</strong> {candidate.baseline}</p>
        {frozen && <p><strong>供后续复验的锁定档位</strong> {frozen["锁定档位"]} · {frozen["验证状态"]}</p>}
        <details><summary>独立验证与通过标准</summary><p>{study.protocol.promotion}</p>
          {study.futureValidation && <p>{study.futureValidation.gate}</p>}</details>
      </div>
    </Panel>
    <Panel title="研究明细" sub="保留分期、消融、压力结果以及尝试记录。">
      <div className="research-tools">
        <Field label="证据表"><select value={table} onChange={e => { setTable(e.target.value); setPage(0); }}>
          {Object.keys(study.tables).filter(s => s !== "判断").map(name => <option key={name}>{name}</option>)}
        </select></Field>
        <div className="research-pages">
          <button className="button small" aria-label="上页证据" disabled={!page} onClick={() => setPage(page - 1)}><ChevronLeft size={14}/></button>
          <span>{rows.length} 条 · {page + 1} / {Math.max(1, Math.ceil(rows.length / 20))}</span>
          <button className="button small" aria-label="下页证据" disabled={(page + 1) * 20 >= rows.length} onClick={() => setPage(page + 1)}><ChevronRight size={14}/></button>
        </div>
      </div>
      <DataGrid columns={columns} data={row.map(withNames)}/>
    </Panel>
    <PortfolioEvidence/>
  </div>;
}

function PortfolioEvidence() {
  const [report,setReport]=useState<{status:string;tables:Record<string,Row[]>}|null>(null);
  const [error,setError]=useState("");
  useEffect(()=>{
    let active=true;
    request<{status:string;tables:Record<string,Row[]>}>("portfolio-study").then(value=>{if(active)setReport(value);})
      .catch(e=>{if(active)setError(message(e));});
    return ()=>{active=false;};
  },[]);
  if(!report) return error?<div className="info-box" role="alert">{error}</div>:null;
  return <Panel title="A 股与 ETF 组合证据" sub={report.status}
    right={<button className="button small" onClick={()=>downloadJson("方圆量化_组合研究.json",report)}><Download size={13}/>导出完整证据</button>}>
    <DataGrid columns={["策略","版本","状态","判断"]} data={(report.tables["候选判断"] || []).map(row=>({
      ...row,"策略":row["策略"]==="stock-trend"?"A 股趋势组合":"ETF 双动量",
    }))}/>
    <DataGrid columns={["策略","版本","年化收益","年化主动收益差","平均现金","累计费用元","双边累计换手"]}
      data={(report.tables["仓位与成本消融"] || []).map(row=>({...row,"策略":row["策略"]==="stock-trend"?"A 股趋势组合":"ETF 双动量"}))}/>
  </Panel>;
}
