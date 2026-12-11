"""官网适配注册表。未验证来源只开放入口，绝不假称能够同步。"""
import json
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from config import BASE_DIR
from .domain import web_url, STAGES
from .base import BaseAdapter, NeedsLogin, UnsupportedSource, SyncResult
from .feishu import FeishuApplicationsAdapter

CONFIG_PATH = Path(BASE_DIR) / 'config' / 'tracking_sources.json'


def sources():
    configured = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    return [{'id':'manual', 'name':'其他官网 / 人工维护', 'adapter':'manual', 'portal_url':'',
             'note':'保留官网链接，手动维护投递记录', 'verified':False}, *configured]


def source_by_id(source_id):
    source = next((item for item in sources() if item['id'] == source_id), None)
    if source is None:
        raise ValueError('未知官网来源')
    return source


class DomAdapter(BaseAdapter):
    """配置式只读 DOM 适配；选择器必须通过真实个人页核验后配置。"""
    def __init__(self, config):
        self.config = config

    def assert_ready(self, page):
        ready = self.config.get('ready_selector')
        if not ready or page.locator(ready).count() == 0 or not page.locator(ready).first.is_visible():
            raise NeedsLogin('未检测到已登录的投递列表，请登录并打开“我的申请”页面')

    def read_page(self, page):
        self.assert_ready(page)
        config = self.config
        records = []
        cards = page.locator(config['item_selector'])
        if cards.count() == 0 and not (config.get('empty_selector') and page.locator(config['empty_selector']).count()):
            raise ValueError('未找到投递卡片，也未确认空列表，保留原记录')
        if cards.count() > 500:
            raise ValueError('单页记录超出500条上限，请调整分页适配')
        for card in cards.all():
            def field(key):
                rule = config.get('fields', {}).get(key)
                if not rule:
                    return ''
                element = card.locator(rule['selector']).first if rule.get('selector') else card
                if element.count() == 0:
                    return ''
                value = element.get_attribute(rule['attribute']) if rule.get('attribute') else element.inner_text()
                return (value or '').strip()
            raw = field('remote_status')
            stage = config.get('status_map', {}).get(raw, 'unknown')
            url = field('job_url')
            records.append({'external_id':field('external_id'), 'job_title':field('job_title'),
                            'job_url':web_url(urljoin(page.url, url)) if url else '',
                            'remote_status':raw, 'remote_stage':stage if stage in STAGES else 'unknown',
                            **{key:field(key) for key in ('applied_at','interview_at','interview_round','interview_location','remote_updated_at')}})
        return records

    def collect(self, page):
        records = []
        fingerprints = set()
        max_pages = min(int(self.config.get('max_pages', 5)), 10)
        for _ in range(max_pages):
            batch = self.read_page(page)
            fingerprint = tuple(item['external_id'] for item in batch)
            if fingerprint in fingerprints:
                raise ValueError('分页未变化，暂停本次同步，保留原记录')
            fingerprints.add(fingerprint)
            records.extend(batch)
            selector = self.config.get('next_selector')
            if not selector:
                return SyncResult(records, complete=not self.config.get('has_pagination', False))
            button = page.locator(selector).first
            if not button.count() or button.is_disabled() or button.get_attribute('aria-disabled') == 'true':
                return SyncResult(records)
            # 仅允许配置明确的翻页按钮，不操作投递、撤回或面试确认。
            button.click(timeout=10000)
            page.wait_for_timeout(800)
        return SyncResult(records, complete=False)


ADAPTERS = {'dom': DomAdapter, 'feishu_applications': FeishuApplicationsAdapter}


def get_adapter(source):
    if not source.get('verified') or source.get('adapter') not in ADAPTERS:
        raise UnsupportedSource('此官网个人页尚未验证，当前可人工维护；不能自动同步')
    required = ('applications_api_path','applications_url') if source['adapter'] == 'feishu_applications' else ('ready_selector','item_selector')
    for key in required:
        if not source.get(key):
            raise UnsupportedSource('适配器缺少登录或投递列表选择器')
    return ADAPTERS[source['adapter']](source)


def allowed_url(url, source):
    host = urlsplit(url).hostname
    hosts = {urlsplit(source['portal_url']).hostname, *source.get('allowed_hosts', [])}
    return urlsplit(url).scheme == 'https' and host in hosts
