// Shared deterministic research engine: all inputs are historical completed bars.
export type Bar = { date: string; open: number; close: number; high: number; low: number; volume: number };
export type Algorithm = "ridge" | "tree" | "forest";
export const FEATURE_NAMES = ["一日动量", "五日动量", "二十日动量", "六十日动量", "均线偏离", "短期波动", "中期波动", "相对强弱", "日内振幅", "成交量比", "高点回撤", "趋势动量"];
const avg = (a: number[]) => a.reduce((x, y) => x + y, 0) / (a.length || 1);
const variance = (a: number[]) => { if (a.length < 2) return 0; const mean = avg(a); return a.reduce((s, x) => s + (x - mean) ** 2, 0) / (a.length - 1); };
const stdev = (a: number[]) => Math.sqrt(variance(a));
const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));
export const finite = (n: number) => Number.isFinite(n) ? n : null;
export function random(seed = 42) { let s = seed >>> 0; return () => { s += 0x6D2B79F5; let t = s; t = Math.imul(t ^ t >>> 15, t | 1); t ^= t + Math.imul(t ^ t >>> 7, t | 61); return ((t ^ t >>> 14) >>> 0) / 4294967296; }; }

export function validateBars(input: unknown): Bar[] {
  if (!Array.isArray(input) || input.length < 2 || input.length > 6500) throw new Error("需要2至6500条日线记录");
  const seen = new Set<string>();
  const out: Bar[] = input.map((b: any) => {
    if (!b || ["open","close","high","low","volume"].some(k => b[k] == null || typeof b[k] === "boolean" || String(b[k]).trim() === "")) throw new Error("行情包含缺失值或无效字段");
    if (!/^\d{4}-\d{2}-\d{2}$/.test(b.date || "") || Number.isNaN(Date.parse(b.date)) || new Date(b.date).toISOString().slice(0, 10) !== b.date) throw new Error("日期必须为有效的年-月-日");
    if (seen.has(b.date)) throw new Error(`日期重复：${b.date}`); seen.add(b.date);
    const v: Bar = { date: b.date, open: Number(b.open), close: Number(b.close), high: Number(b.high), low: Number(b.low), volume: Number(b.volume) };
    if (![v.open, v.close, v.high, v.low, v.volume].every(Number.isFinite)) throw new Error(`${b.date}存在缺失或非数值`);
    if (Math.min(v.open, v.close, v.high, v.low) <= 0 || v.volume < 0) throw new Error(`${b.date}价格或成交量无效`);
    if (v.high < Math.max(v.open, v.close, v.low) || v.low > Math.min(v.open, v.close, v.high)) throw new Error(`${b.date}最高最低价逻辑异常`);
    return v;
  });
  return out.sort((a, b) => a.date.localeCompare(b.date));
}

export function indicators(bars: Bar[]) {
  const c = bars.map(b => b.close), r = c.map((v, i) => i ? v / c[i - 1] - 1 : 0);
  const ema = (n: number, values = c) => { let last = values[0]; return values.map((v, i) => last = i ? (2 * v / (n + 1) + (1 - 2 / (n + 1)) * last) : v); };
  const e12 = ema(12), e26 = ema(26), dif = c.map((_, i) => e12[i] - e26[i]), dea = ema(9, dif);
  let up = 0, down = 0, atr = 0;
  return bars.map((b, i) => {
    const delta = i ? c[i] - c[i - 1] : 0;
    const tr = i ? Math.max(b.high - b.low, Math.abs(b.high - c[i - 1]), Math.abs(b.low - c[i - 1])) : b.high - b.low;
    up = i ? (13 * up + Math.max(0, delta)) / 14 : 0;
    down = i ? (13 * down + Math.max(0, -delta)) / 14 : 0;
    atr = i ? (13 * atr + tr) / 14 : tr;
    const ma = (n: number) => i >= n - 1 ? avg(c.slice(i - n + 1, i + 1)) : null;
    const mid = ma(20), sd = i >= 19 ? Math.sqrt(c.slice(i - 19, i + 1).reduce((s, x) => s + (x - mid!) ** 2, 0) / 20) : null;
    return { ...b, ma5: ma(5), ma15: ma(15), ma20: mid, ma60: ma(60), rsi: i >= 14 ? (down === 0 ? up === 0 ? 50 : 100 : 100 - 100 / (1 + up / down)) : null,
      dif: i >= 26 ? dif[i] : null, dea: i >= 34 ? dea[i] : null, macd: i >= 34 ? dif[i] - dea[i] : null,
      upper: mid === null ? null : mid + 2 * sd!, lower: mid === null ? null : mid - 2 * sd!, atr: i >= 14 ? atr : null, return: r[i] };
  });
}

