# -*- coding: utf-8 -*-
"""
企业官网爬虫，优先读取已适配的招聘列表。
"""

import logging
import json
import re
from urllib.parse import parse_qs, urljoin, urlsplit

from .base_crawler import BaseCrawler, CrawlSourceError, matches_locations
from .official_jobs import PUBLIC_JOB_LISTS
from job_content import mark_detail, mark_detail_pending
from config import JOB_TYPE_GRADUATE, JOB_TYPE_INTERN, WEBSITE_CONFIG, SOURCE_WEBSITE

# 配置日志
logger = logging.getLogger(__name__)


class WebsiteCrawler(BaseCrawler):
    """
    通用官网爬虫类
    读取公司配置文件，遍历各公司招聘官网，智能解析岗位信息
    """
    
    use_stealth = False

    def __init__(self):
        """初始化通用官网爬虫"""
        super().__init__(WEBSITE_CONFIG)
        self.config_file = WEBSITE_CONFIG['config_file']
        self.job_list_selectors = WEBSITE_CONFIG['job_list_selectors']
        self.job_card_selectors = WEBSITE_CONFIG['job_card_selectors']
        self.companies = []
        self.failures = []
    
    def load_companies(self):
        """
        从配置文件加载公司列表
        
        Returns:
            list: 公司配置列表
        """
        try:
            with open(self.config_file, 'r', encoding='utf-8') as f:
                self.companies = json.load(f)
            logger.info(f"成功加载 {len(self.companies)} 家公司配置")
            return self.companies
        except Exception as e:
            logger.error(f"加载公司配置文件失败: {e}")
            return []
    
    def crawl(self, filters=None):
        """
        执行通用官网爬虫的抓取任务

        遍历配置文件中的所有公司，逐一抓取其招聘官网的岗位信息

        Args:
            filters: 定向抓取过滤条件 dict，可选键: companies, industries, locations

        Returns:
            list: 抓取到的岗位数据列表
        """
        all_jobs = []

        # 加载公司配置
        companies = self.load_companies()
        if not companies:
            logger.error("未加载到公司配置，无法执行抓取")
            return all_jobs

        # 按过滤条件筛选公司
        if filters:
            filtered = []
            for c in companies:
                name = c.get('name', '')
                industry = c.get('industry', '')
                # 按公司名过滤
                if filters.get('companies') and name not in filters['companies']:
                    continue
                # 按行业过滤
                if filters.get('industries') and industry not in filters['industries']:
                    continue
                filtered.append(c)
            companies = filtered
            logger.info(f"定向过滤后剩余 {len(companies)} 家公司")

        # 同名公司的专用列表只请求一次，通用列表保留不同入口。
        unique = {}
        for company in companies:
            name = company.get('name', '未知公司')
            key = (name, '') if name in PUBLIC_JOB_LISTS else (name, company.get('url'))
            unique.setdefault(key, company)
        companies = sorted(unique.values(), key=lambda company: (
            company.get('name') not in PUBLIC_JOB_LISTS and not company.get('intern_url')
        ))
        total_companies = len(companies)
        seen = set()
        self.failures = []
        locations = (filters or {}).get('locations')

        for idx, company in enumerate(companies, 1):
            if self.should_stop():
                break
            company_name = company.get('name', '未知公司')
            company_url = company.get('url', '')
            
            if not company_url:
                logger.warning(f"[{idx}/{total_companies}] {company_name} 未配置URL，跳过")
                continue
            
            logger.info(f"[{idx}/{total_companies}] 开始抓取: {company_name} - {company_url}")
            self.report_progress(
                f"[{idx}/{total_companies}] 正在抓取: {company_name}",
                len(all_jobs)
            )
            
            count = 0
            try:
                fetch = PUBLIC_JOB_LISTS.get(company_name)
                batches = fetch(self) if fetch else self._crawl_company(company)
                for batch in batches:
                    new_jobs = []
                    for job in batch:
                        if not job.get('job_title') or not job.get('job_url') or job['job_url'] in seen:
                            continue
                        if not matches_locations(job.get('location', ''), locations):
                            continue
                        seen.add(job['job_url'])
                        new_jobs.append({
                            **job, 'company_name': company_name,
                            'industry': company.get('industry', ''), 'source': SOURCE_WEBSITE,
                        })
                    all_jobs.extend(new_jobs)
                    self.emit_jobs(new_jobs)
                    count += len(new_jobs)
                    if self.should_stop():
                        break
            except Exception as e:
                logger.error(f"[{idx}/{total_companies}] {company_name} 抓取异常: {e}")
                message = str(e) if isinstance(e, CrawlSourceError) else '访问或解析失败'
                self.failures.append(f'{company_name}（{message}）')
            logger.info(f"[{idx}/{total_companies}] {company_name} 抓取到 {count} 条岗位")
            
            # 每家公司之间随机延迟
            if idx < total_companies and not self.should_stop():
                self.random_delay()

        if self.failures and not all_jobs and not self.should_stop():
            raise CrawlSourceError('官网未取得岗位。' + '、'.join(self.failures[:3]))
        logger.info(f"通用官网爬虫完成，共抓取 {len(all_jobs)} 条岗位数据")
        return all_jobs
    
    def _crawl_company(self, company):
        """抓取配置入口及官网公开的实习列表。"""
        entries = [(company['url'], False)]
        if company.get('intern_url'):
            entries.insert(0, (company['intern_url'], True))
        discover_intern_url = not company.get('intern_url')
        seen = set()
        opened_listing = False
        page = self.create_page()
        detail_budget = 30
        try:
            while entries and not self.should_stop() and len(seen) < 50:
                url, intern_only = entries.pop(0)
                if not self.safe_goto(page, url):
                    continue
                if self.check_captcha_or_login(page):
                    logger.warning('%s 需要登录或人机验证', page.url)
                    continue
                opened_listing = True
                if intern_only and company.get('intern_job_selector'):
                    self.safe_wait_for_selector(page, company['intern_job_selector'], timeout=8000)
                if discover_intern_url:
                    discover_intern_url = False
                    intern_url = self._find_intern_url(page)
                    if intern_url:
                        entries.extend([(intern_url, True), (url, False)])
                        continue

                for number in range(1, self.max_pages + 1):
                    if self.should_stop():
                        break
                    batch = self._read_cards(page, intern_only, seen)
                    if not batch and number == 1 and not self.should_stop():
                        page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
                        page.wait_for_timeout(700)
                        batch = self._read_cards(page, intern_only, seen)
                    if not batch:
                        break
                    if not intern_only:
                        mark_detail_pending(batch, detail_budget)
                        self._enrich_job_details(batch[:detail_budget])
                        detail_budget -= min(detail_budget, len(batch))
                    yield batch
                    if self.should_stop() or len(seen) >= 50 or number == self.max_pages:
                        break
                    next_button = page.query_selector(
                        'a[rel="next"], button[aria-label="下一页"], button[title="下一页"], '
                        '.ant-pagination-next:not(.ant-pagination-disabled) button'
                    )
                    if not next_button or not next_button.is_enabled():
                        break
                    next_button.click(timeout=3000)
                    page.wait_for_timeout(1000)
        finally:
            page.close()
        if not opened_listing and not self.should_stop():
            raise CrawlSourceError('招聘入口无法访问或需要验证')

    def _read_cards(self, page, intern_only, seen):
        jobs = []
        for element in self._find_job_elements(page):
            if len(seen) >= 50 or self.should_stop():
                break
            try:
                job = self._parse_job_element(element, page.url, intern_only)
                if job and job['job_title'] and job['job_url'] not in seen:
                    seen.add(job['job_url'])
                    jobs.append(job)
            except Exception as e:
                logger.debug(f'解析岗位元素失败: {e}')
        return jobs

    def _find_job_elements(self, page):
        selectors = [selector for selector in self.job_card_selectors if selector not in ('li', 'tr')]
        list_selectors = ', '.join(self.job_list_selectors)
        card_selectors = ', '.join([*selectors, f':is({list_selectors}) :is(li, tr)'])
        cards = page.query_selector_all(card_selectors)
        links = page.query_selector_all(
            'a[href*="job" i], a[href*="position" i], a[href*="recruit" i], a[href*="detail" i]'
        )
        return cards + links

    @staticmethod
    def _find_intern_url(page):
        """从招聘站的导航中识别公开实习入口。"""
        for link in page.query_selector_all('a[href]'):
            text = ' '.join(link.inner_text().split())
            if not re.fullmatch(r'(?:进入)?(?:日常|暑期|应届|转正)?实习(?:生)?(?:招聘官网|招聘|岗位|职位)?', text):
                continue
            url = urljoin(page.url, link.get_attribute('href') or '')
            target = urlsplit(url)
            if (
                target.scheme in ('http', 'https') and target.netloc == urlsplit(page.url).netloc
                and url != page.url and not WebsiteCrawler._detail_url(page.url, url)
            ):
                return url
        return ''

    @staticmethod
    def _detail_url(base_url, href):
        url = urlsplit(urljoin(base_url, href))
        if not href or url.scheme not in ('http', 'https') or url.netloc != urlsplit(base_url).netloc:
            return ''
        route = url.fragment if url.fragment.startswith('/') else url.path
        path, _, query = route.partition('?')
        details = re.search(
            r'/(?:jobs?|positions?|job[_-]detail|opening|vacanc(?:y|ies)|detail)/'
            r'(?:[\w~-]+/)*[\w~-]*\d[\w~.-]*/?$', path, re.I,
        )
        detail_page = re.search(r'(?:[/_-]detail|/view)(?:\.html)?/?$', path, re.I)
        if details or (detail_page and set(parse_qs(query or url.query).keys()) & {
            'id', 'pid', 'postid', 'jobId', 'positionId', 'jobUnionId',
        }):
            return url.geturl()
        return ''
    
    # 广告/推广相关关键词
    AD_KEYWORDS = [
        '广告', '推广', 'banner', 'ad-', '-ad', 'sponsor', 'promo',
        'hot-list', 'recommend', 'promotion', 'marketing-banner',
        'sidebar', 'footer', 'header', 'nav', 'menu', 'breadcrumb',
    ]

    def _is_ad_element(self, element):
        """
        判断元素是否为广告或非岗位内容

        Args:
            element: DOM 元素

        Returns:
            bool: True 表示是广告
        """
        # 检查 class 和 id 是否包含广告关键词
        try:
            class_attr = element.get_attribute('class') or ''
            id_attr = element.get_attribute('id') or ''
            attrs = (class_attr + ' ' + id_attr).lower()

            for kw in self.AD_KEYWORDS:
                if kw in attrs:
                    return True

            # 检查是否包含广告链接模式
            links = element.query_selector_all('a[href]')
            for link in links:
                href = (link.get_attribute('href') or '').lower()
                domain = urlsplit(href).hostname or ''
                if domain.split('.')[0] in ('ad', 'ads', 'click', 'track', 'redirect'):
                    return True

        except Exception:
            pass

        return False

    def _parse_job_element(self, element, base_url, intern_only=False):
        """
        解析单个岗位元素，提取岗位信息

        使用多种策略智能提取字段

        Args:
            element: 岗位元素
            base_url: 基础URL
            intern_only: 是否来自明确的实习列表

        Returns:
            dict: 岗位数据字典，如果判定为广告则返回 None
        """
        href = element.get_attribute('href')
        links = [href] if href else [link.get_attribute('href') for link in element.query_selector_all('a[href]')]
        urls = {url for link in links if link and (url := self._detail_url(base_url, link))}
        if len(urls) != 1:
            return None
        job_data = {
            'job_title': '',
            'location': '',
            'salary': '',
            'job_type': 'unknown',  # 列表未说明类型时不猜测
            'education': '',
            'publish_date': '',
            'job_desc': '',
            'job_url': urls.pop(),
        }

        # 获取元素的完整文本
        full_text = element.inner_text().strip()

        # 过滤广告元素
        if not full_text or self._is_ad_element(element):
            return None

        # 提取岗位名称
        # 策略1: 查找标题元素
        title_selectors = [
            'h1', 'h2', 'h3', 'h4', 'h5',
            '.title', '.name', '.job-title', '.position-name', '.target-color-container',
            '[class*="title"]', '[class*="name"]',
            'a',  # 链接文本通常是岗位名称
        ]

        for selector in title_selectors:
            el = element.query_selector(selector)
            if el:
                text = el.inner_text().strip()
                if text and len(text) < 100:  # 标题不应该太长
                    job_data['job_title'] = text
                    break

        # 如果没找到标题，使用元素的第一行文本
        lines = [line.strip() for line in full_text.splitlines() if line.strip()]
        if not job_data['job_title']:
            job_data['job_title'] = lines[0][:80]
        
        # 提取工作地点
        location_patterns = [
            r'(北京|上海|广州|深圳|杭州|成都|武汉|南京|西安|重庆|天津|苏州|长沙|郑州|青岛|大连|厦门|合肥|福州|济南|昆明|贵阳|南昌|太原|石家庄|哈尔滨|长春|沈阳|南宁|兰州|银川|西宁|乌鲁木齐|呼和浩特|拉萨|海口|三亚|珠海|东莞|佛山|中山|惠州|无锡|常州|徐州|宁波|温州|嘉兴|绍兴|金华|台州|泉州|漳州|龙岩|三明|南平|宁德|莆田|晋江|石狮|南安|惠安|安溪|永春|德化|金门|连江|罗源|闽清|永泰|平潭|长乐|福清|闽侯)',
            r'([A-Z][a-z]+(?:\s[A-Z][a-z]+)*)',  # 英文城市名
        ]
        
        for pattern in location_patterns:
            match = re.search(pattern, full_text)
            if match:
                job_data['location'] = match.group(1)
                break
        
        # 提取薪资
        salary_patterns = [
            r'(\d+[kK]-\d+[kK])',
            r'(\d+-\d+[kK])',
            r'(\d+万-\d+万)',
            r'(\d+-\d+万)',
            r'(\d+元/月)',
            r'(\d+-\d+元/月)',
            r'(面议)',
        ]
        
        for pattern in salary_patterns:
            match = re.search(pattern, full_text, re.IGNORECASE)
            if match:
                job_data['salary'] = match.group(1)
                break
        
        # 提取学历要求
        education_patterns = [
            r'(博士|硕士|本科|大专|高中|中专|不限)',
            r'(PhD|Master|Bachelor|Diploma)',
        ]
        
        for pattern in education_patterns:
            match = re.search(pattern, full_text, re.IGNORECASE)
            if match:
                job_data['education'] = match.group(1)
                break
        
        # 提取发布时间
        date_patterns = [
            r'(\d{4}[-/]\d{1,2}[-/]\d{1,2})',
            r'(\d{1,2}[-/]\d{1,2})',
            r'(\d+天前)',
            r'(\d+小时前)',
            r'(今天|昨天)',
        ]
        
        for pattern in date_patterns:
            match = re.search(pattern, full_text)
            if match:
                job_data['publish_date'] = self.parse_relative_date(match.group(1))
                break
        
        # 判断岗位类型
        title_lower = job_data.get('job_title', '').lower()
        intern_label = {'实习', '实习生', '日常实习', '暑期实习', '转正实习'}.intersection(lines)
        if intern_only or intern_label or '实习' in title_lower or re.search(r'\bintern(?:ship)?s?\b', title_lower):
            job_data['job_type'] = JOB_TYPE_INTERN
        elif any(word in title_lower for word in ('校招', '应届', 'graduate')):
            job_data['job_type'] = JOB_TYPE_GRADUATE
        
        return job_data
    
    def _enrich_job_details(self, jobs):
        """
        为岗位列表补充详情描述
        
        访问每个岗位的详情页，提取完整的岗位描述
        
        Args:
            jobs: 岗位数据列表
        """
        for job in jobs:
            if self.should_stop():
                break
            if not job.get('job_url') or job.get('job_desc'):
                continue
            
            try:
                detail_page = self.create_page()
                
                try:
                    if self.safe_goto(detail_page, job['job_url']):
                        # 查找详情内容
                        detail_selectors = [
                            '.job-detail', '.detail-content', '.job-desc',
                            '.position-detail', '.job-content', '.content',
                            '[class*="detail"]', '[class*="desc"]',
                            'article', 'main',
                        ]
                        
                        for selector in detail_selectors:
                            detail_el = detail_page.query_selector(selector)
                            if detail_el:
                                text = detail_el.inner_text().strip()
                                if len(text) > 50:
                                    mark_detail(job, text, specific=False)
                                    break
                        
                        # 如果没找到详情，尝试获取页面主体
                        if not job.get('job_desc'):
                            body = detail_page.query_selector('main') or detail_page.query_selector('body')
                            if body:
                                text = body.inner_text().strip()
                                if len(text) > 100:
                                    mark_detail(job, text, specific=False)
                finally:
                    detail_page.close()
                
                # 随机延迟
                self.random_delay(1, 2)
                
            except Exception as e:
                logger.debug(f"获取岗位详情失败: {job.get('job_url')} - {e}")
                continue


def run_website_crawler():
    """
    运行通用官网爬虫的入口函数
    
    Returns:
        list: 抓取到的岗位数据列表
    """
    crawler = WebsiteCrawler()
    return crawler.run()
