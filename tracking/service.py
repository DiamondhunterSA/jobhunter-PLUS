"""有界后台任务。每个官网连接串行运行，Playwright 只在所属线程使用。"""
import threading
import time
from dataclasses import dataclass, field
from . import store, vault
from .adapters import source_by_id, get_adapter, allowed_url, NeedsLogin, UnsupportedSource


@dataclass
class Task:
    connection_id: int
    action: str
    state: str = 'running'
    message: str = '正在启动'
    finish: threading.Event = field(default_factory=threading.Event)
    cancel: threading.Event = field(default_factory=threading.Event)
    worker: threading.Thread | None = field(default=None, repr=False)


class TrackingService:
    def __init__(self):
        self._lock = threading.Lock()
        self._tasks = {}
        self._scheduler = None

    def start_scheduler(self):
        with self._lock:
            if self._scheduler is not None:
                return
            from .scheduler import SyncScheduler
            self._scheduler = SyncScheduler(self)
            threading.Thread(target=self._scheduler.run, daemon=True).start()

    def snapshot(self):
        with self._lock:
            return [{'connection_id':t.connection_id, 'action':t.action, 'state':t.state, 'message':t.message}
                    for t in self._tasks.values()]

    def _update(self, task, state, message):
        with self._lock:
            task.state, task.message = state, message

    def start(self, connection_id, action):
        connection = store.get_connection(connection_id)
        source = source_by_id(connection['source_id'])
        if source['id'] == 'manual':
            raise UnsupportedSource('人工来源不执行官网登录或同步')
        if action == 'sync':
            get_adapter(source)  # 未适配来源不发请求、不假报同步完成。
        with self._lock:
            old = self._tasks.get(connection_id)
            if old and (old.state == 'running' or (old.worker and old.worker.is_alive())):
                raise RuntimeError('此官网已有任务在运行')
            task = Task(connection_id, action)
            self._tasks[connection_id] = task
        task.worker = threading.Thread(target=self._run, args=(task, connection, source), daemon=True)
        task.worker.start()

    def command(self, connection_id, action):
        with self._lock:
            task = self._tasks.get(connection_id)
            if not task or task.state != 'running':
                raise ValueError('没有正在运行的连接任务')
            if action == 'finish' and task.action != 'login':
                raise ValueError('该任务不是登录任务')
            (task.finish if action == 'finish' else task.cancel).set()

    def disconnect(self, connection_id):
        with self._lock:
            task = self._tasks.get(connection_id)
            if task and task.state == 'running':
                raise RuntimeError('请先取消或等待当前任务结束，再断开连接')
            connection = store.get_connection(connection_id)
            vault.forget(connection_id)
            store.connection_state(connection_id, 'manual' if connection['source_id'] == 'manual' else 'not_connected')
            store.set_schedule(connection_id, False)

    def _run(self, task, connection, source):
        from playwright.sync_api import sync_playwright
        run_id = None
        try:
            if task.action == 'sync':
                run_id = store.begin_run(connection['id'])
                store.connection_state(connection['id'], 'syncing')
            saved = vault.load(connection['id'])
            if task.action == 'sync' and not saved:
                raise NeedsLogin('本机没有登录会话，请先连接官网')
            state = saved.get('storage_state', saved) if saved else None
            destination = source.get('applications_url') or (saved or {}).get('landing_url') or connection['portal_url']
            if not allowed_url(destination, source):
                raise ValueError('官网地址不在允许的域名内')
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=task.action != 'login')
                try:
                    context = browser.new_context(storage_state=state, locale='zh-CN', timezone_id='Asia/Shanghai')
                    page = context.new_page()
                    adapter = get_adapter(source) if task.action == 'sync' else None
                    if adapter:
                        adapter.prepare(page)
                    page.goto(destination, wait_until='domcontentloaded', timeout=30000)
                    if task.action == 'login':
                        success_message = self._login(task, page, context, source)
                    else:
                        if not allowed_url(page.url, source):
                            raise NeedsLogin('页面跳转到未配置的域名，请检查官网入口或重新登录')
                        page.wait_for_timeout(1200)
                        result = adapter.collect(page)
                        if task.cancel.is_set():
                            raise InterruptedError()
                        if not result.complete:
                            raise ValueError('分页未完整读取，未覆盖原进度；请调整适配器')
                        # 保留网站在本次读取中正常刷新的会话，避免每次还原过期令牌。
                        vault.save(connection['id'], {'storage_state':context.storage_state(), 'landing_url':page.url})
                        received, changed = store.merge_remote(connection, result.applications)
                        store.connection_state(connection['id'], 'connected', success=True)
                        store.finish_run(run_id, 'done', received, changed)
                        success_message = f'读取{received}条，新增或更新{changed}条；空列表不会删除历史'
                finally:
                    browser.close()
            self._update(task, 'done', success_message)
        except NeedsLogin as exc:
            store.connection_state(connection['id'], 'needs_login', str(exc))
            if run_id:
                store.finish_run(run_id, 'error', error=str(exc))
            self._update(task, 'error', str(exc))
        except InterruptedError:
            store.connection_state(connection['id'], 'not_connected' if task.action == 'login' else 'error', '任务已取消，历史进度保留')
            if run_id:
                store.finish_run(run_id, 'cancelled', error='用户取消')
            self._update(task, 'cancelled', '任务已取消')
        except Exception:
            # 不把官网 URL、cookie、浏览器异常正文写入日志或返回前端。
            message = '任务未成功，已保留原进度。请检查浏览器安装、登录状态和适配配置'
            store.connection_state(connection['id'], 'error', message)
            if run_id:
                store.finish_run(run_id, 'error', error=message)
            self._update(task, 'error', message)
        finally:
            if task.action == 'sync':
                store.schedule_after_task(connection['id'])

    def _login(self, task, page, context, source):
        self._update(task, 'running', '请在弹出的浏览器登录并进入投递记录，再点击“完成登录”；五分钟后自动关闭')
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            if task.cancel.is_set() or page.is_closed():
                raise InterruptedError()
            if task.finish.is_set():
                candidates = [tab for tab in context.pages if not tab.is_closed() and allowed_url(tab.url, source)]
                if not candidates:
                    self._update(task, 'running', '当前域名不在此官网配置中，请回到官网投递记录页再完成')
                    task.finish.clear()
                    continue
                landing = candidates[-1]
                if source.get('verified'):
                    get_adapter(source).assert_ready(landing)
                state = context.storage_state()
                if not state.get('cookies') and not state.get('origins'):
                    self._update(task, 'running', '未发现可保存的会话，请完成登录后重试')
                    task.finish.clear()
                    continue
                vault.save(task.connection_id, {'storage_state':state, 'landing_url':landing.url})
                store.connection_state(task.connection_id, 'connected' if source.get('verified') else 'session_saved')
                store.schedule_after_task(task.connection_id)
                return '本机会话已加密保存' + ('；可点击同步' if source.get('verified') else '；该官网个人页尚未适配，未声称登录验证或自动读取成功')
            page.wait_for_timeout(300)
        raise NeedsLogin('登录等待超时，请重新连接')


service = TrackingService()
