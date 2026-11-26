"""Features shared by portfolio jobs and the registered CTA study."""
import numpy as np
import pandas as pd

from sources import cta


def liquidity_ratio(market):
    """For the decision contract, compare today's liquidity to its own prior observations."""
    columns = ["date", "product", "contract", "volume", "oi"]
    rows = [(day, product, symbol, bar.volume, bar.oi)
            for day, groups in zip(market.dates, market.bars)
            for product, quotes in zip(cta.PRODUCTS, groups)
            for symbol, bar in quotes.items()]
    tape = pd.DataFrame(rows, columns=columns)
    by_contract = tape.groupby(["product", "contract"], sort=False)
    medians = by_contract[["volume", "oi"]].transform(lambda s: s.shift(1).rolling(20).median())
    ratios = tape[["volume", "oi"]].div(medians.where(medians.gt(0))).min(axis=1, skipna=False)
    tape["ratio"] = ratios
    lookup = tape.set_index(["date", "product", "contract"]).ratio
    selected = market.choice.rename_axis(index="date", columns="product").stack()
    result = lookup.reindex(pd.MultiIndex.from_arrays([*zip(*selected.index), selected.to_numpy()]))
    return pd.Series(result.to_numpy(), index=selected.index).unstack().reindex_like(market.choice)


def score(market, key, variant, liquidity=None, moments=None):
    mom = moments if moments is not None else {n: cta.momentum(market, n) for n in (20, 40, 60, 120)}
    if key == "trend-strength":
        standardized = [np.tanh(mom[n].div(market.vol * np.sqrt(n / 252))) for n in (20, 60, 120)]
        returns = np.log1p(market.ret)
        efficiency = returns.rolling(variant).sum().abs().div(returns.abs().rolling(variant).sum())
        return (sum(standardized) / 3) * (.25 + .75 * efficiency)
    if key == "carry-confirm":
        momentum = cta.sector_rank(mom[60])
        carry = cta.sector_rank(market.carry.rolling(5, min_periods=3).mean())
        return momentum * (1 + variant * np.sign(momentum * carry) * carry.abs())
    if key == "sector-relative":
        return (cta.sector_rank(mom[variant].div(market.vol)) +
                cta.sector_rank(mom[60].div(market.vol))) / 2
    if key == "liquidity":
        liq = liquidity if liquidity is not None else liquidity_ratio(market)
        return np.sign(mom[60]).mul(liq.ge(variant)).where(liq.notna())
    raise ValueError("未知因子")
