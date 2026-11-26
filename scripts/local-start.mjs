import { randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { spawn, spawnSync } from "node:child_process";
import { resolve } from "node:path";
import { parseArgs } from "node:util";

const { values } = parseArgs({ options: {
  port: { type: "string", default: "5173" },
  state: { type: "string", default: ".wrangler/state" },
  "no-research": { type: "boolean", default: false },
} });
const node = process.execPath;
const state = resolve(values.state);
const port = Number(values.port);

if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("请填写有效的本地端口");
if (Number(process.versions.node.split(".")[0]) < 22) throw new Error("请先安装 Node.js 22 或更新版本");
if (!existsSync("node_modules/vinext")) throw new Error("请在 quant-workbench 内执行 npm ci");

function run(args, capture = false) {
  const result = spawnSync(node, args, {
    stdio: capture ? "pipe" : "inherit", encoding: "utf8", windowsHide: true,
  });
  if (result.status !== 0) throw new Error(result.stderr || result.error?.message || "启动准备失败");
  return result.stdout;
}

function localDatabase() {
  const base = ["--import", "./scripts/sites-env.mjs", "./node_modules/wrangler/bin/wrangler.js",
    "d1", "execute", "DB", "--local", "--config", "dist/server/wrangler.json", "--persist-to", state];
  const sql = "SELECT name FROM sqlite_master WHERE name IN ('stocks','research_runs','market_jobs','experiments_owner_created_id')";
  const check = JSON.parse(run([...base, "--command", sql, "--json"], true));
  const tables = new Set(check.flatMap(item => (item.results || []).map(row => row.name)));
  if (!tables.has("stocks")) run([...base, "--file", "drizzle/0000_legal_siren.sql"]);
  if (!tables.has("research_runs")) run([...base, "--file", "drizzle/0001_multi_asset_runs.sql"]);
  if (!tables.has("market_jobs")) run([...base, "--file", "drizzle/0002_market_jobs.sql"]);
  if (!tables.has("experiments_owner_created_id")) run([...base, "--file", "drizzle/0003_experiment_archive_index.sql"]);
}

function readyPort(worker) {
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error("本机 Python 研究服务启动超时")), 30_000);
    let buffer = "";
    worker.stdout.setEncoding("utf8");
    worker.stdout.on("data", chunk => {
      process.stdout.write(chunk);
      buffer = (buffer + chunk).slice(-1000);
      const match = buffer.match(/QINGLAN_RESEARCH_PORT=(\d+)/);
      if (match) {
        clearTimeout(timeout);
        resolve(match[1]);
      }
    });
    worker.once("error", error => { clearTimeout(timeout); reject(error); });
    worker.once("exit", () => { clearTimeout(timeout); reject(new Error("本机研究服务未能启动")); });
  });
}

run(["scripts/run-framework.mjs", "build"]);
localDatabase();

let runner, frontend;
function close() {
  frontend?.kill();
  runner?.kill();
}
process.on("SIGINT", close);
process.on("SIGTERM", close);
process.on("exit", close);

const localEnv = { ...process.env, QUANT_LOCAL_STATE: state };
delete localEnv.QUANT_RESEARCH_URL;
delete localEnv.QUANT_RESEARCH_TOKEN;
try {
  if (!values["no-research"]) {
    const token = randomBytes(32).toString("hex");
    runner = spawn(process.env.QUANT_PYTHON || "python",
      ["-B", "-u", "research/service.py", "--state", resolve(state, "research")],
      { env: { ...localEnv, QUANT_RESEARCH_TOKEN: token, PYTHONIOENCODING: "utf-8", OPENBLAS_NUM_THREADS: "1" },
        stdio: ["ignore", "pipe", "inherit"], windowsHide: true });
    const internalPort = await readyPort(runner);
    localEnv.QUANT_RESEARCH_URL = `http://127.0.0.1:${internalPort}`;
    localEnv.QUANT_RESEARCH_TOKEN = token;
  }
  console.log(`\n方圆量化正在启动 http://127.0.0.1:${port}/\n本地状态 ${state}\n`);
  frontend = spawn(node, ["scripts/run-framework.mjs", "dev", "--port", String(port), "--strictPort", "--hostname", "127.0.0.1"],
    { env: localEnv, stdio: "inherit", windowsHide: true });
  frontend.on("error", error => { console.error(error.message); close(); process.exitCode = 1; });
  frontend.on("exit", code => { runner?.kill(); process.exitCode ||= code ?? 0; });
} catch (error) {
  close();
  console.error(`${error.message}。请检查 Python 3.11、研究依赖和本地状态目录。`);
  process.exitCode = 1;
}
