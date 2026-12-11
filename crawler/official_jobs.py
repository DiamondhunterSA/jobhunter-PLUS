"""已核对的企业官网岗位列表。"""

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from config import JOB_TYPE_GRADUATE, JOB_TYPE_INTERN
from .base_crawler import CrawlSourceError


TENCENT = 'https://join.qq.com'
MEITUAN = 'https://zhaopin.meituan.com'
BAIDU = 'https://talent.baidu.com/jobs'
ALIBABA = 'https://campus-talent.alibaba.com'
PAGE_SIZE = 20
CHINA_TIME = timezone(timedelta(hours=8))
logger = logging.getLogger(__name__)


def _read_json(response):
    if not response.ok:
        raise CrawlSourceError(f'岗位接口返回 HTTP {response.status}')
    try:
        data = response.json()
    except ValueError as exc:
        raise CrawlSourceError('岗位接口未返回 JSON') from exc
    if not isinstance(data, dict):
        raise CrawlSourceError('岗位接口返回格式已变更')
    return data


def _date(milliseconds):
    if isinstance(milliseconds, (int, float)) and milliseconds > 0:
        return datetime.fromtimestamp(milliseconds / 1000, CHINA_TIME).date().isoformat()
    return ''


def _pages(crawler, load, size=PAGE_SIZE):
    for number in range(1, crawler.max_pages + 1):
        if crawler.should_stop():
            break
        if number > 1:
            crawler.random_delay(1, 2)
        if crawler.should_stop():
            break
        rows, total = load(number)
        if not isinstance(rows, list):
            raise CrawlSourceError('岗位列表字段缺失')
        if not rows:
            break
        yield rows
        if len(rows) < size or (isinstance(total, int) and number * size >= total):
            break


def tencent_jobs(crawler):
    request = crawler.context.request
    timeout = min(crawler.timeout, 15000)
    projects = _read_json(request.get(f'{TENCENT}/api/v1/position/getProjectMapping', timeout=timeout)).get('data')
    if not isinstance(projects, list) or not projects:
        raise CrawlSourceError('腾讯招聘项目分类未返回')
    groups = {JOB_TYPE_INTERN: [], JOB_TYPE_GRADUATE: []}
    for project in projects:
        for item in project.get('subProjectList') or []:
            if item.get('status') != 1 or not item.get('mappingId'):
                continue
            label = f"{item.get('projectName', '')} {project.get('recruitTypeName', '')}"
            if '实习' in label:
                groups[JOB_TYPE_INTERN].append(item['mappingId'])
            elif any(word in label for word in ('应届', '校招', '校园招聘')):
                groups[JOB_TYPE_GRADUATE].append(item['mappingId'])

    for job_type, project_ids in groups.items():
        if not project_ids:
            continue

        def load(number):
            payload = {
                'projectIdList': [], 'projectMappingIdList': project_ids,
                'keyword': '', 'bgList': [], 'workCountryType': 0,
                'workCityList': [], 'recruitCityList': [], 'positionFidList': [],
                'pageIndex': number, 'pageSize': PAGE_SIZE,
            }
            result = _read_json(request.post(
                f'{TENCENT}/api/v1/position/searchPosition', data=payload, timeout=timeout
            ))
            data = result.get('data') or {}
            return data.get('positionList'), data.get('count')

        for rows in _pages(crawler, load):
            yield [
                {
                    'job_title': row.get('positionTitle') or '',
                    'job_type': job_type,
                    'location': ' / '.join((row.get('workCities') or '').split()),
                    'job_url': f"{TENCENT}/post_detail.html?postid={row['postId']}",
                    'content_origin': 'api_list',
                }
                for row in rows if row.get('postId')
            ]


def meituan_jobs(crawler):
    request = crawler.context.request
    timeout = min(crawler.timeout, 15000)
    campaigns = ((['6'], JOB_TYPE_INTERN), (['2'], JOB_TYPE_INTERN), ([], JOB_TYPE_GRADUATE))
    for codes, job_type in campaigns:
        def load(number):
            job_types = [{'code': '4', 'subCode': codes}] if codes else [
                {'code': '1', 'subCode': []}, {'code': '2', 'subCode': []},
            ]
            payload = {
                'page': {'pageNo': number, 'pageSize': PAGE_SIZE},
                'jobShareType': '1', 'keywords': '', 'cityList': [], 'department': [],
                'jfJgList': [], 'specialCode': [], 'typeCode': codes, 'jobType': job_types,
            }
            result = _read_json(request.post(
                f'{MEITUAN}/api/official/job/getJobList', data=payload, timeout=timeout
            ))
            data = result.get('data') or {}
            return data.get('list'), (data.get('page') or {}).get('totalCount')

        for rows in _pages(crawler, load):
            yield [
                {
                    'job_title': row.get('name') or '',
                    'job_type': JOB_TYPE_INTERN if str(row.get('jobSpecialCode')) in ('2', '6') else job_type,
                    'location': ' / '.join(city['name'] for city in row.get('cityList') or [] if city.get('name')),
                    'publish_date': _date(row.get('refreshTime')),
                    'responsibilities': row.get('jobDuty') or '',
                    'requirements': row.get('jobRequirement') or '',
                    'job_url': f"{MEITUAN}/web/position/detail?jobUnionId={row['jobUnionId']}",
                    'content_origin': 'api_list',
                }
                for row in rows if row.get('jobUnionId')
            ]


