"""Default read-only cached primary-date validation; apply requires a pinned plan."""
import argparse,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import pmlr_date_validation as validation

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply-plan');parser.add_argument('--plan-sha256')
    options=parser.parse_args()
    if bool(options.apply_plan)!=bool(options.plan_sha256):parser.error('Apply requires both --apply-plan and --plan-sha256')
    result=validation.apply_plan(options.apply_plan,options.plan_sha256) if options.apply_plan else validation.dry_run()
    print(json.dumps(result,ensure_ascii=False,default=str),flush=True)
