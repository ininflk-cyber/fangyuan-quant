// Emit a V0 experiment before the research migration is applied to the isolated D1.
import { readFileSync } from "node:fs";
import { backtest } from "../lib/engine.ts";

const { bars } = JSON.parse(readFileSync(new URL("../public/seed/sh600519.json", import.meta.url), "utf8"));
const config = {
  strategy: "ma", start: bars.at(-80).date, end: bars.at(-1).date, capital: 100000,
  fee: .001, slippage: .0005, short: 5, long: 15, entry: 20, exit: 10, stop: 2,
};
const result = backtest(bars, config);
const quote = value => "'" + value.replaceAll("'", "''") + "'";
const data = [
  "legacy-ma-qa", "local_researcher", "backtest", "迁移前双均线", "sh600519",
  JSON.stringify(config), JSON.stringify(result), "{}", "fixture-v0", "2026-01-01T00:00:00.000Z",
];
console.log(`INSERT INTO experiments (id,owner_id,kind,name,symbol,config,result,artifact,dataset_version,created_at) VALUES (${data.map(quote).join(",")});`);
