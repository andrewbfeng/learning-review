"""Browser acceptance for the interactive graph. Only synthetic notebooks."""

import threading

from playwright.sync_api import expect
from test_learning import Learning

from app.server import serve


def check_graph(browser):
    fixture = Learning()
    fixture.setUp()
    try:
        server = serve(fixture.path, 0, "test-password-only", "test", "example")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            exercise_graph(browser, fixture, f"http://127.0.0.1:{server.server_port}/")
        finally:
            server.shutdown()
            server.server_close()
    finally:
        fixture.doCleanups()


def exercise_graph(browser, f, url):
    nodes = [
        {"id": "K", "name": "整式", "kind": "chapter"},
        {"id": "L", "name": "一元一次方程", "kind": "chapter"},
        {"id": "A", "name": "分配律", "aliases": ["乘法分配律"]},
        {"id": "B", "name": "去括号"},
        {"id": "C", "name": "化简系数"},
        {"id": "D", "name": "解一元一次方程"},
        {"id": "E", "name": "验算"},
        {"id": "F", "name": "验算"},
    ]
    edges = [
        ["K", "contains", "A"],
        ["K", "contains", "C"],
        ["L", "contains", "B"],
        ["L", "contains", "C"],
        ["L", "contains", "D"],
        ["L", "contains", "E"],
        ["A", "requires_before", "B"],
        ["A", "requires_before", "C"],
        ["B", "requires_before", "D"],
        ["C", "requires_before", "D"],
        ["D", "related", "E"],
    ]
    v = f.v = f.publish(f.plan(nodes, edges))
    q = f.save(outcome="错误")
    f.review(f.propose(q, "A", "negative", tested=["A", "B"]))
    for day in (1, 1, 2):
        f.record("C", day=day)
    f.record("D")
    f.record("F")
    f.record("F")
    f.record("E", "negative", outcome="错误")
    f.exercise(q)
    f.plan(nodes + [{"id": "X", "name": "仅预览"}], edges)
    page = browser.new_page(http_credentials={"username": "review", "password": "test-password-only"})
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.goto(url)
    loc = page.locator
    detail = loc("#inspector")

    def node(k):
        return loc(f'[data-node="{k}"]')

    def action(name):
        page.get_by_role("button", name=name, exact=True).click()

    action("知识图谱")
    # LR-19 and LR-21. Both versions contain A. One draft and two same-name points.
    expect(loc("[data-node]")).to_have_count(8)
    expect(loc("[data-edge]")).to_have_count(11)
    expect(loc('[data-edge="requires_before"][marker-end]')).to_have_count(4)
    expect(loc('[data-edge="related"][marker-end]')).to_have_count(0)
    for key in "ABCDEF":
        expect(node(key)).to_contain_text(f.level(key)["level"])
    assert node("A").locator("span").first.evaluate("n=>n.clientWidth>0 && n.scrollWidth<=n.clientWidth")
    page.select_option("#course", str(f.preview["preview_id"]))
    expect(node("A")).to_contain_text("未知")
    expect(loc("[data-node]")).to_have_count(3)
    page.select_option("#course", str(v))
    expect(node("A")).to_contain_text("待巩固")
    # LR-20. Collapsing a chapter must not hide the shared point.
    node("K").click()
    action("收起章节")
    expect(node("A")).to_have_count(0)
    expect(node("C")).to_have_count(1)
    expect(loc('[data-edge="contains"]')).to_have_count(4)
    page.fill("#search", "不存在")
    expect(loc("#matches")).to_contain_text("0 项")
    page.fill("#search", "乘法分配律")
    page.press("#search", "Enter")
    expect(detail).to_contain_text("分配律")
    expect(node("A")).to_be_visible()
    page.fill("#search", "")
    action("放大")
    zoom = loc("#scale").inner_text()
    old = node("A").bounding_box()
    box = loc("#viewport").bounding_box()
    page.mouse.move(box["x"] + 12, box["y"] + 12)
    page.mouse.down()
    page.mouse.move(box["x"] + 42, box["y"] + 18)
    page.mouse.up()
    assert abs(node("A").bounding_box()["x"] - old["x"] - 30) < 1
    action("适配全图")
    expect(loc("#scale")).not_to_have_text(zoom)
    # LR-22. Tested and lost points must not be confused.
    node("B").click()
    action("查考点")
    expect(loc("#list article")).to_have_count(1)
    action("知识图谱")
    action("查失分")
    expect(loc("#empty")).to_contain_text("0 条失分记录")
    action("知识图谱")
    action("开始练习")
    expect(loc("dialog")).to_contain_text("暂无合适新题")
    action("关闭")
    # LR-23. Diamond, unrelated weak point and orphan.
    node("D").click()
    action("直接前置")
    expect(loc("[data-edge].traced")).to_have_count(2)
    action("全部前置")
    expect(loc("[data-edge].traced")).to_have_count(4)
    expect(loc("#traceList button")).to_have_count(3)
    expect(loc("#traceList")).not_to_contain_text("验算")
    action("退出追溯")
    expect(loc("[data-edge].traced")).to_have_count(0)
    node("E").click()
    action("直接前置")
    expect(detail).to_contain_text("没有前置知识点")
    # LR-22 and E2E-04. Return to the selected point, keep the same viewport.
    node("D").click()
    action("全部前置")
    loc("#traceList button").filter(has_text="分配律").click()
    zoom = loc("#scale").inner_text()
    action("查失分")
    expect(loc("#list article")).to_have_count(1)
    action("知识图谱")
    expect(detail).to_contain_text("分配律")
    expect(loc("#scale")).to_have_text(zoom)
    with page.expect_response(
        lambda r: r.url.endswith("/api/learn") and r.request.post_data_json["op"] == "practice_next"
    ) as response:
        action("开始练习")
    assert "SECRET" not in response.value.text()
    expect(loc("dialog")).to_contain_text("分配律")
    expect(loc("dialog")).not_to_contain_text("SECRET")
    action("关闭")
    assert f.level("A")["n"] == 1
    action("开始练习")
    page.get_by_label("独立写下解题过程").fill("第一步")
    action("提交原答")
    expect(loc("dialog")).to_contain_text("SECRET")
    action("正确")
    action("添加诊断")
    action("添加考点")
    loc("#panel .soft select").nth(1).select_option("positive")
    page.get_by_label("引用原答片段", exact=False).fill("第一步")
    action("提交复核")
    action("确认诊断")
    expect(node("A")).to_contain_text("验证中")
    expect(node("B")).to_contain_text("未知")
    action("卡片")
    expect(loc("#topics")).to_contain_text("验证中")
    action("关系图")

    # Close while the server is still preparing diagnosis history after grading.
    f.exercise(q)
    action("开始练习")
    page.get_by_label("独立写下解题过程").fill("第二步")
    action("提交原答")
    expect(loc("dialog")).to_contain_text("SECRET")

    def close_before_response(route):
        if route.request.post_data_json["op"] == "diagnosis_history":
            page.click("#close")
        route.continue_()

    page.route("**/api/learn", close_before_response)
    with page.expect_response(
        lambda r: r.url.endswith("/api/learn") and r.request.post_data_json["op"] == "diagnosis_history"
    ) as delayed:
        action("正确")
    assert "history" in delayed.value.json()
    page.unroute("**/api/learn", close_before_response)
    expect(loc("dialog")).not_to_be_visible()

    # LR-19-AC04. A failed dashboard must not leave stale nodes.
    def fail(route):
        if route.request.post_data_json["op"] == "dashboard":
            route.fulfill(status=500, json={"error": "读取失败"})
        else:
            route.continue_()

    page.route("**/api/learn", fail)
    action("同步提案")
    expect(loc("#graph")).to_contain_text("重试")
    expect(loc("[data-node]")).to_have_count(0)
    page.unroute("**/api/learn", fail)
    action("重试")
    expect(loc("[data-node]")).to_have_count(8)
    # LR-20-AC04. Keyboard-only navigation and 390px touch.
    page.focus("#viewport")
    page.keyboard.press("+")
    page.keyboard.press("ArrowRight")
    page.focus("#search")
    page.keyboard.type("B")
    page.keyboard.press("Enter")
    expect(detail).to_contain_text("去括号")
    page.keyboard.press("Tab")
    expect(page.get_by_role("button", name="收起详情")).to_be_focused()
    page.keyboard.press("Enter")
    expect(loc("#viewport")).to_be_focused()
    mobile = browser.new_page(
        http_credentials={"username": "review", "password": "test-password-only"},
        viewport={"width": 390, "height": 844},
        has_touch=True,
        is_mobile=True,
    )
    mobile.on("pageerror", lambda err: errors.append(str(err)))
    mobile.goto(url)
    mobile.tap('[data-page="graph"]')
    mobile.tap("#zoomIn")
    mobile.fill("#search", "去括号")
    mobile.tap("#matches button")
    expect(mobile.locator("#inspector")).to_contain_text("去括号")
    mobile.tap(".closeDetail")
    mobile.tap("#fit")
    assert mobile.evaluate("document.documentElement.scrollWidth<=innerWidth")
    mobile.close()

    # LR-20-AC05. Full 3000 node version, including the very last point.
    chapters = [{"id": f"K{i}", "name": f"第{i}章", "kind": "chapter"} for i in range(1, 31)]
    points = [{"id": f"P{i}", "name": f"知识点{i}"} for i in range(1, 2971)]
    links = [[f"K{1 + (i - 1) // 99}", "contains", f"P{i}"] for i in range(1, 2971)]
    large = f.publish(f.plan(chapters + points, links))
    action("同步提案")
    page.select_option("#course", str(large))
    expect(loc("[data-node]")).to_have_count(30)
    page.fill("#search", "P2970")
    page.press("#search", "Enter")
    expect(node("P2970")).to_be_in_viewport()
    expect(detail).to_contain_text("知识点2970")
    page.fill("#search", "第1章")
    page.press("#search", "Enter")
    action("展开章节")
    expect(loc("[data-node]")).to_have_count(228)
    expect(loc('[data-edge="contains"]')).to_have_count(198)
    expect(node("P99")).to_have_count(1)
    action("展开全部")
    expect(loc("[data-node]")).to_have_count(3000)
    action("收起全部")
    expect(loc("[data-node]")).to_have_count(30)
    assert not errors, errors
    page.close()
