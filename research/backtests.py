"""Adapters for the site's multi-asset runs. Matching and accounting live in the teaching engines."""
from datetime import date
from functools import lru_cache
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from factors import liquidity_ratio, score
from sources import HERE, allocation, cta, dataset_key, etfs, lesson, market, old_cta, old_weights, option_inputs, sha256, shared_returns
import portfolio

CATALOG = {item["id"]: item for file in ("catalog.json","portfolio-catalog.json")
           for item in json.loads((HERE / file).read_text(encoding="utf-8"))}
PROTOCOL = json.loads((HERE / "protocol.json").read_text(encoding="utf-8"))
CANDIDATES = {item["id"]: item for item in PROTOCOL["candidates"]}
CTA_VERSIONS = {
    "trend": {"baseline": "时序基线", "multiscale": "时序多周期", "buffer": "时序多周期缓冲"},
    "cross": {"baseline": "截面动量基线", "multiscale": "截面多周期动量",
              "carry": "截面动量加期限结构", "curve": "截面纯期限结构"},
}
OPTION_NAMES = {"baseline": "持续卖方四腿保护", "filtered": "波动差筛选四腿保护"}
ETF_NAMES = {"baseline": "等权", "parity": "风险平价", "proxy": "宏观代理加趋势"}
BLEND_NAMES = {"baseline": "固定三等分", "budget": "风险平价限制期权"}
CTA_FILES = [cta.DATA / name for name in ("contracts.csv.gz", "calendar.csv", "sources.csv")]
OPTION_FILES = [lesson.DATA / name for name in ("copper_options.csv.gz", "option_sources.csv")]
ETF_FILES = [lesson.DATA / (name + ".csv") for name in lesson.TICKERS]
ALL_FILES = [*CTA_FILES, *OPTION_FILES, *ETF_FILES]


def validate(body):
    if not isinstance(body, dict) or set(body) - {"strategy", "version", "start", "end", "params", "pool"}:
        raise ValueError("回测请求格式错误")
    kind = body.get("strategy")
    if not isinstance(kind, str) or kind not in CATALOG:
        raise ValueError("未知策略")
    item = CATALOG[kind]
    version = body.get("version", "baseline")
    if not any(v["id"] == version for v in item["versions"]):
        raise ValueError("未知策略版本")
    start, end = body.get("start", item["start"]), body.get("end", item["end"])
    for value in (start, end):
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError("请填写有效日期")
    if not item["minStart"] <= start <= end <= item["end"]:
        raise ValueError("观察区间超出保存行情或开始日期晚于结束日期")
    limits = [p for p in item["parameters"] if not p.get("versions") or version in p["versions"]]
    if version in CANDIDATES:
        variants = CANDIDATES[version]["variants"]
        limits += [{"id": "variant", "value": variants[0], "min": min(variants), "max": max(variants),
                    "choices": variants}]
    params = body.get("params", {})
    if not isinstance(params, dict) or set(params) - {p["id"] for p in limits}:
        raise ValueError("包含不支持的策略参数")
    out = {}
    for spec in limits:
        key = spec["id"]
        value = params.get(key, spec["value"])
        if type(value) not in (int, float) or not spec["min"] <= value <= spec["max"]:
            raise ValueError(f"参数超出允许范围：{spec.get('label', key)}")
        if spec.get("choices") and value not in spec["choices"] or key in {"delay","lookback","rebalance"} and int(value) != value:
            raise ValueError(f"不支持的参数档位：{spec.get('label', key)}")
        out[key] = int(value) if key in {"delay","lookback","rebalance"} else value
    result = {"strategy": kind, "version": version, "start": start, "end": end, "params": out}
    if kind in portfolio.KINDS:
        known = portfolio.CONFIG["universe"][portfolio.KINDS[kind]]
        pool = body.get("pool",known)
        if (not isinstance(pool,list) or not 2 <= len(pool) <= len(known)
                or any(not isinstance(code,str) or code not in known for code in pool)
                or len(set(pool)) != len(pool)):
            raise ValueError("从已完成双价格校验的样本池选取至少两只证券")
        result["pool"] = [code for code in known if code in pool]
    elif "pool" in body:
        raise ValueError("当前策略使用原始资产池")
    return result


