"""Browsing must not resume acquisition or mutate the saved corpus."""
import contextlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import server
import ensure_view_only as view
from fastapi.testclient import TestClient

class ViewOnlyTests(unittest.TestCase):
    def test_browsing_start_skips_migrations_registry_and_worker(self):
        with patch.dict(os.environ, {'WI_READ_ONLY':'1','WI_DISABLE_WORKER':'0'}), \
             patch('wi_service_guard.service_instance', return_value=contextlib.nullcontext()), \
             patch.object(server.db,'one',return_value={'ok':1}), \
             patch.object(server.db,'migrate') as migrate, \
             patch.object(server.db,'log') as log, \
             patch.object(server.registry,'import_original') as registry, \
             patch.object(server.worker,'start') as worker:
            with TestClient(server.app) as client:
                response=client.get('/api/health')
                self.assertEqual(response.status_code,200)
                self.assertTrue(response.json()['read_only'])
            for action in (migrate,log,registry,worker):action.assert_not_called()

    def test_mutating_requests_rejected_before_handler(self):
        with patch.dict(os.environ,{'WI_READ_ONLY':'1'}):
            client=TestClient(server.app)
            for method in ('POST','PATCH','PUT','DELETE'):
                response=client.request(method,'/api/delivery/resume',headers={'x-local-request':'1'},json={})
                self.assertEqual(response.status_code,423)
                self.assertEqual(response.json()['code'],'PAUSED_BY_USER')

    def test_home_remains_accessible(self):
        with patch.dict(os.environ,{'WI_READ_ONLY':'1'}):
            self.assertEqual(TestClient(server.app).get('/').status_code,200)

    def test_failed_database_never_launches_web_or_login(self):
        with patch.object(view.supervisor,'ensure_existing_database',return_value=False), \
             patch.object(view.supervisor,'ensure_service') as launch, \
             patch.object(view.supervisor,'record_observation'):
            self.assertEqual(view.main(),1)
            launch.assert_not_called()

    def test_ready_database_launches_only_web(self):
        with patch.object(view.supervisor,'ensure_existing_database',return_value=True), \
             patch.object(view.supervisor,'ensure_service',return_value={'state':'READY','health':{'worker_alive':False,'read_only':True}}) as launch, \
             patch('wi_view_qos.configure_read_only_web_qos',return_value={'state':'ALREADY_HIGH_QOS'}) as qos, \
             patch.object(view.supervisor,'record_observation'):
            self.assertEqual(view.main(),0)
            self.assertEqual(launch.call_count,1)
            self.assertEqual(launch.call_args.args[0].name,'server.py')
            qos.assert_called_once_with(view.supervisor.ROOT,expected_pid=None)

if __name__=='__main__':unittest.main()
