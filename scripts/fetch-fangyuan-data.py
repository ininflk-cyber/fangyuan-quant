"""Refresh the dated exchange directory and freeze public historical study inputs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime
import gzip
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
PORTFOLIO = ROOT / "research/portfolio-data"
PROTOCOL = json.loads((ROOT / "research/portfolio-protocol.json").read_text(encoding="utf-8"))
SSE = "https://query.sse.com.cn/sseQuery/commonQuery.do"
SZSE = "https://www.szse.cn/api/report/ShowReport"
TENCENT = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


def download(url, query, referer):
    req = Request(url + "?" + urlencode(query), headers={"Referer": referer, "User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=24) as response:
        return response.read()


def save_json(path, item):
    path.write_text(json.dumps(item, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def hash_bytes(data):
    return hashlib.sha256(data).hexdigest()


def shanghai_time():
    # Python's standard offset is sufficient since the project only uses contemporary China dates.
    from datetime import timedelta, timezone
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def directory():
    rows, sources = [], []
    for cat, board in [("1", "主板"), ("8", "科创板")]:
        number, captured, total = 1, [], None
        while total is None or len(captured) < total:
            args = {"sqlId": "COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L", "STOCK_TYPE": cat,
                    "REG_PROVINCE": "", "CSRC_CODE": "", "STOCK_CODE": "", "isPagination": "true",
                    "pageHelp.pageSize": 100, "pageHelp.pageNo": number, "pageHelp.beginPage": number,
                    "pageHelp.endPage": number, "pageHelp.cacheSize": 1}
            raw = download(SSE, args, "https://www.sse.com.cn/")
            page = json.loads(raw)["pageHelp"]
            total = int(page["total"])
            data = page["data"]
            if not data or number > 100:
                raise ValueError(f"上交所 {board} 目录分页不完整")
            captured.extend(data)
            sources.append({"exchange":"sh", "board":board, "page":number, "sha256":hash_bytes(raw)})
            number += 1
        if len(captured) != total or len({r["A_STOCK_CODE"] for r in captured}) != total:
            raise ValueError(f"上交所 {board} 目录分页重复或总数不一致")
        for row in captured:
            if re.fullmatch(r"(60|68)\d{4}", row["A_STOCK_CODE"]) and row["DELIST_DATE"] == "-":
                day = row["LIST_DATE"]
                rows.append(["sh" + row["A_STOCK_CODE"], row["SEC_NAME_CN"], board,
                             f"{day[:4]}-{day[4:6]}-{day[6:]}", row["CSRC_CODE_DESC"]])

    raw = download(SZSE, {"SHOWTYPE":"xlsx", "CATALOGID":"1110", "TABKEY":"tab1"}, "https://www.szse.cn/")
    sources.append({"exchange":"sz", "sha256":hash_bytes(raw)})
    with ZipFile(BytesIO(raw)) as book:
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    for record in sheet.findall("s:sheetData/s:row", ns)[1:]:
        cells = {re.sub(r"\d+$","",cell.attrib["r"]): "".join(t.text or "" for t in cell.findall(".//s:t", ns))
                 for cell in record}
        code = cells.get("E", "")
        if re.fullmatch(r"(00|30)\d{4}", code):
            rows.append(["sz" + code, cells["F"], cells["A"], cells["G"], cells.get("R","")])
    if len({row[0] for row in rows}) != len(rows) or not 4500 <= len(rows) <= 8000:
        raise ValueError(f"沪深 A 股目录校验失败，共 {len(rows)} 条")
    save_json(ROOT / "lib/security-directory.json", {"retrieved":shanghai_time(), "sources":sources,
              "rows":sorted(rows)})
    print("directory", len(rows), flush=True)


def sina_data(symbol, mode):
    import akshare as ak
    frame = ak.stock_zh_a_daily_sina(symbol=symbol, start_date="20190101",
                                   end_date=PROTOCOL["dataEnd"].replace("-",""), adjust=mode)
    keys = ["open","close","high","low","volume","amount"]
    frame = frame[["date",*keys]].sort_values("date")
    if len(frame) < 800 or frame.date.duplicated().any():
        raise ValueError(f"{symbol} 日线覆盖不足或存在重复")
    rows = {str(v[0]):list(v[1:]) for v in frame.itertuples(index=False,name=None)}
    return rows, hash_bytes(frame.to_csv(index=False,lineterminator="\n").encode())


def portfolio():
    import akshare as ak
    names = {row[0]:row[1] for row in json.loads((ROOT / "lib/security-directory.json").read_text(encoding="utf-8"))["rows"]}
    def pair(symbol):
        raw, raw_hash = sina_data(symbol, "")
        adjusted, adj_hash = sina_data(symbol, "hfq")
        if raw.keys() != adjusted.keys() or sorted(raw)[-1] < PROTOCOL["sample"]["observation"][1]:
            raise ValueError(f"{symbol} 原始行情与复权行情日期未对齐")
        print(symbol, len(raw), flush=True)
        rows = [(symbol, date, *raw[date],
                 adjusted[date][0], adjusted[date][1])
                for date in sorted(raw)]
        return rows, {"symbol":symbol,"name":names.get(symbol,symbol),"rawSha256":raw_hash,"adjustedSha256":adj_hash,
                      "rows":len(rows),"first":min(raw),"last":max(raw)}

    # AKShare's V8 decoder initializes process-global state on Windows.
    items = [pair(symbol) for symbol in PROTOCOL["universe"]["stock"]]
    csv_buffer = StringIO(newline="")
    writer = csv.writer(csv_buffer, lineterminator="\n")
    writer.writerow(["symbol","date","open","close","high","low","volume","amount","adjopen","adjclose"])
    for rows, _ in items:
        writer.writerows(rows)
    out = gzip.compress(csv_buffer.getvalue().encode(),mtime=0)
    PORTFOLIO.mkdir(exist_ok=True)
    (PORTFOLIO / "ashares.csv.gz").write_bytes(out)
    save_json(PORTFOLIO / "manifest.json", {"source":"AKShare 新浪未复权及后复权日线","akshare":ak.__version__,"retrieved":shanghai_time(),
              "sha256":hash_bytes(out), "symbols":[item for _,item in items]})
    calendar()


def calendar():
    from collections import Counter
    with (ROOT / "research/lessons/CTA期货策略/data/calendar.csv").open(encoding="utf-8-sig") as stream:
        early = {row["date"] for row in csv.DictReader(stream)}
    max_day = max(early)
    recent = Counter()
    payload = json.loads((ROOT / "lib/expanded-snapshots.json").read_text(encoding="utf-8"))
    for entry in payload["rows"]:
        snapshot = json.loads((ROOT / "public/seed" / (entry["symbol"]+".json")).read_text(encoding="utf-8"))
        recent.update(row["date"] for row in snapshot["bars"] if row["date"]>max_day)
    days = early | {day for day,n in recent.items() if n>=2}
    save_json(ROOT / "lib/market-calendar.json", {"dates":sorted(days),
              "source":"期货交易所历史参考日历及两只以上 A 股日线的共同观察日"})
    print("calendar", min(days), max(days), len(days), flush=True)


def seeds():
    current = json.loads((ROOT / "lib/catalog.json").read_text(encoding="utf-8"))
    known = {row["symbol"] for row in current}
    extra = ["sz002371","sz000028","sh600845","sz002050","sh600011","sh601006",
             "sh600886","sh601985","sz000009","sz000021","sz000063","sz002415","sh600000","sz000423"]
    def one(symbol):
        if symbol in known:
            return None
        all_bars, hashes, name = {}, [], symbol
        for start,end in [("2020-01-01","2022-01-01"),("2022-01-01","2024-01-01"),
                          ("2024-01-01","2026-01-01"),("2026-01-01",PROTOCOL["dataEnd"])]:
            raw = download(TENCENT,{"param":f"{symbol},day,{start},{end},640,hfq"},"https://gu.qq.com/")
            data = json.loads(raw.decode("utf-8",errors="replace"))["data"][symbol]
            hashes.append(hash_bytes(raw))
            for day,op,cl,hi,lo,volume,*_ in data["hfqday"]:
                if start <= day <= end:
                    all_bars[day] = dict(date=day,open=float(op),close=float(cl),high=float(hi),low=float(lo),volume=float(volume))
            label = data.get("qt", {}).get(symbol, [None, symbol])[1]
            if label and "\ufffd" not in label:
                name = label
        bars = [all_bars[day] for day in sorted(all_bars)]
        if len(bars)<800 or bars[-1]["date"]!=PROTOCOL["dataEnd"]:
            raise ValueError(f"{symbol} 腾讯研究快照覆盖不足")
        return {"symbol":symbol,"name":name,"bars":bars}, {
            "symbol":symbol,"name":name,"rows":len(bars),"start":bars[0]["date"],"end":bars[-1]["date"],
            "close":bars[-1]["close"], "change":bars[-1]["close"]/bars[-2]["close"]-1, "hashes":hashes}
    with ThreadPoolExecutor(max_workers=3) as pool:
        items = [r for r in pool.map(one, extra) if r]
    for payload, _ in items:
        save_json(ROOT / "public/seed" / f"{payload['symbol']}.json", payload)
    save_json(ROOT / "lib/expanded-snapshots.json", {"retrieved":shanghai_time(),"rows":[row for _,row in items]})
    print("new snapshots", len(items), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=("directory","portfolio","seeds","calendar"))
    {"directory": directory,"portfolio": portfolio,"seeds": seeds,"calendar":calendar}[parser.parse_args().scope]()
