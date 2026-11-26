import { env } from "cloudflare:workers";
import directory from "./security-directory.json";
import portfolio from "../research/portfolio-protocol.json";
import { normalizeSymbol, shanghaiDay, stockSnapshots, syncStock } from "./server";

function db() {
  if (!env.DB) throw new Error("数据库未连接");
  return env.DB;
}
const symbols = new Map(directory.rows.map(row => [row[0], row]));
const snapshots = new Map(stockSnapshots.map(row => [row.symbol, row]));

type Coverage = {
  symbol: string; name: string; rows: number; start: string; end: string;
  source: string; version: string; updated_at: string;
};

export async function universe(query: URLSearchParams) {
  const q = (query.get("q") || "").trim().toLowerCase().slice(0, 60);
  const exchange = query.get("exchange") || "";
  const state = query.get("state") || "all";
  const warmup = Math.min(1000, Math.max(2, Number(query.get("warmup")) || 120));
  const page = Math.min(1000, Math.max(1, Math.trunc(Number(query.get("page"))) || 1));
  const size = 20;
  const [stored, logged] = await Promise.all([
    db().prepare("SELECT symbol,name,rows,start,end,source,version,updated_at FROM stocks").all<Coverage>(),
    db().prepare(`SELECT symbol,status,message,created_at FROM (
      SELECT symbol,status,message,created_at, row_number() OVER (PARTITION BY symbol ORDER BY created_at DESC) AS n
      FROM sync_logs) WHERE n=1`).all<{symbol: string; status: string; message: string; created_at: string}>(),
  ]);
  const byCode = new Map(stored.results.map(row => [row.symbol, row]));
  const logs = new Map(logged.results.map(row => [row.symbol, row]));
  const index = new Map(symbols);
  for (const row of [...stockSnapshots, ...stored.results]) {
    if (!index.has(row.symbol)) index.set(row.symbol, [row.symbol,row.name,"","",""]);
  }
  let ready = 0, withHistory = 0;
  const results = [];
  for (const row of index.values()) {
    const [symbol, name, board, listed, industry] = row;
    const saved = byCode.get(symbol), snap = snapshots.get(symbol);
    const history = saved || snap;
    const usable = !!history && history.rows >= warmup;
    if (history) withHistory++;
    if (usable) ready++;
    if (exchange && !symbol.startsWith(exchange)) continue;
    if (q && !symbol.includes(q) && !name.toLowerCase().includes(q)) continue;
    if ((state === "stored" && !saved) || (state === "snapshot" && (saved || !snap)) ||
        (state === "missing" && history) || (state === "ready" && !usable)) continue;
    results.push({ symbol, name, board, listed, industry, status: saved ? "stored" : snap ? "snapshot" : "missing",
      rows: history?.rows ?? 0, start: history?.start ?? null, end: history?.end ?? null,
      source: saved?.source || (snap ? "腾讯后复权归档" : "—"), adjustment: history ? "后复权" : null,
      eligible: usable, portfolioReady:portfolio.universe.stock.includes(symbol), update: logs.get(symbol) ?? null });
  }
  return { total: results.length, page, size, rows: results.slice((page-1)*size, page*size),
    stats: { directory: symbols.size, stored: byCode.size, withHistory, ready, warmup,
      portfolioReady:portfolio.universe.stock.length, retrieved: directory.retrieved } };
}

type Quote = { symbol: string; price: number; mode: string; source: string; marketAt: string; retrievedAt: string; note?: string };
const quotes = new Map<string,{ expires:number; value:Quote }>();

