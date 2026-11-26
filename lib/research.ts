import { env } from "cloudflare:workers";
import registry from "../research/catalog.json";
import portfolioRegistry from "../research/portfolio-catalog.json";
import portfolioProtocol from "../research/portfolio-protocol.json";
import protocol from "../research/protocol.json";
import historical from "../research/evidence/snapshots.json";
import evidence from "../research/evidence/cta-increment-v1/summary.json";
import portfolioEvidence from "../research/evidence/portfolios.json";
import { getExperiment } from "./server";

export type Parameter = {
  id: string; label: string; value: number; min: number; max: number; step: number;
  versions?: string[]; choices?: number[]; choiceLabels?: string[];
};
export type Strategy = {
  id: string; name: string; symbol: string; description: string; coverage: string;
  minStart: string; start: string; end: string; versions: { id: string; name: string; state: string }[];
  parameters: Parameter[];
  pool?: string[];
};
export type ResearchConfig = {
  strategy: string; version: string; start: string; end: string; params: Record<string, number>; pool?: string[];
};
type JobState = {
  status: "queued" | "running" | "completed" | "failed" | "missing";
  progress: number; message: string; result?: { dataset: { version: string } } & Record<string, unknown>;
};

function database() {
  if (!env.DB) throw new Error("数据库尚未连接");
  return env.DB;
}

function executorAvailable() {
  return !!env.QUANT_RESEARCH_TOKEN && /^http:\/\/127\.0\.0\.1:\d{1,5}$/.test(env.QUANT_RESEARCH_URL || "");
}

const strategies: Strategy[] = [...registry,...portfolioRegistry].map((row) => ({
  ...row,
  pool: row.id === "etf-momentum" ? portfolioProtocol.universe.etf
       : row.id === "stock-trend" ? portfolioProtocol.universe.stock : undefined,
  parameters: [
    ...row.parameters,
    ...protocol.candidates.filter(candidate => candidate.family === row.id).map(candidate => ({
      id: "variant", label: "登记参数档", value: candidate.variants[0], min: Math.min(...candidate.variants),
      max: Math.max(...candidate.variants), step: 1, versions: [candidate.id], choices: candidate.variants,
    })),
  ],
}));

export function researchCatalog() {
  return { strategies, mode: executorAvailable() ? "local" : "snapshot" };
}

export function researchSnapshot(id: string) {
  const snapshots = { ...historical, ...portfolioEvidence.snapshots };
  if (!Object.hasOwn(snapshots, id)) throw new Error("该策略没有历史快照");
  return snapshots[id as keyof typeof snapshots];
}

export function factorStudy() {
  return evidence;
}

export function portfolioStudy() {
  const { snapshots, ...study } = portfolioEvidence;
  return study;
}

function object(value: unknown): Record<string, unknown> {
  if (value && typeof value === "object" && !Array.isArray(value)) return value as Record<string, unknown>;
  throw new Error("回测请求格式错误");
}

function isoDay(value: unknown) {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
}

function configure(request: unknown) {
  const body = object(request);
  if (Object.keys(body).some(key => !["strategy", "version", "start", "end", "params", "pool"].includes(key))) throw new Error("回测请求格式错误");
  const strategy = strategies.find(row => row.id === body.strategy);
  if (!strategy) throw new Error("未知策略");
  const version = strategy.versions.find(row => row.id === (body.version ?? "baseline"));
  if (!version) throw new Error("未知策略版本");
  const start = (body.start ?? strategy.start) as string;
  const end = (body.end ?? strategy.end) as string;
  if (!isoDay(start) || !isoDay(end) || start < strategy.minStart || end > strategy.end || start > end) {
    throw new Error("观察区间超出保存行情或日期顺序错误");
  }
  const input = object(body.params ?? {});
  const allowed = strategy.parameters.filter(p => !p.versions || p.versions.includes(version.id));
  if (Object.keys(input).some(key => !allowed.some(p => p.id === key))) throw new Error("包含不支持的策略参数");
  const params: Record<string, number> = {};
  for (const p of allowed) {
    const value = Object.hasOwn(input, p.id) ? input[p.id] : p.value;
    if (typeof value !== "number" || !Number.isFinite(value) || value < p.min || value > p.max ||
        (p.choices && !p.choices.includes(value)) || (["delay","lookback","rebalance"].includes(p.id) && !Number.isInteger(value))) {
      throw new Error(`请检查参数「${p.label}」的数值范围或档位`);
    }
    params[p.id] = value;
  }
  let pool: string[] | undefined = undefined;
  if (strategy.pool) {
    const chosen = body.pool ?? strategy.pool;
    if (!Array.isArray(chosen) || chosen.length < 2 || new Set(chosen).size !== chosen.length ||
        chosen.some(code=>!strategy.pool?.includes(code))) throw new Error("从已核验的样本池选取至少两只证券");
    pool = strategy.pool.filter(code=>chosen.includes(code));
  } else if (Object.hasOwn(body,"pool")) {
    throw new Error("当前策略使用原始资产池");
  }
  return { strategy, version, config: { strategy: strategy.id, version: version.id, start, end, params,
                                         ...(pool ? {pool} : {}) } };
}

