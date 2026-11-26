"""商品期货研究：信号、头寸和真实合约的逐日账本。"""
from dataclasses import dataclass
from pathlib import Path
import math

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA, OUTPUT = ROOT / "data", ROOT / "outputs"
DEV, VALID, TEST, END = "2017-01-03", "2022-01-01", "2024-01-01", "2026-10-30"
CAPITAL = 10_000_000
TARGET_VOL = .10
GROSS_CAP, SINGLE_CAP, MARGIN_RATE, MARGIN_BUDGET = 1.20, .18, .18, .25
ONE_WAY_BPS = 3
REBALANCE = 5

# 每手交易单位。报价单位由交易所规定，例如黄金为元/克，铜为元/吨。
GROUP_UNITS = {
    "有色": dict(CU=5, AL=5, ZN=5, PB=5, NI=1, SN=1, AO=20),
    "贵金属": dict(AU=1000, AG=15),
    "黑色": dict(RB=10, HC=10, SS=5),
    "能源化工": dict(SC=1000, BU=10, FU=10, LU=10, TA=5, MA=10,
                 FG=20, SA=20, UR=20, PF=5, SH=30, PX=5),
    "软商品与农产品": dict(RU=10, NR=10, SP=10, BR=5, SR=10, CF=5,
                       AP=10, PK=5, OI=10, RM=10),
}
PRODUCTS = list(p for group in GROUP_UNITS.values() for p in group)
UNITS = np.array([v for group in GROUP_UNITS.values() for v in group.values()])
GROUPS = {g: [PRODUCTS.index(p) for p in group] for g, group in GROUP_UNITS.items()}


@dataclass(frozen=True)
class Bar:
    open: float
    high: float
    low: float
    settle: float
    volume: float
    oi: float
    expiry: pd.Timestamp


@dataclass
class Market:
    dates: pd.DatetimeIndex
    bars: list
    choice: pd.DataFrame
    carry: pd.DataFrame
    ret: pd.DataFrame
    chain: pd.DataFrame
    vol: pd.DataFrame
    cov: np.ndarray
    quality: pd.DataFrame


def price_ok(num):
    return np.isfinite(num) and num > 0