export async function latestQuote(query: URLSearchParams): Promise<Quote> {
  const symbol = normalizeSymbol(query.get("symbol") || "");
  const cached = quotes.get(symbol);
  if (cached && cached.expires > Date.now()) return cached.value;
  const retrievedAt = new Date().toISOString();
  try {
    const reply = await fetch(`https://qt.gtimg.cn/q=${symbol}`, { signal: AbortSignal.timeout(6500) });
    if (!reply.ok) throw new Error("报价接口暂不可用");
    const fields = new TextDecoder().decode(await reply.arrayBuffer()).split("~");
    const stamp = fields[30];
    const price = Number(fields[3]);
    if (fields[2] !== symbol.slice(2) || !/^\d{14}$/.test(stamp || "") || !Number.isFinite(price) || price <= 0) {
      throw new Error("公开报价缺少有效价格或时间");
    }
    const day = `${stamp.slice(0,4)}-${stamp.slice(4,6)}-${stamp.slice(6,8)}`;
    const marketAt = `${day}T${stamp.slice(8,10)}:${stamp.slice(10,12)}:${stamp.slice(12,14)}+08:00`;
    if (!Number.isFinite(Date.parse(marketAt)) || day > shanghaiDay()) throw new Error("报价日期无效");
    const value = { symbol, price, mode: stamp.slice(8,14) >= "150000" ? "最近收盘" : "延迟",
      source: "腾讯公开未复权报价", marketAt, retrievedAt, note: "时间来自报价源。公开接口未提供延迟与可用性承诺。" };
    if (quotes.size >= 128) quotes.delete(quotes.keys().next().value!);
    quotes.set(symbol, { expires: Date.now() + 25_000, value });
    return value;
  } catch {
    const row = await db().prepare("SELECT end,source,json_extract(bars,'$[#-1].close') price FROM stocks WHERE symbol=?")
      .bind(symbol).first<{end: string; source: string; price: number}>();
    const seed = snapshots.get(symbol);
    const value = row || (seed && { end: seed.end, source: "腾讯后复权归档", price: seed.close });
    if (!value) throw new Error("公开报价暂不可用，当前也没有该股历史快照");
    return { symbol, price: value.price, mode: "历史快照", source: value.source, marketAt: value.end, retrievedAt,
      note:"公开报价暂不可用。当前显示已保存的后复权收盘。" };
  }
}

type Item = { symbol: string; status: "pending" | "success" | "failed"; message?: string };
type JobRow = { id:string; mode:string; items:string; lease:string; created_at:string; updated_at:string };

function display(job: JobRow) {
  const items = JSON.parse(job.items) as Item[];
  const done = items.filter(item => item.status !== "pending").length;
  return { id: job.id, mode: job.mode, items, done, total: items.length,
    status: done === items.length ? "completed" : "running", updatedAt: job.updated_at };
}

async function readJob(id: string, owner: string) {
  const result = await db().prepare("SELECT * FROM market_jobs WHERE id=? AND owner_id=?").bind(id,owner).first<JobRow>();
  if (!result) throw new Error("更新任务不存在或不属于当前账户");
  return result;
}

export async function marketJob(id: string, owner: string) {
  return display(await readJob(id, owner));
}

export async function latestMarketJob(owner: string) {
  const job = await db().prepare("SELECT * FROM market_jobs WHERE owner_id=? ORDER BY created_at DESC LIMIT 1")
    .bind(owner).first<JobRow>();
  return job ? display(job) : null;
}

export async function createMarketJob(body: { symbols?: unknown; full?: boolean }, owner: string) {
  if (!Array.isArray(body.symbols) || body.symbols.length < 1 || body.symbols.length > 20) {
    throw new Error("每批请选择 1 至 20 只沪深股票");
  }
  const items = [...new Set(body.symbols.map(normalizeSymbol))].map(symbol => ({ symbol, status: "pending" }));
  const id = crypto.randomUUID(), now = new Date().toISOString(), mode = body.full === true ? "full" : "incremental";
  await db().prepare("INSERT INTO market_jobs VALUES (?,?,?,?,?,?,?)")
    .bind(id,owner,mode,JSON.stringify(items),"",now,now).run();
  return marketJob(id, owner);
}

export async function stepMarketJob(id: string, owner: string) {
  const prior = await readJob(id, owner);
  const items = JSON.parse(prior.items) as Item[];
  const item = items.find(row => row.status === "pending");
  if (!item) return display(prior);
  const now = new Date().toISOString();
  const lease = new Date(Date.now()+210_000).toISOString();
  const acquired = await db().prepare("UPDATE market_jobs SET lease=? WHERE id=? AND owner_id=? AND items=? AND lease <= ?")
    .bind(lease,id,owner,prior.items,now).run();
  if (!acquired.meta.changes) return marketJob(id, owner);
  try {
    const row = await syncStock({symbol:item.symbol, full:prior.mode === "full"});
    item.status = "success";
    item.message = `${row.rows} 条 · ${row.end}`;
  } catch (error) {
    item.status = "failed";
    item.message = (error instanceof Error ? error.message : "更新失败").slice(0,300);
  }
  await db().prepare("UPDATE market_jobs SET items=?,lease='',updated_at=? WHERE id=? AND owner_id=? AND lease=?")
    .bind(JSON.stringify(items),new Date().toISOString(),id,owner,lease).run();
  return marketJob(id, owner);
}
