"""用临时库验证启动即更新；不改用户的定时设置或真实投递记录。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tempfile
import time
from datetime import datetime, timedelta
import models
from tracking import store, vault
from tracking.adapters import source_by_id
from tracking.domain import now
from tracking.service import TrackingService


def main():
    if not vault.load(1):
        raise SystemExit('需要已保存的上海创智学院会话')
    output = Path('validation-output').resolve()
    output.mkdir(exist_ok=True)
    original_db = models.DATABASE_PATH
    service = TrackingService()
    with tempfile.TemporaryDirectory(dir=str(output)) as folder:
        try:
            models.DATABASE_PATH = str(Path(folder)/'startup.db')
            models.init_database()
            connection_id = store.create_connection({'company_name':'上海创智学院'}, source_by_id('sii'))
            assert connection_id == 1  # 复用同一编号的现有加密会话；不复制或输出凭据。
            store.connection_state(1, 'connected')
            store.set_schedule(1, True, 240)
            future = store.get_connection(1)['next_sync_at']
            assert future > now()
            started = time.monotonic()
            service.start_scheduler()
            for _ in range(150):
                tasks = service.snapshot()
                task = next((t for t in tasks if t['connection_id'] == 1), None)
                connection = store.get_connection(1)
                if task and task['state'] == 'error':
                    raise RuntimeError(task['message'])
                if task and task['state'] == 'done' and connection['next_sync_at'] > (datetime.fromisoformat(now())+timedelta(hours=3)).isoformat():
                    print('startup_sync', task['message'])
                    print('elapsed_seconds', round(time.monotonic()-started, 1))
                    print('interval_preserved', connection['sync_interval_minutes'] == 240)
                    break
                time.sleep(.2)
            else:
                raise RuntimeError('启动更新未在验证时间内完成')
        finally:
            if service._scheduler:
                service._scheduler.stop.set()
            for task in service._tasks.values():
                task.cancel.set()
                if task.worker:
                    task.worker.join(timeout=60)
                    if task.worker.is_alive():
                        raise RuntimeError('测试任务尚未退出，不还原数据库指向')
            # 成功路径已等到浏览器关闭、下一次计划写入后，再还原数据库。
            models.DATABASE_PATH = original_db


if __name__ == '__main__':
    main()
