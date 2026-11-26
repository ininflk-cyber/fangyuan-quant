"""三个策略共享的行情、真实成交账本与评价。中文注释解释每个关键步骤。"""
from pathlib import Path
from dataclasses import dataclass
import json
import math
import sys

import numpy as np
import pandas as pd
from scipy.optimize import brentq, minimize
from scipy.special import ndtr

ROOT=Path(__file__).resolve().parent
DATA,OUT=ROOT/"data",ROOT/"outputs"
CAPITAL=10_000_000
TEST="2025-01-01"
END="2026-10-30"
TICKERS=["510300.SS","511010.SS","518880.SS","159985.SZ"]
LABELS=["沪深三百","国债","黄金","豆粕"]


def black76(f,k,t,sigma,cp):
    """欧式期货期权，r=0 教学假设；输出每吨价格、Delta、Gamma和每单位波动率Vega。"""
    t=max(float(t),1/365)
    d1=(np.log(f/k)+.5*sigma*sigma*t)/(sigma*np.sqrt(t))
    d2=d1-sigma*np.sqrt(t)
    density=np.exp(-.5*d1*d1)/np.sqrt(2*np.pi)
    call=f*ndtr(d1)-k*ndtr(d2)
    price=call if cp=="C" else call-f+k
    delta=ndtr(d1) if cp=="C" else ndtr(d1)-1
    return price,delta,density/(f*sigma*np.sqrt(t)),f*density*np.sqrt(t)


def implied(price,f,k,t,cp):
    """数值求根：找到能把模型价格变成真实期权价格的波动率。"""
    if not all(np.isfinite(v) and v>0 for v in [price,f,k,t]):
        return np.nan
    try:
        return brentq(lambda sigma:black76(f,k,t,sigma,cp)[0]-price,.01,3)
    except ValueError:
        return np.nan


def performance(book):
    r=book["ret"]
    peak=book.nav.cummax().clip(lower=1)
    return dict(累计收益=book.nav.iloc[-1]-1,年化收益=book.nav.iloc[-1]**(252/len(r))-1,
                年化波动=r.std()*np.sqrt(252),最大回撤=(1-book.nav/peak).max(),
                夏普=r.mean()/r.std()*np.sqrt(252) if r.std()>0 else np.nan)


def save(frame,name,index=True):
    OUT.mkdir(exist_ok=True)
    frame.to_csv(OUT/f"{name}.csv",index=index,encoding="utf-8-sig")


def etf_data():
    frames=[pd.read_csv(DATA/f"{symbol}.csv",parse_dates=["date"]).set_index("date")
            for symbol in TICKERS]
    opens=pd.concat([f.adjopen.rename(label) for f,label in zip(frames,LABELS)],axis=1)
    closes=pd.concat([f.adjclose.rename(label) for f,label in zip(frames,LABELS)],axis=1)
    good=(opens.notna()&closes.notna()).all(axis=1)
    return opens.loc[good],closes.loc[good]


def risk_parity(cov):
    """等风险贡献求解；归一化方差防止优化器因量纲太小而误判已收敛。"""
    cov=cov/max(np.trace(cov),1e-12)
    n=len(cov)
    def objective(w):
        contribution=w*(cov@w)
        return np.square(contribution-contribution.mean()).sum()*1e4
    result=minimize(objective,np.ones(n)/n,method="SLSQP",bounds=[(.02,.7)]*n,
                    constraints={"type":"eq","fun":lambda w:w.sum()-1},
                    options={"ftol":1e-12,"maxiter":200})
    return result.x if result.success else np.ones(n)/n


