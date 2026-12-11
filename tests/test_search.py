"""构造岗位 + 真实 BGE CPU 模型；临时数据库，绝不修改用户岗位。"""
import json
import os
import sqlite3
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

import models
import search_engine as engine
from app import app
from ai_review import review_candidates
from openpyxl import load_workbook

FIXTURES = [
    {'job_title': '控制算法实习生', 'company_name': '构造公司甲', 'job_desc': '岗位职责：研发机器人运动规划算法。任职要求：熟悉 Python 和 ROS。'},
    {'job_title': '算法实习生', 'company_name': '构造公司乙', 'job_desc': '岗位职责：参与机械臂操作策略研发，研究模仿学习和视觉语言动作模型 VLA。任职要求：熟悉 Python、PyTorch，具备深度学习经验。'},
    {'job_title': '行政实习生', 'company_name': '构造机器人公司', 'job_desc': '岗位职责：负责会议安排、办公用品采购、报销材料整理。任职要求：熟练使用 Excel 和 Word。'},
    {'job_title': '财务实习生', 'company_name': '构造公司丙', 'job_desc': '岗位职责：财务报表整理和发票核对。任职要求：会计专业，掌握税务知识。'},
    {'job_title': '研发实习生', 'company_name': '构造公司丁', 'job_desc': '', 'description_status': 'missing'},
]