def load_market():
    source = pd.read_csv(DATA / "sources.csv", dtype={"date": str})
    dates = pd.DatetimeIndex(pd.read_csv(DATA / "calendar.csv", parse_dates=["date"]).date)
    # 避免把交易所下载失败误读成“没有合约”。
    if (source.rows <= 0).any() or len(source) != len(dates) * 2:
        raise ValueError("数据有未解决的交易所日文件缺口，请先重试 download.py")
    raw = pd.read_csv(DATA / "contracts.csv.gz", dtype={"expiry": str}, parse_dates=["date"])
    raw["expiry"] = pd.to_datetime(raw.expiry, format="%Y%m")
    if raw.duplicated(["date", "contract"]).any():
        raise ValueError("同日合约记录重复")
    raw = raw[raw["product"].isin(PRODUCTS)]
    # 2020 年前交易所成交量、持仓量采用双边口径，统一为单边。
    old_report = raw.date < "2020-01-01"
    raw.loc[old_report, ["volume", "oi"]] /= 2
    pos = {p: i for i, p in enumerate(PRODUCTS)}
    by_date = {d: part for d, part in raw.groupby("date", sort=False)}
    bars = []
    chosen = np.full((len(dates), len(PRODUCTS)), "", dtype=object)
    curves = np.full(chosen.shape, np.nan)
    changes = np.full(chosen.shape, np.nan)
    for t, date in enumerate(dates):
        # 每天只读取这一天已经公布的日行情。
        now = [dict() for _ in PRODUCTS]
        for row in by_date[date].itertuples(index=False):
            now[pos[row.product]][row.contract] = Bar(
                row.open, row.high, row.low, row.settle, row.volume, row.oi, row.expiry
            )
        for j, quotes in enumerate(now):
            old = chosen[t - 1, j] if t else ""
            if old and old in quotes and old in bars[-1][j]:
                s0, s1 = bars[-1][j][old].settle, quotes[old].settle
                if price_ok(s0) and price_ok(s1):
                    # 只比较同一张合约的两个结算价，去掉换月拼接跳点。
                    changes[t, j] = s1 / s0 - 1
            eligible = [(c, b) for c, b in quotes.items()
                        if (b.expiry - date).days >= 20
                        and b.volume >= 500 and b.oi >= 1000 and price_ok(b.settle)]
            if not eligible:
                continue
            current = dict(eligible).get(old)
            # 延续已有合约；只向远月滚动，并用持仓量差减少来回换月。
            if current:
                future = [(c, b) for c, b in eligible if b.expiry > current.expiry]
                best = max(future, key=lambda x: (x[1].oi, x[1].volume), default=(old, current))
                selected = best if best[1].oi > 1.20 * current.oi else (old, current)
            else:
                selected = max(eligible, key=lambda x: (x[1].oi, x[1].volume))
            near_id, near = selected
            chosen[t, j] = near_id
            # 教学定义：使用当时选中合约和后续最近的合格远月，相对价差年化。
            farther = [(c, b) for c, b in eligible if (b.expiry - near.expiry).days >= 28]
            if farther:
                _, far = min(farther, key=lambda x: x[1].expiry)
                curves[t, j] = np.log(near.settle / far.settle) * 365.25 / (far.expiry - near.expiry).days
        bars.append(now)

    ret = pd.DataFrame(changes, index=dates, columns=PRODUCTS)
    choice = pd.DataFrame(chosen, index=dates, columns=PRODUCTS)
    carry = pd.DataFrame(curves, index=dates, columns=PRODUCTS)
    # 这个链仅用于展示与估计信号。实际盈亏只取逐合约结算及开盘价。
    chain = (1 + ret.fillna(0)).cumprod().where(choice.ne(""))
    vol = ret.rolling(40, min_periods=35).std() * np.sqrt(252)
    cov = np.zeros((len(dates), len(PRODUCTS), len(PRODUCTS)))
    for t in range(59, len(dates)):
        block = changes[t - 59:t + 1]
        count = np.isfinite(block).sum(axis=0)
        # 预热不足的品种不参与；余下零星缺值按去均值后零贡献处理。
        centered = np.nan_to_num(block - (np.nansum(block, axis=0) / np.maximum(count, 1)))
        sample = centered.T @ centered / 59 * 252
        cov[t] = .65 * sample + .35 * np.diag(np.diag(sample))
    quality = raw.groupby("product").agg(
        first=("date", "min"), last=("date", "max"), rows=("contract", "size"),
        contracts=("contract", "nunique"),
    ).reindex(PRODUCTS)
    quality["eligible_days"] = choice.ne("").sum()
    quality["missing_signal_days"] = (choice.ne("") & ret.isna()).sum()
    return Market(dates, bars, choice, carry, ret, chain, vol, cov, quality)


def momentum(market, days):
    # 复利收益，窗口缺数据时先不给分，防止把缺行情当成真实零收益。
    return np.expm1(np.log1p(market.ret).rolling(days).sum())


def trend_scores(market):
    one = np.sign(momentum(market, 60))
    windows = (20, 60, 120)
    signals = [momentum(market, n).div(market.vol * np.sqrt(n / 252)) for n in windows]
    smooth = sum(np.tanh(x) for x in signals) / len(windows)
    # 死区减少低置信度信号的小额来回交易。
    deadband = ((smooth.abs() - .18).clip(lower=0) / .82) * np.sign(smooth)
    return {"时序基线": one, "时序多周期": smooth, "时序多周期缓冲": deadband}


def sector_rank(frame):
    out = pd.DataFrame(index=frame.index, columns=frame.columns, dtype=float)
    for indices in GROUPS.values():
        cols = [PRODUCTS[j] for j in indices]
        ranks = frame[cols].rank(axis=1, method="average")
        n = frame[cols].notna().sum(axis=1)
        out[cols] = ranks.sub((n + 1) / 2, axis=0).div((n - 1) / 2, axis=0)
    return out


