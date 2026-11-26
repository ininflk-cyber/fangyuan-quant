"""Read-only API validation after loading archive fixtures into an isolated local D1."""
from argparse import ArgumentParser
from http.cookiejar import CookieJar
import json
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, ProxyHandler, build_opener


def fixture():
    # Identical timestamps exercise the id tie-breaker at every page boundary.
    return """WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i+1 FROM n WHERE i<64)
    INSERT OR IGNORE INTO experiments(id,owner_id,kind,name,symbol,config,result,artifact,dataset_version,created_at)
    SELECT printf('archive-qa-%02d',i),'local_researcher','backtest','档案分页验收','sh600519','{}',
      '{"metrics":{"totalReturn":0.01,"maxDrawdown":0.02},"curve":[1,2,3]}','{}','qa','2025-01-01T00:00:00.000Z' FROM n;"""


def verify(port):
    url = f"http://127.0.0.1:{port}"
    primary = build_opener(ProxyHandler({}))
    other = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))

    def fetch(args, client=primary):
        with client.open(url + "/api/experiments/archive?" + urlencode(args),timeout=20) as response:
            return json.load(response)

    args = {"q":"档案分页验收", "kind":"backtest"}
    ids, cursor = [], {}
    for expected in [20,20,20,5]:
        page = fetch({**args,**cursor})
        assert len(page["rows"]) == expected
        assert all("curve" not in row["result"] for row in page["rows"])
        ids.extend(row["id"] for row in page["rows"])
        cursor = page["next"]
    assert cursor is None and len(set(ids)) == 65 and ids == sorted(ids,reverse=True)
    assert fetch({"q":"ARCHIVE-QA-00"})["rows"][0]["id"] == "archive-qa-00"
    assert not fetch({**args,"kind":"model"})["rows"]
    with other.open(url + "/signin-with-chatgpt") as response:
        response.read()
    assert not fetch(args,other)["rows"]
    print("65 records, 4 pages, stable ties, case-insensitive id search, type filter, owner isolation passed")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--fixture",action="store_true")
    group.add_argument("--port",type=int)
    options = parser.parse_args()
    if options.fixture:
        print(fixture())
    else:
        verify(options.port)
