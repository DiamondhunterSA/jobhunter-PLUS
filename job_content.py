"""统一岗位内容契约：不截断原文，不把摘要宣称为完整详情。"""
import re
from html import unescape
from html.parser import HTMLParser


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1
        if tag in ('br', 'p', 'div', 'li', 'h3', 'h4'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)
        if tag in ('p', 'div', 'li'):
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def clean_html(value):
    if isinstance(value, list):
        value = '\n'.join(str(x) for x in value if x)
    parser = _Text()
    parser.feed(str(value or ''))
    return re.sub(r'\n\s*\n+', '\n', unescape(''.join(parser.parts))).strip()


def normalize_job(job):
    data = dict(job)
    for field in ('job_desc', 'responsibilities', 'requirements'):
        data[field] = clean_html(data.get(field, ''))
    desc = data['job_desc']
    # 只在有明确标题时拆分；无标题保留整段，避免凭空归类。
    match = re.search(r'(任职要求|岗位要求|职位要求|任职资格|招聘要求)\s*[:：]?', desc)
    if match and not data['requirements']:
        data['requirements'] = desc[match.end():].strip()
        data['responsibilities'] = data['responsibilities'] or desc[:match.start()].strip()
    if not desc:
        data['job_desc'] = '\n'.join(x for x in (data['responsibilities'], data['requirements']) if x)
    if 'description_status' not in data:
        data['description_status'] = 'partial' if data['job_desc'] else 'missing'
    if not data['job_desc']:
        data['description_status'] = 'missing'
    data['description_error'] = data.get('description_error', '')
    if data['description_status'] != 'complete' and not data['description_error']:
        data['description_error'] = '仅有列表内容或未经核验的历史描述' if data['job_desc'] else '来源未返回描述或尚未补抓详情'
    data['content_origin'] = data.get('content_origin', 'list')
    data['job_type'] = data.get('job_type') or 'unknown'
    return data


def mark_detail_pending(jobs, budget):
    for index, job in enumerate(jobs):
        if job.get('description_status') == 'complete':
            continue
        job['description_status'] = 'partial' if job.get('job_desc') else 'missing'
        job['description_error'] = '详情补抓数量上限，尚未访问' if index >= budget else '详情尚未成功解析（访问失败、登录限制或选择器不匹配）'


def mark_detail(job, text, specific=True):
    job['job_desc'] = clean_html(text)
    job['content_origin'] = 'detail'
    duties = any(word in text for word in ('岗位职责', '工作职责', '职位描述', '工作内容'))
    requirements = any(word in text for word in ('任职要求', '职位要求', '岗位要求', '任职资格', '招聘要求'))
    job['description_status'] = 'complete' if specific and duties and requirements else 'partial'
    job['description_error'] = '' if job['description_status'] == 'complete' else '已取得详情文本，但职责和要求未同时确认，或使用了通用页面选择器'
