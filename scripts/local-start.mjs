import { existsSync } from 'node:fs';
import { spawnSync, spawn } from 'node:child_process';
const node=process.execPath;
if(Number(process.versions.node.split('.')[0])<22)throw new Error('请先安装Node.js 22或更新版本。');
if(!existsSync('node_modules/vinext'))throw new Error('请先在此目录执行 npm ci 安装依赖。');
function run(args,capture=false){const r=spawnSync(node,args,{stdio:capture?'pipe':'inherit',encoding:'utf8',windowsHide:true});if(r.status!==0)throw new Error(r.stderr||r.error?.message||'启动准备失败');return r.stdout;}
run(['scripts/run-framework.mjs','build']);
const cli=['--import','./scripts/sites-env.mjs','./node_modules/wrangler/bin/wrangler.js','d1','execute','DB','--local','--config','dist/server/wrangler.json','--persist-to','.wrangler/state'];
const raw=run([...cli,'--command',"SELECT name FROM sqlite_master WHERE type='table' AND name='stocks'",'--json'],true);
let ready=false;try{ready=JSON.parse(raw).some(item=>item.results?.some(row=>row.name==='stocks'));}catch{throw new Error('无法确认本地数据库状态，请参考README完成初始化。');}
if(!ready)run([...cli,'--file','drizzle/0000_legal_siren.sql']);
console.log('\n青岚量化正在启动：http://127.0.0.1:5173/\n');
const child=spawn(node,['scripts/run-framework.mjs','dev','--port','5173','--hostname','127.0.0.1'],{stdio:'inherit',windowsHide:true});
process.on('SIGINT',()=>child.kill('SIGINT'));child.on('exit',code=>process.exit(code??0));