export type Sample = { index: number; date: string; end: number; x: number[]; y: number };
export function features(bars: Bar[]) {
  const ind = indicators(bars);
  return ind.map((b, i) => {
    if (i < 60) return null;
    const c = b.close, prev = (n: number) => c / bars[i - n].close - 1;
    const recent = ind.slice(i - 59, i + 1), v20 = avg(recent.slice(-20).map(x => x.volume)), v60 = avg(recent.map(x => x.volume));
    const x = [prev(1), prev(5), prev(20), prev(60), c / b.ma20! - 1,
      stdev(recent.slice(-20).map(x => x.return)), stdev(recent.map(x => x.return)), b.rsi! / 100,
      (b.high - b.low) / c, v60 > 0 ? v20 / v60 - 1 : 0, c / Math.max(...recent.map(x => x.close)) - 1, b.dif! / c];
    return x.every(Number.isFinite) ? x : null;
  });
}
export function samples(bars: Bar[], horizon = 5): Sample[] {
  const f = features(bars); const out: Sample[] = [];
  for (let i = 60; i + horizon < bars.length; i++) if (f[i]) out.push({ index: i, date: bars[i].date, end: i + horizon, x: f[i]!, y: bars[i + horizon].close / bars[i + 1].open - 1 });
  return out;
}

