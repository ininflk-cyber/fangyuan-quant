"""Auditable long-only opening-auction simulations for stock and ETF portfolios."""
from functools import lru_cache
import json
import math

import numpy as np
import pandas as pd

from sources import HERE, lesson, sha256

CONFIG = json.loads((HERE / "portfolio-protocol.json").read_text(encoding="utf-8"))
STOCK_FILE = HERE / "portfolio-data" / "ashares.csv.gz"
CALENDAR = HERE.parent / "lib" / "market-calendar.json"
KINDS = {"etf-momentum": "etf", "stock-trend": "stock"}


@lru_cache(maxsize=2)
def tape(kind):
    if kind == "stock-trend":
        frame = pd.read_csv(STOCK_FILE, parse_dates=["date"])
    else:
        pieces = []
        for ticker in lesson.TICKERS:
            frame = pd.read_csv(lesson.DATA / f"{ticker}.csv", parse_dates=["date"])
            frame["symbol"] = ticker
            frame["amount"] = frame.close * frame.volume
            pieces.append(frame)
        frame = pd.concat(pieces, ignore_index=True)
    if frame.duplicated(["date","symbol"]).any():
        raise ValueError("组合日线含重复证券日期")
    if frame[["open","close","adjopen","adjclose"]].le(0).any().any():
        raise ValueError("组合存在非正交易价或估值")
    return frame


def dates_for(frame):
    dates = pd.DatetimeIndex(json.loads(CALENDAR.read_text(encoding="utf-8"))["dates"])
    return dates[(dates >= "2019-01-01") & (dates <= frame.date.max())]


def targets(fields, kind, version, lookback):
    close, amount = fields["adjclose"], fields["amount"]
    weights = pd.DataFrame(0., index=close.index, columns=close.columns)
    why = pd.DataFrame("", index=close.index, columns=close.columns)
    if kind == "etf-momentum":
        signal = close.pct_change(lookback, fill_method=None)
        eligible = signal.notna() & close.notna() & fields["volume"].gt(0)
        order = signal.where(eligible).rank(axis=1, ascending=False, method="first")
        if version == "equal":
            return eligible / close.shape[1], why.assign(**{s:"同池等权" for s in close})
        keep = order.le(2) & (signal.gt(0) if version == "baseline" else eligible)
        why = why.mask(keep, "相对动量入选")
        why = why.mask(~keep & eligible & order.le(2) & signal.le(0),"绝对动量未转正")
        why = why.mask(order.gt(2),"相对排名落后").mask(~eligible,"报价或预热不足")
        return keep.astype(float)*.5, why

    liquid = amount.rolling(20, min_periods=18).median().ge(100_000_000)
    vol = close.pct_change(fill_method=None).rolling(40,min_periods=35).std()
    fast, slow = close.rolling(20).mean(), close.rolling(60).mean()
    valid = close.notna() & fields["volume"].gt(0) & slow.notna()
    if version == "equal":
        return valid * min(.20,1/close.shape[1]), why.assign(**{s:"同池等权" for s in close})
    if version == "turtle":
        high = close.rolling(55).max().shift()
        low = close.rolling(20).min().shift()
        held = pd.DataFrame(np.nan,index=close.index,columns=close.columns).mask(close.gt(high),1).mask(close.lt(low),0)
        active = held.ffill().eq(1)
    else:
        active = fast.gt(slow)
    if version == "single":
        first = close.columns[0]
        weights[first] = (active[first] & valid[first]).astype(float)*.20
        return weights, why.assign(**{s:"首只证券双均线对照" for s in close})
    good = active & liquid & valid & vol.notna()
    inverse = (1 / vol.clip(lower=.004)).where(good,0)
    weights = inverse.div(inverse.sum(axis=1).replace(0,np.nan),axis=0).fillna(0).clip(upper=.20)
    why = why.mask(good,"趋势入选，逆波动配置").mask(valid & ~liquid,"流动性低于门槛")
    why = why.mask(valid & liquid & ~active,"趋势条件未满足").mask(~valid,"报价或预热不足")
    return weights, why