def allocation_weights(closes,kind):
    """每行仅用到该日已收盘信息，信号日之后的开盘才执行。"""
    returns=closes.pct_change(fill_method=None)
    target=pd.DataFrame(np.nan,index=closes.index,columns=closes.columns)
    for i in range(126,len(closes)):
        if i%20:continue
        hist=returns.iloc[i-59:i+1]
        cov=hist.cov().to_numpy()*252
        cov=.7*cov+.3*np.diag(np.diag(cov))
        if kind=="等权":
            w=np.ones(len(closes.columns))/len(closes.columns)
        else:
            w=risk_parity(cov)
            if kind=="宏观代理加趋势":
                # 利率下降、增长走强、通胀压力为“价格代理”，没有使用未披露的宏观值。
                mom=(closes.iloc[i]/closes.iloc[i-63]-1).to_numpy()
                growth=mom[0]-mom[1]
                inflation=(mom[2]+mom[3])/2-mom[1]
                tilt=np.exp(np.clip([growth,-growth-inflation,inflation,inflation+growth],-.3,.3)*2)
                trend=np.where(closes.iloc[i].to_numpy()>closes.iloc[i-119:i+1].mean().to_numpy(),1.,.35)
                w=w*tilt*trend
                # 下调的仓位留现金，不把防御动作重新归一成满仓。
            risk=np.sqrt(w@cov@w)
            w*=min(1,1/max(w.sum(),1e-8),.08/max(risk,1e-8)) # 无杠杆，风险目标8%仅用于降仓
        target.iloc[i]=w
    target=target.ffill().fillna(0)
    return target


def etf_backtest(opens,closes,weights,start=TEST,cost=.001,audit=False):
    """使用复权份额研究单位，逐日按真实开盘相对价成交，模拟分红再投资口径。"""
    nav=CAPITAL
    units=np.zeros(len(closes.columns))
    cash=nav
    rows=[]
    trades=[];details=[];holdings=[]
    first=closes.index.searchsorted(start)
    if not 0<first<len(closes):
        raise ValueError("ETF 观察区间为空或预热不足")
    for i in range(first,len(closes)):
        op=opens.iloc[i].to_numpy();cl=closes.iloc[i].to_numpy()
        before=nav
        fee=0.
        if i==first or (i-1)%20==0:
            equity=cash+units@op
            target=weights.iloc[i-1].to_numpy()
            desired=equity*(1-2*cost)*target/op # 预留最多双边周转费用，防止卖出与买入合计扣费透支
            change=desired-units
            cash-=change@op
            fee=np.abs(change*op).sum()*cost
            cash-=fee
            units=desired
            trades.append((closes.index[i],closes.index[i-1],fee,np.abs(change*op).sum()))
            if audit:
                for asset,price,delta in zip(closes.columns,op,change):
                    if delta:
                        traded=abs(delta)*price
                        details.append((closes.index[i],closes.index[i-1],asset,delta,price,traded,traded*cost))
        nav=cash+units@cl
        assert cash>=-1e-6 and nav>0
        rows.append((closes.index[i],nav/CAPITAL,nav/before-1,fee,(units@cl)/nav))
        if audit:
            holdings.extend((closes.index[i],asset,q,p,q*p/nav) for asset,q,p in zip(closes.columns,units,cl))
            holdings.append((closes.index[i],"现金",cash,1.,cash/nav))
    book=pd.DataFrame(rows,columns=["date","nav","ret","cost","gross"]).set_index("date")
    fills=pd.DataFrame(trades,columns=["date","signal","cost","traded"])
    assert (fills.signal<fills.date).all()
    if audit:
        return book,fills,{
            "资产成交":pd.DataFrame(details,columns=["date","signal_date","asset","units","price","notional","cost"]),
            "收盘持仓":pd.DataFrame(holdings,columns=["date","asset","units","price","weight"]),
        }
    return book,fills


