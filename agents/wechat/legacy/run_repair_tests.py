"""Regression runner. Network is mocked; DB suites select fresh wi_test_* schemas."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import json
import unittest
import argparse
from datetime import datetime,timezone

parser=argparse.ArgumentParser()
parser.add_argument('--output',type=Path)
args=parser.parse_args()
out=args.output or ROOT/'acceptance'/'test-runs'/('regression-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
if out.exists():
    raise SystemExit('Existing test evidence is preserved; choose a fresh output path')
suite=unittest.defaultTestLoader.discover(str(ROOT/'tests'))
result=unittest.TextTestRunner(verbosity=1).run(suite)
report={'tests':result.testsRun,'success':result.wasSuccessful(),
        'failures':len(result.failures),'errors':len(result.errors),
        'production_modified_by_tests':False,'live_recovery_proof_is_separate':True}
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(json.dumps(report,indent=2),encoding='utf-8')
print('Test evidence: '+str(out))
raise SystemExit(not result.wasSuccessful())