def value_cost(side, notional, day, equity, p):
    brokerage = max(5., notional * p["bps"]/10_000)
    slip = notional * p["slip"]/10_000
    tax = notional * (.0005 if day >= pd.Timestamp("2023-08-28") else .001) if equity and side == "卖出" else 0.
    return brokerage, slip, tax


def simulate(fields, weights, why, kind, start, end, p):
    dates, codes = weights.index, weights.columns
    first, stop = dates.searchsorted(start), dates.searchsorted(end, side="right")
    if stop-first < 2 or first < 126 + p["delay"]:
        raise ValueError("观察区间没有足够交易日或预热历史")
    funds = 1_000_000.
    cash, pre_nav = funds, funds
    units = np.zeros(len(codes))
    marks = np.zeros(len(codes))
    bought_on = np.full(len(codes),-1)
    book, fills, blocks, holdings, intentions = [], [], [], [], []
    selected = np.zeros(len(codes))
    matrix = {key: panel.to_numpy() for key,panel in fields.items()}
    reasons, allocation = why.to_numpy(), weights.to_numpy()
    for t in range(first,stop):
        day = dates[t]
        rebalance = t == first or (t-1) % p["rebalance"] == 0
        spent, traded, deals = 0., 0., 0
        if rebalance:
            signal = t-1-p["delay"]
            selected = allocation[signal]
            for j, code in enumerate(codes):
                intentions.append((dates[signal],day,code,selected[j],reasons[signal,j]))
            orders = []
            for j, code in enumerate(codes):
                if not units[j] and not selected[j]:
                    continue
                op, aop = matrix["open"][t,j], matrix["adjopen"][t,j]
                if not (np.isfinite(op) and np.isfinite(aop) and op > 0 and aop > 0 and matrix["volume"][t,j] > 0):
                    blocks.append((dates[signal],day,code,"缺开盘或成交量为零"))
                    continue
                ratio = aop/op
                raw_shares = units[j]*ratio
                desired = pre_nav * selected[j]/op
                delta = math.floor(abs(desired-raw_shares)/100 + 1e-8)*100
                if delta == 0:
                    continue
                side = "卖出" if desired < raw_shares else "买入"
                prior_raw = marks[j]/ratio if units[j] and marks[j] else matrix["adjclose"][t-1,j]/ratio
                spread = abs(matrix["high"][t,j]-matrix["low"][t,j])
                limited = np.isfinite(prior_raw) and prior_raw>0 and spread < .0001 and (
                    (side=="买入" and (op/prior_raw-1) >= .098) or
                    (side=="卖出" and (op/prior_raw-1) <= -.098))
                if limited or (p["strict"] and spread < .0001):
                    blocks.append((dates[signal],day,code,"单价不可成交代理"))
                    continue
                if side=="卖出" and bought_on[j]>=t:
                    blocks.append((dates[signal],day,code,"当日买入份额未交收"))
                    continue
                orders.append((side,j,delta,op,ratio))
            for side,j,delta,op,ratio in sorted(orders,key=lambda x:x[0]=="买入"):
                if side=="买入":
                    affordable = max(0.,cash-5) / (op*(1+(p["bps"]+p["slip"])/10_000))
                    allowed = math.floor(affordable/100)*100
                    if delta > allowed:
                        blocks.append((dates[signal],day,codes[j],"现金约束，缩量或未成交"))
                        delta = allowed
                    if not delta:
                        continue
                value = delta*op
                commission,slip,tax = value_cost(side,value,day,kind=="stock-trend",p)
                fee = commission+slip+tax
                sign = 1 if side=="买入" else -1
                units[j] = max(0.,units[j]+sign*delta/ratio)
                cash -= sign*value+fee
                if sign == 1:
                    bought_on[j] = t
                spent += fee
                traded += value
                deals += 1
                fills.append((dates[signal],day,codes[j],side,delta,op,value,commission,slip,tax,fee))
        today_mark = matrix["adjclose"][t]
        missing = (units>0) & ~np.isfinite(today_mark)
        marks = np.where(np.isfinite(today_mark),today_mark,marks)
        total = cash + units@marks
        if total <= 0 or cash < -.001:
            raise ArithmeticError("持仓与现金对账失败")
        held_value = units*marks
        for j in np.where(units>1e-9)[0]:
            holdings.append((day,codes[j],units[j],held_value[j],held_value[j]/total, bool(missing[j])))
        book.append((day,total/funds,total/pre_nav-1,spent,traded/pre_nav,cash,cash/total,deals,int(missing.sum())))
        assert abs(cash+held_value.sum()-total) < 1e-5
        pre_nav = total
    daily = pd.DataFrame(book,columns=["date","nav","ret","cost","turnover","cash","cash_weight","trades","missing_mark"]).set_index("date")
    sections = {
       "目标仓位与换仓原因":pd.DataFrame(intentions,columns=["signal_date","date","asset","weight","reason"]),
       "模拟成交":pd.DataFrame(fills,columns=["signal_date","date","asset","side","shares","open_price","notional","commission","slippage","stamp_tax","cost"]),
       "未成交与缩量":pd.DataFrame(blocks,columns=["signal_date","date","asset","reason"]),
       "收盘持仓":pd.DataFrame(holdings,columns=["date","asset","reference_units","market_value","weight","carried_mark"]),
    }
    assert math.isclose(sections["模拟成交"].cost.sum(), daily.cost.sum(), abs_tol=1e-6)
    return daily,sections


