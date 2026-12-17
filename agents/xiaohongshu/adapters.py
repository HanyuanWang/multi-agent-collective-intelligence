"""Pluggable providers; provider failure never blocks other independent channels."""
class ProviderUnavailable(RuntimeError):pass
class BrowserAdapter:
 name='browser'
 def execute(self,job):
  import importlib,browser_executor
  return importlib.reload(browser_executor).execute(job)
class DisabledQoviaAdapter:
 name='qovia'
 def execute(self,job):raise ProviderUnavailable('QOVIA_DISABLED_BY_USER_NO_RECHARGE')
def adapter_for(job):
 provider=job.get('cursor',{}).get('provider','browser')
 if provider=='browser':return BrowserAdapter()
 if provider=='qovia':return DisabledQoviaAdapter()
 raise ProviderUnavailable('PROVIDER_NOT_CONFIGURED:'+provider)