def option_inputs():
    options=pd.read_csv(DATA/"copper_options.csv.gz",dtype={"date":str})
    options["date"]=pd.to_datetime(options.date,format="%Y%m%d")
    futures=pd.read_csv(ROOT.parent/"CTA期货策略/data/contracts.csv.gz",parse_dates=["date"])
    futures=futures[futures["product"].eq("CU")].copy()
    calendar=pd.DatetimeIndex(pd.read_csv(ROOT.parent/"CTA期货策略/data/calendar.csv",parse_dates=["date"]).date)
    # 报价截至10月，但10月底仍可交易11月到期的12月期权；
    # 2026年11月无全国法定节假日，用工作日补全该到期月份的日历。
    expiry_calendar=calendar.union(pd.bdate_range("2026-11-01","2026-11-30"))
    # 按合约规则，用交割月前一月倒数第五个交易日近似到期日，日历来自既有交易日代理。
    expiry={}
    for month in futures.expiry.unique():
        boundary=pd.to_datetime(str(month),format="%Y%m")
        prev=boundary-pd.offsets.MonthBegin(1)
        days=expiry_calendar[(expiry_calendar>=prev)&(expiry_calendar<boundary)]
        if len(days)>=15 and days[-1].month==(boundary-pd.Timedelta(days=1)).month:
            expiry["CU"+str(month)]=days[-5]
    options["expiry"]=options.future.map(expiry)
    # 截止月完整性以calendar最后一天为限，不能从不完整月份推算到期。
    options=options.dropna(subset=["expiry"])
    dates=calendar[calendar>="2022-01-01"]
    option_days={day:g.set_index("option") for day,g in options.groupby("date")}
    future_days={day:g.set_index("contract") for day,g in futures.groupby("date")}
    realized=futures.sort_values(["contract","date"]).copy()
    realized["r"]=realized.groupby("contract").settle.pct_change(fill_method=None)
    realized["forecast"]=realized.groupby("contract").r.transform(
        lambda x:np.sqrt(x.ewm(span=30,min_periods=20).var()*252))
    forecasts=realized.set_index(["date","contract"]).forecast
    return dates,option_days,future_days,forecasts


def select_package(day,options,futures,forecasts):
    """同月份卖ATM跨式，买上下保护翼；所有筛选只用信号日信息。"""
    valid=options[(options.expiry-day).dt.days.between(25,65)&(options.volume>=20)&
                  (options.oi>=20)&(options.settle>0)]
    candidates=[]
    for future,chain in valid.groupby("future"):
        if future not in futures.index:continue
        f=float(futures.loc[future,"settle"])
        pairs=chain.groupby("strike").cp.nunique()
        strikes=pairs[pairs==2].index.to_numpy()
        if not len(strikes):continue
        k=float(strikes[np.abs(strikes-f).argmin()])
        put=chain[(chain.cp=="P")&(chain.strike<k*.95)]
        call=chain[(chain.cp=="C")&(chain.strike>k*1.05)]
        if put.empty or call.empty:continue
        lower=put.loc[put.strike.idxmax()]
        upper=call.loc[call.strike.idxmin()]
        atm=chain[chain.strike.eq(k)]
        short_c=atm[atm.cp.eq("C")].iloc[0];short_p=atm[atm.cp.eq("P")].iloc[0]
        legs=[(short_c.name,-1),(short_p.name,-1),(lower.name,1),(upper.name,1)]
        expiry=short_c.expiry
        t=(expiry-day).days/365
        iv=np.nanmean([implied(short_c.settle,f,k,t,"C"),implied(short_p.settle,f,k,t,"P")])
        forecast=forecasts.get((day,future),np.nan)
        credit=short_c.settle+short_p.settle-lower.settle-upper.settle
        maxloss=(max(k-lower.strike,upper.strike-k)-credit)*5
        if np.isfinite(iv) and np.isfinite(forecast) and credit>0 and maxloss>0:
            candidates.append(dict(future=future,expiry=expiry,legs=legs,iv=iv,forecast=forecast,
                                   maxloss=maxloss,liquidity=min(options.loc[x,"volume"] for x,_ in legs)))
    return max(candidates,key=lambda x:x["liquidity"],default=None)


