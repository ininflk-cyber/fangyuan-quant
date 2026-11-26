"""Recompute the archived strategies without writing into either teaching project."""
import argparse
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from sources import allocation, cta, etfs, lesson, market, old_cta, old_weights, option_inputs, sha256, shared_returns


def compare():
    rows = []

    def record(name, book, old, metrics, total, previous_total=None, option_fees=None):
        new = metrics(book)
        saved = {"期末净值": 1 + old["累计收益"], "最大回撤": old["最大回撤"],
                 "累计费用元": old["总成本元"], "成交或调仓数": previous_total}
        replay = {"期末净值": book.nav.iloc[-1], "最大回撤": new["最大回撤"],
                  "累计费用元": book.cost.sum(), "成交或调仓数": total}
        delta = {key: None if saved[key] is None else replay[key] - saved[key] for key in saved}
        for key, value in delta.items():
            if value is not None:
                assert math.isclose(value, 0, abs_tol=1e-6), (name, key, value)
        row = {"版本": name, "保存": saved, "重跑": replay, "差异": delta}
        if option_fees is not None:
            row["旧账本中未单列的期货对冲费"] = option_fees
        rows.append(row)
        print(name, replay, flush=True)

    archived = pd.read_csv(cta.OUTPUT / "候选保留期诊断.csv").set_index("版本")
    benchmark = pd.read_csv(cta.OUTPUT / "样本外绩效.csv").set_index("版本")
    for name in [*old_cta.FAMILIES["时序"], *old_cta.FAMILIES["截面"], old_cta.COMMODITY]:
        old_file = cta.OUTPUT / f"{name}_日度账本.csv"
        actual, detail = cta.simulate(market(), old_weights()[name], cta.TEST, cta.END,
                                      buffer=old_cta.BUFFER.get(name, 0), audit=True)
        old_cta.check_reconciliation(actual, detail)
        original = pd.read_csv(old_file) if old_file.exists() else None
        if original is not None:
            np.testing.assert_allclose(actual.nav, original.nav, atol=1e-12)
        record(name, actual, (archived if name in archived.index else benchmark).loc[name],
               cta.metrics, int(actual.trades.sum()), None if original is None else int(original.trades.sum()))
    performance = pd.read_csv(lesson.OUT / "绩效比较.csv").set_index("策略")
    books = {}
    for name, filtered, fee in [("期权持续卖方基线", False, 1), ("期权波动差筛选", True, 1), ("期权两倍费用", True, 2)]:
        book, fills, _ = lesson.option_backtest(option_inputs(), filtered, fee_multiplier=fee)
        books[name] = book
        old = pd.read_csv(lesson.OUT / f"{name}.csv")
        path = lesson.OUT / f"{name}_成交.csv"
        prior = pd.read_csv(path) if path.exists() else None
        np.testing.assert_allclose(book.nav, old.nav, atol=1e-12)
        record(name, book, {**performance.loc[name], "总成本元": old.cost.sum()},
               lesson.performance, len(fills), None if prior is None else len(prior),
               None if prior is None else float(old.cost.sum() - prior.cost.sum()))
    opens, closes = etfs()
    for name in ["等权", "风险平价", "宏观代理加趋势"]:
        key = "宏观_" + name
        book, fills = lesson.etf_backtest(opens, closes, allocation(name))
        books[key] = book
        old = pd.read_csv(lesson.OUT / f"{key}.csv")
        np.testing.assert_allclose(book.nav, old.nav, atol=1e-12)
        record(key, book, {**performance.loc[key], "总成本元": old.cost.sum()}, lesson.performance,
               len(fills), len(pd.read_csv(lesson.OUT / f"{key}_成交.csv")))
    # The original CTA sleeve was kept running from 2024. Rebase before intersecting dates.
    trend = cta.simulate(market(), old_weights()["时序基线"], cta.TEST, cta.END).loc[lesson.TEST:].copy()
    trend["nav"] = (1 + trend.ret).cumprod()
    dates = option_inputs()[0]
    returns, gaps = shared_returns(trend, books["宏观_宏观代理加趋势"], books["期权波动差筛选"],
                                   dates[dates >= lesson.TEST])
    assert gaps.index.strftime("%Y-%m-%d").tolist() == pd.read_csv(lesson.OUT / "估值缺口审计.csv").date.to_list()
    for name in ["固定三等分", "风险平价限制期权"]:
        key = "组合_" + name
        book, weights = lesson.blend(returns, name)
        old = pd.read_csv(lesson.OUT / f"{key}.csv")
        np.testing.assert_allclose(book.nav, old.nav, atol=1e-12)
        record(key, book, {**performance.loc[key], "总成本元": old.cost.sum()}, lesson.performance,
               len(weights), len(pd.read_csv(lesson.OUT / f"{key}_权重.csv")))
    hashes = {f"{root.parent.name}/{p.name}": sha256(p) for root in (cta.OUTPUT, lesson.OUT)
              for p in sorted(root.glob("*.csv"))}
    return {"核对": rows, "旧结果哈希": hashes, "共同估值日": len(returns),
            "共同估值缺口": list(gaps.index.strftime("%Y-%m-%d"))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = compare()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
