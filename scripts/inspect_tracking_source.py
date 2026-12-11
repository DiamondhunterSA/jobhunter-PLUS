"""只读检查已保存会话的投递页；输出字段结构，不落盘响应或登录凭据。"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import argparse
import json
from urllib.parse import urlsplit
import config
from playwright.sync_api import sync_playwright
from tracking import store, vault
from tracking.adapters import source_by_id, allowed_url


def shape(value, depth=0):
    if depth > 5:
        return type(value).__name__
    if isinstance(value, dict):
        return {str(k):shape(v, depth+1) for k,v in list(value.items())[:50]}
    if isinstance(value, list):
        return {'length':len(value), 'item':shape(value[0],depth+1) if value else None}
    return type(value).__name__


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--connection',type=int,default=1)
    args=parser.parse_args()
    connection=store.get_connection(args.connection)
    source=source_by_id(connection['source_id'])
    saved=vault.load(connection['id'])
    if not saved:
        print('NO_SAVED_SESSION')
        return 2
    observed=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True)
        try:
            context=browser.new_context(storage_state=saved.get('storage_state',saved),locale='zh-CN',timezone_id='Asia/Shanghai')
            page=context.new_page()
            def response_handler(response):
                url=urlsplit(response.url)
                if url.hostname!=urlsplit(source['portal_url']).hostname:
                    return
                if 'json' not in response.headers.get('content-type',''):
                    return
                if not any(word in url.path.lower() for word in ('application','apply','delivery','process')):
                    return
                try:
                    data=response.json()
                    observed.append({'path':url.path,'method':response.request.method,'status':response.status,'shape':shape(data)})
                except Exception:
                    pass
            page.on('response',response_handler)
            target=source['portal_url'].rstrip('/')+'/position/application'
            page.goto(target,wait_until='domcontentloaded',timeout=30000)
            page.wait_for_timeout(5000)
            print('allowed_page',allowed_url(page.url,source))
            print('page_title',page.title())
            print('responses',json.dumps(observed,ensure_ascii=False))
            # 仅获取岗位卡片相关 DOM 元数据，排除输入值、脚本和个人账号信息。
            print('dom_candidates',json.dumps(page.locator('main').evaluate('''root => Array.from(root.querySelectorAll('[class]')).filter(el => /application|apply|process|step|record|card|position-title/i.test(el.className)).slice(0,80).map(el=>({tag:el.tagName,class:el.className,attrs:Array.from(el.attributes).filter(a=>a.name.startsWith('data-')).map(a=>a.name)}))''') if page.locator('main').count() else [],ensure_ascii=False))
        finally:
            browser.close()
    return 0


if __name__=='__main__':
    raise SystemExit(main())
