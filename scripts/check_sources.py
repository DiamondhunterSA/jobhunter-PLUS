"""有界真实来源检查：各最多一页，记录实际访问限制，不伪造岗位。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
import logging
import time
from config import NCSS_CONFIG, SHIXISENG_CONFIG
from crawler.ncss_crawler import NCSSCrawler
from crawler.shixiseng_crawler import ShixisengCrawler
from models import init_database, batch_insert_jobs


def main():
    init_database()
    report = {}
    logging.basicConfig(level=logging.INFO)
    for crawler_class in (NCSSCrawler, ShixisengCrawler):
        crawler = crawler_class()
        crawler.max_pages = 1
        crawler.timeout = 20000
        crawler.max_retries = 1
        deadline = time.monotonic() + 65
        crawler.set_stop_check(lambda: time.monotonic() > deadline)
        if isinstance(crawler, NCSSCrawler):
            enrich = crawler._enrich_jobs
            crawler._enrich_jobs = lambda jobs, max_count=50: enrich(jobs, max_count=3)
        else:
            enrich = crawler.enrich_jobs
            crawler.enrich_jobs = lambda jobs, max_count=50: enrich(jobs, max_count=3)
        try:
            jobs = crawler.run({'keywords': ['机械臂']})
            inserted, updated = batch_insert_jobs(jobs)
            report[crawler_class.__name__] = {'received': len(jobs), 'inserted': inserted, 'updated': updated,
                'with_description': sum(bool(j.get('job_desc')) for j in jobs),
                'limitation': '零结果不能证明来源可用；请检查登录、接口和查询范围' if not jobs else '本次仅一页，最多3个详情',
                'samples': jobs[:3]}
        except Exception as e:
            report[crawler_class.__name__] = {'received': 0, 'error': type(e).__name__, 'limitation': str(e)[:500]}
        print(crawler_class.__name__, {k:v for k,v in report[crawler_class.__name__].items() if k!='samples'})
    Path('validation-output').mkdir(exist_ok=True)
    Path('validation-output/source-results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