type Node = { value: number; feature?: number; threshold?: number; left?: Node; right?: Node };
export type Estimator = { algorithm: Algorithm; means?: number[]; scales?: number[]; coefficients?: number[]; trees?: Node[]; importance: number[] };
export type TrainConfig = { algorithm: Algorithm; horizon: number; trees: number; depth: number; seed?: number };
function solve(a: number[][], b: number[]) {
  const m = a.map((row, i) => [...row, b[i]]), n = b.length;
  for (let i = 0; i < n; i++) {
    let pivot = i; for (let k = i + 1; k < n; k++) if (Math.abs(m[k][i]) > Math.abs(m[pivot][i])) pivot = k;
    [m[i], m[pivot]] = [m[pivot], m[i]];
    if (Math.abs(m[i][i]) < 1e-12) m[i][i] = 1e-12;
    const divisor = m[i][i]; for (let k = i; k <= n; k++) m[i][k] /= divisor;
    for (let j = 0; j < n; j++) if (j !== i) { const factor = m[j][i]; for (let k = i; k <= n; k++) m[j][k] -= factor * m[i][k]; }
  }
  return m.map(row => row[n]);
}
export function fit(data: Sample[], config: TrainConfig): Estimator {
  if (data.length < 40) throw new Error("训练样本不足40条");
  const p = data[0].x.length, importance = new Array(p).fill(0);
  if (config.algorithm === "ridge") {
    const means = Array.from({ length: p }, (_, j) => avg(data.map(s => s.x[j])));
    const scales = means.map((_, j) => stdev(data.map(s => s.x[j])) || 1);
    const matrix = Array.from({ length: p + 1 }, () => new Array(p + 1).fill(0)), target = new Array(p + 1).fill(0);
    for (const s of data) { const x = [1, ...s.x.map((v, j) => (v - means[j]) / scales[j])]; for (let j = 0; j <= p; j++) { target[j] += x[j] * s.y; for (let k = 0; k <= p; k++) matrix[j][k] += x[j] * x[k]; } }
    for (let j = 1; j <= p; j++) matrix[j][j] += 10;
    const coefficients = solve(matrix, target);
    const total = coefficients.slice(1).reduce((s, x) => s + Math.abs(x), 0) || 1;
    return { algorithm: "ridge", means, scales, coefficients, importance: coefficients.slice(1).map(x => Math.abs(x) / total) };
  }
  const rng = random(config.seed || 42), forest = config.algorithm === "forest";
  function grow(rows: Sample[], depth: number): Node {
    const value = avg(rows.map(s => s.y));
    if (depth >= config.depth || rows.length < 24) return { value };
    const sum = rows.reduce((s, r) => s + r.y, 0), sq = rows.reduce((s, r) => s + r.y ** 2, 0), parentLoss = sq - sum * sum / rows.length;
    if (parentLoss < 1e-10) return { value };
    let dims = Array.from({ length: p }, (_, j) => j);
    if (forest) { for (let j = p - 1; j > 0; j--) { const k = Math.floor(rng() * (j + 1)); [dims[j], dims[k]] = [dims[k], dims[j]]; } dims = dims.slice(0, Math.max(2, Math.floor(Math.sqrt(p)))); }
    let bestLoss = parentLoss, bestFeature = -1, bestThreshold = 0;
    for (const f of dims) {
      const sorted = rows.map(r => r.x[f]).sort((a, b) => a - b);
      for (let t = 1; t <= 7; t++) {
        const threshold = sorted[Math.floor(sorted.length * t / 8)]; let nl = 0, sl = 0, ql = 0;
        for (const r of rows) if (r.x[f] <= threshold) { nl++; sl += r.y; ql += r.y ** 2; }
        const nr = rows.length - nl; if (nl < 10 || nr < 10) continue;
        const loss = ql - sl * sl / nl + (sq - ql) - (sum - sl) ** 2 / nr;
        if (loss < bestLoss - 1e-12) { bestLoss = loss; bestFeature = f; bestThreshold = threshold; }
      }
    }
    if (bestFeature < 0) return { value };
    importance[bestFeature] += parentLoss - bestLoss;
    const left = rows.filter(r => r.x[bestFeature] <= bestThreshold), right = rows.filter(r => r.x[bestFeature] > bestThreshold);
    return { value, feature: bestFeature, threshold: bestThreshold, left: grow(left, depth + 1), right: grow(right, depth + 1) };
  }
  const count = forest ? clamp(config.trees, 10, 60) : 1;
  const trees = Array.from({ length: count }, () => grow(forest ? Array.from({ length: data.length }, () => data[Math.floor(rng() * data.length)]) : data, 0));
  const total = importance.reduce((a, b) => a + b, 0) || 1;
  return { algorithm: config.algorithm, trees, importance: importance.map(x => x / total) };
}
export function predict(model: Estimator, x: number[]): number {
  if (model.algorithm === "ridge") return model.coefficients![0] + x.reduce((sum, v, j) => sum + (v - model.means![j]) / model.scales![j] * model.coefficients![j + 1], 0);
  const walk = (n: Node): number => n.feature === undefined ? n.value : walk(x[n.feature] <= n.threshold! ? n.left! : n.right!);
  return avg(model.trees!.map(walk));
}
export function regressionMetrics(data: Sample[], estimates: number[]) {
  const y = data.map(s => s.y), mean = avg(y), mse = avg(y.map((v, i) => (v - estimates[i]) ** 2));
  const sst = y.reduce((sum, v) => sum + (v - mean) ** 2, 0);
  return { count: y.length, mae: avg(y.map((v, i) => Math.abs(v - estimates[i]))), rmse: Math.sqrt(mse), r2: sst > 0 ? 1 - mse * y.length / sst : null,
    direction: avg(y.map((v, i) => Number((v > 0) === (estimates[i] > 0)))), baselineRmse: Math.sqrt(avg(y.map(v => v ** 2))) };
}
export function trainModel(bars: Bar[], config: TrainConfig) {
  const all = samples(bars, config.horizon);
  if (all.length < 240) throw new Error("至少需要约310条日线，才能进行带隔离区的时间验证");
  const a = Math.floor(all.length * .6), b = Math.floor(all.length * .8), validationStart = all[a].index, testStart = all[b].index;
  const training = all.slice(0, a).filter(s => s.end < validationStart), validation = all.slice(a, b).filter(s => s.end < testStart), test = all.slice(b);
  const folds = [];
  for (const fraction of [.45, .65, .8]) {
    const k = Math.floor(training.length * fraction), end = Math.min(training.length, k + Math.floor(training.length * .15));
    const train = training.slice(0, k).filter(s => s.end < training[k].index), valid = training.slice(k, end);
    if (train.length < 40 || !valid.length) continue;
    const fitted = fit(train, { ...config, trees: Math.min(config.trees, 20) });
    folds.push({ trainStart: train[0].date, trainEnd: bars[train.at(-1)!.end].date, validationStart: valid[0].date, validationEnd: valid.at(-1)!.date,
      ...regressionMetrics(valid, valid.map(s => predict(fitted, s.x))) });
  }
  const estimator = fit(training, config);
  const metrics = { train: regressionMetrics(training, training.map(s => predict(estimator, s.x))), validation: regressionMetrics(validation, validation.map(s => predict(estimator, s.x))), test: regressionMetrics(test, test.map(s => predict(estimator, s.x))) };
  const f = features(bars), latest = f.at(-1);
  const split = { train: [training[0].date, training.at(-1)!.date], validation: [validation[0].date, validation.at(-1)!.date], test: [test[0].date, test.at(-1)!.date],
    latestTrainingLabel: bars[training.at(-1)!.end].date, latestValidationLabel: bars[validation.at(-1)!.end].date, gap: config.horizon };
  const residual = validation.map(s => s.y - predict(estimator, s.x)).sort((a, b) => a - b);
  return { estimator, config, result: { metrics, folds, split, sampleCount: all.length, importance: estimator.importance.map((value, i) => ({ name: FEATURE_NAMES[i], value })),
    testPredictions: test.map(s => ({ date: s.date, actual: s.y, predicted: predict(estimator, s.x) })),
    forecast: { date: bars.at(-1)!.date, value: latest ? predict(estimator, latest) : null, horizon: config.horizon,
      residualLow: residual[Math.floor(residual.length * .1)], residualHigh: residual[Math.floor(residual.length * .9)] } } };
}

