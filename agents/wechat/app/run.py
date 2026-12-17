"""Launch a copied full workbench with scoped collection and business APIs."""
import os,sys,json
from pathlib import Path
from contextlib import asynccontextmanager
ROOT=Path(__file__).resolve().parent
config=json.loads((ROOT/'agent-config.json').read_text('utf-8'))
os.environ['WECHAT_AGENT_ID']=config['agent_id']
# 端口优先级：外部环境变量 > agent-config.json，方便统一 launcher 调端口。
os.environ['WI_PORT']=os.getenv('WI_PORT') or str(config['port'])
os.environ.setdefault('WI_READ_ONLY','1')
os.environ.setdefault('WI_DISABLE_WORKER','1')
# 三层结构：app（本目录）/ core（采集底层）/ legacy（wi_* 核心模块）。
SHARED=ROOT.parent/'core'
ORIGINAL=ROOT.parent/'legacy'
sys.path[:0]=[str(SHARED),str(ORIGINAL),str(ROOT)]
# Establish original DB and OAuth paths once; no duplicated raw store or secrets.
import wi_db
sys.path.insert(0,str(ROOT))
import server
import wechat_split_api as api
import wechat_shared_queue as queue
from fastapi import APIRouter
from wi_service_guard import service_instance

@asynccontextmanager
async def lifespan(app):
 # 单例锁跟随实际监听端口，而不是配置文件里的固定端口，便于统一启动器换端口。
 with service_instance(ROOT/'run.py',int(os.environ['WI_PORT'])):
  wi_db.one('SELECT 1 AS ok')
  if not wi_db.one("SELECT to_regclass('wechat_agent_business.agents') present")['present']:
   raise RuntimeError('公众号业务 schema 未初始化：先执行 scripts/bootstrap_databases.py，或确认 DATABASE_URL 指向已初始化的库')
  queue.start()
  import wechat_manual_weekly_worker
  wechat_manual_weekly_worker.start()
  profile_runtime.start()
  ai_auto.start()
  try:yield
  finally:
   ai_auto.stop()
   profile_runtime.stop()
   queue.STOP.set()
app=server.app
app.router.lifespan_context=lifespan
app.router.routes[:]=[r for r in app.router.routes if not getattr(r,'path','').startswith('/api/collection-ui/') and getattr(r,'path','')!='/api/health']
@app.get('/api/health')
def health():
 wi_db.one('SELECT 1 AS ok')
 shared=queue.shared_alive()
 local=bool(queue.THREAD and queue.THREAD.is_alive() and not queue.STOP.is_set())
 return {'ok':True,'database':'PostgreSQL','schema':wi_db.SCHEMA,
         'agent_id':config['agent_id'],'port':int(os.environ['WI_PORT']),
         'worker_alive':shared,'shared_worker_alive':shared,
         'local_scheduler_alive':local,'read_only':True,
         'collection_api':'/api/split','legacy_worker_enabled':False}
app.include_router(api.router)
# Local-only Alpha派 OAuth entry (one click in the workbench, credentials stay on this PC).
import alpha_auth_api
app.include_router(alpha_auth_api.router)
import wechat_investment_api
app.include_router(wechat_investment_api.router)
import wechat_financing_projects
app.include_router(wechat_financing_projects.router)
import wechat_manual_weekly_api
app.include_router(wechat_manual_weekly_api.router)

# Investment-only encrypted model settings; saving does not start model work.
sys.path.append(str(ORIGINAL))
from wechat_profile_settings import ProviderSettings
from wechat_profile_settings_api import settings_router
app.include_router(settings_router(ProviderSettings(ROOT/'data'/'settings')))
from wechat_profile_runtime import ProfileRuntime
profile_runtime=ProfileRuntime(wi_db,ROOT/'data'/'settings')
# Operator-supplied API key drives article-level AI extraction with embedded rules.
# The same router owns the opt-in background loop that consumes new articles.
import wechat_ai_extract_api
ai_router=wechat_ai_extract_api.build_router(ProviderSettings(ROOT/'data'/'settings'),ROOT)
app.include_router(ai_router)
ai_auto=ai_router.auto_runner

compat=APIRouter(prefix='/api/collection-ui')
for route in api.router.routes:
 compat.add_api_route(route.path.removeprefix('/api/split'),route.endpoint,methods=list(route.methods))
app.include_router(compat)
if __name__=='__main__':
 import uvicorn
 # 监听端口以环境变量为准，配置文件的 port 只作为默认值。
 uvicorn.run(app,host=os.getenv('WI_BIND_HOST','127.0.0.1'),port=int(os.environ['WI_PORT']))