def files_for(kind):
    if kind in portfolio.KINDS:
        return portfolio.paths(kind)
    if kind in CTA_VERSIONS:
        return CTA_FILES
    if kind == "macro":
        return [*ETF_FILES, cta.DATA / "calendar.csv"]
    if kind == "options":
        return [*CTA_FILES, *OPTION_FILES]
    return ALL_FILES


@lru_cache(maxsize=16)
def dataset(kind):
    files = {dataset_key(p): sha256(p) for p in files_for(kind)}
    version = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
    return {"version": version, "files": files, "coverage": CATALOG[kind]["coverage"]}


@lru_cache(maxsize=1)
def engine_revision():
    inputs = [Path(cta.__file__), Path(old_cta.__file__), Path(lesson.__file__), HERE / "sources.py", HERE / "backtests.py",
              HERE / "factors.py", HERE / "catalog.json", HERE / "protocol.json",
              HERE / "portfolio.py", HERE / "portfolio-catalog.json", HERE / "portfolio-protocol.json"]
    return "ql-multi-1+" + hashlib.sha256("".join(sha256(p) for p in inputs).encode()).hexdigest()[:12]


@lru_cache(maxsize=1)
def liquidity():
    return liquidity_ratio(market())


@lru_cache(maxsize=8)
def experimental_weights(kind, version, variant):
    return cta.build_weights(market(), score(market(), version, variant,
                                            liquidity() if version == "liquidity" else None), kind)


def records(frame):
    return json.loads(frame.to_json(orient="records", date_format="iso", double_precision=15,
                                   force_ascii=False))


def normalized_metrics(book, count, traded=None):
    stats = lesson.performance(book)

    def safe(value):
        return float(value) if np.isfinite(value) else None

    return {
        "endNav": float(book.nav.iloc[-1]), "totalReturn": float(stats["累计收益"]),
        "annualReturn": float(stats["年化收益"]), "annualVol": safe(stats["年化波动"]),
        "sharpe": safe(stats["夏普"]), "maxDrawdown": float(stats["最大回撤"]),
        "totalCost": float(book.cost.sum()), "count": int(count), "days": len(book),
        "turnover": safe(book.turnover.sum()) if "turnover" in book else traded,
        "peakMargin": float(book.margin.max()) if "margin" in book else None,
    }


def synthetic_gaps():
    """Same nine illustrative jumps as the published lesson, kept distinct from historical fills."""
    legs = [("C", 80000, -1), ("P", 80000, -1), ("P", 75000, 1), ("C", 85000, 1)]

    def mark(move, shock):
        return sum(side * lesson.black76(80000 * (1 + move), strike, 40 / 365, .25 + shock, cp)[0] * 5
                   for cp, strike, side in legs)

    initial = mark(0, 0)
    hedge = -sum(side * lesson.black76(80000, strike, 40 / 365, .25, cp)[1]
                 for cp, strike, side in legs)
    rows = [(move, shift, mark(move, shift) - initial, hedge * 5 * 80000 * move)
            for move in (-.10, 0., .10) for shift in (-.10, 0., .10)]
    table = pd.DataFrame(rows, columns=["价格变动", "波动变动", "四腿损益元", "冻结对冲损益元"])
    table["每组情景损益元"] = table["四腿损益元"] + table["冻结对冲损益元"]
    return table


def cta_run(kind, version, start, end, p):
    name = CTA_VERSIONS[kind].get(version)
    weights = old_weights()[name] if name else experimental_weights(kind, version, p["variant"])
    kwargs = {"bps": p["bps"], "signal_delay": p["delay"], "conservative": bool(p["blocks"])}
    book, details = cta.simulate(market(), weights, start, end, buffer=old_cta.BUFFER.get(name, 0),
                                 audit=True, **kwargs)
    old_cta.check_reconciliation(book, details)
    details["换月成交"] = details["成交"].loc[lambda table: table.reason.eq("换月")]
    details["目标权重"] = (weights.loc[book.index].rename_axis("date").reset_index())
    details["行情质量"] = market().quality.rename_axis("品种").reset_index()
    baseline_name = CTA_VERSIONS[kind]["baseline"]
    baseline = book if name == baseline_name else cta.simulate(market(), old_weights()[baseline_name], start, end, **kwargs)
    commodity = cta.simulate(market(), old_weights()[old_cta.COMMODITY], start, end, **kwargs)
    comparisons = [(old_cta.COMMODITY, commodity, int(commodity.trades.sum()))]
    if name != baseline_name:
        comparisons.insert(0, (baseline_name, baseline, int(baseline.trades.sum())))
    assumptions = [
        f"单边 {p['bps']} 基点综合成本（费用与滑点情景），目标年化波动 10%，初始资金一千万元。",
        f"昨日结算后出信号，下一交易日开盘整手成交；额外目标延迟 {p['delay']} 日，保守封板代理{'启用' if p['blocks'] else '关闭'}。",
        "换月两腿同日校验，容量上限为前日成交量的 1%。缺失结算时用可用开盘或最近估值。",
        "统一保证金率 18% 为研究估计。2024—2026 包含以前已分析的历史行情，期末按账本估值。",
    ]
    return book, details, comparisons, int(book.trades.sum()), "成交笔数（含换月腿）", assumptions


