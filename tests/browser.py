import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.server import serve
from browser_graph import check_graph

with tempfile.TemporaryDirectory() as temp, sync_playwright() as pw:
    server = serve(Path(temp) / "test.db", 0, "test-password-only", "test", "example")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM"))
    page = browser.new_page(http_credentials={"username": "review", "password": "test-password-only"})
    page.set_default_timeout(4500)
    page.goto("http://127.0.0.1:%d/" % server.server_port)
    page.fill("[name=material]", "他把伞往孩子那边挪了挪。")
    for question, answer, outcome in [
        ("他是怎样的人？", "关爱孩子", "正确"),
        ("从哪句话看出来？", "他很善良", "错误"),
    ]:
        if outcome == "错误":
            page.get_by_text("添加一问").click()
        page.fill("[name=question]", question)
        page.fill("[name=answer]", answer)
        page.select_option("[name=outcome]", outcome)
        page.get_by_text("保存记录").click()
        expect(page.locator("#list article b").first).to_have_text(question)
    page.select_option("#mode", "错题")
    expect(page.locator("#list article")).to_have_count(1)
    expect(page.locator("#list article b")).to_have_text("从哪句话看出来？")
    page.get_by_text("查看同组").click()
    expect(page.locator("#list article")).to_have_count(2)
    page.locator("#list article").first.get_by_text("重做").click()
    page.fill("[name=answer]", "<b>挪了挪</b>")
    page.select_option("[name=outcome]", "正确")
    page.get_by_text("保存记录").click()
    expect(page.locator("#list article")).to_have_count(3)
    expect(page.locator("#list article").first).to_contain_text("<b>挪了挪</b>")
    page.set_viewport_size({"width": 375, "height": 780})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    # Import, diagnose, review and practice without exposing the reference answer early.
    page.set_viewport_size({"width": 1200, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def click(name):
        page.get_by_role("button", name=name, exact=True).first.click()

    click("知识图谱")
    expect(page.locator("#graphStatus")).to_contain_text("先导入")
    click("导入图谱")
    example = json.loads((Path(__file__).resolve().parents[1] / "examples/grade8-math.json").read_text())
    expect(page.get_by_label("课程名称")).to_have_value(example["course"])
    graph = json.loads(page.get_by_label("知识点与关系").input_value())
    assert graph == {key: example[key] for key in ("nodes", "edges")}
    click("预检图谱")
    expect(page.locator("#panel")).to_contain_text("数学 / 八年级上册")
    expect(page.locator("#panel")).to_contain_text("节点 新增 6")
    expect(page.locator("#panel")).to_contain_text("关系 新增 11")
    click("确认发布")
    expect(page.locator("[data-node]")).to_have_count(6)
    page.locator('[data-node="D"]').click()
    click("直接前置")
    expect(page.locator("#traceList button")).to_have_count(2)
    click("全部前置")
    expect(page.locator("#traceList button")).to_have_count(4)
    click("卡片")
    expect(page.locator("#topics .topic")).to_have_count(6)
    click("错题本")
    page.select_option("[name=subject]", "数学")
    page.fill("[name=question]", "展开 (x−3)²")
    page.fill("[name=answer]", "x²+9")
    page.select_option("[name=outcome]", "错误")
    click("保存记录")
    expect(page.locator("#list article b").first).to_have_text("展开 (x−3)²")
    click("诊断与复核")
    click("添加诊断")
    click("添加考点")
    page.locator("#panel .soft select").nth(1).select_option("negative")
    page.get_by_label("引用原答片段", exact=False).fill("x²+9")
    click("提交复核")
    click("确认诊断")
    expect(page.locator("dialog")).not_to_be_visible()
    click("关联练习")
    click("挂载练习题")
    page.get_by_label("新题题干").fill("展开 (x+4)²")
    page.get_by_label("参考答案或量规").fill("x²+8x+16")
    page.get_by_label("共同技能或关联理由").fill("巩固完全平方公式的中间项")
    click("保存草稿")
    click("核验草稿")
    click("核验通过")
    expect(page.get_by_role("button", name="练习此题")).to_be_visible()
    click("关闭")
    click("知识图谱")
    expect(page.locator("#topics")).to_contain_text("待巩固")
    page.locator("#topics .topic").filter(has_text="差的平方").get_by_text("开始练习").click()
    expect(page.locator("dialog")).to_contain_text("展开 (x+4)²")
    expect(page.locator("dialog")).not_to_contain_text("x²+8x+16")
    page.get_by_label("独立写下解题过程").fill("x²+2·x·4+16")
    click("提交原答")
    expect(page.locator("dialog")).to_contain_text("x²+8x+16")
    click("正确")
    expect(page.locator("#modalTitle")).to_contain_text("诊断与复核")
    expect(page.locator("dialog")).to_contain_text("x²+2·x·4+16")
    click("关闭")
    click("今日复习")
    expect(page.locator("#tasks")).to_contain_text("暂无到期")
    assert not errors, errors
    check_graph(browser)
    browser.close()
    server.shutdown()
    print("Browser acceptance passed")
