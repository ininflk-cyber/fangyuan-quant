"""Focused regressions for execution order, accounting, and sample boundaries."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

WORKBENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WORKBENCH / "research"))
from backtests import dataset, synthetic_gaps, validate
from factors import score
from sources import cta, lesson, market, shared_returns
from study import forward_labels


class ResearchRegressions(unittest.TestCase):
    def test_cta_roll_is_atomic_and_open_pnl_and_fee_reconcile(self):
        dates = pd.bdate_range("2025-03-03", periods=4)
        old, new = "CU202506", "CU202507"

        def bar(op, mark, month):
            return cta.Bar(op, 120, 90, mark, 500000, 4000, pd.Timestamp(month))

        quotes = [
            {old: bar(100, 100, "2025-06-01")},
            {old: bar(101, 103, "2025-06-01"), new: bar(111, 111, "2025-07-01")},
            {old: bar(105, np.nan, "2025-06-01"), new: bar(np.nan, 112, "2025-07-01")},
            {old: bar(106, 107, "2025-06-01"), new: bar(112, 114, "2025-07-01")},
        ]
        groups = [[q] + [{} for _ in cta.PRODUCTS[1:]] for q in quotes]
        chosen = pd.DataFrame("", index=dates, columns=cta.PRODUCTS)
        chosen["CU"] = [old, new, new, new]
        mkt = cta.Market(dates, groups, chosen, None, None, None, None, None, None)
        weights = pd.DataFrame(0., index=dates, columns=cta.PRODUCTS)
        weights["CU"] = .1
        book, detail = cta.simulate(mkt, weights, dates[1], dates[3], audit=True)
        orders = detail["成交"]
        self.assertTrue((orders.signal_date < orders.date).all())
        self.assertEqual(orders.loc[orders.date == dates[3], "contract"].tolist(), [old, new])
        self.assertEqual(detail["受阻"].date.tolist(), [dates[2]])
        self.assertEqual(book.loc[dates[2], "missing_mark"], 1)
        self.assertEqual(detail["持仓"].loc[lambda d: d.date == dates[2], "contract"].item(), old)
        n = int(orders.iloc[0].lots)
        rolled = int(orders.iloc[-1].lots)
        np.testing.assert_allclose(book.pnl, [n*5*2, n*5*2, n*5*(106-105) + rolled*5*(114-112)])
        np.testing.assert_allclose(orders.cost, orders.lots.abs() * orders.open_price * 5 * .0003)
        np.testing.assert_allclose(book.nav, 1 + (book.pnl - book.cost).cumsum() / cta.CAPITAL)

    def test_delay_uses_an_older_signal(self):
        m = market()
        name = cta.PRODUCTS[0]
        dates = m.dates
        score_panel = pd.DataFrame(0., index=dates, columns=cta.PRODUCTS)
        score_panel[name] = .05
        score_panel[name] = score_panel[name].where(dates < "2025-01-01", 0.)
        start = dates[dates.searchsorted("2025-01-01") + 1]
        _, ordinary = cta.simulate(m, score_panel, start, start, audit=True)
        _, delayed = cta.simulate(m, score_panel, start, start, audit=True, signal_delay=1)
        self.assertEqual(len(ordinary["成交"]), 0)
        signal = delayed["成交"].signal_date.item()
        self.assertEqual(dates.get_loc(start) - dates.get_loc(signal), 2)

    def test_option_and_hedge_cash_and_missing_quotes(self):
        dates = pd.bdate_range("2025-01-02", periods=13)
        past = pd.DataFrame({
            "open": [100.,120.,20.,25.], "settle": [102.,124.,21.,28.],
            "exchange_delta": [.6,-.35,-.2,.1], "volume": [10000]*4,
            "strike":[80000,80000,75000,85000], "cp":["C","P","P","C"],
        }, index=["C", "P", "L", "U"])
        option_days = {d: past.copy() for d in dates}
        option_days[dates[6]] = past.drop("L")
        option_days[dates[10]] = past.drop("U")
        future_days = {d: pd.DataFrame({"open": [81000.], "settle": [81200.]}, index=["CU"]) for d in dates}
        future_days[dates[6]] = future_days[dates[6]].iloc[:0]
        future_days[dates[7]] = pd.DataFrame({"open": [81400.], "settle": [81600.]}, index=["CU"])
        def proposal(day, *_):
            if day != dates[4]:
                return None
            return {"future":"CU", "expiry":dates[-1]+pd.Timedelta(days=50), "qty":20,
                    "legs":[("C",-1),("P",-1),("L",1),("U",1)], "iv":.35, "forecast":.20, "maxloss":2000}
        with patch.object(lesson, "select_package", side_effect=proposal):
            book, trades, _, detail = lesson.option_backtest((dates, option_days, future_days, None),
                                                            start=str(dates[5].date()), audit=True)
        self.assertEqual(trades.groupby("date").size().to_dict(), {dates[5]: 4, dates[11]: 4})
        h = detail["期货对冲成交"]
        # The old engine's margin cap reduces the intended 20 option packages to 8.
        self.assertEqual(trades.lots.abs().unique().tolist(), [8])
        self.assertEqual(h.lots.tolist(), [3, -3])
        risk = detail["对冲与风险账本"].set_index("date")
        self.assertEqual(risk.loc[dates[5], "option_pnl"], -80)
        self.assertEqual(risk.loc[dates[5], "hedge_pnl"], 3000)
        self.assertEqual(risk.loc[dates[6], "missing_hedge"], 1)
        self.assertEqual(risk.loc[dates[6], "missing"], 1)
        self.assertEqual(risk.loc[dates[7], "hedge_pnl"], 6000)
        self.assertGreater(risk.loc[dates[5], "margin"], 0)
        self.assertAlmostEqual(h.cost.sum(), risk.hedge_cost.sum())
        self.assertAlmostEqual(trades.cost.sum(), risk.option_cost.sum())
        np.testing.assert_allclose(risk.option_pnl + risk.hedge_pnl, book.gross_pnl)
        np.testing.assert_allclose(risk.option_cost + risk.hedge_cost, book.cost)
        self.assertTrue((h.signal_date < h.date).all() and
                        (detail["期权四腿成交"].signal_date < detail["期权四腿成交"].date).all())

    def test_jump_scenario_matches_nine_original_revaluations(self):
        saved = pd.read_csv(lesson.OUT / "期权跳空情景.csv")
        fresh = synthetic_gaps()
        np.testing.assert_allclose(saved["每组情景损益元"], fresh["每组情景损益元"], atol=1e-9)

    def test_common_dates_keep_pnl_and_cash_and_costs(self):
        dates = pd.bdate_range("2025-02-03", periods=100)
        a = pd.DataFrame({"nav": 1+.001*np.arange(100)}, index=dates)
        b = a.drop(dates[20])
        c = a.copy()
        common, gaps = shared_returns(a,b,c,dates)
        self.assertEqual(gaps.index.tolist(), [dates[20]])
        self.assertAlmostEqual(common.loc[dates[21],"趋势"], a.loc[dates[21],"nav"]/a.loc[dates[19],"nav"]-1)
        book, targets, details = lesson.blend(common, "风险平价限制期权", cost=.002, option_cap=.10, audit=True)
        holdings = details["实际配置"]
        self.assertTrue((targets["期权"] <= .10).all())
        np.testing.assert_allclose(holdings.drop(columns="date").sum(axis=1), 1.)
        self.assertTrue((holdings["现金"] >= 0).all())
        trade = details["外层调仓"]
        self.assertTrue((trade.signal_date < trade.date).all())
        self.assertAlmostEqual((trade.traded * .002).sum(), book.cost.sum())

    def test_factor_signal_is_causal_and_labels_do_not_overlap(self):
        m = market()
        n = m.dates.searchsorted("2024-01-01")
        chopped = cta.Market(m.dates[:n], m.bars[:n], m.choice.iloc[:n], m.carry.iloc[:n], m.ret.iloc[:n],
                             m.chain.iloc[:n], m.vol.iloc[:n], m.cov[:n], m.quality)
        for name, variant in [("trend-strength",10), ("carry-confirm",.25),
                              ("sector-relative",20), ("liquidity",.55)]:
            pd.testing.assert_frame_equal(score(m, name, variant).iloc[:n], score(chopped, name, variant))
        labels, ends = forward_labels(m)
        self.assertTrue((ends.iloc[:-1].to_numpy() <= labels.index[1:]).all())
        self.assertTrue((ends.to_numpy() > labels.index).all())
        self.assertTrue((ends.loc[(ends < m.dates[n])] < m.dates[n]).all())

    def test_stored_baselines_and_evidence_versions(self):
        fixture = WORKBENCH / "research/evidence"
        # Every frozen input must resolve inside a standalone checkout, even after renaming the directory.
        from backtests import CATALOG, files_for
        for kind in CATALOG:
            self.assertTrue(all(p.is_file() and p.is_relative_to(WORKBENCH) for p in files_for(kind)))
        portfolios = json.loads((fixture / "portfolios.json").read_text(encoding="utf-8"))
        for kind, saved in portfolios["datasets"].items():
            self.assertEqual(dataset(kind)["version"], saved["version"])
        preserved = json.loads((fixture / "reproduction.json").read_text(encoding="utf-8"))
        compared = json.loads((fixture / "reproduction-audited.json").read_text(encoding="utf-8"))
        self.assertEqual(len(compared["核对"]), 16)
        self.assertEqual(preserved, compared)
        for row in compared["核对"]:
            self.assertTrue(all(d is None or abs(d) < 1e-6 for d in row["差异"].values()))
        self.assertEqual(compared["共同估值缺口"], ["2025-10-24"])
        evidence = json.loads((fixture / "cta-increment-v1/summary.json").read_text(encoding="utf-8"))
        self.assertEqual(evidence["data"]["version"], dataset("trend")["version"])
        self.assertEqual(evidence["status"], "历史复用观察")
        self.assertEqual(len(evidence["tables"]["判断"]), 4)
        attempts = evidence["tables"]["尝试与分期选参"]
        self.assertEqual(len(attempts), 4 * 2 * 5)
        self.assertTrue(all(r["训练标签最后结束日"] < r["评估首个交易日"] for r in attempts))
        self.assertEqual(evidence["futureValidation"]["minimumTradingDays"], 252)

    def test_parameter_allowlist(self):
        with self.assertRaises(ValueError):
            validate({"strategy": "trend", "params": {"delay": 1.5}})
        with self.assertRaises(ValueError):
            validate({"strategy": "options", "version": "baseline", "params": {"edge": 4}})
        self.assertEqual(validate({"strategy":"cross","version":"carry-confirm","params":{"variant":.5}})["params"]["variant"], .5)


if __name__ == "__main__":
    unittest.main()
