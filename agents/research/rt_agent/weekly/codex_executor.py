"""One serial Codex request; no shell interpolation or approval bypass flags."""
import json,subprocess,time,os,tomllib,re
from pathlib import Path
from .codex_usage import read_usage
from .weekly_quota import quota_readiness
from .weekly_usage_monitor import UsageMonitor

def minimal_mcp_overrides(config_path):
    """Disable configured external MCP servers for this process only.

    Authentication and user model selection remain untouched. This does not
    prove that built-in tool/system context fits any token budget.
    """
    path=Path(config_path)
    if not path.is_file():return []
    config=tomllib.loads(path.read_text('utf-8-sig'))
    args=[]
    for name in sorted((config.get('mcp_servers') or {})):
        if not re.fullmatch(r'[A-Za-z0-9_-]+',name):raise ValueError('Unsupported MCP configuration key')
        args.extend(['-c',f'mcp_servers.{name}.enabled=false'])
    return args

def execute_codex(executable,workdir,prompt,output_schema,run_dir,should_pause=lambda:False,timeout_seconds=240,quota_path=None,web_search=True,model=None,model_catalog_path=None,token_budget=None):
    if token_budget is not None and (not isinstance(token_budget,int) or isinstance(token_budget,bool) or token_budget<=0):raise ValueError('Positive observed token budget required')
    executable=Path(executable).resolve();workdir=Path(workdir).resolve();run_dir=Path(run_dir).resolve()
    if not executable.is_file():raise FileNotFoundError('Codex CLI unavailable')
    if len(prompt)>48000:raise ValueError('Prompt exceeds bounded evidence envelope')
    quota=quota_readiness(quota_path) if quota_path else {'ready':False,'reason':'额度监控未配置'}
    if not quota['ready']:return {'status':'paused_before_call','reason':quota['reason'],'usage':read_usage([])}
    if should_pause():return {'status':'paused_before_call','usage':read_usage([])}
    run_dir.mkdir(parents=True,exist_ok=False)
    schema=run_dir/'schema.json';schema.write_text(json.dumps(output_schema),encoding='utf-8')
    result_path=run_dir/'result.json';log_path=run_dir/'events.jsonl';error_path=run_dir/'stderr.log'
    overrides=minimal_mcp_overrides(Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'config.toml')
    args=[str(executable),*overrides,'--disable','apps','--disable','plugins','--disable','multi_agent','--disable','multi_agent_v2',*(['--search'] if web_search else ['-c','web_search="disabled"']),'exec','--sandbox','read-only','--skip-git-repo-check','--json','--color','never','--output-schema',str(schema),'--output-last-message',str(result_path),'-C',str(workdir),'-']
    if model:args[1:1]=['--model',model]
    if model_catalog_path:args[1:1]=['-c','model_catalog_json='+json.dumps(str(model_catalog_path))]
    started=time.monotonic();status='failed';reason=None
    monitor=UsageMonitor(log_path,Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')/'sessions',time.time())
    with log_path.open('wb') as out,error_path.open('wb') as err:
        proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        (run_dir/'process.json').write_text(json.dumps({'pid':proc.pid,'executable':str(executable),'started_at':time.time()}),encoding='utf-8')
        try:
            proc.stdin.write(prompt.encode('utf-8'));proc.stdin.close()
            while proc.poll() is None:
                observed=monitor.poll()
                if token_budget is not None and observed and observed['total_tokens']>=token_budget:reason='observed_token_budget_reached';proc.terminate();break
                if not quota_readiness(quota_path)['ready']:reason='quota_stop';proc.terminate();break
                if should_pause():reason='pause_requested';proc.terminate();break
                if time.monotonic()-started>timeout_seconds:reason='timeout';proc.terminate();break
                time.sleep(.5)
            try:proc.wait(timeout=10)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=5)
            status='paused' if reason in {'pause_requested','quota_stop','observed_token_budget_reached'} else 'failed' if reason or proc.returncode else 'succeeded'
        finally:
            if proc.poll() is None:proc.terminate()
    usage=read_usage(log_path.read_text('utf-8',errors='replace').splitlines())
    monitor.poll()
    if usage['usage_status']!='reported' and monitor.observed:
        usage.update(reported_partial_input_tokens=monitor.observed['input_tokens'],reported_partial_output_tokens=monitor.observed['output_tokens'],usage_status='partial')
    diagnostics={'events_bytes':log_path.stat().st_size,'stderr_bytes':error_path.stat().st_size,
      'session_started':bool(getattr(monitor,'session_id',None)),'process_started':True,
      'classification':'no_provider_events' if not getattr(monitor,'session_id',None) and log_path.stat().st_size==0 else 'provider_events_seen'}
    result=None
    if status=='succeeded':
        try:result=json.loads(result_path.read_text('utf-8'))
        except (OSError,ValueError):status='failed';reason='invalid_structured_output'
    record={'status':status,'reason':reason,'exit_code':proc.returncode,'usage':usage,'result':result,'elapsed_seconds':round(time.monotonic()-started,2),'log_path':str(log_path),'observed_token_budget':token_budget,'live_usage_monitor':monitor.receipt(),'startup_diagnostics':diagnostics}
    (run_dir/'completion.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    return record