def option_backtest(inputs,filtered=True,start=TEST,fee_multiplier=1,edge_min=.03,
                    forecast_max=.40,audit=False):
    dates,od,fd,forecasts=inputs
    nav=CAPITAL
    position=None
    hedge=0
    old_future=None
    last_marks={}
    rows=[];fills=[];signals=[];option_fills=[];hedge_fills=[];risk=[];positions=[]
    empty_options=next(iter(od.values())).iloc[:0]
    empty_futures=next(iter(fd.values())).iloc[:0]

    def quote(table,name,field):
        value=float(table.at[name,field]) if name in table.index else np.nan
        return value if np.isfinite(value) and value>0 else np.nan

    def option_fill(day,signal,name,delta,op,charge,reason):
        fills.append((day,name,delta,op,charge,reason))
        if audit:
            option_fills.append((day,signal,name,delta,op,charge,reason))

    for i,day in enumerate(dates):
        if day<pd.Timestamp(start):continue
        if i==0:
            raise ValueError("期权观察区间缺少上一交易日")
        yesterday=dates[i-1]
        chain=od.get(day,empty_options);previous=od.get(yesterday,empty_options)
        futures=fd.get(day,empty_futures);pf=fd.get(yesterday,empty_futures)
        old_nav=nav
        option_pnl=hedge_pnl=option_fees=hedge_fees=0.
        missing=blocked=missing_hedge=0
        # 旧仓先从昨结算估到今结算，交易增量随后修正为实际开盘。
        option_marks={}
        future_marks={}

        def mark_future(name,fallback):
            mark=quote(futures,name,"settle")
            if not np.isfinite(mark):
                mark=quote(futures,name,"open")
            return float(mark if np.isfinite(mark) else fallback)

        def hedge_fill(name,change,reason,mark):
            op=quote(futures,name,"open")
            adjustment=change*5*(mark-op)
            charge=abs(change)*5*op*.0003*fee_multiplier
            if audit and change:
                hedge_fills.append((day,yesterday,name,change,op,mark,adjustment,charge,reason))
            return adjustment,charge

        if position:
            for name,side in position["legs"]:
                mark=quote(chain,name,"settle")
                if not np.isfinite(mark):
                    missing+=1
                    op=quote(chain,name,"open")
                    mark=op if np.isfinite(op) else last_marks[name]
                option_marks[name]=mark
                option_pnl+=position["qty"]*side*5*(mark-last_marks[name])
                last_marks[name]=mark
            future=position["future"]
            missing_hedge+=int(not np.isfinite(quote(futures,future,"settle")))
            future_marks[future]=mark_future(future,old_future)
            hedge_pnl+=hedge*5*(future_marks[future]-old_future)
        exit_now=position and ((i-position["entry"]>=5) or (position["expiry"]-day).days<=12)
        # 退出由已知日历触发；四条腿和需要平掉的期货须均有可用开盘报价。
        if exit_now:
            names=[name for name,_ in position["legs"]]
            future=position["future"]
            if all(np.isfinite(quote(chain,n,"open")) for n in names) and (
                    not hedge or np.isfinite(quote(futures,future,"open"))):
                for name,side in position["legs"]:
                    delta=-side*position["qty"]
                    op=quote(chain,name,"open")
                    option_pnl+=delta*5*(option_marks[name]-op)
                    charge=(3+op*5*.005)*abs(delta)*fee_multiplier # 每腿每手3元及权利金0.5%摩擦
                    option_fees+=charge
                    option_fill(day,yesterday,name,delta,op,charge,"平仓")
                if hedge:
                    adjustment,charge=hedge_fill(future,-hedge,"平仓",future_marks[future])
                    hedge_pnl+=adjustment;hedge_fees+=charge
                hedge=0;position=None;last_marks={}
            else:
                blocked+=1
                if day>=position["expiry"]:
                    raise ValueError(f"{day:%F} 到期组合未能全腿平仓，缺少行权与交割模型")
        if position is None and i%5==0:
            package=select_package(yesterday,previous,pf,forecasts)
            if package:
                edge=package["iv"]-package["forecast"]
                allowed=not filtered or (edge>edge_min and package["forecast"]<forecast_max)
                signals.append((yesterday,package["future"],package["iv"],package["forecast"],edge,allowed))
                f0=float(pf.loc[package["future"],"settle"])
                qty=min(20,math.floor(old_nav*.015/package["maxloss"]),
                        math.floor(old_nav*.20/(f0*5*.60)))
                names=[n for n,_ in package["legs"]]
                available=all(np.isfinite(quote(chain,n,"open")) and
                              qty<=previous.loc[n,"volume"]*.01 for n in names)
                available=available and np.isfinite(quote(futures,package["future"],"open"))
                if allowed and qty>0 and available:
                    position={**package,"qty":qty,"entry":i}
                    for name,side in package["legs"]:
                        op=quote(chain,name,"open");mark=quote(chain,name,"settle")
                        if not np.isfinite(mark):
                            mark=op
                            missing+=1
                        option_pnl+=qty*side*5*(mark-op)
                        last_marks[name]=mark
                        charge=(3+op*5*.005)*qty*fee_multiplier
                        option_fees+=charge
                        option_fill(day,yesterday,name,side*qty,op,charge,"开仓")
                elif allowed and qty>0:blocked+=1
        gamma=vega=delta_value=margin=0.
        if position:
            future=position["future"]
            # 今日开盘对冲仅使用昨日官方Delta，避免用当日结算后数据决定开盘下单。
            deltas=[side*float(previous.loc[name,"exchange_delta"]) if name in previous.index else np.nan
                    for name,side in position["legs"]]
            known_delta=sum(deltas)
            current=mark_future(future,float(pf.loc[future,"settle"]) if future in pf.index else old_future)
            if np.isfinite(known_delta) and np.isfinite(quote(futures,future,"open")):
                desired=int(round(-position["qty"]*known_delta))
                change=desired-hedge
                adjustment,charge=hedge_fill(future,change,"调整Delta",current)
                hedge_pnl+=adjustment;hedge_fees+=charge
                hedge=desired
            else:
                blocked+=1
            old_future=current
            for name,side in position["legs"]:
                if audit:
                    positions.append((day,name,"期权",side*position["qty"],last_marks[name]))
                if name not in chain.index:continue
                q=chain.loc[name];t=max((position["expiry"]-day).days/365,1/365)
                iv=implied(float(q.settle),old_future,float(q.strike),t,q.cp)
                if np.isfinite(iv):
                    _,d,g,v=black76(old_future,float(q.strike),t,iv,q.cp)
                    delta_value+=side*position["qty"]*5*d
                    gamma+=side*position["qty"]*5*g;vega+=side*position["qty"]*5*v
            delta_value+=hedge*5
            # 保守估算两张卖出期权各20%标的名义，不假设保护翼获得交易所减免。
            margin=position["qty"]*old_future*5*.40+abs(hedge)*old_future*5*.20
            if audit and hedge:
                positions.append((day,future,"期货",hedge,old_future))
        gross_pnl=option_pnl+hedge_pnl
        fees=option_fees+hedge_fees
        nav+=gross_pnl-fees
        assert nav>0
        rows.append((day,nav/CAPITAL,nav/old_nav-1,gross_pnl,fees,margin/nav,delta_value,gamma,vega,blocked,missing))
        if audit:
            risk.append((day,option_pnl,hedge_pnl,option_fees,hedge_fees,margin,margin/nav,
                         delta_value,gamma,vega,missing,missing_hedge,blocked))
    if position and (position["expiry"]-dates[-1]).days<=0:
        raise ValueError("存在未模拟行权的到期仓位")
    book=pd.DataFrame(rows,columns=["date","nav","ret","gross_pnl","cost","margin","delta","gamma","vega","blocked","missing"]).set_index("date")
    trades=pd.DataFrame(fills,columns=["date","option","lots","price","cost","reason"])
    signal=pd.DataFrame(signals,columns=["date","future","iv","forecast","edge","allowed"])
    assert np.allclose(book.nav,1+(book.gross_pnl-book.cost).cumsum()/CAPITAL)
    if audit:
        return book,trades,signal,{
            "期权四腿成交":pd.DataFrame(option_fills,columns=["date","signal_date","option","lots","price","cost","reason"]),
            "期货对冲成交":pd.DataFrame(hedge_fills,columns=["date","signal_date","contract","lots","price","settlement","mark_adjustment","cost","reason"]),
            "对冲与风险账本":pd.DataFrame(risk,columns=["date","option_pnl","hedge_pnl","option_cost","hedge_cost","margin_cny","margin","delta","gamma","vega","missing","missing_hedge","blocked"]),
            "期权及期货持仓":pd.DataFrame(positions,columns=["date","contract","asset","lots","settle"]),
        }
    return book,trades,signal


