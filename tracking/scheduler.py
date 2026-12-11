"""随本地服务运行的轻量调度器；默认不启用任何连接。"""
import logging
import threading
from . import store, vault
from .adapters import get_adapter, source_by_id, UnsupportedSource
from .domain import now

logger = logging.getLogger(__name__)


class SyncScheduler:
    def __init__(self, service):
        self.service = service
        self.stop = threading.Event()
        self._startup_done = False

    def sync_on_startup(self, moment=None):
        """每次启动只补查一次；正常间隔由同步完成后的逻辑重新计算。"""
        if self._startup_done:
            return
        self._startup_done = True
        moment = moment or now()
        running = {t['connection_id'] for t in self.service.snapshot() if t['state'] == 'running'}
        for connection in store.list_connections():
            if not connection['auto_sync'] or connection['state'] not in ('connected', 'error') or connection['id'] in running:
                continue
            try:
                get_adapter(source_by_id(connection['source_id']))
            except (UnsupportedSource, ValueError):
                continue
            try:
                saved = vault.load(connection['id'])
            except Exception:
                saved = None
            if not saved:
                store.connection_state(connection['id'], 'needs_login', '启动更新需要有效的本机会话，请重新登录')
                store.schedule_after_task(connection['id'])
                continue
            store.queue_startup_sync(connection['id'], moment)
        self.tick(moment)

    def tick(self, moment=None):
        moment = moment or now()
        running = {t['connection_id'] for t in self.service.snapshot() if t['state'] == 'running'}
        for connection in store.list_connections():
            due = connection['next_sync_at']
            if not connection['auto_sync'] or not due or due > moment or connection['id'] in running:
                continue
            if connection['state'] not in ('connected', 'error'):
                continue
            if not store.claim_due_schedule(connection['id'], due, moment):
                continue
            try:
                self.service.start(connection['id'], 'sync')
            except Exception:
                store.connection_state(connection['id'], 'error', '自动同步未启动，请检查会话及来源配置')
                store.schedule_after_task(connection['id'])

    def run(self):
        try:
            self.sync_on_startup()
        except Exception:
            logger.warning('启动进度更新暂不可用，将继续检查定时任务')
        while not self.stop.wait(30):
            try:
                self.tick()
            except Exception:
                logger.warning('投递自动同步调度暂不可用，将在下一周期重试')
