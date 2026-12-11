"""构造投递数据验证业务逻辑，不冒充官网真实读取结果。"""
import json
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from openpyxl import load_workbook
import models
from app import app
from tracking import store, vault
from tracking.adapters import DomAdapter, source_by_id, get_adapter, UnsupportedSource
from tracking.snapshots import parse_feishu_snapshot
from tracking.feishu import FeishuApplicationsAdapter, timestamp_date
from tracking.scheduler import SyncScheduler
from datetime import datetime, timedelta


class TrackingTests(unittest.TestCase):
    def setUp(self):
        Path('validation-output').mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=str(Path('validation-output').resolve()))
        self.original_db = models.DATABASE_PATH
        self.original_vault = vault.VAULT_DIR
        models.DATABASE_PATH = str(Path(self.temp.name)/'tracking.db')
        vault.VAULT_DIR = Path(self.temp.name)/'sessions'
        models.init_database()
        self.client = app.test_client()
        self.base = {'company_name':'构造公司', 'job_title':'算法实习生', 'manual_stage':'submitted', 'notes':'准备模仿学习项目介绍'}

    def tearDown(self):
        models.DATABASE_PATH = self.original_db
        vault.VAULT_DIR = self.original_vault
        self.temp.cleanup()

    def test_manual_crud_and_timeline(self):
        response = self.client.post('/api/tracking/applications', json=self.base)
        self.assertEqual(response.status_code, 201)
        record = response.json
        self.assertEqual(record['stage'], 'submitted')
        response = self.client.patch('/api/tracking/applications/'+str(record['id']), json={'manual_stage':'interview','interview_at':'2026-12-10T14:00','interview_round':'技术一面'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json['events']), 2)
        self.assertTrue(response.json['interview_at'].endswith('+08:00'))
        self.client.patch('/api/tracking/applications/'+str(record['id']), json={'manual_stage':'interview'})
        self.assertEqual(len(store.get_application(record['id'])['events']), 2)
        self.assertEqual(self.client.get('/api/tracking/applications?stage=interview&query=算法').json['total'], 1)
        self.assertEqual(self.client.get('/api/tracking/applications?stage=offer').json['total'], 0)

    def test_remote_dedupe_account_isolation_and_manual_override(self):
        cid = store.create_connection({'company_name':'构造公司'}, source_by_id('huawei'))
        connection = store.get_connection(cid)
        payload = {'external_id':'application-1','job_title':'算法实习生','remote_status':'筛选中','remote_stage':'screening','job_url':'https://example.com/job'}
        self.assertEqual(store.merge_remote(connection,[payload,payload]), (1,1))
        self.assertEqual(store.merge_remote(connection,[payload]), (1,0))
        record = store.list_applications()['data'][0]
        self.assertEqual(len(store.get_application(record['id'])['events']),1)
        store.update_application(record['id'], {'manual_stage':'assessment','notes':'人工备注'})
        store.merge_remote(connection,[{**payload,'remote_status':'一面','remote_stage':'interview'}])
        updated = store.get_application(record['id'])
        self.assertEqual(updated['stage'], 'assessment')
        self.assertEqual(updated['remote_stage'], 'interview')
        self.assertEqual(updated['notes'], '人工备注')
        store.update_application(record['id'], {'manual_stage':''})
        self.assertEqual(store.get_application(record['id'])['stage'],'interview')
        cid2 = store.create_connection({'company_name':'构造公司','account_label':'第二账号'},source_by_id('huawei'))
        store.merge_remote(store.get_connection(cid2), [payload])
        self.assertEqual(store.list_applications()['total'],2)

    def test_failure_empty_and_unknown_preserve_history(self):
        cid=store.create_connection({'company_name':'构造公司'},source_by_id('huawei'))
        connection=store.get_connection(cid)
        payload={'external_id':'1','job_title':'岗位','remote_status':'流程处理中','remote_stage':'unrecognized'}
        store.merge_remote(connection,[payload])
        self.assertEqual(store.merge_remote(connection,[]),(0,0))
        store.connection_state(cid,'needs_login','登录已失效')
        record=store.list_applications()['data'][0]
        self.assertEqual(record['stage'],'unknown')
        self.assertEqual(record['remote_status'],'流程处理中')
        self.assertEqual(record['connection_state'],'needs_login')
        with self.assertRaises(ValueError):
            store.merge_remote(connection,[{**payload,'external_id':'2'}, {**payload,'external_id':''}])
        self.assertEqual(store.list_applications()['total'],1)

    def test_validation_and_cross_site(self):
        for invalid in ({}, {**self.base,'manual_stage':'fake'}, {**self.base,'job_url':'javascript:alert(1)'}, {**self.base,'interview_at':'明天下午'}, {**self.base,'linked_job_id':True}):
            self.assertEqual(self.client.post('/api/tracking/applications',json=invalid).status_code,400)
        self.assertEqual(self.client.get('/api/tracking/applications/999').status_code,404)
        self.assertEqual(self.client.post('/api/tracking/applications',json=self.base,headers={'Origin':'https://example.com'}).status_code,403)

    def test_sources_never_claim_unverified_sync(self):
        for source_id in ('huawei','bytedance'):
            source=source_by_id(source_id)
            self.assertFalse(source['verified'])
            with self.assertRaises(UnsupportedSource):
                get_adapter(source)
        self.assertIsInstance(get_adapter(source_by_id('sii')), FeishuApplicationsAdapter)
        response=self.client.post('/api/tracking/connections',json={'source_id':'huawei','company_name':'华为'})
        self.assertEqual(response.status_code,201)
        self.assertEqual(self.client.post(f"/api/tracking/connections/{response.json['id']}/sync",json={}).status_code,422)
        serialized=json.dumps(self.client.get('/api/tracking/connections').json)
        self.assertNotIn('cookies',serialized)

    def test_web_snapshot_preview_import_and_repeat(self):
        connection_id=store.create_connection({'company_name':'上海创智学院'},source_by_id('sii'))
        content='应聘记录\n构造算法实习生第 1 志愿\n官网投递\n投递简历\n2026-10-01\n评估中\n2026-10-03\n构造仿真实习生第 2 志愿\n投递简历\n2026-11-01'
        payload={'page_url':'https://sii-czxy.jobs.feishu.cn/campus/position/application','page_text':content}
        route=f'/api/tracking/connections/{connection_id}/snapshot'
        preview=self.client.post(route,json=payload)
        self.assertEqual(preview.status_code,200)
        self.assertEqual(preview.json['data'][0]['remote_stage'],'review')
        self.assertEqual(store.list_applications()['total'],0)
        first=self.client.post(route,json={**payload,'preview':False})
        self.assertEqual(first.json['changed'],2)
        self.assertEqual(self.client.post(route,json={**payload,'preview':False}).json['changed'],0)
        records=store.list_applications()['data']
        self.assertTrue(all(r['source_label']=='官网网页快照' for r in records))
        self.assertEqual(store.get_connection(connection_id)['state'],'not_connected')
        self.assertEqual(len(store.get_application(records[0]['id'])['events']),1)
        self.assertEqual(self.client.post(route,json={**payload,'page_url':'https://example.com/position/application'}).status_code,400)

    def test_snapshot_ambiguity_and_future_steps(self):
        content='应聘记录\n构造岗位第 1 志愿\n投递简历\n2026-10-01\n面试中\nOffer'
        records=parse_feishu_snapshot(source_by_id('sii'),'https://sii-czxy.jobs.feishu.cn/campus/position/application',content)
        self.assertEqual(records[0]['remote_stage'],'submitted')
        with self.assertRaises(ValueError):
            parse_feishu_snapshot(source_by_id('sii'),'https://sii-czxy.jobs.feishu.cn/campus/position/application',content+'\n构造岗位第 2 志愿\n投递简历\n2026-10-01')

    def test_snapshot_upgrades_to_official_id_without_duplicates(self):
        cid=store.create_connection({'company_name':'构造公司'},source_by_id('sii'))
        connection=store.get_connection(cid)
        snapshot={'external_id':'snapshot:constructed','job_title':'构造岗位','applied_at':'2026-10-01','remote_status':'投递简历','remote_stage':'submitted'}
        store.merge_remote(connection,[snapshot],capture_method='snapshot')
        original=store.list_applications()['data'][0]
        store.update_application(original['id'],{'notes':'个人备注','manual_stage':'interview'})
        remote={**snapshot,'external_id':'feishu_delivery:official-constructed','remote_status':'评估中','remote_stage':'review'}
        self.assertEqual(store.merge_remote(connection,[remote]),(1,1))
        records=store.list_applications()['data']
        self.assertEqual(len(records),1)
        self.assertEqual(records[0]['id'],original['id'])
        self.assertEqual(records[0]['notes'],'个人备注')
        self.assertEqual(records[0]['stage'],'interview')
        self.assertEqual(records[0]['remote_stage'],'review')
        self.assertEqual(store.merge_remote(connection,[remote]),(1,0))
        self.assertEqual(store.merge_remote(connection,[snapshot],capture_method='snapshot'),(1,0))
        self.assertEqual(len(store.get_application(original['id'])['events']),3)

    def test_scheduler_due_claim_and_no_overlap(self):
        cid=store.create_connection({'company_name':'构造公司'},source_by_id('sii'))
        self.assertFalse(store.get_connection(cid)['auto_sync'])
        store.connection_state(cid,'connected',success=True)
        store.set_schedule(cid,True,60)
        class FakeService:
            def __init__(self):self.calls=[]
            def snapshot(self):return [{'connection_id':i,'state':'running'} for i in self.calls]
            def start(self,i,action):self.calls.append(i)
        service=FakeService();scheduler=SyncScheduler(service)
        connection=store.get_connection(cid)
        deadline=datetime.fromisoformat(connection['next_sync_at'])
        scheduler.tick((deadline-timedelta(seconds=1)).isoformat())
        self.assertEqual(service.calls,[])
        scheduler.tick((deadline+timedelta(seconds=1)).isoformat())
        scheduler.tick((deadline+timedelta(minutes=20)).isoformat())
        self.assertEqual(service.calls,[cid])
        self.assertFalse(store.claim_due_schedule(cid,connection['next_sync_at'],deadline.isoformat()))

    def test_schedule_validation_backoff_and_login_pause(self):
        cid=store.create_connection({'company_name':'构造公司'},source_by_id('sii'))
        route=f'/api/tracking/connections/{cid}/schedule'
        self.assertEqual(self.client.post(route,json={'enabled':True}).status_code,400)
        with self.assertRaises(ValueError):store.set_schedule(cid,True,1)
        store.set_schedule(cid,True,60)
        store.connection_state(cid,'error','构造临时失败')
        store.schedule_after_task(cid)
        self.assertEqual(store.get_connection(cid)['sync_failures'],1)
        store.connection_state(cid,'needs_login','构造会话失效')
        store.schedule_after_task(cid)
        self.assertEqual(store.get_connection(cid)['next_sync_at'],'')
        store.connection_state(cid,'connected',success=True)
        store.schedule_after_task(cid)
        self.assertEqual(store.get_connection(cid)['sync_failures'],0)
        self.assertTrue(store.get_connection(cid)['next_sync_at'])
        self.assertEqual(self.client.post(route,json={'enabled':False}).status_code,200)
        self.assertFalse(store.get_connection(cid)['auto_sync'])
        self.assertEqual(timestamp_date(1790784000000),timestamp_date(1790784000))

    def test_startup_sync_runs_once_even_when_next_time_is_future(self):
        cid=store.create_connection({'company_name':'构造公司'},source_by_id('sii'))
        store.connection_state(cid,'connected',success=True)
        store.set_schedule(cid,True,240)
        vault.save(cid,{'cookies':[],'origins':[]})
        before=store.get_connection(cid)
        class FakeService:
            def __init__(self):self.calls=[]
            def snapshot(self):return [{'connection_id':i,'state':'running'} for i in self.calls]
            def start(self,i,action):self.calls.append(i)
        service=FakeService();scheduler=SyncScheduler(service)
        moment=(datetime.fromisoformat(before['next_sync_at'])-timedelta(hours=3)).isoformat(timespec='seconds')
        scheduler.sync_on_startup(moment)
        scheduler.sync_on_startup(moment)
        self.assertEqual(service.calls,[cid])
        self.assertEqual(store.get_connection(cid)['sync_interval_minutes'],240)
        self.assertTrue(store.get_connection(cid)['auto_sync'])

    def test_startup_skips_disabled_and_missing_session(self):
        disabled=store.create_connection({'company_name':'未开启公司'},source_by_id('sii'))
        missing=store.create_connection({'company_name':'会话缺失公司'},source_by_id('sii'))
        store.connection_state(disabled,'connected')
        store.connection_state(missing,'connected')
        store.set_schedule(missing,True,240)
        class NoRequests:
            def snapshot(self):return []
            def start(self,*args):raise AssertionError('不应发起外部请求')
        SyncScheduler(NoRequests()).sync_on_startup()
        self.assertEqual(store.get_connection(disabled)['state'],'connected')
        self.assertEqual(store.get_connection(missing)['state'],'needs_login')
        self.assertEqual(store.get_connection(missing)['next_sync_at'],'')

    def test_export_formula_safety(self):
        store.create_application({**self.base,'job_title':'=1+1'})
        response=self.client.get('/api/tracking/export?stage=submitted')
        self.assertEqual(response.status_code,200)
        sheet=load_workbook(BytesIO(response.data)).active
        self.assertEqual(sheet.max_row,2)
        self.assertEqual(sheet['B2'].value,'=1+1')
        self.assertEqual(sheet['B2'].data_type,'s')

    @unittest.skipUnless(os.name=='nt','Windows DPAPI')
    def test_encrypted_session_round_trip_and_disconnect(self):
        secret={'cookies':[{'name':'session','value':'test-secret'}],'origins':[]}
        vault.save(1,secret)
        raw=(vault.VAULT_DIR/'1.dpapi').read_bytes()
        self.assertNotIn(b'test-secret',raw)
        self.assertEqual(vault.load(1),secret)
        vault.forget(1)
        self.assertIsNone(vault.load(1))

    def test_add_from_job_idempotent_and_job_clear_independent(self):
        jid=models.insert_job({'job_title':'算法实习生','company_name':'构造公司','job_url':'https://example.com/1','source':'构造测试'})
        first=store.create_application({**self.base,'linked_job_id':jid})
        second=store.create_application({**self.base,'linked_job_id':jid})
        self.assertEqual(first,second)
        models.clear_all_jobs()
        self.assertEqual(store.get_application(first)['job_title'],'算法实习生')
        models.init_database()
        self.assertEqual(store.list_applications()['total'],1)


if __name__=='__main__':
    unittest.main(verbosity=2)
