"""Run one real queue task through the same locks, cooldown and source adapter."""
import json
from worker import tick
if __name__=='__main__':print(json.dumps({'job_executed':tick()},ensure_ascii=False),flush=True)