def _baidu_postings(html):
    marker = re.search(r'window\.__INITIAL_DATA__\s*=\s*', html)
    if not marker:
        raise CrawlSourceError('百度招聘页面未返回岗位列表')
    script = html[marker.end():].split('</script>', 1)[0]
    # 页面内嵌的是对象字面量。将字符串之外的 undefined 转为 JSON 的 null。
    payload = re.sub(r'("(?:\\.|[^"\\])*")|\bundefined\b', lambda m: m[1] or 'null', script)
    try:
        state, _ = json.JSONDecoder().raw_decode(payload)
        return state['listData']['listDetailData']
    except (ValueError, TypeError, KeyError) as exc:
        raise CrawlSourceError('百度招聘岗位列表格式已变更') from exc


def baidu_jobs(crawler):
    request = crawler.context.request
    for category, job_type in (('INTERN', JOB_TYPE_INTERN), ('GRADUATE', JOB_TYPE_GRADUATE)):
        if crawler.should_stop():
            break
        response = request.get(
            f'{BAIDU}/list', params={'recruitType': category}, timeout=min(crawler.timeout, 15000)
        )
        if not response.ok:
            raise CrawlSourceError(f'百度招聘列表返回 HTTP {response.status}')
        yield [
            {
                'job_title': row.get('name') or '',
                'job_type': job_type,
                'location': row.get('workPlace') or '',
                'publish_date': row.get('publishDate') or '',
                'education': row.get('education') or '',
                'responsibilities': row.get('workContent') or '',
                'job_url': f"{BAIDU}/detail/{category}/{row['jobId']}",
            }
            for row in _baidu_postings(response.text()) if row.get('jobId')
        ]


def alibaba_jobs(crawler):
    page = crawler.create_page()
    timeout = min(crawler.timeout, 15000)
    opened_list = False
    try:
        for program, job_type in (
            ('日常实习生', JOB_TYPE_INTERN),
            ('研究型实习生', JOB_TYPE_INTERN),
            (re.compile(r'^\d{4}届应届生$'), JOB_TYPE_GRADUATE),
        ):
            if crawler.should_stop():
                break
            response = page.goto(f'{ALIBABA}/campus/index', wait_until='domcontentloaded', timeout=timeout)
            if not response or not response.ok or crawler.check_captcha_or_login(page):
                raise CrawlSourceError('阿里巴巴校园招聘入口无法访问')
            cards = page.locator('[class*="Portal--openCardContent--"]')
            cards.first.wait_for(timeout=timeout)
            card = cards.filter(
                has=page.get_by_text(program, exact=True)
            )
            button = card.get_by_role('button', name='去投递')
            if not button.count():
                continue
            try:
                with page.expect_response(
                    lambda res: res.url.split('?', 1)[0] == f'{ALIBABA}/position/search'
                    and res.request.method == 'POST',
                    timeout=timeout,
                ) as search:
                    button.click(timeout=min(timeout, 5000))
            except PlaywrightTimeout:
                logger.info('阿里巴巴项目 %s 当前未打开职位列表', program)
                continue
            first = search.value
            payload = first.request.post_data_json
            size = payload['pageSize']
            headers = {
                name: value for name, value in first.request.headers.items()
                if name in ('accept', 'content-type', 'x-xsrf-token')
            }

            def load(number):
                response = first if number == 1 else page.request.post(
                    first.url, data={**payload, 'pageIndex': number}, headers=headers, timeout=timeout
                )
                data = _read_json(response).get('content') or {}
                return data.get('datas'), data.get('totalCount')

            for rows in _pages(crawler, load, size=size):
                opened_list = True
                yield [
                    {
                        'job_title': row.get('name') or '',
                        'job_type': job_type,
                        'location': ' / '.join(row.get('workLocations') or []),
                        'publish_date': _date(row.get('publishTime') or row.get('modifyTime')),
                        'responsibilities': row.get('description') or '',
                        'requirements': row.get('requirement') or '',
                        'job_url': f"{ALIBABA}/campus/position/{row['id']}",
                        'content_origin': 'api_list',
                    }
                    for row in rows if row.get('id')
                ]
        if not opened_list and not crawler.should_stop():
            raise CrawlSourceError('阿里巴巴招聘项目未返回岗位')
    finally:
        page.close()


PUBLIC_JOB_LISTS = {
    '腾讯': tencent_jobs,
    '美团': meituan_jobs,
    '百度': baidu_jobs,
    '阿里巴巴': alibaba_jobs,
}
