"""飞书招聘：读取页面实际请求的投递列表，结合高亮步骤解释状态。"""
import re
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urlsplit
from .base import BaseAdapter, NeedsLogin, SyncResult
from .snapshots import STATUS_MAP

CHINA = timezone(timedelta(hours=8))


def timestamp_date(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        return ''
    return datetime.fromtimestamp(value / 1000 if value > 100000000000 else value, CHINA).date().isoformat()


class FeishuApplicationsAdapter(BaseAdapter):
    """仅访问官网投递页；不自行猜测、重放或修改私有接口请求。"""
    def __init__(self, config):
        self.config = config
        self._payload = None
        self._status = None
        self._request_keys = set()

    def prepare(self, page):
        self._payload = None
        host = urlsplit(self.config['portal_url']).hostname
        path = self.config['applications_api_path']

        def capture(response):
            parsed = urlsplit(response.url)
            if parsed.hostname != host or parsed.path != path:
                return
            self._status = response.status
            try:
                self._payload = response.json()
                body = response.request.post_data_json
                self._request_keys = set(body) if isinstance(body, dict) else set()
            except Exception:
                self._payload = {'invalid_response': True}
        page.on('response', capture)

    def assert_ready(self, page):
        parsed = urlsplit(page.url)
        if parsed.hostname != urlsplit(self.config['portal_url']).hostname or not parsed.path.rstrip('/').endswith('/position/application'):
            raise NeedsLogin('请登录并进入官网的应聘记录页')
        if page.get_by_text('应聘记录', exact=True).count() == 0:
            raise NeedsLogin('未确认登录后的应聘记录页面，请重新连接')

    def collect(self, page):
        deadline = time.monotonic() + 12
        while self._payload is None and time.monotonic() < deadline:
            page.wait_for_timeout(150)
        self.assert_ready(page)
        if self._status in (401, 403):
            raise NeedsLogin('官网会话已失效，请重新登录')
        payload = self._payload
        if not isinstance(payload, dict) or payload.get('code') != 0:
            raise ValueError('官网未返回可核验的投递列表，保留原进度')
        data = payload.get('data')
        if not isinstance(data, dict) or not isinstance(data.get('delivery_list'), list):
            raise ValueError('投递接口结构发生变化，保留原进度')
        rows = data['delivery_list']
        if any(key in self._request_keys for key in ('offset','limit','page','page_size','pageSize','page_num')):
            raise ValueError('检测到新的分页参数，需验证分页后再同步')
        if any(data.get(key) for key in ('has_more','next_page','next_cursor')):
            return SyncResult([], complete=False)
        if any(isinstance(data.get(key), int) and data[key] != len(rows) for key in ('total','total_count')):
            return SyncResult([], complete=False)
        if page.locator('[class*=pagination]').count():
            return SyncResult([], complete=False)
        if len(rows) > 500:
            raise ValueError('投递记录超出单次上限，请核验分页')
        if not rows:
            return SyncResult([])
        page.locator('.applicationListItem .step-highlight').first.wait_for(state='visible', timeout=10000)
        cards = page.locator('.applicationListItem')
        if cards.count() != len(rows):
            raise ValueError('接口记录数和页面卡片数不一致，未覆盖进度')
        visible = []
        for card in cards.all():
            heading = card.locator('.applicationListItem-name-text').inner_text().strip()
            title = re.sub(r'\s*第\s*\d+\s*志愿\s*$', '', heading).strip()
            active = card.locator('.step-highlight')
            if active.count() != 1:
                raise ValueError('未确认唯一当前步骤，保留原进度')
            raw = active.locator('.action').inner_text().strip()
            date_node = active.locator('.date')
            occurred = date_node.inner_text().strip() if date_node.count() else ''
            if occurred:
                datetime.strptime(occurred, '%Y-%m-%d')
            visible.append({'title':title, 'raw':raw, 'date':occurred})
        output = []
        ids = set()
        for row in rows:
            job = row.get('job_post_info') or {}
            delivery_id = row.get('id')
            title = job.get('title')
            if not isinstance(delivery_id, str) or not delivery_id or delivery_id in ids:
                raise ValueError('缺少唯一官方投递编号，保留原进度')
            ids.add(delivery_id)
            matches = [card for card in visible if card['title'] == title]
            # 同名多条投递须有额外 DOM 标识才可关联，不能猜当前阶段。
            if len(matches) != 1 or sum((r.get('job_post_info') or {}).get('title') == title for r in rows) != 1:
                raise ValueError('同名投递无法可靠关联官网当前步骤，需补充适配')
            card = matches[0]
            output.append({'external_id':'feishu_delivery:'+delivery_id, 'job_title':title,
                           'job_url':self.config['applications_url'],
                           'applied_at':timestamp_date(row.get('biz_create_time')),
                           'remote_status':card['raw'], 'remote_stage':STATUS_MAP.get(card['raw'], 'unknown'),
                           'remote_updated_at':card['date']})
        return SyncResult(output)