def option_run(version, start, end, p):
    dates, *inputs = option_inputs()
    limited = (dates[dates <= end], *inputs)
    selected = version == "filtered"
    fee, edge, vol = p["feeMultiplier"], p.get("edge", 3) / 100, p.get("volGate", 40) / 100
    book, fills, signals, details = lesson.option_backtest(limited, selected, start, fee,
                                                           edge, vol, audit=True)
    if book.empty:
        raise ValueError("观察区间没有交易日")
    baseline, baseline_fills = (lesson.option_backtest(limited, False, start, fee)[:2]
                                if selected else (book, fills))
    details["筛选信号"] = signals.rename(columns={"date": "signal_date"})
    details["跳空与波动情景"] = synthetic_gaps()
    details["期权及期货持仓"] = details["期权及期货持仓"].sort_values("date")
    assumptions = [
        f"费用倍数 {fee:g}。每腿每手 3 元加权利金 0.5%，对冲期货按名义金额单边 3 基点。",
        f"筛选版条件：隐含波动率高于预测至少 {edge * 100:g} 个百分点，预测波动低于 {vol * 100:g}%。",
        "缺任一期权腿开盘价暂停整组开平；需平掉期货但无开盘价时同时延后。四腿前一日 Delta 必须齐全才调整对冲。",
        "保证金按两条卖腿各 20% 标的名义与对冲期货 20% 估算。缺结算用可用开盘或最近估值；不模拟行权。跳空表为固定人工样例。",
    ]
    cash = pd.DataFrame({"nav": 1., "ret": 0., "cost": 0.}, index=book.index)
    comparisons = [("现金", cash, 0)]
    if selected:
        comparisons.insert(0, (OPTION_NAMES["baseline"], baseline, len(baseline_fills)))
    return book, details, comparisons, len(fills), "期权腿成交数（期货对冲单列）", assumptions


def macro_run(version, start, end, p):
    opens, closes = etfs()
    windows = (opens.loc[:end], closes.loc[:end])
    cost = p["bps"] / 10_000
    name = ETF_NAMES[version]
    book, fills, detail = lesson.etf_backtest(*windows, allocation(name), start, cost, audit=True)
    comparisons = []
    for other in ("等权", "风险平价", "宏观代理加趋势"):
        if name == other:
            continue
        b, f = lesson.etf_backtest(*windows, allocation(other), start, cost)
        comparisons.append(("宏观价格代理加趋势" if other == "宏观代理加趋势" else "ETF " + other, b, len(f)))
    detail["配置目标"] = allocation(name).loc[book.index].rename_axis("date").reset_index()
    detail["调仓汇总"] = fills.rename(columns={"signal": "signal_date"})
    calendar = pd.read_csv(cta.DATA / "calendar.csv", parse_dates=["date"]).date
    missing = pd.DatetimeIndex(calendar[(calendar >= start) & (calendar <= end)]).difference(book.index)
    detail["估值缺口"] = pd.DataFrame({"date": missing, "reason": "四只 ETF 共同开收盘行情不完整"})
    assumptions = [
        f"复权 ETF 研究份额按下一共同交易日开盘成交，单边综合成本 {p['bps']:g} 基点。",
        "宏观价格代理用 ETF 相对历史涨跌构造，实际发布的 GDP、CPI 时间序列未使用。",
        "无杠杆，风险平价可降低目标总仓位，未分配部分留现金。四支中任一缺价的日期不做共同估值。",
    ]
    return book, detail, comparisons, len(fills), "调仓日数", assumptions


