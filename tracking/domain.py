"""统一字段与校验。官网原文始终保留，不推测未出现的阶段。"""
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit

STAGES = {
    'unknown': '未知', 'saved': '待投递', 'submitted': '已投递',
    'screening': '简历筛选', 'review': '评估中', 'assessment': '笔试/测评', 'interview': '面试中',
    'offer': 'Offer', 'rejected': '未通过', 'withdrawn': '已撤回',
}
CONNECTION_STATES = {
    'manual': '人工维护', 'not_connected': '尚未连接', 'connected': '已连接',
    'needs_login': '需要登录', 'syncing': '同步中', 'error': '同步失败',
    'session_saved': '会话已保存，个人页待验证',
}
TEXT_FIELDS = ('company_name', 'job_title', 'job_url', 'applied_at', 'notes',
               'manual_stage', 'interview_at', 'interview_round', 'interview_location')


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')


def text(value, limit=2000):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f'文本字段必须为字符串，最多{limit}字')
    return value.strip()


def web_url(value, required=False):
    value = text(value)
    if not value and not required:
        return ''
    parsed = urlsplit(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('链接必须是有效的 http(s) 地址，不能包含账号密码')
    return value


def validate_application(data, partial=False):
    if not isinstance(data, dict):
        raise ValueError('记录必须为对象')
    result = {key: text(data[key], 10000 if key == 'notes' else 2000)
              for key in TEXT_FIELDS if key in data}
    if not partial and not all(result.get(key) for key in ('company_name', 'job_title')):
        raise ValueError('请填写公司和岗位名称')
    for key in ('company_name', 'job_title'):
        if key in result and not result[key]:
            raise ValueError('公司和岗位名称不能为空')
    if result.get('manual_stage', '') not in ('', *STAGES):
        raise ValueError('未知投递阶段')
    if 'job_url' in result:
        result['job_url'] = web_url(result['job_url'])
    if result.get('applied_at'):
        datetime.strptime(result['applied_at'], '%Y-%m-%d')
    if result.get('interview_at'):
        value = datetime.fromisoformat(result['interview_at'])
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone(timedelta(hours=8)))
        result['interview_at'] = value.isoformat(timespec='minutes')
    return result