def cross_scores(market):
    mom = momentum(market, 60)
    stable_mom = (sector_rank(momentum(market, 60)) +
                  sector_rank(momentum(market, 120))) / 2
    curve = sector_rank(market.carry.rolling(5, min_periods=3).mean())
    return {"截面动量基线": mom, "截面多周期动量": stable_mom,
            "截面动量加期限结构": .65 * stable_mom + .35 * curve,
            "截面纯期限结构": curve}


def build_weights(market, scores, kind):
    """每行都是当日盘后可生成的目标，不在这里向前看下一根 K 线。"""
    target = np.zeros(scores.shape)
    score, vol, selected = scores.to_numpy(), market.vol.to_numpy(), market.choice.to_numpy()
    for t in range(59, len(market.dates)):
        # 对极低估计波动设定下限，避免逆波动权重失控。
        sigma = np.maximum(vol[t], .10)
        good = np.isfinite(score[t]) & np.isfinite(sigma) & (selected[t] != "")
        risk = np.zeros(len(PRODUCTS))
        for indices in GROUPS.values():
            ix = np.array([j for j in indices if good[j]], dtype=int)
            if kind == "cross":
                if len(ix) < 3:
                    continue
                # 板块内选边。贵金属只有两个品种，因此不做该板块截面对冲。
                order = ix[np.argsort(score[t, ix], kind="stable")]
                count = 2 if len(order) >= 6 else 1
                low, high = order[:count], order[-count:]
                if score[t, high[0]] <= score[t, low[-1]]:
                    continue
                # 各组多空名义相等；组内单侧按逆波动分配，组间再做风险调整。
                risk[high] = .5 * (1 / sigma[high]) / (1 / sigma[high]).sum()
                risk[low] = -.5 * (1 / sigma[low]) / (1 / sigma[low]).sum()
                if count == 1:
                    risk[[high[0], low[0]]] *= .7
                block = risk[indices]
                sub = market.cov[t][np.ix_(indices, indices)]
                group_vol = max(float(block @ sub @ block), .08**2) ** .5
                risk[indices] /= group_vol
            elif len(ix):
                # 板块分散，信号绝对值保留置信度；板块内以波动归一。
                risk[ix] = score[t, ix] / sigma[ix] / len(ix)
        if not np.any(risk):
            continue
        annual_risk = max(float(risk @ market.cov[t] @ risk), 0) ** .5
        scale = min(TARGET_VOL / max(annual_risk, 1e-8),
                    GROSS_CAP / np.abs(risk).sum(),
                    SINGLE_CAP / np.abs(risk).max(),
                    MARGIN_BUDGET / (MARGIN_RATE * np.abs(risk).sum()))
        target[t] = risk * scale
    return pd.DataFrame(target, index=scores.index, columns=scores.columns)


def weights_for(market):
    weights = {name: build_weights(market, score, "trend")
               for name, score in trend_scores(market).items()}
    weights.update({name: build_weights(market, score, "cross")
                    for name, score in cross_scores(market).items()})
    weights["风险匹配商品多头"] = build_weights(
        market, pd.DataFrame(1., index=market.dates, columns=PRODUCTS), "trend"
    )
    return weights


@dataclass(frozen=True)
class Order:
    date: pd.Timestamp
    signal_date: pd.Timestamp
    product: str
    contract: str
    lots: int             # 正为买，负为卖。期货负持仓为做空。
    open_price: float
    notional: float
    cost: float
    reason: str


def executable(bar, conservative):
    # 基准仅使用开盘报价。压力情景再以全日单价 OHLC 作保守的未成交代理。
    return bar is not None and price_ok(bar.open) and not (
        conservative and price_ok(bar.high) and bar.high == bar.low
    )


