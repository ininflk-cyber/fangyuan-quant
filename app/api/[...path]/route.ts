import { owner, listCatalog, importStock, syncStock, runTraining, getExperiment, listExperiments, experimentArchive, runPrediction, runBacktest, health, dataDetail, logs } from "../../../lib/server";
import { factorStudy, portfolioStudy, researchCatalog, researchDetail, researchRun, researchSnapshot, startResearch } from "../../../lib/research";
import { createMarketJob, latestMarketJob, latestQuote, marketJob, stepMarketJob, universe } from "../../../lib/securities";
export const dynamic = "force-dynamic";

async function handle(request: Request) {
  try {
    const url = new URL(request.url), path = url.pathname.replace(/^\/api\//, "");
    const user = owner(request);
    let result: unknown;
    if (request.method === "GET") {
      if (path === "research/catalog") result = researchCatalog();
      else if (path === "research/factors") result = factorStudy();
      else if (path === "research/portfolio-study") result = portfolioStudy();
      else if (path.startsWith("research/snapshots/")) result = researchSnapshot(path.split("/")[2]);
      else if (path.startsWith("research/runs/")) {
        const [, , id, operation] = path.split("/");
        if (!operation) result = await researchRun(id, user);
        else if (operation === "details") result = await researchDetail(id, user, url.searchParams, false);
        else if (operation === "export") return await researchDetail(id, user, url.searchParams, true) as Response;
        else return Response.json({ error: "接口不存在" }, { status: 404 });
      }
      else if (path === "health") result = await health(user);
      else if (path === "data/universe") result = await universe(url.searchParams);
      else if (path === "data/quote") result = await latestQuote(url.searchParams);
      else if (path === "data/jobs") result = await latestMarketJob(user);
      else if (/^data\/jobs\/[0-9a-f-]{36}$/.test(path)) result = await marketJob(path.split("/")[2], user);
      else if (path === "catalog") result = await listCatalog();
      else if (path === "logs") result = await logs();
      else if (path === "experiments") result = await listExperiments(user);
      else if (path === "experiments/archive") result = await experimentArchive(user,url.searchParams);
      else if (path.startsWith("experiments/")) { const exp = await getExperiment(path.split("/")[1], user); const { artifact, ...safe } = exp; result = safe; }
      else if (path === "data") result = await dataDetail(url.searchParams.get("symbol") || "sh600519");
      else if (path === "export") {
        const data = await dataDetail(url.searchParams.get("symbol") || "sh600519");
        const csv = "\ufeff日期,开盘,收盘,最高,最低,成交量\n" + data.bars.map((b: import("../../../lib/engine").Bar) => [b.date, b.open, b.close, b.high, b.low, b.volume].join(",")).join("\n");
        const file = encodeURIComponent(`方圆量化_${data.meta.symbol}_后复权.csv`);
        return new Response(csv, { headers: { "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": `attachment; filename*=UTF-8''${file}`, "Cache-Control": "no-store" } });
      } else return Response.json({ error: "接口不存在" }, { status: 404 });
    } else {
      const text = await request.text();
      if (text.length > 2_000_000) throw new Error("单次请求过大，请按股票分别导入");
      const body = JSON.parse(text || "{}");
      if (path === "research/runs") {
        const origin = request.headers.get("origin");
        if (origin && origin !== url.origin) throw new Error("请从研究工作台提交回测");
        result = await startResearch(body, user);
      }
      else if (path === "data/import") result = await importStock(body);
      else if (path === "data/sync") result = await syncStock(body);
      else if (path === "data/jobs" || /^data\/jobs\/[0-9a-f-]{36}\/step$/.test(path)) {
        const origin = request.headers.get("origin");
        if (origin && origin !== url.origin) throw new Error("请从交易工作台提交更新");
        result = path === "data/jobs" ? await createMarketJob(body,user) : await stepMarketJob(path.split("/")[2],user);
      }
      else if (path === "models/train") result = await runTraining(body, user);
      else if (path.startsWith("models/") && path.endsWith("/predict")) result = await runPrediction(path.split("/")[1], user);
      else if (path === "backtests/run") result = await runBacktest(body, user);
      else if (path === "backtests/optimize") result = await runBacktest(body, user, true);
      else return Response.json({ error: "接口不存在" }, { status: 404 });
    }
    return Response.json(result, { headers: { "Cache-Control": "no-store" } });
  } catch (e: any) {
    const message = e instanceof Error ? e.message : "请求失败，请稍后再试";
    console.error("Research API:", message);
    return Response.json({ error: message }, { status: message.includes("登录") ? 401 : 400, headers: { "Cache-Control": "no-store" } });
  }
}
export const GET = handle;
export const POST = handle;