async function executor(path: string, config?: ResearchConfig): Promise<Response> {
  if (!executorAvailable()) throw new Error("此环境提供历史快照。请启动本机研究服务运行或读取逐笔明细");
  const request = () => fetch(env.QUANT_RESEARCH_URL + path, {
      method: config ? "POST" : "GET",
      headers: {
        Authorization: `Bearer ${env.QUANT_RESEARCH_TOKEN}`,
        ...(config ? { "Content-Type": "application/json" } : {}),
      },
      body: config ? JSON.stringify(config) : undefined,
      signal: AbortSignal.timeout(12_000),
    });
  try {
    try {
      return await request();
    } catch (error) {
      // workerd can lose a reused loopback connection before any response headers arrive.
      if (config || !(error instanceof Error) || !("retryable" in error && error.retryable)) throw error;
      return await request();
    }
  } catch (error) {
    console.error("Local research executor transport:", error);
    throw new Error("本机研究服务暂不可达，请检查启动终端后重试");
  }
}

async function readJob(response: Response): Promise<JobState> {
  const result = await response.json<JobState & { error?: string }>();
  if (!response.ok) throw new Error(result.error || "本机服务请求失败");
  return result;
}

async function writeStatus(id: string, user: string, status: JobState) {
  const state = status.status === "missing" ? "failed" : status.status;
  const result = status.result ?? { status: state, progress: status.progress, message: status.message };
  const now = new Date().toISOString();
  const db = database();
  await db.batch([
    db.prepare(`UPDATE experiments SET result=?,dataset_version=?
      WHERE id=? AND owner_id=? AND EXISTS (SELECT 1 FROM research_runs
        WHERE experiment_id=experiments.id AND status IN ('queued','running'))`)
      .bind(JSON.stringify(result), status.result?.dataset.version ?? "pending", id, user),
    db.prepare(`UPDATE research_runs SET status=?,updated_at=?
      WHERE experiment_id=? AND status IN ('queued','running') AND
      EXISTS (SELECT 1 FROM experiments WHERE id=research_runs.experiment_id AND owner_id=?)`)
      .bind(state, now, id, user),
  ]);
}

export async function startResearch(body: unknown, user: string) {
  if (!executorAvailable()) throw new Error("请在本机运行策略。此环境提供历史快照");
  const { strategy, version, config } = configure(body);
  const id = crypto.randomUUID(), created = new Date().toISOString();
  const initial = { status: "queued", progress: 0, message: "等待本机执行器" };
  const db = database();
  await db.batch([
    db.prepare(`INSERT INTO experiments(id,owner_id,kind,name,symbol,config,result,artifact,dataset_version,created_at)
      VALUES (?,?,'research',?,?,?,?, '{}','pending',?)`)
      .bind(id, user, `${strategy.name} · ${version.name}`, strategy.symbol, JSON.stringify(config), JSON.stringify(initial), created),
    db.prepare("INSERT INTO research_runs (experiment_id,status,updated_at) VALUES (?,?,?)").bind(id, "queued", created),
  ]);
  // A lost response is ambiguous: the local job may have been accepted. The next owned read reconciles it.
  let response: Response;
  try {
    response = await executor(`/runs/${id}`, config);
  } catch {
    return { id, ...initial };
  }
  try {
    const job = await readJob(response);
    if (job.status !== "queued") await writeStatus(id, user, job);
    return { id, status: job.status, progress: job.progress, message: job.message };
  } catch (error) {
    if (!response.ok) {
      const message = error instanceof Error ? error.message : "本机执行器拒绝任务";
      await writeStatus(id, user, { status: "failed", progress: 0, message });
      return { id, status: "failed", progress: 0, message };
    }
    throw error;
  }
}

async function ownedResearch(id: string, user: string) {
  if (!/^[0-9a-f-]{36}$/.test(id)) throw new Error("无效实验编号");
  const experiment = await getExperiment(id, user);
  if (experiment.kind !== "research") throw new Error("请选择多资产实验");
  return experiment;
}

function publicExperiment(exp: Awaited<ReturnType<typeof ownedResearch>>) {
  const { artifact, owner_id, ...publicFields } = exp;
  return publicFields;
}

export async function researchRun(id: string, user: string) {
  const exp = await ownedResearch(id, user);
  if (exp.result.status === "completed" || exp.result.status === "failed") return publicExperiment(exp);
  if (!executorAvailable()) return publicExperiment({
    ...exp, result: { ...exp.result, message: "请在保存此实验的本机环境读取进度" },
  });
  const job = await readJob(await executor(`/runs/${id}`));
  await writeStatus(id, user, job);
  return publicExperiment(await ownedResearch(id, user));
}

export async function researchDetail(id: string, user: string, query: URLSearchParams, download: boolean) {
  const exp = await ownedResearch(id, user);
  if (exp.result.status !== "completed") throw new Error("实验完成后可查看明细");
  const section = query.get("section") || "";
  if (!exp.result.sections?.some((s: { name: string }) => s.name === section)) throw new Error("未知明细类型");
  const params = new URLSearchParams({ section, page: query.get("page") || "0" });
  const response = await executor(`/runs/${id}/${download ? "export" : "details"}?${params}`);
  if (!response.ok) {
    const error = await response.json<{ error?: string }>();
    throw new Error(error.error || "本机明细不可用");
  }
  if (!download) return response.json();
  const file = encodeURIComponent(`方圆量化_${exp.symbol}_${section}.csv`);
  return new Response(response.body, { headers: {
    "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": `attachment; filename*=UTF-8''${file}`,
    "Cache-Control": "no-store",
  } });
}
