"""Small loopback-only job executor for the local workbench."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import csv
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import BoundedSemaphore, Lock
from urllib.parse import parse_qs, urlsplit

from backtests import ALL_FILES, build, records, validate
from portfolio import KINDS as PORTFOLIOS, paths as portfolio_paths

PAGE_SIZE = 100
RUN_PATH = re.compile(r"/runs/([0-9a-f-]{36})(?:/(details|export))?")
MARKET_LOCK = Lock()


def history(query):
    from datetime import date, timedelta, timezone, datetime
    args = parse_qs(query)
    symbol, start, end = (args.get(key,[""])[0] for key in ("symbol","start","end"))
    if not re.fullmatch(r"(?:sh|sz)\d{6}",symbol):
        raise ValueError("股票代码格式错误")
    left,right = date.fromisoformat(start),date.fromisoformat(end)
    today = datetime.now(timezone(timedelta(hours=8))).date()
    if not date(2010,1,1)<=left<=right<=today:
        raise ValueError("日期超出支持范围")
    try:
        import akshare as ak
    except ImportError:
        raise ValueError("本机新浪日线需要安装 AKShare")
    with MARKET_LOCK:
        frame = ak.stock_zh_a_daily_sina(symbol=symbol,start_date=left.strftime("%Y%m%d"),
                                         end_date=right.strftime("%Y%m%d"),adjust="hfq")
    frame = frame[["date","open","close","high","low","volume"]].copy()
    frame["date"] = frame.date.astype(str)
    frame = frame[frame.date < str(today)]
    return {"bars":records(frame),"source":"AKShare 新浪日线 · 后复权"}


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def input_stats():
    paths = {*ALL_FILES, *(path for kind in PORTFOLIOS for path in portfolio_paths(kind))}
    return {p: (p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None for p in paths}


@contextmanager
def state_lease(path):
    """Each state directory has a single writer process, even with launches on different ports."""
    with path.open("a+b") as lease:
        lease.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lease.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


class Runs:
    def __init__(self, path):
        self.path = path
        self.queue = BoundedSemaphore(8)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.statistics = input_stats()
        with self.db() as db, db:
            db.execute("PRAGMA journal_mode=WAL").fetchone()
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, progress INTEGER NOT NULL,
                    message TEXT NOT NULL, result TEXT
                );
                CREATE TABLE IF NOT EXISTS pages (
                    run_id TEXT NOT NULL, section TEXT NOT NULL, number INTEGER NOT NULL,
                    rows TEXT NOT NULL, PRIMARY KEY (run_id, section, number)
                );
            """)
            db.execute("UPDATE runs SET status='failed', message=? WHERE status IN ('queued','running')",
                       ("上一次本机研究服务在运行结束前退出，请重新提交。",))

    def db(self):
        return closing(sqlite3.connect(self.path, timeout=15))

    def status(self, run_id):
        with self.db() as db:
            row = db.execute("SELECT status,progress,message,result FROM runs WHERE id=?", (run_id,)).fetchone()
        if row:
            state, progress, message, result = row
            return {"status": state, "progress": progress, "message": message,
                    "result": json.loads(result) if result else None}
        return None

    def submit(self, run_id, body):
        config = validate(body)
        if not self.queue.acquire(blocking=False):
            raise ValueError("本机回测队列已满，请等待已有实验完成")
        try:
            with self.db() as db, db:
                added = db.execute("INSERT OR IGNORE INTO runs VALUES(?, 'queued', 0, ?, NULL)",
                                   (run_id, "等待本机执行器")).rowcount
            if added:
                self.pool.submit(self.execute, run_id, config)
            else:
                self.queue.release()
        except Exception:
            self.queue.release()
            raise
        # A job can already be running, so report the persisted state.
        return self.status(run_id)

    def progress(self, run_id, amount, message):
        with self.db() as db, db:
            db.execute("UPDATE runs SET status='running',progress=?,message=? WHERE id=?",
                       (amount, message, run_id))

    def execute(self, run_id, config):
        try:
            if input_stats() != self.statistics:
                raise ValueError("行情文件在服务启动后发生变化。请重启研究服务载入新版本。")
            self.progress(run_id, 5, "打开已存储的行情")
            result, data = build(config, lambda amount, message: self.progress(run_id, amount, message))
            if input_stats() != self.statistics:
                raise ValueError("回测期间行情文件被修改。请重启后用固定数据重跑。")
            sections = []
            with self.db() as db, db:
                for name, frame in data.items():
                    count = len(frame)
                    size = (count + PAGE_SIZE - 1) // PAGE_SIZE
                    sections.append({"name": name, "rows": count, "pages": size, "columns": list(frame.columns)})
                    for page in range(size):
                        part = frame.iloc[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
                        db.execute("INSERT INTO pages VALUES (?,?,?,?)", (run_id, name, page, encode(records(part))))
                result["sections"] = sections
                db.execute("UPDATE runs SET status='completed',progress=100,message=?,result=? WHERE id=?",
                           ("回测完成", encode(result), run_id))
        except Exception as exc:
            message = str(exc) if isinstance(exc, ValueError) else "本机计算失败，请查看启动终端中的错误类型。"
            print(f"{run_id} {type(exc).__name__}: {exc}", flush=True)
            with self.db() as db, db:
                db.execute("UPDATE runs SET status='failed',message=? WHERE id=?", (message[:420], run_id))
        finally:
            self.queue.release()

    def detail(self, run_id, section, page):
        with self.db() as db:
            row = db.execute("SELECT rows FROM pages WHERE run_id=? AND section=? AND number=?",
                             (run_id, section, page)).fetchone()
        return json.loads(row[0]) if row else []

    def csv_parts(self, run_id, section, columns):
        buf = io.StringIO(newline="")
        writer = csv.writer(buf)
        writer.writerow(columns)
        yield ("\ufeff" + buf.getvalue()).encode("utf-8")
        with self.db() as db:
            pages = db.execute("SELECT rows FROM pages WHERE run_id=? AND section=? ORDER BY number",
                               (run_id, section))
            for row, in pages:
                buf.seek(0)
                buf.truncate()
                writer.writerows([[values.get(col) for col in columns] for values in json.loads(row)])
                yield buf.getvalue().encode("utf-8")


def handler_for(runs, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def respond(self, status, payload):
            content = encode(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", len(content))
            self.end_headers()
            self.wfile.write(content)

        def authorized(self):
            if hmac.compare_digest(self.headers.get("Authorization", "").encode(), f"Bearer {token}".encode()):
                return True
            self.respond(403, {"error": "研究服务认证失败"})
            return False

        def do_POST(self):
            if not self.authorized():
                return
            match = RUN_PATH.fullmatch(self.path)
            if match is None or match[2] is not None:
                return self.respond(404, {"error": "未知研究接口"})
            try:
                count = int(self.headers.get("Content-Length", 0))
                if not 0 < count <= 16000:
                    raise ValueError("无效回测请求大小")
                body = json.loads(self.rfile.read(count))
                return self.respond(200, runs.submit(match[1], body))
            except ValueError as exc:
                return self.respond(400, {"error": str(exc)})

        def do_GET(self):
            if not self.authorized():
                return
            url = urlsplit(self.path)
            if url.path == "/market/history":
                try:
                    return self.respond(200, history(url.query))
                except Exception as exc:
                    message = str(exc) if isinstance(exc,ValueError) else "AKShare 新浪日线暂不可用"
                    return self.respond(400, {"error":message[:300]})
            match = RUN_PATH.fullmatch(url.path)
            if not match:
                return self.respond(404, {"error": "未知研究接口"})
            run_id, operation = match.groups()
            status = runs.status(run_id)
            if not status:
                if operation:
                    return self.respond(404, {"error": "本机明细已移走或尚未生成"})
                return self.respond(200, {"status": "missing", "progress": 0, "message": "本机找不到该任务"})
            if operation is None:
                return self.respond(200, status)
            if status["status"] != "completed":
                return self.respond(409, {"error": "本机明细尚未生成"})
            args = parse_qs(url.query)
            section = args.get("section", [""])[0]
            descriptor = next((s for s in status["result"]["sections"] if s["name"] == section), None)
            if descriptor is None:
                return self.respond(400, {"error": "未知明细类型"})
            if operation == "details":
                page = args.get("page", ["0"])[0]
                if not re.fullmatch(r"\d{1,5}", page) or int(page) >= max(1, descriptor["pages"]):
                    return self.respond(400, {"error": "明细分页超出范围"})
                return self.respond(200, {**descriptor, "page": int(page), "data": runs.detail(run_id, section, int(page))})
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.end_headers()
            try:
                for chunk in runs.csv_parts(run_id, section, descriptor["columns"]):
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--port", default=0, type=int)
    args = parser.parse_args()
    token = os.environ.get("QUANT_RESEARCH_TOKEN")
    if not token or len(token) < 32:
        raise SystemExit("请使用 scripts/local-start.mjs 提供本地研究服务凭证")
    args.state.mkdir(parents=True, exist_ok=True)
    with state_lease(args.state / "service.lock"):
        runs = Runs(args.state / "runs.sqlite")
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(runs, token)) as server:
            print(f"QINGLAN_RESEARCH_PORT={server.server_port}", flush=True)
            server.serve_forever()


if __name__ == "__main__":
    main()
