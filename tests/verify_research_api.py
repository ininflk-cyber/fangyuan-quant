"""Check the live local routes against an isolated database containing the V0 fixture."""
import argparse
from collections import Counter
import csv
import http.cookiejar
import io
import json
import math
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
BASELINES = {
    "trend": "时序基线",
    "cross": "截面动量基线",
    "options": "期权持续卖方基线",
    "macro": "宏观_等权",
    "blend": "组合_固定三等分",
}


def verify(port):
    base = f"http://127.0.0.1:{port}"
    anonymous = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    alternate = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                           urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(path, body=None, operator=anonymous, expected=200):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with operator.open(req, timeout=20) as reply:
                status, contents = reply.status, reply.read().decode("utf-8-sig")
        except urllib.error.HTTPError as error:
            status, contents = error.code, error.read().decode("utf-8")
        assert status == expected, (path, status, contents[:500])
        return contents

    def get(path, body=None, operator=anonymous, expected=200):
        return json.loads(call("/api/" + path, body, operator, expected))

    def start(strategy, **choices):
        return get("research/runs", {"strategy": strategy, **choices})["id"]

    def complete(run, terminal="completed"):
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline:
            info = get("research/runs/" + run)
            result = info["result"]
            if result["status"] in ("completed", "failed"):
                assert result["status"] == terminal, result
                return info
            time.sleep(.4)
        raise AssertionError(f"实验 {run} 未执行完")

    def details(run, section):
        query = urllib.parse.urlencode({"section": section})
        path = f"/api/research/runs/{run}/export?{query}"
        return list(csv.DictReader(io.StringIO(call(path))))

    fixture = get("experiments/legacy-ma-qa")
    assert fixture["dataset_version"] == "fixture-v0" and fixture["result"]["metrics"]
    assert get("research/catalog")["mode"] == "local"
    study = get("research/factors")
    assert study["nFamilies"] == 4 and len(study["tables"]["判断"]) == 4
    for id_, state in (("bad-strategy", {}), ("trend", {"params": {"unknown": 1}})):
        get("research/runs", {"strategy": id_, **state}, expected=400)

    runs = {kind: start(kind) for kind in BASELINES}
    repr_path = ROOT / "research/evidence/reproduction-audited.json"
    replay = {row["版本"]: row["重跑"] for row in json.loads(repr_path.read_text(encoding="utf-8"))["核对"]}
    verified = {}
    for kind, expected_name in BASELINES.items():
        run = runs[kind]
        exp = complete(run)
        result = exp["result"]
        assert len(result["dataset"]["version"]) == 64 and result["curve"] and result["benchmark"]
        summary = result["metrics"]
        expected = replay[expected_name]
        for key, label in [("endNav", "期末净值"), ("maxDrawdown", "最大回撤"),
                           ("totalCost", "累计费用元"), ("count", "成交或调仓数")]:
            assert math.isclose(summary[key], expected[label], abs_tol=1e-8), (kind, key, summary, expected)
        assert "artifact" not in get("experiments/" + run)
        first = get(f"research/runs/{run}/details?section=" + urllib.parse.quote("日度账本"))
        second = get(f"research/runs/{run}/details?page=1&section=" + urllib.parse.quote("日度账本"))
        assert len(first["data"]) == 100 and first["data"][-1]["date"] < second["data"][0]["date"]
        table = details(run, "日度账本")
        assert len(table) == summary["days"]
        assert math.isclose(sum(float(row["cost"]) for row in table), summary["totalCost"], abs_tol=1e-6)
        verified[kind] = {"id": run, "endNav": summary["endNav"], "cost": summary["totalCost"],
                          "maxDrawdown": summary["maxDrawdown"], "count": summary["count"]}

    for kind in ("trend", "cross"):
        fills = details(runs[kind], "成交")
        rolls = details(runs[kind], "换月成交")
        assert len(fills) == verified[kind]["count"] and rolls
        assert all(row["signal_date"] < row["date"] for row in fills)
        counts = Counter((row["date"], row["product"]) for row in rolls)
        assert max(counts.values()) == 2
    legs = details(runs["options"], "期权四腿成交")
    hedges = details(runs["options"], "期货对冲成交")
    risk = details(runs["options"], "对冲与风险账本")
    assert legs and hedges and all(row["signal_date"] < row["date"] for row in legs + hedges)
    assert all(value % 4 == 0 for value in Counter((r["date"], r["reason"]) for r in legs).values())
    assert math.isclose(sum(float(r["cost"]) for r in legs+hedges), verified["options"]["cost"], abs_tol=1e-8)
    assert math.isclose(sum(float(r["hedge_cost"]) for r in risk),
                        sum(float(r["cost"]) for r in hedges), abs_tol=1e-8)
    verified["options"]["hedgeCount"] = len(hedges)
    verified["options"]["hedgeCost"] = sum(float(r["cost"]) for r in hedges)
    assert len(details(runs["options"], "跳空与波动情景")) == 9
    etf = details(runs["macro"], "资产成交")
    assert etf and all(row["signal_date"] < row["date"] for row in etf)
    aligned = details(runs["blend"], "共同估值日子策略收益")
    missing = details(runs["blend"], "估值缺口")
    assert len(aligned) == 440 and missing[0]["date"].startswith("2025-10-24")
    changed = complete(start("macro", params={"bps": 20}))
    m = changed["result"]["metrics"]
    assert changed["config"]["params"]["bps"] == 20
    assert m["totalCost"] > 1.9 * verified["macro"]["cost"] and m["endNav"] < verified["macro"]["endNav"]
    verified["recalculation"] = {"id": changed["id"], "bps": 20, "cost": m["totalCost"], "endNav": m["endNav"]}
    failure = complete(start("trend", start="2024-01-06", end="2024-01-06"), "failed")
    assert "观察区间" in failure["result"]["message"]
    assert any(e["id"] == failure["id"] and e["result"]["status"] == "failed" for e in get("experiments"))

    # The built-in mock sign-in uses a different stable ID. It requires no personal account.
    call("/signin-with-chatgpt", operator=alternate)
    seen = {exp["id"] for exp in get("experiments", operator=alternate)}
    assert not set(runs.values()).intersection(seen) and fixture["id"] not in seen
    for path in ["research/runs/" + runs["trend"], "experiments/legacy-ma-qa", "experiments/" + runs["trend"],
                 "research/runs/" + runs["trend"] + "/details?section=" + urllib.parse.quote("成交"),
                 "research/runs/" + runs["trend"] + "/export?section=" + urllib.parse.quote("成交")]:
        assert "不属于" in get(path, operator=alternate, expected=400)["error"]
    own = get("research/runs", {"strategy": "macro", "start": "2025-01-02", "end": "2025-02-01"}, alternate)["id"]
    assert "不属于" in get("research/runs/" + own, expected=400)["error"]
    verified["legacy"] = fixture["id"]
    verified["ownerIsolation"] = True
    return verified


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    opts = parser.parse_args()
    print(json.dumps(verify(opts.port), ensure_ascii=False, indent=2))