def simulate(market, weights, start, end, bps=ONE_WAY_BPS, buffer=.0,
             conservative=False, audit=False, signal_delay=0):
    """以先结算、后决策、下一交易日开盘成交为约束模拟真实合约。"""
    dates, target = market.dates, weights.to_numpy()
    chosen = market.choice.to_numpy()
    first, stop = dates.searchsorted(start), dates.searchsorted(end, side="right")
    if not 0 <= signal_delay < first or first >= stop:
        raise ValueError("观察区间为空或信号预热不足")
    held = [("", 0, np.nan) for _ in PRODUCTS]  # 合约、带符号手数、上次估值
    pending = [None for _ in PRODUCTS]          # (目标金额, 目标日期)
    nav = CAPITAL
    daily, orders, positions, blocks, attribution = [], [], [], [], []
    for t in range(first, stop):
        i = t - 1
        prior, today = market.bars[i], market.bars[t]
        pnl, costs, cash_volume, num_trades = 0., 0., 0., 0
        long_pnl, short_pnl = 0., 0.
        gross, net, missing, near_expiry, blocked = 0., 0., 0, 0, 0
        rebalance = t == first or (t - 1) % REBALANCE == 0
        if rebalance:
            # 压力测试只延迟目标信号，换月与合约容量仍按上一交易日已知报价处理。
            observed = i - signal_delay
            pending = [(nav * x, dates[observed]) for x in target[observed]]
        for j, (old, lots, mark) in enumerate(held):
            unit = UNITS[j]
            new = chosen[i, j]
            old_today = today[j].get(old)
            raw_pnl = 0.
            product_cost = 0.
            notional = 0.
            if lots:
                # 先把昨仓按旧合约盯到今天结算，再用成交增量修正盈亏。
                last = mark
                if old_today:
                    if price_ok(old_today.settle):
                        last = old_today.settle
                    elif price_ok(old_today.open):
                        last = old_today.open
                raw_pnl = lots * unit * (last - mark)
                if lots > 0:
                    long_pnl += raw_pnl
                else:
                    short_pnl += raw_pnl
            else:
                last = np.nan

            roll = bool(lots and new != old)
            if roll and pending[j] is None:
                pending[j] = (lots * unit * mark, dates[i])
            if pending[j] is not None:
                target_notional, signal = pending[j]
                known = prior[j].get(new)
                desired = math.trunc(target_notional / (known.settle * unit)) if known else 0
                if (not roll and lots * desired > 0
                        and abs(desired - lots) * known.settle * unit < nav * buffer):
                    desired = lots
                changes = ([(old, -lots), (new, desired)] if roll else
                           [(new or old, desired - lots)])
                active = [(name, delta) for name, delta in changes if delta]
                # 换月两腿一起检查。用前一日成交量作容量上限，实际成交价取下一根开盘。
                checks = all(executable(today[j].get(name), conservative)
                             and prior[j].get(name) is not None
                             and abs(delta) <= max(1, prior[j][name].volume * .01)
                             for name, delta in active)
                if not checks:
                    blocked += 1
                    if audit:
                        blocks.append((dates[t], signal, PRODUCTS[j], old, new, "开盘缺价、成交量约束或压力情景"))
                else:
                    for name, delta in active:
                        bar = today[j][name]
                        price = bar.open
                        settlement = bar.settle if price_ok(bar.settle) else price
                        # 顺序很重要：平掉的旧仓只赚昨结算到今开盘；
                        # 新开的头寸只赚今开盘到今结算。
                        adjustment = delta * unit * (settlement - price)
                        raw_pnl += adjustment
                        if name == old and lots and delta * lots < 0:
                            closing = np.sign(delta) * min(abs(delta), abs(lots))
                            close_adj = closing * unit * (settlement - price)
                            if lots > 0:
                                long_pnl += close_adj
                            else:
                                short_pnl += close_adj
                            adjustment -= close_adj
                        if delta > 0:
                            long_pnl += adjustment
                        else:
                            short_pnl += adjustment
                        traded = abs(delta) * price * unit
                        fee = traded * bps / 10_000
                        costs += fee
                        product_cost += fee
                        cash_volume += traded
                        num_trades += 1
                        if audit:
                            orders.append(Order(dates[t], signal, PRODUCTS[j], name, delta, price,
                                                traded, fee, "换月" if roll else "调仓"))
                    lots = desired
                    old = new if lots else ""
                    if lots:
                        bar = today[j][old]
                        last = bar.settle if price_ok(bar.settle) else (bar.open if price_ok(bar.open) else mark)
                    pending[j] = None

            if lots:
                bar = today[j].get(old)
                missing += int(bar is None or not price_ok(bar.settle))
                expiry_month = pd.to_datetime(old[-6:], format="%Y%m") if bar is None else bar.expiry
                near_expiry += int(dates[t] >= expiry_month)
                notional = lots * unit * last
                net += notional
                gross += abs(notional)
                if audit:
                    positions.append((dates[t], PRODUCTS[j], old, lots, last, notional))
            held[j] = (old, lots, last)
            pnl += raw_pnl
            if audit:
                attribution.append((dates[t], PRODUCTS[j], raw_pnl, product_cost, notional))
        old_nav = nav
        nav += pnl - costs
        if nav <= 0:
            raise ValueError(f"{dates[t]:%F} 账户净值为零或负数")
        if not np.isclose(long_pnl + short_pnl, pnl, atol=1e-6):
            raise AssertionError("多空收益与总收益未能对账")
        daily.append((dates[t], nav / CAPITAL, nav / old_nav - 1, pnl, long_pnl, short_pnl,
                      costs, cash_volume / old_nav, gross / nav, net / nav,
                      gross * MARGIN_RATE / nav, num_trades, blocked, missing, near_expiry))
    result = pd.DataFrame(daily, columns=["date", "nav", "ret", "pnl", "long_pnl", "short_pnl",
                          "cost", "turnover", "gross", "net", "margin", "trades", "blocked",
                          "missing_mark", "delivery_month_positions"]).set_index("date")
    if (result.delivery_month_positions > 0).any():
        raise ValueError("持仓进入交割月份，须另行模拟结算与强平")
    if audit:
        fills = pd.DataFrame([o.__dict__ for o in orders], columns=list(Order.__annotations__))
        assert (fills.signal_date < fills.date).all()
        assert np.isclose(fills.cost.sum(), result.cost.sum())
        return result, {
            "成交": fills,
            "持仓": pd.DataFrame(positions, columns=["date", "product", "contract", "lots", "settle", "notional"]),
            "受阻": pd.DataFrame(blocks, columns=["date", "signal_date", "product", "old", "new", "reason"]),
            "品种归因": pd.DataFrame(attribution, columns=["date", "product", "gross_pnl", "cost", "notional"]),
        }
    return result


