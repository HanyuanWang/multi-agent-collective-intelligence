"""Reload owned children only when both model and browser are idle."""
import time,subprocess,json
import pg_store as s
with s.db() as c:
 c.execute("SET lock_timeout='160s'")
 # Queue for idle locks, so continuously running workers cannot starve deployment.
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_model_review'))")
 c.execute("SELECT pg_advisory_lock(hashtext('xhs_browser_worker'))")
 try:
  command=r'''$owned = Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^python(w)?\.exe$' -and $_.CommandLine -match '[\\/]xiaohongshu-intelligence[\\/](api|worker|model_worker)\.py(?:"|\s|$)' }; foreach ($p in $owned) { Stop-Process -Id $p.ProcessId -ErrorAction SilentlyContinue }; Write-Output 'Idle-owned workers reloaded; no active model call interrupted' '''
  r=subprocess.run(['powershell','-NoProfile','-Command',command],capture_output=True,text=True,timeout=20);print(r.stdout.strip(),flush=True)
 finally:
  c.execute("SELECT pg_advisory_unlock(hashtext('xhs_browser_worker'))");c.execute("SELECT pg_advisory_unlock(hashtext('xhs_model_review'))")
