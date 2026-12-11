"""真实浏览器检查：临时 SQLite 和本地 Flask，构造数据不会进入正式库。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
import tempfile
import threading
from werkzeug.serving import make_server
import config
import models
import search_engine as engine
from app import app
from tests.test_search import FIXTURES
from playwright.sync_api import sync_playwright


def main():
    out = Path('validation-output').resolve()
    out.mkdir(exist_ok=True)
    original = models.DATABASE_PATH
    with tempfile.TemporaryDirectory(dir=str(out)) as folder:
        models.DATABASE_PATH = str(Path(folder)/'ui.db')
        models.init_database()
        models.batch_insert_jobs([{**j, 'job_url': f'https://example.com/constructed/{i}', 'source': '构造测试', 'location': '上海', 'job_type':'intern', 'description_status':j.get('description_status', 'complete')} for i,j in enumerate(FIXTURES)])
        engine.load_model()
        server = make_server('127.0.0.1', 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        errors = []
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width':1440,'height':1100})
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(f'http://127.0.0.1:{server.server_port}', wait_until='networkidle')
                page.wait_for_selector('.job-card', timeout=20000)
                search = page.locator('input[placeholder="机器人，或上海机械臂算法实习…"]')
                search.fill('机器人')
                search.press('Enter')
                page.wait_for_function("document.querySelectorAll('.job-card').length === 3")
                assert page.locator('.job-card').nth(1).inner_text().find('算法实习生') >= 0
                page.locator('.semantic-controls select').first.select_option('keyword')
                page.wait_for_function("document.querySelectorAll('.job-card').length === 2")
                page.locator('.semantic-controls select').first.select_option('semantic')
                page.wait_for_function("document.querySelectorAll('.job-card').length === 2 && !Array.from(document.querySelectorAll('.job-card')).some(x=>x.innerText.includes('行政实习生'))")
                page.locator('.expand-btn').nth(1).click()
                assert '视觉语言动作模型' in page.locator('.job-card').nth(1).inner_text()
                page.wait_for_timeout(1200)  # 等待现有岗位卡片淡入动画完成
                page.screenshot(path=str(out/'ui-semantic.png'), full_page=True)
                assert not errors, errors
                browser.close()
            report = {'status':'passed','checks':['Vue 无运行错误','关键词/语义/混合切换','相关性排序','完整描述展开'], 'page_errors':errors}
            (out/'ui-results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print(report)
        finally:
            server.shutdown()
            models.DATABASE_PATH = original


if __name__ == '__main__':
    main()
