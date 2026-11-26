"""Exercise new local routes in the migration QA state only."""
import argparse
import csv
from http.cookiejar import CookieJar
import io
import json
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request

ROOT = Path(__file__).resolve().parents[1]


def verify(port, online):
    base=f"http://127.0.0.1:{port}"
    primary=build_opener(ProxyHandler({}))
    alternate=build_opener(ProxyHandler({}),HTTPCookieProcessor(CookieJar()))

    def call(path, data=None, client=primary, expected=200, raw=False):
        req=Request(base+path,data=json.dumps(data).encode() if data is not None else None,
                    headers={"Content-Type":"application/json"})
        try:
            with client.open(req,timeout=80) as result:
                status, content=result.status,result.read()
        except HTTPError as error:
            status,content=error.code,error.read()
        assert status==expected,(path,status,content[:300])
        return content if raw else json.loads(content)

    def run(cfg):
        job=call("/api/research/runs",cfg)
        deadline=monotonic()+75
        while monotonic()<deadline:
            result=call("/api/research/runs/"+job["id"])
            state=result["result"]["status"]
            if state=="completed":
                return result
            if state=="failed":
                raise AssertionError(result)
            sleep(.6)
        raise AssertionError("回测任务未结束")

    assert call("/api/experiments/legacy-ma-qa")["dataset_version"]=="fixture-v0"
    assert "方圆量化".encode() in call("/",raw=True)
    t=monotonic()
    first=call("/api/data/universe")
    directory_ms=round((monotonic()-t)*1000)
    assert first["stats"]["directory"]>5000 and len(first["rows"])==20
    t=monotonic()
    new=call("/api/data/universe?q=002371&exchange=sz")
    filter_ms=round((monotonic()-t)*1000)
    assert len(new["rows"])==1
    assert new["rows"][0]["name"]=="北方华创" and new["rows"][0]["portfolioReady"]
    assert call("/api/data/universe?q=002371&exchange=sh")["total"]==0
    seed=json.loads((ROOT/"public/seed/sz002371.json").read_text(encoding="utf-8"))
    stored=call("/api/data/import",{**seed,"source":"project"})
    assert call("/api/data?symbol=sz002371")["meta"]["version"]==stored["version"]
    by_name=urlencode({"q":"北方华创","state":"stored"})
    assert call("/api/data/universe?"+by_name)["rows"][0]["status"]=="stored"
    bad = [{**bar} for bar in seed["bars"][:5]]
    bad[0]["date"]="2024-01-06"
    call("/api/data/import",{**seed,"bars":bad},expected=400)
    assert call("/api/data?symbol=sz002371")["meta"]["version"]==stored["version"]
    quote=call("/api/data/quote?symbol=sz002371")
    assert quote["mode"] in ("最近收盘","延迟","历史快照") and quote["marketAt"] and quote["retrievedAt"]
    assert len(call("/api/research/portfolio-study")["tables"]["候选判断"])==2
    comparisons={}
    for strategy,params in [("stock-trend",{"rebalance":15}),("etf-momentum",{"lookback":42})]:
        old=run({"strategy":strategy})
        new=run({"strategy":strategy,"params":params})
        r1,r2=old["result"],new["result"]
        assert r1["metrics"]["endNav"]!=r2["metrics"]["endNav"]
        assert r1["dataset"]["pool"]==r2["dataset"]["pool"]
        report=call("/api/research/runs/"+new["id"]+"/export?"+urlencode({"section":"模拟成交"}),raw=True)
        orders=list(csv.DictReader(io.StringIO(report.decode("utf-8-sig"))))
        assert len(orders)==r2["metrics"]["count"] and all(x["signal_date"]<x["date"] for x in orders)
        comparisons[strategy]={"first":r1["metrics"]["endNav"],"changed":r2["metrics"]["endNav"],"trades":len(orders)}

    queued=call("/api/data/jobs",{"symbols":["sz001979","sh600919"]})
    call("/signin-with-chatgpt",client=alternate,raw=True)
    assert "不属于" in call("/api/data/jobs/"+queued["id"],client=alternate,expected=400)["error"]
    assert "不属于" in call("/api/research/runs/"+old["id"],client=alternate,expected=400)["error"]
    if online:
        path="/api/data/jobs/"+queued["id"]+"/step"
        mid=call(path,{})
        assert mid["done"]==1
        assert call("/api/data/jobs")["done"]==1
        end=call(path,{})
        assert end["done"]==2 and any(x["status"]=="success" for x in end["items"]),end
        queued=end
        for item in end["items"]:
            if item["status"]=="success":
                code=item["symbol"]
                assert call("/api/data?symbol="+code)["meta"]["rows"]>300
    final=call("/api/data/universe")["stats"]
    return {"catalog":final,"directoryMillis":directory_ms,"filterMillis":filter_ms,
            "quote":quote,"parameterReplay":comparisons,"batch":queued,"ownerIsolation":True}


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port",type=int,required=True)
    cli.add_argument("--online",action="store_true")
    a=cli.parse_args()
    print(json.dumps(verify(a.port,a.online),ensure_ascii=False,indent=2))
