"""先验证选型，再评估冻结版本；保存全套回测证据。"""
import hashlib
import json

import numpy as np
import pandas as pd

from cta import (CAPITAL, DATA, DEV, END, MARGIN_BUDGET, ONE_WAY_BPS, OUTPUT,
                 TARGET_VOL, TEST, VALID, information, load_market, metrics,
                 replay_check, simulate, weights_for)

FAMILIES = {
    "时序": ["时序基线", "时序多周期", "时序多周期缓冲"],
    "截面": ["截面动量基线", "截面多周期动量", "截面动量加期限结构", "截面纯期限结构"],
}
COMMODITY = "风险匹配商品多头"
BUFFER = {"时序多周期缓冲": .012}


def save(table, name, index=False):
    table.to_csv(OUTPUT / f"{name}.csv", index=index, encoding="utf-8-sig")


def select_on_validation(market, weights):
    rows = []
    for family, names in FAMILIES.items():
        for name in names:
            for label, start, end in [
                ("开发期", DEV, "2021-12-31"), ("验证期", VALID, "2023-12-31")
            ]:
                ledger = simulate(market, weights[name], start, end, buffer=BUFFER.get(name, 0))
                rows.append({"策略族": family, "版本": name, "区间": label, **metrics(ledger)})
    comparison = pd.DataFrame(rows)
    validation = comparison[comparison.区间 == "验证期"]
    idx = validation.groupby("策略族", sort=False).夏普.idxmax()
    frozen = dict(zip(validation.loc[idx, "策略族"], validation.loc[idx, "版本"]))
    return comparison, frozen


def block_interval(daily, block=20, draws=2000):
    """成对保留时间相关性，粗略估计算术年化收益差区间。"""
    values = np.asarray(daily, dtype=float)
    n = len(values)
    rng = np.random.default_rng(20261119)
    starts = rng.integers(0, n, (draws, int(np.ceil(n / block)), 1))
    indices = ((starts + np.arange(block)) % n).reshape(draws, -1)[:, :n]
    return np.quantile(values[indices].mean(axis=1) * 252, [.025, .975])


def check_reconciliation(book, details):
    assert np.allclose(book.nav, 1 + (book.pnl - book.cost).cumsum() / CAPITAL)
    assert np.allclose(book.pnl, book.long_pnl + book.short_pnl)
    fills = details["成交"]
    rolls = fills[fills.reason == "换月"]
    if len(rolls):
        # 零目标或提前退出可以只有平旧一腿；其它换月同日最多两个合约。
        n = rolls.groupby(["date", "product"]).contract.nunique()
        assert n.max() <= 2
    by_day = details["品种归因"].groupby("date").gross_pnl.sum()
    np.testing.assert_allclose(by_day, book.pnl, atol=1e-6)


def main():
    OUTPUT.mkdir(exist_ok=True)
    market = load_market()
    print("data ready", len(market.dates), len(market.quality), flush=True)
    weights = weights_for(market)
    for name in ["时序多周期", "截面动量加期限结构"]:
        replay_check(market, name, weights[name])
    save(market.quality.rename_axis("品种"), "数据质量", True)
    comparison, frozen = select_on_validation(market, weights)
    save(comparison, "开发与验证")
    sha = hashlib.file_digest((DATA / "contracts.csv.gz").open("rb"), "sha256").hexdigest()
    protocol = dict(锁定版本=frozen, 验证规则="每个策略族取验证期扣费后夏普最高版本",
                    开发=[DEV, "2021-12-31"], 验证=[VALID, "2023-12-31"], 测试=[TEST, END],
                    单边成本基点=ONE_WAY_BPS, 初始资金=CAPITAL, 年化风险目标=TARGET_VOL,
                    保证金预算=MARGIN_BUDGET, 行情SHA256=sha, 数据条数=int(market.quality.rows.sum()),
                    交易日数=len(market.dates), 品种数=len(market.quality))
    (OUTPUT / "研究口径.json").write_text(json.dumps(protocol, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print("validation finished", {k: FAMILIES[k].index(v) for k, v in frozen.items()}, flush=True)

    names = list(dict.fromkeys([*frozen.values(), *(v[0] for v in FAMILIES.values()), COMMODITY]))
    ledgers = {}
    for name in names:
        book, details = simulate(market, weights[name], TEST, END, buffer=BUFFER.get(name, 0), audit=True)
        check_reconciliation(book, details)
        ledgers[name] = book
        save(book, f"{name}_日度账本", True)
        if name in frozen.values():
            for table, frame in details.items():
                save(frame, f"{name}_{table}")
            save(weights[name].loc[TEST:END], f"{name}_目标敞口", True)
    perf = pd.DataFrame({name: metrics(book) for name, book in ledgers.items()}).T
    perf.index.name = "版本"
    save(perf, "样本外绩效", True)
    relative = []
    stress = []
    for family, selected in frozen.items():
        book = ledgers[selected]
        for baseline in [FAMILIES[family][0], COMMODITY]:
            ref = ledgers[baseline]
            low, high = block_interval(book.ret - ref.ret)
            relative.append({"策略": selected, "基准": baseline, **information(book, ref),
                             "成对差收益区间下限": low, "成对差收益区间上限": high})
        for bps, conservative, label in [(0, False, "无成本"), (3, False, "基准"),
                                        (6, False, "两倍成本"), (12, False, "四倍成本"),
                                        (3, True, "单价日不成交")]:
            result = simulate(market, weights[selected], TEST, END, bps=bps,
                              buffer=BUFFER.get(selected, 0), conservative=conservative)
            stress.append({"策略": selected, "情景": label, "单边基点": bps, **metrics(result)})
    save(pd.DataFrame(relative), "样本外超额与区间")
    save(pd.DataFrame(stress), "成本及成交压力")
    yearly = pd.DataFrame({k: (1 + ledger.ret).groupby(ledger.index.year).prod() - 1
                           for k, ledger in ledgers.items()})
    save(yearly.rename_axis("年份"), "样本外分年收益", True)

    # 固定主结果之后再做完整候选诊断，保留结果但不据此改选主策略。
    diagnostics = []
    for family, candidates in FAMILIES.items():
        baseline = ledgers[candidates[0]]
        for name in candidates:
            book = ledgers.get(name)
            if book is None:
                book = simulate(market, weights[name], TEST, END, buffer=BUFFER.get(name, 0))
            diagnostics.append({"策略族": family, "版本": name, "验证期是否选中": name == frozen[family],
                                **metrics(book), **information(book, baseline)})
    save(pd.DataFrame(diagnostics), "候选保留期诊断")
    print("holdout finished", perf.shape, flush=True)


if __name__ == "__main__":
    main()
