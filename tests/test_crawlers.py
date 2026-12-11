import json
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from crawler.base_crawler import CrawlSourceError
from crawler.boss_crawler import BossCrawler
from crawler.official_jobs import _baidu_postings, tencent_jobs
from crawler.website_crawler import WebsiteCrawler


class SourceImportTests(unittest.TestCase):
    def test_boss_config_failure_does_not_block_other_sources(self):
        # 复现旧进程已加载配置、磁盘上的爬虫模块已经更新的情况。
        result = subprocess.run(
            [sys.executable, '-B', '-c', '''
import sys
import config
del config.BOSS_CONFIG

from crawler import NCSSCrawler, WebsiteCrawler
assert 'crawler.boss_crawler' not in sys.modules

try:
    from crawler import BossCrawler
except ImportError as error:
    assert error.name == 'config'
else:
    raise AssertionError('BOSS should require its own configuration')

from crawler.shixiseng_crawler import ShixisengCrawler
from crawler.api_crawler import ApiCrawler
assert NCSSCrawler() and WebsiteCrawler() and ShixisengCrawler() and ApiCrawler()
'''],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class BossTests(unittest.TestCase):
    def test_imports_jobs_from_public_lists_with_source_and_type(self):
        crawler = BossCrawler()
        page = Mock(url='https://www.zhipin.com/school/shixi')
        page.title.return_value = 'BOSS 直聘公开岗位'
        page.goto.return_value = SimpleNamespace(ok=True, status=200)
        page.locator.return_value.evaluate_all.side_effect = [
            [{
                'job_title': '算法工程师', 'company_name': '示例公司', 'industry': '互联网',
                'location': '深圳', 'job_url': 'https://www.zhipin.com/job_detail/abc123.html?from=list',
            }],
            [{
                'job_title': '开发工程师', 'company_name': '示例公司', 'industry': '互联网',
                'location': '深圳', 'job_url': 'https://www.zhipin.com/job_detail/xyz123.html',
            }],
        ]
        crawler.create_page = Mock(return_value=page)
        crawler.random_delay = Mock()
        found = Mock()
        crawler.set_jobs_callback(found)

        jobs = crawler.crawl({'companies': ['示例'], 'locations': ['广东']})

        self.assertEqual([job['job_type'] for job in jobs], ['intern', 'graduate'])
        self.assertEqual(jobs[0]['source'], 'BOSS 直聘')
        self.assertEqual(jobs[0]['job_url'], 'https://www.zhipin.com/job_detail/abc123.html')
        self.assertEqual(found.call_count, 2)
        page.close.assert_called_once()

    def test_stops_on_access_restriction(self):
        crawler = BossCrawler()
        page = Mock()
        page.goto.return_value = SimpleNamespace(ok=False, status=429)
        crawler.create_page = Mock(return_value=page)
        with self.assertRaises(CrawlSourceError):
            crawler.crawl()
        page.goto.assert_called_once()
        page.close.assert_called_once()


class WebsiteTests(unittest.TestCase):
    def test_single_card_on_intern_list_and_relative_detail_link(self):
        crawler = WebsiteCrawler()
        page = Mock(url='https://careers.example.com/campus/list')
        card = Mock()
        card.get_attribute.side_effect = {'href': '../job/123'}.get
        card.query_selector.return_value = None
        card.query_selector_all.return_value = []
        card.inner_text.return_value = '算法工程师\n深圳'
        page.query_selector_all.side_effect = [[card], []]

        jobs = crawler._read_cards(page, intern_only=True, seen=set())

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]['job_type'], 'intern')
        self.assertEqual(jobs[0]['job_title'], '算法工程师')
        self.assertEqual(jobs[0]['job_url'], 'https://careers.example.com/job/123')

    def test_normal_login_link_does_not_block_website(self):
        crawler = WebsiteCrawler()
        page = Mock(url='https://careers.example.com/campus')
        page.title.return_value = '示例公司招聘'
        page.content.return_value = '<nav><a href="/login">登录</a></nav>'
        self.assertFalse(crawler.check_captcha_or_login(page))
        page.url = 'https://careers.example.com/login'
        self.assertTrue(crawler.check_captcha_or_login(page))

    def test_tencent_uses_active_project_and_distinct_pages(self):
        request = Mock()
        request.get.return_value.json.return_value = {
            'data': [{'recruitTypeName': '实习生', 'subProjectList': [
                {'status': 1, 'mappingId': 801, 'projectName': '日常实习'},
                {'status': 0, 'mappingId': 104, 'projectName': '已结束实习'},
            ]}],
        }
        first = [{'positionTitle': '后台开发', 'postId': str(index)} for index in range(20)]
        last = [{'positionTitle': '视觉设计', 'postId': 'new'}]
        request.post.side_effect = [
            SimpleNamespace(ok=True, json=Mock(return_value={'data': {'positionList': rows, 'count': 21}}))
            for rows in (first, last)
        ]
        crawler = SimpleNamespace(context=SimpleNamespace(request=request), max_pages=3, timeout=5000,
                                  random_delay=Mock(), should_stop=lambda: False)

        batches = list(tencent_jobs(crawler))

        self.assertEqual([len(batch) for batch in batches], [20, 1])
        self.assertEqual(batches[1][0]['job_type'], 'intern')
        self.assertTrue(batches[1][0]['job_url'].endswith('?postid=new'))
        payloads = [call.kwargs['data'] for call in request.post.call_args_list]
        self.assertEqual([payload['pageIndex'] for payload in payloads], [1, 2])
        self.assertEqual([payload['projectMappingIdList'] for payload in payloads], [[801], [801]])

    def test_baidu_state_preserves_text_with_undefined(self):
        post = {'name': '测试 undefined 工程师', 'jobId': 'test-id'}
        state = json.dumps({'listData': {'listDetailData': [post]}, 'other': None})
        html = f'<script>window.__INITIAL_DATA__ = {state.replace("null", "undefined")};</script>'
        self.assertEqual(_baidu_postings(html), [post])


if __name__ == '__main__':
    unittest.main()