export type BacktestConfig = { strategy: "ma" | "turtle" | "rsi" | "model"; start: string; end: string; capital: number; fee: number; slippage: number; short: number; long: number; entry: number; exit: number; stop: number; threshold?: number };
export function backtest(bars: Bar[], config: BacktestConfig, model?: Estimator) {
  const ind = indicators(bars), f = config.strategy === "model" ? features(bars) : [];
  const indices = bars.map((b, i) => i).filter(i => bars[i].date >= config.start && bars[i].date <= config.end);
  if (indices.length < 25) throw new Error("回测区间至少需要25个交易日");
  if (config.strategy === "ma" && config.short >= config.long) throw new Error("短均线周期须小于长均线周期");
  const first = indices[0]; let cash = config.capital, units = 0, pending: null | { action: "buy" | "sell"; atr: number; reason: string; signal: string } = null, stopPrice = 0, peak = config.capital, buyValue = 0, wins = 0, closed = 0;
  const trades: any[] = [], equity: any[] = [], returns: number[] = []; let previous = config.capital;
  const buyMultiplier = (1 + config.slippage) * (1 + config.fee), sellMultiplier = (1 - config.slippage) * (1 - config.fee);
  for (const i of indices) {
    const b = bars[i];
    if (pending && b.volume > 0) {
      if (pending.action === "buy" && units === 0) {
        const price = b.open * (1 + config.slippage), fee = cash * config.fee / (1 + config.fee);
        buyValue = cash; units = cash / (price * (1 + config.fee)); cash = 0; stopPrice = price - config.stop * pending.atr;
        trades.push({ date: b.date, signalDate: pending.signal, side: "buy", price, units, fee, reason: pending.reason });
      } else if (pending.action === "sell" && units > 0) {
        const price = b.open * (1 - config.slippage), fee = units * price * config.fee;
        cash = units * price - fee; closed++; if (cash > buyValue) wins++;
        trades.push({ date: b.date, signalDate: pending.signal, side: "sell", price, units, fee, reason: pending.reason }); units = 0;
      }
      pending = null;
    }
    const value = cash + units * b.close; peak = Math.max(peak, value); returns.push(value / previous - 1); previous = value;
    const baseline = config.capital * b.close / bars[first].open / buyMultiplier;
    equity.push({ date: b.date, strategy: value / config.capital, benchmark: baseline / config.capital, drawdown: 1 - value / peak, cash, position: units * b.close / value });
    if (!pending) {
      let want = units > 0, reason = "";
      if (config.strategy === "ma" && i >= config.long - 1) { want = avg(bars.slice(i - config.short + 1, i + 1).map(x => x.close)) > avg(bars.slice(i - config.long + 1, i + 1).map(x => x.close)); reason = want ? "短均线高于长均线" : "短均线低于长均线"; }
      if (config.strategy === "turtle" && i >= Math.max(config.entry, config.exit)) {
        if (units === 0) { want = b.close > Math.max(...bars.slice(i - config.entry, i).map(x => x.high)); reason = "收盘突破此前高点通道"; }
        else { const hit = b.close <= stopPrice; want = !(hit || b.close < Math.min(...bars.slice(i - config.exit, i).map(x => x.low))); reason = hit ? "触发初始波幅止损" : "收盘跌破退出通道"; }
      }
      if (config.strategy === "rsi" && ind[i].rsi !== null) { if (ind[i].rsi! < 30) want = true; else if (ind[i].rsi! > 70) want = false; reason = want ? "相对强弱低于30" : "相对强弱高于70"; }
      if (config.strategy === "model" && f[i] && model) { const score = predict(model, f[i]!); want = score > (config.threshold || 0); reason = `模型预计收益${(score * 100).toFixed(2)}%`; }
      if (want && units === 0) pending = { action: "buy", atr: ind[i].atr || b.high - b.low, reason, signal: b.date };
      if (!want && units > 0) pending = { action: "sell", atr: 0, reason, signal: b.date };
    }
  }
  const totalReturn = previous / config.capital - 1, sd = stdev(returns), maxDrawdown = Math.max(...equity.map(e => e.drawdown));
  return { metrics: { totalReturn, annualReturn: (1 + totalReturn) ** (252 / returns.length) - 1, sharpe: sd ? avg(returns) / sd * Math.sqrt(252) : null,
    maxDrawdown, volatility: sd * Math.sqrt(252), trades: trades.length, closedTrades: closed, winRate: closed ? wins / closed : null,
    benchmarkReturn: equity.at(-1)!.benchmark - 1, exposure: avg(equity.map(e => e.position)), finalEquity: previous },
    equity, trades, config, start: bars[first].date, end: bars[indices.at(-1)!].date,
    assumptions: ["收盘形成信号，下一条有效日线开盘成交", "后复权价格与零碎模拟份额，未模拟整手和涨跌停排队", "综合手续费与滑点分别计入；不计现金利息", "期末持仓按收盘估值，不强制平仓；基准也不强制平仓", "若缺失整日行情，需交易日历进一步核验"] };
}

