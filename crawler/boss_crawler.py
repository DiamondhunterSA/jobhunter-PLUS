"""读取 BOSS 直聘的公开实习与校招列表。"""

import re
from urllib.parse import urljoin, urlsplit

from config import BOSS_CONFIG, JOB_TYPE_GRADUATE, JOB_TYPE_INTERN, SOURCE_BOSS
from .base_crawler import BaseCrawler, CrawlSourceError, matches_locations


class BossCrawler(BaseCrawler):
    use_stealth = False
    java_script_enabled = False
    LISTINGS = (
        ('/school/shixi', JOB_TYPE_INTERN, '实习'),
        ('/school/', JOB_TYPE_GRADUATE, '校招'),
    )

    def __init__(self):
        super().__init__(BOSS_CONFIG)

    def crawl(self, filters=None):
        filters = filters or {}
        jobs = []
        seen = set()
        found = 0
        page = self.create_page()
        try:
            for index, (path, job_type, label) in enumerate(self.LISTINGS):
                if self.should_stop():
                    break
                if index:
                    self.random_delay()
                if self.should_stop():
                    break
                self.report_progress(f'BOSS 直聘 · 正在抓取公开{label}列表', len(jobs))
                url = urljoin(self.config['base_url'], path)
                response = page.goto(url, wait_until='domcontentloaded', timeout=self.timeout)
                if (response and response.status in (401, 403, 429)) or self.check_captcha_or_login(page):
                    raise CrawlSourceError('BOSS 直聘公开列表当前要求登录或验证，或限制了访问频率')
                if not response or not response.ok:
                    raise CrawlSourceError(f'BOSS 直聘公开{label}列表加载失败')

                rows = self._read_listing(page, job_type)
                found += len(rows)
                batch = []
                for job in rows:
                    if job['job_url'] in seen or not self._matches_filters(job, filters):
                        continue
                    seen.add(job['job_url'])
                    batch.append(job)
                jobs.extend(batch)
                self.emit_jobs(batch)
        finally:
            page.close()

        if not found and not self.should_stop():
            raise CrawlSourceError('BOSS 直聘公开列表未返回可读取的岗位')
        return jobs

    def _read_listing(self, page, job_type):
        rows = page.locator('a[href*="/job_detail/"]').evaluate_all('''links => {
            const text = element => (element?.textContent || '').trim();
            return links.map(link => {
                const card = link.closest('.job-card-wrapper') || link;
                const tags = [...link.querySelectorAll('.tag-list li, .job-tag-list li')].map(text);
                return {
                    job_title: text(link.querySelector('.job-name')),
                    company_name: text(card.querySelector('.company-logo, .company-name')),
                    location: text(link.querySelector('.job-area, .tag-list > li:first-child')),
                    salary: text(link.querySelector('.job-salary')),
                    industry: text(card.querySelector('.company-tag-list li')),
                    education: tags.find(tag => /^(博士|硕士|本科|大专|中专|高中|学历不限)$/.test(tag)) || '',
                    job_url: link.href,
                };
            });
        }''')
        jobs = []
        for row in rows:
            url = urlsplit(row['job_url'])
            if url.hostname != urlsplit(self.config['base_url']).hostname:
                continue
            if not row['job_title'] or not row['company_name'] or not re.fullmatch(r'/job_detail/[-\w~]+\.html', url.path):
                continue
            jobs.append({
                **row,
                'job_url': urljoin(self.config['base_url'], url.path),
                'job_type': job_type,
                'source': SOURCE_BOSS,
                'description_error': '公开列表未提供岗位正文，请打开原职位链接',
            })
        return jobs

    @staticmethod
    def _matches_filters(job, filters):
        companies = filters.get('companies') or []
        if companies and not any(company.casefold() in job['company_name'].casefold() for company in companies):
            return False
        industries = filters.get('industries') or []
        if industries and not any(job['industry'] in name.split('/') for name in industries):
            return False
        if not matches_locations(job['location'], filters.get('locations')):
            return False
        keywords = filters.get('keywords') or []
        text = f"{job['job_title']} {job['company_name']} {job['industry']}".casefold()
        if job['job_type'] == JOB_TYPE_INTERN:
            text += ' 实习 实习生'
        if job['job_type'] == JOB_TYPE_GRADUATE:
            text += ' 校招 应届生'
        return not keywords or any(keyword.casefold() in text for keyword in keywords)
