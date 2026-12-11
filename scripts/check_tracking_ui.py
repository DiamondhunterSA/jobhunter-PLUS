"""投递中心浏览器验收：临时数据库，构造数据与构造 DOM，不代表官网适配完成。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
import config
import models
from app import app
from tracking import store
from tracking.adapters import DomAdapter, NeedsLogin
from tracking.feishu import FeishuApplicationsAdapter


def check_dom(page):
    adapter = DomAdapter({'ready_selector':'#applications', 'item_selector':'.application',
                          'fields':{'external_id':{'attribute':'data-id'},'job_title':{'selector':'.title'},
                                    'remote_status':{'selector':'.status'},'job_url':{'selector':'a','attribute':'href'}},
                          'status_map':{'面试中':'interview'}, 'empty_selector':'.empty'})
    page.goto('about:blank')
    page.set_content('<main id="applications"><article class="application" data-id="constructed-1"><h2 class="title">构造算法实习生</h2><p class="status">面试中</p><a href="https://example.com/job">详情</a></article></main>')
    result = adapter.collect(page)
    assert result.complete and result.applications[0]['remote_stage'] == 'interview'
    assert result.applications[0]['external_id'] == 'constructed-1'
    page.locator('.status').evaluate("el => el.textContent='待人工确认'")
    assert adapter.read_page(page)[0]['remote_stage'] == 'unknown'
    page.set_content('<main id="applications"><div class="empty">暂无投递</div></main>')
    assert adapter.collect(page).applications == []
    page.set_content('<main>请登录</main>')
    try:
        adapter.collect(page)
        raise AssertionError('登录检测应失败')
    except NeedsLogin:
        pass

    # 构造响应与DOM仅验证适配器契约；真实官网验证另外记录。
    origin='https://tracking-fixture.invalid'
    fixture={'code':0,'data':{'delivery_list':[{'id':'constructed-delivery','job_post_info':{'title':'构造飞书岗位'},'biz_create_time':1790784000000}]}}
    html='''<main><h1>应聘记录</h1><div class="applicationListItem"><span class="applicationListItem-name-text">构造飞书岗位第 1 志愿</span><div class="step step-highlight"><div class="action">评估中</div><div class="date">2026-10-03</div></div></div></main><script>fetch('/api/v1/search/user/applications',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({portal_entrance:1})})</script>'''
    page.route(origin+'/api/v1/search/user/applications',lambda route:route.fulfill(content_type='application/json',body=json.dumps(fixture)))
    page.route(origin+'/campus/position/application',lambda route:route.fulfill(content_type='text/html; charset=utf-8',body=html))
    adapter=FeishuApplicationsAdapter({'portal_url':origin+'/campus','applications_url':origin+'/campus/position/application','applications_api_path':'/api/v1/search/user/applications'})
    adapter.prepare(page)
    page.goto(origin+'/campus/position/application')
    records=adapter.collect(page).applications
    assert records[0]['remote_stage']=='review'
    assert records[0]['external_id']=='feishu_delivery:constructed-delivery'


def main():
    output=Path('validation-output').resolve()
    output.mkdir(exist_ok=True)
    old_path=models.DATABASE_PATH
    with tempfile.TemporaryDirectory(dir=str(output)) as folder:
        models.DATABASE_PATH=str(Path(folder)/'tracking-ui.db')
        models.init_database()
        models.insert_job({'job_title':'具身智能算法实习生','company_name':'构造岗位公司','job_url':'https://example.com/constructed-job','job_desc':'构造测试岗位','source':'构造数据'})
        interview=(datetime.now(timezone(timedelta(hours=8)))+timedelta(days=3)).replace(hour=14,minute=0).isoformat(timespec='minutes')
        for company,title,stage in [('构造·上海创智学院','具身智能科研实习生','interview'),('构造·华为','算法工程师（校招）','screening'),('构造·字节跳动','多模态算法实习生','submitted')]:
            store.create_application({'company_name':company,'job_title':title,'manual_stage':stage,'applied_at':'2026-12-01',
                                      'interview_at':interview if stage=='interview' else '', 'interview_round':'技术一面' if stage=='interview' else '',
                                      'notes':'构造数据，仅用于界面与业务验证'})
        server=make_server('127.0.0.1',0,app,threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        errors=[]
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(headless=True)
                page=browser.new_page(viewport={'width':1440,'height':1080})
                page.on('pageerror',lambda e:errors.append(str(e)))
                page.goto(f'http://127.0.0.1:{server.server_port}',wait_until='domcontentloaded')
                page.locator('.workspace-nav button').nth(1).click()
                page.wait_for_selector('.tracking-card')
                assert page.locator('.tracking-card').count()==3
                page.locator('.tracking-header .track-btn.primary').click()
                page.get_by_label('公司名称',exact=True).fill('构造·新增公司')
                page.get_by_label('岗位名称',exact=True).fill('算法实习生')
                page.get_by_label('人工阶段',exact=True).select_option('submitted')
                page.get_by_role('button',name='保存记录',exact=True).click()
                page.wait_for_function("document.querySelectorAll('.tracking-card').length===4")
                page.get_by_role('button',name='编辑',exact=True).first.click()
                page.get_by_label('人工阶段',exact=True).select_option('interview')
                page.get_by_label('面试轮次',exact=True).fill('技术二面')
                page.get_by_role('button',name='保存记录',exact=True).click()
                page.wait_for_selector('.tracking-card .tracking-stage.interview')
                page.get_by_role('button',name='时间线',exact=False).first.click()
                page.wait_for_selector('.tracking-timeline li')
                assert page.locator('.tracking-timeline li').count()==2
                page.get_by_role('button',name='关闭时间线').click()
                page.get_by_role('combobox',name='投递阶段',exact=True).select_option('offer')
                page.wait_for_selector('.tracking-empty')
                page.get_by_role('combobox',name='投递阶段',exact=True).select_option(label='全部阶段')
                page.wait_for_selector('.tracking-card')
                page.screenshot(path=str(output/'tracking-desktop.png'),full_page=True)
                page.get_by_role('button',name='官网连接',exact=False).click()
                page.get_by_role('button',name='添加连接',exact=True).click()
                page.wait_for_selector('.tracking-connection')
                assert page.get_by_role('button',name='同步进度',exact=True).is_enabled()
                page.locator('.tracking-snapshot-import summary').click()
                page.get_by_label('快照官网连接').select_option(index=1)
                page.get_by_label('应聘记录页地址').fill('https://sii-czxy.jobs.feishu.cn/campus/position/application')
                page.get_by_label('官网页面正文').fill('应聘记录\n构造快照岗位第 1 志愿\n投递简历\n2026-12-01\n评估中\n2026-12-02')
                page.get_by_role('button',name='解析预览',exact=True).click()
                page.wait_for_selector('.tracking-snapshot-preview')
                assert '评估中' in page.locator('.tracking-snapshot-preview').inner_text()
                page.get_by_role('button',name='保存网页快照',exact=True).click()
                page.wait_for_function("document.querySelector('.tracking-notice').textContent.includes('网页快照已保存')")
                assert store.list_applications()['total']==5
                page.screenshot(path=str(output/'tracking-connections.png'),full_page=True)
                page.get_by_role('button',name='关闭官网连接').click()
                page.wait_for_function("document.querySelectorAll('.tracking-overlay').length===0")
                if not page.locator('.workspace-nav button').first.is_visible():
                    page.locator('.sidebar-toggle').click()
                page.locator('.workspace-nav button').first.click()
                page.get_by_role('button',name='加入投递跟踪',exact=False).click()
                page.wait_for_selector('#tracking-editor-title')
                assert page.get_by_label('岗位名称',exact=True).input_value()=='具身智能算法实习生'
                page.get_by_role('button',name='保存记录',exact=True).click()
                page.wait_for_selector('.tracking-card')
                page.set_viewport_size({'width':390,'height':844})
                page.wait_for_timeout(500)
                assert page.locator('.sidebar').evaluate("el => el.classList.contains('collapsed')")
                assert page.locator('.tracking-header').bounding_box()['x'] >= 64
                assert page.locator('select[aria-label="投递阶段"] option:checked').inner_text().strip() == '全部阶段'
                page.screenshot(path=str(output/'tracking-mobile.png'),full_page=True)
                check_dom(page)
                assert not errors,errors
                browser.close()
            report={'status':'passed','data':'构造记录和构造DOM；未验证真实官网私有页面',
                    'checks':['新增/编辑','阶段筛选与空状态','时间线','官网连接待验证状态','岗位加入跟踪','桌面与移动布局','DOM读取/未知状态/空列表/登录失效','Vue无运行错误'], 'page_errors':errors}
            (output/'tracking-ui-results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print(report)
        finally:
            server.shutdown()
            models.DATABASE_PATH=old_path


if __name__=='__main__':
    main()