export function optimize(bars: Bar[], config: BacktestConfig) {
  if (config.strategy === "model") throw new Error("模型策略请先在模型实验室训练；此处只对技术策略选参");
  const interval = bars.filter(b => b.date >= config.start && b.date <= config.end);
  if (interval.length < 300) throw new Error("参数寻优至少需要300个交易日");
  const a = Math.floor(interval.length * .6), b = Math.floor(interval.length * .8);
  const ranges = { train: [interval[0].date, interval[a - 1].date], validation: [interval[a].date, interval[b - 1].date], test: [interval[b].date, interval.at(-1)!.date] };
  const candidates = config.strategy === "ma" ? [5, 10, 20].flatMap(short => [30, 60].map(long => ({ short, long }))) : config.strategy === "turtle" ? [20, 40, 55].flatMap(entry => [1.5, 2].map(stop => ({ entry, stop, exit: Math.floor(entry / 2) }))) : [{}];
  const scores = candidates.map(params => {
    const c = { ...config, ...params };
    const train = backtest(bars, { ...c, start: ranges.train[0], end: ranges.train[1] });
    const validation = backtest(bars, { ...c, start: ranges.validation[0], end: ranges.validation[1] });
    return { params, trainingReturn: train.metrics.totalReturn, validationReturn: validation.metrics.totalReturn, validationDrawdown: validation.metrics.maxDrawdown, validationSharpe: validation.metrics.sharpe };
  }).sort((x, y) => (y.validationSharpe ?? -Infinity) - (x.validationSharpe ?? -Infinity));
  const chosen = scores[0].params, test = backtest(bars, { ...config, ...chosen, start: ranges.test[0], end: ranges.test[1] });
  return { candidates: scores, chosen, ranges, test, note: "仅用中间20%验证期选择参数，最后20%单独评估；反复查看测试结果会影响其独立性" };
}
