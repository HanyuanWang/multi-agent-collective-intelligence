"""Existing-product attachment. Imports never launch a model or a timer."""
import json,os,sys
from pathlib import Path
from .weekly_api import build_router
from .weekly_worker import WeeklyWorker
from .weekly_local_steps import local_handlers
from .weekly_startup_handlers import startup_handlers
from .weekly_acceptance import acceptance_check
from .weekly_selection_runtime import select_existing
from .http_model_provider import provider_ready

def create_runtime(store):
    default_runtime=r'D:\ResearchTechnologyIntelligenceAgent-runtime\weekly-codex' if os.name=='nt' else str(store.ROOT/'data/weekly')
    runtime=Path(os.environ.get('RT_WEEKLY_RUNTIME',default_runtime))
    config_path=runtime/'settings.json'
    def config():
        cfg=json.loads(config_path.read_text('utf-8-sig')) if config_path.is_file() else {}
        options={'RT_WEEKLY_MODEL_PROVIDER':'model_provider','RT_WEEKLY_MODEL':'model'}
        for key,field in options.items():
            if os.environ.get(key):cfg[field]=os.environ[key]
        for key,field in {'RT_WEEKLY_MODEL_CALLS_ENABLED':'model_calls_enabled',
                          'RT_WEEKLY_EXTERNAL_SEARCH_ENABLED':'external_search_enabled',
                          'RT_WEEKLY_ALLOW_20_WITH_PILOT_GAPS':'allow_20_with_pilot_gaps',
                          'RT_WEEKLY_NO_NEW_MODEL_CALLS':'no_new_model_calls'}.items():
            if key in os.environ:cfg[field]=os.environ[key].lower() in {'1','true','yes'}
        cfg.setdefault('runs_dir',str(runtime/'runs'))
        cfg.setdefault('quota_path',str(runtime/'quota-status.json'))
        cfg.setdefault('reservation_tokens',8000)
        cfg.setdefault('timeout_seconds',120)
        return cfg
    def execution_readiness():
        cfg=config()
        if not cfg.get('model_calls_enabled',False):
            return {'ready':False,'reason':'自动模型调用未启用：此前实测单次用量超出预算，待完成成本控制验收。'}
        if cfg.get('model_provider','codex_chatgpt')=='openai_compatible':
            return {**provider_ready(cfg),'provider':'openai_compatible'}
        if cfg.get('model_provider','codex_chatgpt')!='codex_chatgpt':
            return {'ready':False,'reason':'Unsupported weekly model provider'}
        if not Path(cfg.get('executable','')).is_file():return {'ready':False,'reason':'本机Codex执行文件未配置'}
        return {'ready':True}
    def shared_connection():
        shared=str(store.ROOT.parent/'wechat-intelligence')
        if shared not in sys.path:sys.path.insert(0,shared)
        import wi_db
        return wi_db.connection()
    # Reload only the bounded runtime settings at a new step; no credentials in UI.
    def remote(step):
        def handle(job,item,pause):
            cached=(item.get('checkpoint') or {}).get('reusable_review')
            if cached:
                from .weekly_freshness import fingerprints,reuse_state
                with store.connection() as c:
                    c.execute("SET LOCAL statement_timeout='5s'")
                    current=fingerprints(c,[item['author_id']])[str(item['author_id'])]
                # Local profile refresh must not silently reuse a review after
                # evidence changed during this batch.
                prior={'job_id':cached['prior_job_id'],'completed_at':cached['prior_completed_at'],
                  'score_status':{},'checkpoint':{'source_fingerprint':cached['source_fingerprint'],
                    'startup':cached['startup'],'company_saved':cached['company_saved']}}
                if reuse_state(prior,current)['evidence_unchanged']:
                    value=dict(cached[step]);value['reused_from_job_id']=cached['prior_job_id']
                    value['review_reused_without_new_search']=True
                    if step=='company_saved':
                        value['created_company_ids']=[];value['updated_company_ids']=[]
                    return value
            return startup_handlers(store.connection,shared_connection,config())[step](job,item,pause)
        return handle
    handlers={**local_handlers(store.connection),'startup':remote('startup'),'company_saved':remote('company_saved')}
    quota_path=config().get('quota_path',str(runtime/'quota-status.json'))
    worker=WeeklyWorker(store.connection,handlers,lambda job:select_existing(store.connection,job),quota_path,execution_readiness)
    def acceptance_ready():
        with store.connection() as c:
            c.execute("SET LOCAL statement_timeout='3s'")
            jobs=c.execute("SELECT job_id FROM weekly_scholar_jobs WHERE target_count=5 AND status IN ('completed','completed_with_gaps') ORDER BY completed_at DESC LIMIT 3").fetchall()
            return any(acceptance_check(c,j['job_id'])['passed'] for j in jobs)
    return worker,build_router(store.connection,worker,acceptance_ready,
      provider_name=lambda:config().get('model_provider','codex_chatgpt'),
      allow_gap_run=lambda:config().get('allow_20_with_pilot_gaps',False),
      job_defaults=lambda:{'no_new_model_calls':config().get('no_new_model_calls',False)})