def blend(returns,kind,cost=.0005,option_cap=.15,audit=False):
    """子策略净值份额配置实验：昨日规则、今日收盘重配、下一日开始赚新配置收益。"""
    units=np.zeros(returns.shape[1])
    cash=CAPITAL
    sleeve_nav=(1+returns).cumprod()
    nav=CAPITAL;rows=[];weights=[];holdings=[];rebalance=[]
    for i,day in enumerate(returns.index):
        before=nav
        prices=sleeve_nav.iloc[i].to_numpy()
        nav=cash+units@prices
        fee=0
        if i>=61 and i%20==0:
            # 估计窗口到昨天结束，今天的收益只用于账户估值。
            hist=returns.iloc[i-60:i]
            if kind=="固定三等分":
                w=np.ones(returns.shape[1])/returns.shape[1]
            else:
                cov=hist.cov().to_numpy()*252
                cov=.5*cov+.5*np.diag(np.diag(cov))
                w=risk_parity(cov)
                # 期权子策略权重最多15%，未分配部分留现金。
                w[2]=min(w[2],option_cap)
                w*=min(1,.06/max(np.sqrt(w@cov@w),1e-8))
            desired=nav*(1-2*cost)*w/prices
            delta=desired-units
            traded=np.abs(delta*prices).sum()
            fee=traded*cost
            cash-=delta@prices+fee
            units=desired
            nav=cash+units@prices
            weights.append((day,*w))
            if audit:
                rebalance.append((day,returns.index[i-1],traded,fee,1-w.sum()))
        assert nav>0 and cash>=-1e-5
        rows.append((day,nav/CAPITAL,nav/before-1,fee))
        if audit:
            holdings.append((day,*(units*prices/nav),cash/nav))
    book=pd.DataFrame(rows,columns=["date","nav","ret","cost"]).set_index("date")
    targets=pd.DataFrame(weights,columns=["date",*returns.columns])
    if audit:
        return book,targets,{
            "实际配置":pd.DataFrame(holdings,columns=["date",*returns.columns,"现金"]),
            "外层调仓":pd.DataFrame(rebalance,columns=["date","signal_date","traded","cost","target_cash"]),
        }
    return book,targets


