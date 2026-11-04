import { env } from "cloudflare:workers";
import { backtest, optimize, trainModel, features, predict, validateBars, indicators, type Bar, type BacktestConfig, type TrainConfig } from "./engine";
import catalog from "./catalog.json";

function database() { if (!env.DB) throw new Error("数据库尚未连接，请检查部署绑定或先应用本地迁移"); return env.DB; }
function validDay(value: string) { return /^\d{4}-\d{2}-\d{2}$/.test(value) && !Number.isNaN(Date.parse(value)) && new Date(value).toISOString().slice(0,10) === value; }
export function normalizeSymbol(value: string) {
  const v = String(value || "").trim().toLowerCase().replace(/\.xshg$/, "").replace(/\.xshe$/, "");
  if (/^(sh|sz)\d{6}$/.test(v)) return v;
  if (/^[0369]\d{5}$/.test(v)) return (/^[69]/.test(v) ? "sh" : "sz") + v;
  throw new Error("请输入沪深股票代码，例如600519、000001或sh600519");
}
export function owner(request: Request) {
  const id = request.headers.get("oai-authenticated-user-id");
  if (id) return id;
  const host = new URL(request.url).hostname;
  if (process.env.NODE_ENV !== "production" && ["localhost", "127.0.0.1"].includes(host)) return "local_researcher";
  throw new Error("请先登录后保存或读取个人实验");
}
export function shanghaiDay() {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date());
  const pick = (type: string) => parts.find(p => p.type === type)!.value;
  return `${pick("year")}-${pick("month")}-${pick("day")}`;
}
async function digest(value: string) { const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)); return [...new Uint8Array(bytes)].map(x => x.toString(16).padStart(2, "0")).join(""); }
export async function getStock(symbol: string) {
  const row = await database().prepare("SELECT * FROM stocks WHERE symbol = ?").bind(normalizeSymbol(symbol)).first<any>();
  if (!row) throw new Error("这只股票尚未入库，请先载入项目数据或抓取行情");
  return { ...row, bars: JSON.parse(row.bars) as Bar[] };
}
async function saveStock(symbol: string, name: string, bars: Bar[], source: string) {
  bars = validateBars(bars);
  if (bars.some(b => b.date >= shanghaiDay())) throw new Error("只接受上海日期昨日及更早的完整日线，避免使用未完成行情");
  const value = JSON.stringify(bars), version = await digest(value), now = new Date().toISOString();
  await database().prepare("INSERT INTO stocks (symbol,name,bars,rows,start,end,version,source,updated_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(symbol) DO UPDATE SET name=excluded.name,bars=excluded.bars,rows=excluded.rows,start=excluded.start,end=excluded.end,version=excluded.version,source=excluded.source,updated_at=excluded.updated_at")
    .bind(symbol, name.slice(0, 40), value, bars.length, bars[0].date, bars.at(-1)!.date, version, source, now).run();
  return { symbol, name, rows: bars.length, start: bars[0].date, end: bars.at(-1)!.date, version, source, updated_at: now };
}
async function syncLog(symbol: string, status: string, message: string) {
  await database().prepare("INSERT INTO sync_logs (id,symbol,status,message,created_at) VALUES (?,?,?,?,?)").bind(crypto.randomUUID(), symbol, status, message.slice(0, 500), new Date().toISOString()).run();
}
export async function listCatalog() {
  const stored = (await database().prepare("SELECT symbol,name,rows,start,end,version,source,updated_at,json_extract(bars,'$[#-1].close') AS close,(1.0 * json_extract(bars,'$[#-1].close') / json_extract(bars,'$[#-2].close') - 1) AS change FROM stocks ORDER BY symbol").all<any>()).results;
  const combined = new Map(catalog.map(c => [c.symbol, { ...c, stored: false, source: "项目历史快照" }]));
  for (const s of stored) combined.set(s.symbol, { ...s, stored: true } as any);
  return { stocks: [...combined.values()], storedCount: stored.length, storedRows: stored.reduce((s, x) => s + x.rows, 0), snapshotCount: catalog.length };
}
export async function importStock(body: any) {
  const symbol = normalizeSymbol(body.symbol), name = String(body.name || catalog.find(c => c.symbol === symbol)?.name || symbol);
  const source = body.source === "project" ? "工作坊项目历史快照 · 腾讯后复权" : "用户导入CSV · 需确认后复权口径";
  // 每次导入替换该股票的完整数据集；不将不同复权口径盲目拼接。
  const result = await saveStock(symbol, name, body.bars, source);
  await syncLog(symbol, "success", `已导入${result.rows}条，覆盖${result.start}至${result.end}`);
  return result;
}
async function fetchWindow(symbol: string, start: string, end: string) {
  const url = `https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=${symbol},day,${start},${end},640,hfq`;
  const response = await fetch(url, { signal: AbortSignal.timeout(18000), headers: { "Accept": "application/json" } });
  if (!response.ok) throw new Error(`行情源返回${response.status}，原数据未更改`);
  const bytes = await response.arrayBuffer();
  let text = new TextDecoder("utf-8").decode(bytes);
  if (text.includes("\ufffd")) { try { text = new TextDecoder("gb18030").decode(bytes); } catch { /* preserve known names if legacy decoding is unavailable */ } }
  const raw: any = JSON.parse(text); const item = raw.data?.[symbol];
  const rows = item?.hfqday;
  if (!Array.isArray(rows) || rows.length < 1) throw new Error("行情源没有返回后复权日线，请核对代码或稍后重试");
  const bars = rows.map((r: any[]) => ({ date: r[0], open: Number(r[1]), close: Number(r[2]), high: Number(r[3]), low: Number(r[4]), volume: Number(r[5]) })).filter((b: Bar) => b.date < shanghaiDay() && b.date >= start && b.date <= end);
  const name = item.qt?.[symbol]?.[1];
  return { bars, name: typeof name === "string" && !name.includes("\ufffd") ? name : undefined };
}
export async function syncStock(body: any) {
  const symbol = normalizeSymbol(body.symbol); let old: any = null;
  try { old = await getStock(symbol); } catch { /* first acquisition */ }
  try {
    let start = String(body.start || (old ? new Date(Date.parse(old.end) - 40 * 86400000).toISOString().slice(0, 10) : "2020-01-01"));
    const end = shanghaiDay();
    if (!validDay(start) || start < "2010-01-01" || start >= end) throw new Error("起始日期应在2010年起至昨日之间");
    const full = body.full === true || !old;
    if (!full && old && old.source.startsWith("用户导入")) throw new Error("当前股票来自自定义CSV，不能直接合并行情；请全量抓取确认后复权口径");
    if (full && old && !body.start) start = old.start;
    const windows: [string, string][] = []; let cursor = start;
    while (cursor < end) {
      const year = Number(cursor.slice(0, 4)); const boundary = `${year + 2}-01-01`; const until = boundary < end ? boundary : end;
      windows.push([cursor, until]); cursor = until;
      if (windows.length > 10) throw new Error("单次最多抓取20年数据");
    }
    const fetched: Bar[] = []; let name = (old?.name && !old.name.includes("\ufffd") ? old.name : null) || body.name || catalog.find(c => c.symbol === symbol)?.name || symbol;
    for (const [from, until] of windows) { const result = await fetchWindow(symbol, from, until); fetched.push(...result.bars); if (result.name) name = result.name; }
    if (!fetched.length) throw new Error("未获得新的完整日线，原数据保持不变");
    if (!full && old) {
      const overlap = new Map(old.bars.map((b: Bar) => [b.date, b]));
      for (const b of fetched) {
        const prior = overlap.get(b.date) as Bar | undefined;
        if (prior && ["open", "close", "high", "low"].some(k => Math.abs(b[k as keyof Bar] as number / (prior[k as keyof Bar] as number) - 1) > .0001)) throw new Error("历史复权价格发生修订，请选择全量重抓；本次未混合写入");
      }
    }
    const merged = new Map<string, Bar>((full ? [] : old.bars).map((b: Bar) => [b.date, b]));
    for (const b of fetched) merged.set(b.date, b);
    const result = await saveStock(symbol, name, [...merged.values()], "腾讯历史行情 · 后复权");
    await syncLog(symbol, "success", `${full ? "全量抓取" : "增量更新"}完成，${result.rows}条，最新${result.end}`);
    return result;
  } catch (e: any) { await syncLog(symbol, "error", e.message); throw e; }
}
export function trainConfig(value: any): TrainConfig {
  if (!["ridge", "tree", "forest"].includes(value.algorithm)) throw new Error("不支持该模型");
  const horizon = Number(value.horizon ?? 5), trees = Number(value.trees ?? 30), depth = Number(value.depth ?? 5);
  if (!Number.isInteger(horizon) || horizon < 1 || horizon > 20 || !Number.isInteger(trees) || trees < 10 || trees > 60 || !Number.isInteger(depth) || depth < 2 || depth > 7) throw new Error("请检查预测期、树数与深度范围");
  return { algorithm: value.algorithm, horizon, trees, depth, seed: 42 };
}
export function backtestConfig(v: any): BacktestConfig {
  const result: BacktestConfig = { strategy: v.strategy, start: String(v.start || "2023-01-01"), end: String(v.end || "2099-01-01"), capital: Number(v.capital ?? 100000), fee: Number(v.fee ?? .001), slippage: Number(v.slippage ?? .0005), short: Number(v.short ?? 5), long: Number(v.long ?? 15), entry: Number(v.entry ?? 20), exit: Number(v.exit ?? 10), stop: Number(v.stop ?? 2), threshold: Number(v.threshold ?? .005) };
  if (!["ma", "turtle", "rsi", "model"].includes(result.strategy)) throw new Error("策略类型无效");
  if (result.start >= result.end || !validDay(result.start) || !validDay(result.end)) throw new Error("起止日期无效");
  if (!Object.values(result).filter(x => typeof x === "number").every(Number.isFinite)) throw new Error("参数包含非数值");
  if (result.capital < 1000 || result.capital > 1e9 || result.fee < 0 || result.fee > .02 || result.slippage < 0 || result.slippage > .02) throw new Error("资金、费用或滑点超出允许范围");
  if ([result.short, result.long, result.entry, result.exit].some(n => !Number.isInteger(n) || n < 2 || n > 250) || result.stop < .5 || result.stop > 6 || Math.abs(result.threshold!) > .2) throw new Error("策略周期或阈值范围无效");
  return result;
}
const modelNames: Record<string, string> = { ridge: "岭回归", tree: "决策树", forest: "随机森林" };
const strategyNames: Record<string, string> = { ma: "双均线", turtle: "海龟突破", rsi: "强弱反转", model: "模型信号" };
async function saveExperiment(ownerId: string, kind: string, symbol: string, name: string, config: any, result: any, artifact: any, version: string) {
  const id = crypto.randomUUID(), createdAt = new Date().toISOString();
  await database().prepare("INSERT INTO experiments (id,owner_id,kind,name,symbol,config,result,artifact,dataset_version,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)")
    .bind(id, ownerId, kind, name, symbol, JSON.stringify(config), JSON.stringify(result), JSON.stringify(artifact), version, createdAt).run();
  return { id, kind, name, symbol, config, result, dataset_version: version, created_at: createdAt };
}
export async function runTraining(body: any, user: string) {
  const stock = await getStock(body.symbol); const config = trainConfig(body);
  const trained = trainModel(stock.bars, config);
  return saveExperiment(user, "model", stock.symbol, `${stock.name} · ${modelNames[config.algorithm]}`, config, { ...trained.result, stockName: stock.name, dataEnd: stock.end, engineVersion: "ql-1.0" }, trained.estimator, stock.version);
}
export async function getExperiment(id: string, user: string) {
  const row = await database().prepare("SELECT * FROM experiments WHERE id=? AND owner_id=?").bind(id, user).first<any>();
  if (!row) throw new Error("实验不存在或不属于当前账户");
  return { ...row, config: JSON.parse(row.config), result: JSON.parse(row.result), artifact: JSON.parse(row.artifact) };
}
export async function listExperiments(user: string) {
  const rows = (await database().prepare("SELECT id,kind,name,symbol,config,result,dataset_version,created_at FROM experiments WHERE owner_id=? ORDER BY created_at DESC LIMIT 60").bind(user).all<any>()).results;
  return rows.map(r => {
    const result = JSON.parse(r.result), config = JSON.parse(r.config);
    return { ...r, config, result: r.kind === "model" ? { metrics: result.metrics, forecast: result.forecast, split: result.split } : r.kind === "optimize" ? { metrics: result.test.metrics, chosen: result.chosen } : { metrics: result.metrics } };
  });
}
export async function runPrediction(id: string, user: string) {
  const exp = await getExperiment(id, user); if (exp.kind !== "model") throw new Error("请选择已训练模型");
  const stock = await getStock(exp.symbol), x = features(stock.bars).at(-1);
  if (!x) throw new Error("最新数据不足以构造模型特征");
  return { date: stock.end, value: predict(exp.artifact, x), horizon: exp.config.horizon, modelId: exp.id, trainedRange: exp.result.split.train,
    dataUpdated: exp.dataset_version !== stock.version, residualLow: exp.result.forecast.residualLow, residualHigh: exp.result.forecast.residualHigh };
}
export async function runBacktest(body: any, user: string, doOptimize = false) {
  const stock = await getStock(body.symbol); const config = backtestConfig(body); let model;
  if (config.strategy === "model") {
    const exp = await getExperiment(String(body.modelId || ""), user);
    if (exp.kind !== "model" || exp.symbol !== stock.symbol) throw new Error("模型必须与回测股票一致");
    // 锁定测试期及之后的数据，不允许回测模型已见过的训练样本。
    config.start = config.start > exp.result.split.test[0] ? config.start : exp.result.split.test[0]; model = exp.artifact;
  }
  const result = doOptimize ? optimize(stock.bars, config) : backtest(stock.bars, config, model);
  return saveExperiment(user, doOptimize ? "optimize" : "backtest", stock.symbol, `${stock.name} · ${doOptimize ? "参数寻优" : strategyNames[config.strategy]}`, config, result, {}, stock.version);
}
export async function health(user: string) {
  const count = await database().prepare("SELECT COUNT(*) as n,COALESCE(SUM(rows),0) as rows FROM stocks").first<any>();
  const personal = await database().prepare("SELECT COUNT(*) as experiments,COALESCE(SUM(CASE WHEN kind='model' THEN 1 ELSE 0 END),0) as models FROM experiments WHERE owner_id=?").bind(user).first<any>();
  return { ok: true, stocks: count.n, rows: count.rows, ...personal, date: shanghaiDay(), persistence: "D1", engine: "ql-1.0" };
}
export async function dataDetail(symbol: string) {
  const stock = await getStock(symbol); const { bars, ...meta } = stock;
  return { meta, bars, indicators: indicators(bars), quality: { missing: 0, duplicateDates: 0, invalidRows: 0, checks: ["日期唯一", "价格为正", "最高最低价逻辑", "成交量非负"], note: "记录级检查通过，日期缺口尚需交易日历核验" } };
}
export async function logs() { return (await database().prepare("SELECT * FROM sync_logs ORDER BY created_at DESC LIMIT 30").all()).results; }