def panels(kind,pool):
    data = tape(kind)
    days = dates_for(data)
    return {key: data.pivot(index="date",columns="symbol",values=key).reindex(index=days,columns=pool)
              for key in ["open","adjopen","adjclose","high","low","volume","amount"]}


def run(kind,version,start,end,p,pool):
    fields = panels(kind,pool)
    versions = {"etf-momentum":{"baseline":"ETF 双动量","relative":"ETF 仅相对动量","equal":"同池等权"},
                "stock-trend":{"baseline":"组合双均线","turtle":"组合海龟突破","equal":"同池等权","single":"首只股票双均线（20%上限）"}}[kind]
    if not fields["open"].notna().any(axis=0).all():
        raise ValueError("可选池中含缺少独立撮合行情的证券")
    matrices = {v: targets(fields,kind,v,p.get("lookback",63)) for v in versions}
    book, details = simulate(fields,*matrices[version],kind,start,end,p)
    order = [*versions]
    if version != "equal":
        order.remove("equal")
        order.insert(0,"equal")
    compare = []
    for peer in order:
        if peer != version:
            b,_ = simulate(fields,*matrices[peer],kind,start,end,p)
            compare.append((versions[peer],b,int(b.trades.sum())))
    quality = fields["open"].loc[start:end].notna().sum()
    details["行情覆盖"] = pd.DataFrame({"asset":quality.index,"rows":quality.values,"calendar_days":len(book)})
    return book,details,compare,int(book.trades.sum())


def paths(kind):
    paths_ = [STOCK_FILE, HERE/"portfolio-data/manifest.json"] if kind=="stock-trend" else [
        lesson.DATA / f"{ticker}.csv" for ticker in lesson.TICKERS
    ]
    return [*paths_, CALENDAR, HERE/"portfolio-protocol.json"]


def assumptions(kind,p,pool):
    common = [
        f"初始现金100万元，{p['rebalance']}个交易日调仓，单边佣金{p['bps']}基点且每笔最低5元，单边滑点{p['slip']}基点。",
        f"用可见收盘信号，至少下一交易日开盘；额外延迟{p['delay']}日，不在买入当日反向成交。",
        "按未复权开盘以百股或百份撮合。持仓用复权参考单位估值，分红、拆分及整手零头为近似跟踪；CSV分列佣金、滑点和税。",
        "缺价或零量不交易，已有持仓沿用最近估值。封板和成交能力按日线代理，缺临时停复牌、风险警示历史和订单簿。",
        "已研究日期属于历史复用观察，固定样本存在幸存者偏差。",
        "固定或自选样本："+"、".join(pool),
    ]
    if kind=="stock-trend":
        common.append("沪深普通主板教学池，单股目标上限20%；流动性使用日成交额。卖出印花税按2023年8月28日分段。")
    else:
        common.append(f"ETF相对动量用{p.get('lookback',63)}日；双动量只配置正收益品种，最多两只，余额为现金。")
    return common