def main():
    OUT.mkdir(exist_ok=True)
    inputs=option_inputs()
    results=[]
    for filtered,name in [(False,"期权持续卖方基线"),(True,"期权波动差筛选")]:
        book,trades,signals=option_backtest(inputs,filtered)
        save(book,name);save(trades,name+"_成交",False);save(signals,name+"_信号",False)
        results.append(dict(策略=name,**performance(book)))
        print("option completed",filtered,len(trades),flush=True)
    doubled,_,_=option_backtest(inputs,True,fee_multiplier=2)
    save(doubled,"期权两倍费用")
    results.append(dict(策略="期权两倍费用",**performance(doubled)))
    opens,closes=etf_data()
    for name in ["等权","风险平价","宏观代理加趋势"]:
        w=allocation_weights(closes,name)
        book,fills=etf_backtest(opens,closes,w)
        save(book,"宏观_"+name);save(w,"宏观_"+name+"_目标");save(fills,"宏观_"+name+"_成交",False)
        results.append(dict(策略="宏观_"+name,**performance(book)))
    dates=inputs[0];dates=dates[dates>=TEST]
    trend=pd.read_csv(ROOT.parent/"CTA期货策略/outputs/时序基线_日度账本.csv",
                      parse_dates=["date"]).set_index("date").ret
    macro=pd.read_csv(OUT/"宏观_宏观代理加趋势.csv",parse_dates=["date"]).set_index("date").nav
    option=pd.read_csv(OUT/"期权波动差筛选.csv",parse_dates=["date"]).set_index("date").nav
    # 数据商四只ETF共同缺2025-10-24：保留缺口并按共同估值日重新计算净值变化，
    # 期货24日的收益合并入下一个共同估值点，不能丢掉或把累计收益直接补零。
    navs=pd.concat([(1+trend.loc[TEST:]).cumprod().rename("趋势"),
                    macro.rename("多资产"),option.rename("期权")],axis=1).reindex(dates)
    save(navs[navs.isna().any(axis=1)],"估值缺口审计")
    shared=navs.dropna()
    returns=shared.pct_change(fill_method=None)
    returns.iloc[0]=shared.iloc[0]-1
    save(returns,"子策略净收益")
    for name in ["固定三等分","风险平价限制期权"]:
        book,w=blend(returns,name)
        save(book,"组合_"+name);save(w,"组合_"+name+"_权重",False)
        results.append(dict(策略="组合_"+name,**performance(book)))
    save(pd.DataFrame(results).set_index("策略"),"绩效比较")
    print("research complete",flush=True)


if __name__=="__main__":
    main()
