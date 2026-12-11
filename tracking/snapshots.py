"""解析用户复制的飞书招聘应聘记录文本。不读取浏览器凭据。"""
import hashlib
import re
from datetime import datetime
from urllib.parse import urlsplit
from .domain import text, web_url

TITLE = re.compile(r'(?P<title>[^\n]+?)\s*第\s*(?P<choice>\d+)\s*志愿')
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
STATUS_MAP = {
    '投递简历': 'submitted', '已投递': 'submitted', '评估中': 'review',
    '简历筛选': 'screening', '笔试中': 'assessment', '测评中': 'assessment',
    '面试中': 'interview', '已录用': 'offer', '已拒绝': 'rejected', '已撤回': 'withdrawn',
}


def parse_feishu_snapshot(source, page_url, page_text):
    """只解析有明确日期的已发生步骤；无日期的未来步骤不作为当前进度。"""
    page_url = web_url(page_url, required=True)
    expected = urlsplit(source.get('portal_url', ''))
    parsed = urlsplit(page_url)
    if not expected.hostname or not expected.hostname.endswith('.jobs.feishu.cn'):
        raise ValueError('该来源暂未支持飞书应聘记录文本解析')
    if parsed.scheme != 'https' or parsed.hostname != expected.hostname or not parsed.path.rstrip('/').endswith('/position/application'):
        raise ValueError('请提供此官网“应聘记录”页面的原始地址')
    content = text(page_text, 100000).replace('\ufffc', '')
    matches = list(TITLE.finditer(content))
    if not matches or '应聘记录' not in content:
        raise ValueError('未找到带志愿顺序的应聘记录；请在记录页面全选复制正文')
    records = []
    seen = set()
    for index, match in enumerate(matches):
        title = match['title'].strip()
        block = content[match.end():matches[index+1].start() if index+1<len(matches) else len(content)]
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        steps = []
        for pos, line in enumerate(lines):
            if DATE.fullmatch(line) and pos > 0:
                datetime.strptime(line, '%Y-%m-%d')
                # 仅采用结构明确的“状态行 + 日期行”。
                previous = lines[pos-1]
                if len(previous) <= 30 and not DATE.fullmatch(previous):
                    steps.append((previous, line))
        submitted = next((date for status, date in steps if status in ('投递简历','已投递')), None)
        if not submitted:
            raise ValueError('部分岗位缺少明确投递日期，未导入；请逐条人工补录，避免错误去重')
        identity = title + '\0' + submitted
        if identity in seen:
            raise ValueError('发现同名同日的多条申请，无法可靠区分，请人工录入')
        seen.add(identity)
        current, occurred_at = steps[-1]
        records.append({
            # 页面文本没有官方申请ID。独立 snapshot 命名空间，不冒充官方ID。
            'external_id': 'snapshot:' + hashlib.sha256(identity.encode('utf-8')).hexdigest(),
            'company_name': source['name'], 'job_title': title, 'job_url': page_url,
            'applied_at': submitted, 'remote_status': current,
            'remote_stage': STATUS_MAP.get(current, 'unknown'), 'remote_updated_at': occurred_at,
        })
    return records
