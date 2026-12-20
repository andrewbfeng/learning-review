import os
import sys
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.server import serve

with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
    server = serve(Path(temp)/'test.db',0,'test-password-only','test','example')
    threading.Thread(target=server.serve_forever,daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.environ.get('CHROMIUM'))
    page = browser.new_page(http_credentials={'username':'review','password':'test-password-only'})
    page.set_default_timeout(4500)
    page.goto('http://127.0.0.1:%d/' % server.server_port)
    page.fill('[name=material]','他把伞往孩子那边挪了挪。')
    for question, answer, outcome in [('他是怎样的人？','关爱孩子','正确'),('从哪句话看出来？','他很善良','错误')]:
        if outcome=='错误':
            page.get_by_text('添加一问').click()
        page.fill('[name=question]',question)
        page.fill('[name=answer]',answer)
        page.select_option('[name=outcome]',outcome)
        page.get_by_text('保存记录').click()
        expect(page.locator('article b').first).to_have_text(question)
    page.select_option('#mode','错题')
    expect(page.locator('article')).to_have_count(1)
    expect(page.locator('article b')).to_have_text('从哪句话看出来？')
    page.get_by_text('查看同组').click()
    expect(page.locator('article')).to_have_count(2)
    page.locator('article').first.get_by_text('重做').click()
    page.fill('[name=answer]','<b>挪了挪</b>')
    page.select_option('[name=outcome]','正确')
    page.get_by_text('保存记录').click()
    expect(page.locator('article')).to_have_count(3)
    expect(page.locator('article').first).to_contain_text('<b>挪了挪</b>')
    page.set_viewport_size({'width':375,'height':780})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    browser.close()
    server.shutdown()
    print('Browser acceptance passed')