def blend_run(version, start, end, p):
    opens, closes = etfs()
    macro, _ = lesson.etf_backtest(opens.loc[:end], closes.loc[:end], allocation("宏观代理加趋势"), start)
    dates, *option_tape = option_inputs()
    option, _, _ = lesson.option_backtest((dates[dates <= end], *option_tape), True, start)
    trend = cta.simulate(market(), old_weights()["时序基线"], cta.TEST, end).loc[start:].copy()
    trend["nav"] = (1 + trend.ret).cumprod()
    returns, gaps = shared_returns(trend, macro, option, dates[(dates >= start) & (dates <= end)])
    cost = p["bps"] / 10_000
    book, targets, detail = lesson.blend(returns, BLEND_NAMES[version], cost, p.get("optionCap", 15) / 100, audit=True)
    other = "budget" if version == "baseline" else "baseline"
    base, base_targets = lesson.blend(returns, BLEND_NAMES[other], cost)
    detail["共同估值日子策略收益"] = returns.rename_axis("date").reset_index()
    detail["估值缺口"] = gaps.rename_axis("date").reset_index()
    detail["配置目标"] = targets.assign(现金=1 - targets[returns.columns].sum(axis=1))
    assumptions = [
        f"子策略净值份额配置，外层单边 {p['bps']:g} 基点。子策略净值已含内部费用，页面费用仅为外层。",
        f"风险版期权目标上限 {p.get('optionCap', 15):g}%，无杠杆，剩余现金。实际权重会随估值漂移。",
        "估计窗口截至前一共同日，当日收盘调仓，下一共同日开始计新权重的收益。",
        "先按真实共同估值日对齐净值再求收益。子策略共用保证金、内部交易相互轧差未建模。",
    ]
    reference = "风险预算及期权限额（默认）" if other == "budget" else BLEND_NAMES[other]
    return book, detail, [(reference, base, len(base_targets))], len(targets), "外层调仓日数", assumptions


def build(config, progress=lambda *args: None):
    config = validate(config)
    kind, version, start, end, p = (config[k] for k in ("strategy", "version", "start", "end", "params"))
    dataset_info = dataset(kind)
    progress(20, "载入锁定行情并构造目标仓位")
    if kind in portfolio.KINDS:
        pool = config["pool"]
        book, tables, comparisons, count = portfolio.run(kind,version,start,end,p,pool)
        run = book,tables,comparisons,count,"组合成交笔数",portfolio.assumptions(kind,p,pool)
        dataset_info = {**dataset_info, "pool": pool}
    elif kind in CTA_VERSIONS:
        run = cta_run(kind, version, start, end, p)
    else:
        run = {"options": option_run, "macro": macro_run, "blend": blend_run}[kind](version, start, end, p)
    progress(80, "校验账本并生成可分页明细")
    book, tables, comparisons, count, count_label, assumptions = run
    if book.empty:
        raise ValueError("观察区间没有可估值记录")
    benchmark, benchmark_book, _ = comparisons[0]
    curve = pd.DataFrame({"strategy": book.nav, "drawdown": 1 - book.nav / book.nav.cummax().clip(lower=1),
                          "benchmark": benchmark_book.nav.reindex(book.index)})
    curve.index = curve.index.strftime("%Y-%m-%d")
    catalog_item = CATALOG[kind]
    item = next(v for v in catalog_item["versions"] if v["id"] == version)
    tables = {"日度账本": book.rename_axis("date").reset_index(), **tables}
    result = {
        "status": "completed", "strategyName": catalog_item["name"], "versionName": item["name"],
        "versionState": item["state"], "engineVersion": engine_revision(), "dataset": dataset_info,
        "period": [book.index[0].strftime("%Y-%m-%d"), book.index[-1].strftime("%Y-%m-%d")],
        "capital": 1_000_000 if kind in portfolio.KINDS else cta.CAPITAL, "benchmark": benchmark, "assumptions": assumptions,
        "curve": records(curve.rename_axis("date").reset_index()), "countLabel": count_label,
        "metrics": normalized_metrics(book, count),
        "comparisons": [{"name": name, **normalized_metrics(reference, n)} for name, reference, n in comparisons],
    }
    return result, tables
