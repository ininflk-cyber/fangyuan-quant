"""Reproduce the pre-registered comparisons without writing into production state."""
import argparse
import json
from pathlib import Path

import pandas as pd

from backtests import build, dataset, normalized_metrics, records, validate
from portfolio import CONFIG, KINDS, panels, simulate, targets
from sources import HERE, sha256


def study():
    snapshots, entries, attribution, conclusions = {}, [], [], []
    gates = CONFIG["gate"]
    phases = {key:value for key,value in CONFIG["sample"].items() if isinstance(value,list)}
    phases.update({str(year):[f"{year}-01-01",min(f"{year}-12-31",CONFIG["sample"]["observation"][1])]
                  for year in range(2024,2027)})
    stresses = {"双倍佣金和滑点":{"bps":6,"slip":6},"延迟一日":{"delay":1},
                "一价代理":{"strict":1},"联合压力":{"bps":6,"slip":6,"delay":1,"strict":1}}
    for kind in KINDS:
        print("回测",kind,flush=True)
        cfg = validate({"strategy":kind,"version":"baseline"})
        year_start,year_end = CONFIG["sample"]["observation"]
        stocks = cfg["pool"]
        defaults = cfg["params"]
        fields = panels(kind,stocks)
        variants = {
            "etf-momentum":[("双动量42日","baseline",42),("双动量63日","baseline",63),
                            ("双动量126日","baseline",126),("仅相对动量","relative",63),("等权","equal",63)],
            "stock-trend":[("双均线组合","baseline",63),("海龟突破组合","turtle",63),
                           ("单股双均线","single",63),("等权","equal",63)],
        }[kind]
        definitions = {name:targets(fields,kind,version,lookback) for name,version,lookback in variants}
        if kind=="stock-trend":
            candidate, reasons = definitions["双均线组合"]
            active = candidate.gt(0)
            equal_active = active.div(active.sum(axis=1).replace(0,float("nan")),axis=0).fillna(0).clip(upper=.20)
            risk_cash = definitions["等权"][0]
            # Equal weights over the same universe with the candidate's total prior-close risk budget.
            matched = risk_cash.div(risk_cash.sum(axis=1).replace(0,float("nan")),axis=0).fillna(0)
            matched = matched.mul(candidate.sum(axis=1),axis=0).clip(upper=.20)
            definitions.update({"信号等配（去掉逆波动）":(equal_active,reasons),
                                "等权匹配组合净敞口":(matched,definitions["等权"][1])})

        def replay(name,start,end,parameters):
            ledger,_=simulate(fields,*definitions[name],kind,start,end,parameters)
            info=normalized_metrics(ledger,ledger.trades.sum())
            return {"累计收益":info["totalReturn"],"年化收益":info["annualReturn"],"年化波动":info["annualVol"],
                    "夏普":info["sharpe"],"最大回撤":info["maxDrawdown"],"累计费用元":info["totalCost"],
                    "双边累计换手":info["turnover"],"成交笔数":info["count"],
                    "平均现金":ledger.cash_weight.mean(),"缺估值数":int(ledger.missing_mark.sum()),
                    "平均日收益":ledger.ret.mean()}

        core = "双动量63日" if kind=="etf-momentum" else "双均线组合"
        windows = {**phases, **{case:[year_start,year_end] for case in stresses}}
        for phase,(start,end) in windows.items():
            parameters = {**defaults,**stresses.get(phase,{})}
            reference = replay("等权",start,end,parameters)
            for name in definitions:
                row = reference if name=="等权" else replay(name,start,end,parameters)
                entries.append({"策略":kind,"版本":name,"区间或情景":phase,
                                "开始":start,"结束":end,"口径":CONFIG["status"],**row,
                                "年化主动收益差":row["年化收益"]-reference["年化收益"]})
        evidence = [row for row in entries if row["策略"]==kind]
        main = next(row for row in evidence if row["区间或情景"]=="observation" and row["版本"]==core)
        equal = next(row for row in evidence if row["区间或情景"]=="observation" and row["版本"]=="等权")
        failures = []
        if main["年化主动收益差"]<gates["annualNetExcess"]:
            failures.append("对等权扣费年化增量不足")
        if (main["夏普"] or 0)-(equal["夏普"] or 0)<gates["sharpeGain"]:
            failures.append("夏普增量不足")
        if main["最大回撤"]-equal["最大回撤"]>gates["maxDrawdownIncrease"]:
            failures.append("最大回撤超过预设差值")
        if any(row["年化主动收益差"]<=0 for row in evidence if row["版本"]==core and row["区间或情景"] in stresses):
            failures.append("至少一个成交压力窗口无正超额")
        failures.append("等待独立样本与完整成交数据")
        conclusions.append({"策略":kind,"版本":core,"状态":"历史研究候选","判断":"；".join(failures)})
        attribution.extend({key:row[key] for key in ["策略","版本","年化收益","年化主动收益差","平均现金",
                                                     "累计费用元","双边累计换手"]}
                           for row in evidence if row["区间或情景"]=="observation")
        snapshots[kind] = build(cfg)[0]
    return {"status":CONFIG["status"],"protocol":CONFIG,
            "protocolSha256":sha256(HERE/"portfolio-protocol.json"),
            "datasets":{k:dataset(k) for k in KINDS},
            "tables":{"观察及执行压力":records(pd.DataFrame(entries)),
                      "仓位与成本消融":records(pd.DataFrame(attribution)),
                      "候选判断":conclusions},"snapshots":snapshots}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output",type=Path,default=HERE/"evidence/portfolios.json")
    output=cli.parse_args().output
    evidence=study()
    output.write_text(json.dumps(evidence,ensure_ascii=False,separators=(",",":"),allow_nan=False),encoding="utf-8")
