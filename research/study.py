"""Run the pre-registered CTA comparison and retain unsuccessful attempts."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from backtests import CANDIDATES, PROTOCOL, dataset, engine_revision, records
from factors import liquidity_ratio, score
from sources import HERE, cta, market, old_cta, old_weights, sha256

BASE = {"trend": "时序基线", "cross": "截面动量基线"}
PREVIOUS = {"trend": "时序多周期缓冲", "cross": "截面动量加期限结构"}
SECTOR = {cta.PRODUCTS[j]: name for name, indices in cta.GROUPS.items() for j in indices}


def forward_labels(mkt):
    """Sample non-overlapping five-session labels using the real decision contract."""
    dates = mkt.dates
    samples = np.arange(0, len(dates) - 5, 5)
    matrix = np.full((len(samples), len(cta.PRODUCTS)), np.nan)
    for row, t in enumerate(samples):
        for j in range(len(cta.PRODUCTS)):
            contract = mkt.choice.iat[t, j]
            entry = mkt.bars[t + 1][j].get(contract)
            exit_ = mkt.bars[t + 5][j].get(contract)
            if entry and exit_ and cta.price_ok(entry.open) and cta.price_ok(exit_.settle):
                matrix[row, j] = exit_.settle / entry.open - 1
    return pd.DataFrame(matrix, index=dates[samples], columns=cta.PRODUCTS), pd.Series(dates[samples + 5], index=dates[samples])


def correlation(a, b):
    both = pd.concat([a, b], axis=1).dropna()
    return (float(both.iloc[:, 0].corr(both.iloc[:, 1], method="spearman"))
            if len(both) >= 12 and (both.nunique() > 1).all() else np.nan)


def within_sector_returns(labels):
    neutral = labels.copy()
    for indices in cta.GROUPS.values():
        cols = [cta.PRODUCTS[j] for j in indices]
        panel = labels[cols]
        eligible = panel.notna().sum(axis=1).ge(3)
        neutral[cols] = panel.sub(panel.mean(axis=1).where(eligible), axis=0)
    return neutral


def cross_diagnostics(panel, labels):
    neutral = within_sector_returns(labels)
    scores = panel.where(neutral.notna())
    rows = []
    for day, row in scores.iterrows():
        pairs = pd.DataFrame({"score": row, "return": labels.loc[day], "neutral": neutral.loc[day]}).dropna()
        if len(pairs) < 12 or pairs.score.nunique() < 4:
            continue
        signal = pairs.score.rank(method="average")
        r = pairs["return"].rank(method="average")
        adjusted = pairs.neutral.rank(method="average")
        buckets = np.ceil(signal / len(pairs) * 5).astype(int)
        avg = pairs.groupby(buckets)["return"].mean()
        cell = {"date": day, "样本": len(pairs), "排序相关": signal.corr(r),
                "板块去均值排序相关": signal.corr(adjusted)}
        cell.update({f"第{i}组": avg.get(i, np.nan) for i in range(1, 6)})
        cell["五减一"] = cell["第5组"] - cell["第1组"]
        rows.append(cell)
    return pd.DataFrame(rows, columns=["date", "样本", "排序相关", "板块去均值排序相关",
                                       *[f"第{i}组" for i in range(1, 6)], "五减一"])


def trend_diagnostics(panel, labels):
    rows = []
    for product in panel:
        x, y = panel[product], labels[product]
        rows.append({"品种": product, "板块": SECTOR[product], "时序相关": correlation(x, y),
                     "样本": int((x.notna() & y.notna()).sum()),
                     "正信号平均收益": y[x > 0].mean(), "负信号平均收益": y[x < 0].mean()})
    return pd.DataFrame(rows)


def baseline_similarity(signal, baseline, family):
    if family == "trend":
        return pd.Series([correlation(signal[p], baseline[p]) for p in baseline]).median()
    panel = cta.sector_rank(signal)
    target = cta.sector_rank(baseline)
    ranked = panel.where(target.notna()).rank(axis=1)
    target = target.where(panel.notna()).rank(axis=1)
    return ranked.corrwith(target, axis=1).replace([np.inf, -np.inf], np.nan).mean()


def fit_value(panel, labels, kind):
    if kind == "cross":
        return cross_diagnostics(panel, labels)["板块去均值排序相关"].mean()
    return trend_diagnostics(panel, labels)["时序相关"].median()


def match_risk(mkt, target, baseline):
    """Keep the lower of the candidate's and baseline's estimated risk at each signal date."""
    def risk(w):
        x = w.to_numpy()
        return np.maximum(np.einsum("ti,tij,tj->t", x, mkt.cov, x), 0) ** .5
    original, reference = risk(target), risk(baseline)
    shrink = np.minimum(1., np.divide(reference, original, out=np.ones_like(original), where=original > 0))
    return target.mul(shrink, axis=0)


def combine(books):
    frame = pd.concat(books).sort_index()
    assert not frame.index.has_duplicates
    frame["nav"] = (1 + frame.ret).cumprod()
    return frame


def describe(book, reference):
    left, right = cta.metrics(book), cta.metrics(reference)
    active = book.ret - reference.ret
    return {"净收益": left["累计收益"], "扣费累计超额": left["累计收益"] - right["累计收益"],
            "扣费年化超额": left["年化收益"] - right["年化收益"],
            "算术年化收益差": active.mean() * 252, "夏普": left["夏普"],
            "夏普差": left["夏普"] - right["夏普"], "信息比率": cta.information(book, reference)["信息比率"],
            "年化波动": left["年化波动"], "最大回撤": left["最大回撤"],
            "回撤增加": left["最大回撤"] - right["最大回撤"],
            "年化双边换手": left["年化双边成交额"], "累计费用元": left["总成本元"],
            "平均名义敞口": left["平均名义敞口"], "成交笔数": int(book.trades.sum()),
            "受阻订单": left["受阻订单"], "缺失估值": left["缺结算记录"]}


def interval(daily_folds):
    cfg = PROTOCOL["uncertainty"]
    rng = np.random.default_rng(cfg["seed"])
    n, block, draws = sum(len(x) for x in daily_folds), cfg["block"], cfg["draws"]
    sums = np.zeros(draws)
    for series in daily_folds:
        size = len(series)
        origins = rng.integers(0, size, size=(draws, int(np.ceil(size / block)), 1))
        indices = ((origins + np.arange(block)) % size).reshape(draws, -1)[:, :size]
        sums += series.to_numpy()[indices].sum(axis=1)
    return np.quantile(sums * 252 / n, [.00625, .025, .975, .99375])


def source_premiums(mkt, daily):
    sectors = pd.DataFrame({name: mkt.ret.iloc[:, indices].mean(axis=1) for name, indices in cta.GROUPS.items()})
    joined = pd.concat([daily, sectors.add_prefix("板块·")], axis=1).dropna()
    outcomes = []
    for cols in [["商品多头"], list(sectors.add_prefix("板块·").columns)]:
        x = np.c_[np.ones(len(joined)), joined[cols].to_numpy()]
        y = joined["主动收益"].to_numpy()
        coefficients, *_ = np.linalg.lstsq(x, y, rcond=None)
        prediction = x @ coefficients
        total = np.sum((y - y.mean()) ** 2)
        outcomes.append({"模型": "、".join(cols), "年化截距": coefficients[0] * 252,
                         "解释度": 1 - np.sum((y - prediction) ** 2) / total if total else np.nan,
                         "样本": len(joined), **dict(zip(cols, coefficients[1:]))})
    return outcomes


def study():
    mkt = market()
    prior_weights = old_weights()
    labels, ends = forward_labels(mkt)
    liq = liquidity_ratio(mkt)
    moments = {n: cta.momentum(mkt, n) for n in (20, 40, 60, 120)}
    folds = [(year, f"{year}-01-01", min(f"{year}-12-31", PROTOCOL["calendar"]["lastObservation"]))
             for year in range(2022, 2027)]
    base_score = {"trend": np.sign(moments[60]), "cross": moments[60]}
    previous_score = {"trend": cta.trend_scores(mkt)[PREVIOUS["trend"]],
                      "cross": cta.cross_scores(mkt)[PREVIOUS["cross"]]}
    outputs = defaultdict(list)
    baseline_cache = {}
    simulation_count = 0
    frozen = []
    scenario_params = {"3基点": {}, "6基点": {"bps": 6}, "12基点": {"bps": 12},
                       "延迟一日": {"signal_delay": 1}, "封板代理": {"conservative": True},
                       "联合压力": {"bps": 6, "signal_delay": 1, "conservative": True}}

    def replay(w, start, end, **kwargs):
        nonlocal simulation_count
        simulation_count += 1
        return cta.simulate(mkt, w, start, end, **kwargs)

    def fixed(name, year, start, end, case="3基点"):
        key = name, year, case
        if key not in baseline_cache:
            baseline_cache[key] = replay(prior_weights[name], start, end,
                                         buffer=old_cta.BUFFER.get(name, 0), **scenario_params[case])
        return baseline_cache[key]

    for key, idea in CANDIDATES.items():
        print("评估", idea["name"], flush=True)
        family = idea["family"]
        base, prior = BASE[family], PREVIOUS[family]
        panels = {v: score(mkt, key, v, liq, moments) for v in idea["variants"]}
        archive_end = pd.Timestamp(PROTOCOL["calendar"]["lastObservation"])
        final_train = labels.index[(labels.index >= PROTOCOL["calendar"]["firstFit"]) & (ends <= archive_end)]
        final_objective = {v: fit_value(panel.loc[final_train], labels.loc[final_train], family)
                           for v, panel in panels.items()}
        final_variant = max(panels, key=lambda v: final_objective[v] if np.isfinite(final_objective[v]) else -np.inf)
        weights = {v: cta.build_weights(mkt, x, family) for v, x in panels.items()}
        matched = {v: match_risk(mkt, x, prior_weights[base]) for v, x in weights.items()}
        ledgers = defaultdict(list)
        loop_panels, loop_labels, paired, product_attribution, strategy_returns, selected_folds = [], [], [], [], [], []
        for year, start, end in folds:
            actual_first = mkt.dates[mkt.dates.searchsorted(start)]
            train = labels.index[(labels.index >= PROTOCOL["calendar"]["firstFit"]) & (ends < actual_first)]
            observe = labels.index[(labels.index >= start) & (ends <= pd.Timestamp(end))]
            train_values = {v: fit_value(panel.reindex(train), labels.loc[train], family) for v, panel in panels.items()}
            variant = max(panels, key=lambda v: train_values[v] if np.isfinite(train_values[v]) else -np.inf)
            selected_folds.append(variant)
            for v, value in train_values.items():
                outputs["尝试与分期选参"].append({"因子": key, "评估期": year, "参数": v, "选中": v == variant,
                    "训练相关": value, "训练信号数": len(train), "训练标签最后结束日": ends.loc[train].max(),
                    "评估首个交易日": actual_first, "评估信号数": len(observe)})
            signal = panels[variant].loc[observe].where(mkt.choice.loc[observe].ne(""))
            future = labels.loc[observe]
            loop_panels.append(signal)
            loop_labels.append(future)
            baseline_book = fixed(base, year, start, end)
            prior_book = fixed(prior, year, start, end)
            commodity = fixed(old_cta.COMMODITY, year, start, end)
            for name, comparison in (("基线", baseline_book), ("旧候选", prior_book), ("商品多头", commodity)):
                ledgers[name].append(comparison)

            signal_only = replay(weights[variant], start, end)
            scaled_base = match_risk(mkt, prior_weights[base], weights[variant])
            scale_only = replay(scaled_base, start, end)
            buffer_only = replay(prior_weights[base], start, end, buffer=.012)
            matched_signal = replay(matched[variant], start, end)
            full, audit = replay(matched[variant], start, end, buffer=.012, audit=True)
            old_cta.check_reconciliation(full, audit)
            _, base_audit = replay(prior_weights[base], start, end, audit=True)
            for name, job in (("只换信号", signal_only), ("只缩放基线", scale_only), ("只加缓冲", buffer_only),
                              ("新信号与风险匹配", matched_signal), ("完整候选", full)):
                ledgers[name].append(job)
            outputs["分期绩效"].append({"因子": key, "评估期": year, "参数": variant, **describe(full, baseline_book),
                                        "旧候选净收益": prior_book.nav.iat[-1] - 1})
            paired.append(full.ret - baseline_book.ret)
            strategy_returns.append(pd.DataFrame({"主动收益": paired[-1], "商品多头": commodity.ret}))
            product = audit["品种归因"].groupby("product")[["gross_pnl", "cost"]].sum()
            base_product = base_audit["品种归因"].groupby("product")[["gross_pnl", "cost"]].sum()
            product["净贡献元"] = product.gross_pnl - product.cost
            product["主动净贡献元"] = product["净贡献元"] - (base_product.gross_pnl - base_product.cost)
            product_attribution.append(product)
            for case, kwargs in scenario_params.items():
                reference = fixed(base, year, start, end, case)
                stressed = full if case == "3基点" else replay(matched[variant], start, end, buffer=.012, **kwargs)
                ledgers[f"候选/{case}"].append(stressed)
                ledgers[f"基线/{case}"].append(reference)
        panel, future = pd.concat(loop_panels), pd.concat(loop_labels)
        eligible = mkt.choice.loc[panel.index].ne("") & base_score[family].loc[panel.index].notna()
        coverage = int((panel.notna() & eligible).to_numpy().sum()) / int(eligible.to_numpy().sum())
        observed_values = panel.stack()
        quantiles = observed_values.quantile([.05, .25, .5, .75, .95]).to_list()
        mask = panel.notna() & eligible
        similarity = baseline_similarity(panel.where(mask), base_score[family].loc[panel.index], family)
        prior_similarity = baseline_similarity(panel, previous_score[family].loc[panel.index], family)
        # Correlation can block a proposed combination. Each candidate is independently compared to its baseline.
        if family == "cross":
            ic = cross_diagnostics(panel, future)
            effect = ic["板块去均值排序相关"].mean()
            group_spread = ic["五减一"].mean()
            outputs["逐期排序相关及分组"].extend(ic.assign(因子=key).to_dict("records"))
        else:
            relations = trend_diagnostics(panel, future)
            effect = relations["时序相关"].median()
            group_spread = np.nan
            outputs["时序按品种"].extend(relations.assign(因子=key).to_dict("records"))
            by_sector = relations.groupby("板块")[["时序相关", "正信号平均收益", "负信号平均收益"]].median()
            outputs["时序按板块"].extend(by_sector.reset_index().assign(因子=key).to_dict("records"))
            if key == "liquidity":
                direction = base_score[family].loc[panel.index] * future
                for name, valid in [("过滤", panel.eq(0)), ("保留", panel.ne(0) & panel.notna())]:
                    values = direction.where(valid).stack()
                    outputs["流动性过滤拆分"].append({"样本": name, "数量": len(values), "顺信号平均收益": values.mean()})
        combined = {name: combine(books) for name, books in ledgers.items()}
        full, baseline_book = combined["完整候选"], combined["基线"]
        stats = describe(full, baseline_book)
        old_stats = describe(full, combined["旧候选"])
        low_adj, low, high, high_adj = interval(paired)
        positive_periods = sum(p.mean() > 0 for p in paired)
        t = PROTOCOL["thresholds"]
        reasons = []

        def gate(passed, failure):
            if not passed:
                reasons.append(failure)

        gate(coverage >= t["minCoverage"], "覆盖不足")
        gate(effect >= t["minRankIC" if family == "cross" else "minTrendMedianIC"], "因子相关未达门槛")
        gate(stats["扣费年化超额"] >= t["minAnnualActiveNet"], "相对冻结基线年化增量不足")
        gate(old_stats["扣费年化超额"] >= t["minAnnualActiveNet"], "相对已有候选年化增量不足")
        gate(stats["夏普差"] >= t["minSharpeGain"], "夏普增量不足")
        gate(stats["回撤增加"] <= t["maxDrawdownIncrease"], "回撤增加超限")
        gate(positive_periods >= t["minPositiveFolds"], "超额分期不稳定")
        strategy_stress = {}
        for case in scenario_params:
            row = describe(combined[f"候选/{case}"], combined[f"基线/{case}"])
            strategy_stress[case] = row["扣费年化超额"]
            outputs["执行压力"].append({"因子": key, "情景": case, **row})
        for case, threshold in [("6基点", "requirePositiveAt6Bps"), ("延迟一日", "requirePositiveAtDelay1"),
                                ("封板代理", "requirePositiveUnderBlocks")]:
            if t[threshold]:
                gate(strategy_stress[case] > 0, f"{case}缺正超额")
        if t["requirePositiveBlockLowerBound"]:
            gate(low > 0, "成对区块区间包含零或为负")

        for name in ["基线", "旧候选", "商品多头", "只换信号", "只缩放基线", "只加缓冲", "新信号与风险匹配", "完整候选"]:
            replayed = combined[name]
            peer = ("基线" if name != "完整候选" else "新信号与风险匹配")
            prior_nav = replayed.nav.shift(fill_value=1)
            # Marked returns already encode isolated annual restarts. Per-day cost is converted by source NAV.
            local_cost = pd.concat([b.cost / b.nav.shift(fill_value=1) / cta.CAPITAL for b in ledgers[name]])
            local_peer = pd.concat([b.cost / b.nav.shift(fill_value=1) / cta.CAPITAL for b in ledgers[peer]])
            cost_saving = (local_peer - local_cost).mean() * 252
            active = (replayed.ret - combined[peer].ret).mean() * 252
            assert len(prior_nav) == len(local_cost)
            outputs["消融"].append({"因子": key, "方案": name, "序列归因参照": peer,
                **describe(replayed, baseline_book), "相对归因参照年化扣费差": active,
                "相对归因参照年化毛收益差": active - cost_saving, "相对归因参照年化节省费率": cost_saving})
        contrib = pd.concat(product_attribution).groupby(level=0).sum()
        contrib["板块"] = [SECTOR[p] for p in contrib.index]
        abs_gross = contrib.gross_pnl.abs().sum()
        top_share = contrib.gross_pnl.abs().nlargest(3).sum() / abs_gross if abs_gross else np.nan
        outputs["品种收益归因"].extend(contrib.reset_index().assign(因子=key).to_dict("records"))
        outputs["板块收益归因"].extend(contrib.groupby("板块").sum().reset_index().assign(因子=key).to_dict("records"))
        outputs["方向敞口回归"].extend({**row, "因子": key} for row in source_premiums(mkt, pd.concat(strategy_returns)))
        outputs["因子分布"].append({"因子": key, "覆盖": coverage, "观察值": len(observed_values),
             "有效标签": int((future.notna() & panel.notna()).to_numpy().sum()),
             "相关基线": similarity, "相关旧候选": prior_similarity,
             **dict(zip(("五分位", "二五分位", "中位", "七五分位", "九五分位"), quantiles))})
        outputs["判断"].append({
            "id": key, "因子": idea["name"], "样本状态": "历史复用观察",
            "分期锁定": "/".join(map(str, selected_folds)), "有效覆盖": coverage,
            "与基线相关": similarity, "与旧候选相关": prior_similarity,
            "因子证据": effect, "五减一": group_spread, **stats, "相对旧候选扣费年化超额": old_stats["扣费年化超额"],
            "正超额分期": positive_periods, "贡献前三绝对值占比": top_share, "95%下限": low, "95%上限": high,
            "多重比较参考下限": low_adj, "多重比较参考上限": high_adj, "6基点年化超额": strategy_stress["6基点"],
            "延迟年化超额": strategy_stress["延迟一日"], "封板年化超额": strategy_stress["封板代理"],
            "可与基线另行组合": bool(np.isfinite(similarity) and np.isfinite(prior_similarity)
                and max(abs(similarity), abs(prior_similarity)) < t["maxAbsCorrelationForCombination"] and not reasons),
            "状态": "历史门槛满足 · 待新时期验证" if not reasons else "保留失败实验",
            "原因": "；".join(reasons) if reasons else "需独立的新时期确认",
        })
        frozen.append({
            "因子": key, "锁定档位": final_variant, "训练末标签日": ends.loc[final_train].max().strftime("%Y-%m-%d"),
            "训练相关": float(final_objective[final_variant]) if np.isfinite(final_objective[final_variant]) else None,
            "验证状态": "待独立数据确认" if not reasons else "仅供后续复验",
        })
    meta = {
        "protocol": PROTOCOL, "protocolSha256": sha256(HERE / "protocol.json"),
        "researchCode": hashlib.sha256((HERE / "study.py").read_bytes()).hexdigest(),
        "engineVersion": engine_revision(), "data": dataset("trend"), "status": "历史复用观察",
        "nFamilies": len(CANDIDATES), "nVariants": sum(len(x["variants"]) for x in CANDIDATES.values()),
        "nSimulationRuns": simulation_count, "nFolds": len(folds),
        "futureValidation": {"frozenAfter": PROTOCOL["registeredOn"], "minimumTradingDays": 252,
            "gate": "使用冻结日以后的独立日线，依事先登记的覆盖、相关、扣费增量、夏普、回撤和压力门槛。前后两个半段都须有正扣费增量，且成对区块区间下限大于零。首轮完整样本结束后评估，不以观察中的收益来改参数。", "candidates": frozen},
        "evidence": "因子单期收益按真实同合约标签估计，组合走整手换月账本。各年度从独立现金账户起步，串接的是年度扣费日收益。研究数据缺交易所逐日保证金、实际盘口、发布时间和冻结后新样本。",
    }
    return meta, {name: pd.DataFrame(result) for name, result in outputs.items()}


def write_evidence(out):
    meta, tables = study()
    out.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        table.to_csv(out / (name + ".csv"), encoding="utf-8-sig", index=False)
    compact = {name: records(table) for name, table in tables.items()}
    (out / "summary.json").write_text(json.dumps({**meta, "tables": compact}, ensure_ascii=False, indent=2,
                                               allow_nan=False), encoding="utf-8")
    (out / "future-validation.json").write_text(json.dumps({"protocolSha256": meta["protocolSha256"],
        "archiveVersion": meta["data"]["version"], **meta["futureValidation"]},
        ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return meta


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, required=True)
    options = cli.parse_args()
    result = write_evidence(options.output)
    print(f"完成 {result['nFamilies']} 个因子族、{result['nSimulationRuns']} 次完整撮合", flush=True)
