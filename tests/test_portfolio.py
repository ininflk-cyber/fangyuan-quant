"""Regression checks for the entry points used by the two portfolio pages."""
import json
from pathlib import Path
import sys
import unittest

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"research"))
from backtests import build, validate
from portfolio import CONFIG, panels, simulate, targets, value_cost


class PortfolioTests(unittest.TestCase):
    def test_public_data_and_both_registered_runs(self):
        evidence=json.loads((ROOT/"research/evidence/portfolios.json").read_text(encoding="utf-8"))
        for kind in ("stock-trend","etf-momentum"):
            with self.subTest(kind=kind):
                result,tables=build({"strategy":kind})
                prior=evidence["snapshots"][kind]["metrics"]
                self.assertAlmostEqual(result["metrics"]["endNav"],prior["endNav"],places=10)
                fills=tables["模拟成交"]
                self.assertTrue(len(fills)>0 and (fills.signal_date<fills.date).all())
                self.assertEqual(set(fills.shares % 100),{0})
                self.assertAlmostEqual(fills.cost.sum(),result["metrics"]["totalCost"])
                self.assertTrue((tables["日度账本"].cash>=-.001).all())
                self.assertTrue({"收盘持仓","未成交与缩量","目标仓位与换仓原因"}.issubset(tables))
                self.assertNotIn("通过本轮验证",evidence["tables"]["候选判断"][0]["状态"])

    def test_targets_ignore_future_prices(self):
        for kind,assets in [("stock-trend",CONFIG["universe"]["stock"]),
                            ("etf-momentum",CONFIG["universe"]["etf"])]:
            raw=panels(kind,assets)
            last="2024-01-02"
            clipped={key:frame.loc[:last] for key,frame in raw.items()}
            versions=["baseline","turtle"] if kind=="stock-trend" else ["baseline","relative"]
            for version in versions:
                forecast=targets(raw,kind,version,63)[0].loc[:last]
                pd.testing.assert_frame_equal(forecast,targets(clipped,kind,version,63)[0])
                self.assertTrue(forecast.sum(axis=1).le(1.0000001).all())

    def test_date_and_asset_specific_sell_tax(self):
        p={"bps":3,"slip":3}
        self.assertEqual(value_cost("卖出",10000,pd.Timestamp("2023-08-25"),True,p),(5,3,10))
        self.assertEqual(value_cost("卖出",10000,pd.Timestamp("2023-08-28"),True,p),(5,3,5))
        self.assertEqual(value_cost("卖出",10000,pd.Timestamp("2023-08-28"),False,p),(5,3,0))
        self.assertEqual(value_cost("买入",10000,pd.Timestamp("2023-08-25"),True,p),(5,3,0))

    def test_missing_and_locked_prices_protect_existing_cash_and_positions(self):
        dates=pd.bdate_range("2024-01-01",periods=136)
        fields={key:pd.DataFrame({"sh600000":np.full(len(dates),100.)},index=dates)
                for key in ["open","adjopen","adjclose","high","low","volume","amount"]}
        fields["high"]*=1.02
        fields["low"]*=.98
        # Buy on day 130, then require an exit. The first exit is missing and the second is one-price.
        for key in ["open","adjopen","adjclose"]:
            fields[key].iloc[131]=np.nan
            fields[key].iloc[132]=90.
        fields["high"].iloc[132]=90.
        fields["low"].iloc[132]=90.
        weights=pd.DataFrame({"sh600000":[.20]*130+[0.]*(len(dates)-130)},index=dates)
        why=pd.DataFrame({"sh600000":["测试目标"]*len(dates)},index=dates)
        cfg={"delay":0,"rebalance":1,"strict":1,"bps":3,"slip":3}
        book,tables=simulate(fields,weights,why,"stock-trend",dates[130],dates[134],cfg)
        self.assertEqual(tables["未成交与缩量"].date.to_list(),[dates[131],dates[132]])
        self.assertEqual(tables["模拟成交"].date.to_list(),[dates[130],dates[133]])
        self.assertEqual(book.loc[dates[131],"missing_mark"],1)
        self.assertEqual(book.loc[dates[131],"nav"],book.loc[dates[130],"nav"])

    def test_pool_allowlist_and_integer_parameter(self):
        for payload in [{"pool":["sz002371","bad"]},{"pool":["sz002371","sz002371"]},{"params":{"delay":1.5}}]:
            with self.assertRaises(ValueError):
                validate({"strategy":"stock-trend",**payload})
        r=validate({"strategy":"stock-trend","pool":["sz002371","sh600519"]})
        self.assertEqual(r["pool"],["sh600519","sz002371"])


if __name__=="__main__":
    unittest.main()
