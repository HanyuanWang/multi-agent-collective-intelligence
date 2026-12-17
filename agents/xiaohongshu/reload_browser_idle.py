"""Load collection fixes without touching the model process or restriction latch."""
import subprocess
import pg_store as s
with s.db() as c:
 c.execute("SET lock_timeout='30s'")
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_browser_worker'))")
 try:
  command=(s.ROOT/'reload-research-components.ps1').read_text(encoding='utf-8-sig')
  result=subprocess.run(['powershell','-NoProfile','-Command',command],capture_output=True,text=True,timeout=20)
  print(result.stdout.strip(),flush=True)
  if result.returncode:print(result.stderr.strip(),flush=True)
  result.check_returncode()
 finally:c.execute("SELECT pg_advisory_unlock(hashtext('xhs_browser_worker'))")