class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Path('validation-output').mkdir(exist_ok=True)
        cls.temp = tempfile.TemporaryDirectory(dir=str(Path('validation-output').resolve()))
        cls.original_db = models.DATABASE_PATH
        models.DATABASE_PATH = str(Path(cls.temp.name)/'test.db')
        models.init_database()
        cls.jobs = [{**j, 'job_url': f'https://example.com/constructed/{i}', 'source': '构造测试', 'location': '上海', 'job_type': 'intern', 'education': '本科', 'description_status': j.get('description_status', 'complete')} for i,j in enumerate(FIXTURES)]
        models.batch_insert_jobs(cls.jobs)
        engine.load_model()
        cls.client = app.test_client()
        cls.report = {}

    @classmethod
    def tearDownClass(cls):
        Path('validation-output').mkdir(exist_ok=True)
        Path('validation-output/search-results.json').write_text(json.dumps(cls.report, ensure_ascii=False, indent=2), encoding='utf-8')
        models.DATABASE_PATH = cls.original_db
        cls.temp.cleanup()

    def test_A_body_keyword(self):
        result = engine.search_jobs('机器人', mode='keyword')
        self.report['keyword'] = result
        self.assertIn('控制算法实习生', [j['job_title'] for j in result['data']])
        self.assertNotIn('算法实习生', [j['job_title'] for j in result['data']])

    def test_B_C_D_real_semantic(self):
        if engine.status()['status'] != 'ready':
            self.skipTest('实际中文模型未加载；不使用模拟向量证明效果')
        semantic = engine.search_jobs('机器人', mode='semantic')
        hybrid = engine.search_jobs('机器人', mode='hybrid')
        self.report.update(semantic=semantic, hybrid=hybrid)
        rows = {j['job_title']: j for j in semantic['data']}
        self.assertIn('算法实习生', rows)
        if '行政实习生' in rows:
            self.assertGreater(rows['算法实习生']['semantic_similarity'], rows['行政实习生']['semantic_similarity'])
        self.assertEqual(len(hybrid['data']), len({j['id'] for j in hybrid['data']}))
        self.assertIn('算法实习生', [j['job_title'] for j in hybrid['data']])
        self.assertIn('行政实习生', [j['job_title'] for j in hybrid['data']])
        titles = [j['job_title'] for j in hybrid['data']]
        self.assertLess(titles.index('算法实习生'), titles.index('行政实习生'))
        self.assertNotIn('构造机器人公司', engine.content_text(self.jobs[2]))
        self.assertNotIn('研发实习生', rows)

    def test_E_degradation(self):
        self.assertEqual(self.client.get('/').status_code, 200)
        os.environ['JOBHUNTER_SEMANTIC'] = '0'
        try:
            result = self.client.get('/api/jobs?keyword=机器人&mode=semantic')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['effective_mode'], 'keyword')
        finally:
            os.environ.pop('JOBHUNTER_SEMANTIC', None)
        missing = next(j for j in engine.search_jobs('研发', mode='keyword')['data'] if j['job_title'] == '研发实习生')
        self.assertTrue(missing['uncertainties'])
        # 真实连接失败路径，未发送到付费服务。
        from unittest.mock import patch
        with patch.dict(os.environ, {'JOBHUNTER_AI_ENABLED':'1','JOBHUNTER_AI_KEY':'test-not-a-key','JOBHUNTER_AI_URL':'http://127.0.0.1:1','JOBHUNTER_AI_MODEL':'test'}):
            self.assertEqual(review_candidates('机器人', [models.get_job_by_id(1)])['status'], 'error')
        self.assertEqual(self.client.get('/api/jobs').status_code, 200)
        original_model, original_state = engine._model, dict(engine._state)
        try:
            engine._model = None
            engine._state.update(status='unavailable', message='测试实际不可用状态的降级路径')
            result = self.client.get('/api/jobs?keyword=机器人&mode=hybrid')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json['effective_mode'], 'keyword')
        finally:
            engine._model = original_model
            engine._state.clear()
            engine._state.update(original_state)

    def test_F_cache_invalidation(self):
        if engine.status()['status'] != 'ready':
            self.skipTest('实际模型未加载')
        engine.search_jobs('机器人', mode='semantic')
        with models.get_db_connection() as conn:
            old = dict(conn.execute('SELECT * FROM job_vectors WHERE job_id=2').fetchone())
        changed = {**self.jobs[1], 'job_desc': '岗位职责：参与机械臂操作策略研发，研究模仿学习。任职要求：熟悉 C++、ROS。'}
        models.batch_insert_jobs([changed])
        engine.search_jobs('机器人', mode='semantic')
        with models.get_db_connection() as conn:
            new = dict(conn.execute('SELECT * FROM job_vectors WHERE job_id=2').fetchone())
        self.assertNotEqual(old['content_hash'], new['content_hash'])
        self.assertNotEqual(old['vector'], new['vector'])
        models.batch_insert_jobs([self.jobs[1]])
        from unittest.mock import patch
        with patch.dict(os.environ, {'JOBHUNTER_EMBED_VERSION': 'test-upgrade'}):
            engine.search_jobs('机器人', mode='semantic')
            with models.get_db_connection() as conn:
                row = conn.execute('SELECT * FROM job_vectors WHERE job_id=2 AND model_key=?', (engine.model_key(),)).fetchone()
            self.assertIsNotNone(row)
            self.assertNotEqual(row['model_key'], old['model_key'])

    def test_G_filters_export(self):
        self.assertEqual(self.client.get('/api/jobs?location=北京').json['total'], 0)
        self.assertEqual(self.client.get('/api/jobs?source=构造测试&education=本科&job_type=intern').json['total'], 5)
        response = self.client.get('/api/export?keyword=机器人&mode=keyword&location=上海')
        self.assertEqual(response.status_code, 200)
        wb = load_workbook(BytesIO(response.data))
        self.assertEqual(wb.active.max_row, 3)
        response = self.client.get('/api/export?keyword=机器人&mode=hybrid&location=上海')
        self.assertEqual(response.status_code, 200)

    def test_H_full_text_and_preserve(self):
        job = {**self.jobs[0], 'job_desc': '岗位职责：' + '研发运动规划。'*1000 + '任职要求：Python'}
        models.batch_insert_jobs([job])
        self.assertGreater(len(models.get_job_by_id(1)['job_desc']), 3000)
        models.batch_insert_jobs([{**job, 'job_desc': '', 'description_status': 'missing'}])
        self.assertGreater(len(models.get_job_by_id(1)['job_desc']), 3000)
        models.batch_insert_jobs([self.jobs[0]])

    def test_I_natural_query_unknown(self):
        result = engine.search_jobs('我想找上海的机器人算法实习，偏机械臂操作、模仿学习和 VLA', mode='keyword')
        self.assertEqual(result['inferred_filters']['location'], '上海')
        self.assertEqual(result['inferred_filters']['job_type'], 'intern')
        self.assertIn('未知', result['data'][0]['conditions']['实习时长'])

    def test_J_migration_keeps_existing(self):
        original = models.DATABASE_PATH
        legacy = Path(self.temp.name)/'legacy.db'
        with sqlite3.connect(str(legacy)) as conn:
            conn.execute('CREATE TABLE jobs (id INTEGER PRIMARY KEY, job_title TEXT, company_name TEXT, location TEXT, salary TEXT, job_type TEXT, education TEXT, publish_date TEXT, job_desc TEXT, job_url TEXT UNIQUE, source TEXT, created_at TEXT, updated_at TEXT)')
            conn.execute("INSERT INTO jobs VALUES (77,'旧岗位','旧公司','','','','','','原有描述','https://example.com/old','历史','','')")
        try:
            models.DATABASE_PATH = str(legacy)
            models.init_database()
            models.init_database()
            old = models.get_job_by_id(77)
            self.assertEqual(old['job_desc'], '原有描述')
            self.assertEqual(old['description_status'], 'partial')
            self.assertTrue(list((legacy.parent/'.backups').glob('*.db')))
        finally:
            models.DATABASE_PATH = original

    def test_K_background_and_import(self):
        result = self.client.post('/api/jobs?keyword=机器人&mode=keyword', json={'profile':'本科，Python、ROS，可实习6个月'})
        self.assertIn('Python', result.json['data'][0]['matched_skills'])
        self.assertIn('满足', result.json['data'][0]['conditions']['学历'])
        job = {**self.jobs[0], 'job_desc':'岗位职责：机器人研发。任职要求：Python'}
        response = self.client.post('/api/jobs/import', json={'jobs':[job]})
        self.assertEqual(response.json['updated'], 1)
        self.assertEqual(models.query_jobs()['total'], 5)
        models.batch_insert_jobs([self.jobs[0]])


if __name__ == '__main__':
    unittest.main(verbosity=2)