def metrics(book):
    r = book.ret
    peak = book.nav.cummax().clip(lower=1)
    return dict(累计收益=book.nav.iloc[-1] - 1,
                年化收益=book.nav.iloc[-1] ** (252 / len(r)) - 1,
                年化波动=r.std() * np.sqrt(252),
                夏普=r.mean() / r.std() * np.sqrt(252) if r.std() else np.nan,
                最大回撤=(1 - book.nav / peak).max(),
                年化双边成交额=book.turnover.mean() * 252,
                总成本元=book.cost.sum(),
                平均名义敞口=book.gross.mean(),
                最高估算保证金=book.margin.max(),
                超预算天数=int((book.margin > MARGIN_BUDGET).sum()),
                受阻订单=int(book.blocked.sum()),
                缺结算记录=int(book.missing_mark.sum()))


def information(strategy, benchmark):
    # 年化收益差与信息比率使用两条真实模拟路径的共同日期。
    active = strategy.ret - benchmark.ret
    return dict(累计收益差=metrics(strategy)["累计收益"] - metrics(benchmark)["累计收益"],
                年化收益差=metrics(strategy)["年化收益"] - metrics(benchmark)["年化收益"],
                跟踪误差=active.std() * np.sqrt(252),
                信息比率=active.mean() / active.std() * np.sqrt(252) if active.std() else np.nan)


def replay_check(market, name, target):
    # 对 2023 年末截断数据再做信号：未来样本不应改变此前任一天的目标。
    n = market.dates.searchsorted(TEST)
    truncated = Market(market.dates[:n], market.bars[:n], market.choice.iloc[:n],
                       market.carry.iloc[:n], market.ret.iloc[:n], market.chain.iloc[:n],
                       market.vol.iloc[:n], market.cov[:n], market.quality)
    fresh = weights_for(truncated)[name]
    np.testing.assert_allclose(fresh.to_numpy(), target.iloc[:n].to_numpy(), atol=1e-12)
