import asyncio
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from app.server import serve  # noqa: E402


async def test(home):
    client = StdioServerParameters(
        command=sys.executable,
        args=[str(root / "client/notebook_mcp.py")],
        env={"HOME": str(home), "LR_STAGE": "demo"},
    )
    async with stdio_client(client) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = {t.name for t in (await session.list_tools()).tools}
        assert {
            "question_save",
            "attempt_record",
            "notebook_query",
            "graph_publish",
            "practice_attach",
        } <= tools
        assert not {"diagnosis_review", "practice_review", "graph_approve"} & tools

        async def invoke(name, **args):
            result = await session.call_tool(name, args)
            assert not result.isError, result
            return result.structuredContent

        q = await invoke("question_save", request_id="q", subject="数学", question="展开 (x−3)²")
        args = dict(request_id="a", question_id=q["question_id"], answer="x²+9", outcome="错误")
        a = await invoke("attempt_record", **args)
        assert a == await invoke("attempt_record", **args)
        rows = (await invoke("notebook_query", mode="错题"))["rows"]
        assert len(rows) == 1 and rows[0]["answer"] == "x²+9"
        old = app.book.action(
            "graph_preview",
            dict(subject="数学", course="七年级上册", nodes=[dict(id="A", name="去括号")], edges=[]),
            human=True,
        )
        prior = app.book.action("graph_publish", dict(preview_id=old["preview_id"]), human=True)[
            "version"
        ]
        sample = json.loads((root / "examples/grade8-math.json").read_text())
        p = await invoke("graph_preview", request_id="g", **sample)
        assert p["nodes"]["added"] == 6 and p["edges"]["added"] == 11
        pid = p["preview_id"]
        approval = app.book.action("graph_approve", dict(preview_id=pid), human=True)["approval"]
        v = (await invoke("graph_publish", preview_id=pid, approval=approval))["version"]
        assert (await invoke("knowledge_search", version=v, query="差的平方"))["nodes"][0]["id"] == "A"
        assert (await invoke("knowledge_search", version=prior))["nodes"][0]["name"] == "去括号"
        d = await invoke(
            "diagnosis_propose",
            request_id="d",
            version=v,
            attempt_id=a["id"],
            tested=["A"],
            evidence=[dict(node="A", signal="negative", locator="x²+9", confidence="medium")],
        )
        assert (await invoke("mastery_get", version=v, node="A"))["n"] == 0
        app.book.action(
            "diagnosis_review",
            dict(attempt_id=a["id"], revision=d["revision"], decision="accept"),
            human=True,
        )
        assert (await invoke("mastery_get", version=v, node="A"))["level"] == "待巩固"
        assert (await invoke("mastery_get", version=prior, node="A"))["level"] == "未知"
        target = await invoke(
            "question_save",
            request_id="new",
            subject="数学",
            question="展开 (x+4)²",
            solution="x²+8x+16",
        )
        link = await invoke(
            "practice_attach",
            request_id="l",
            version=v,
            origin=q["question_id"],
            target=target["question_id"],
            node="A",
            kind="similar",
            reason="巩固完全平方公式的中间项",
        )
        app.book.action("practice_review", dict(link_id=link["link_id"], approve=True), human=True)
        assert (await invoke("practice_next", version=v, node="A"))["question"][
            "question"
        ] == "展开 (x+4)²"
        second = await invoke(
            "question_save",
            request_id="second",
            subject="数学",
            question="展开 (x−5)²",
            solution="x²−10x+25",
        )
        another = await invoke(
            "practice_attach",
            request_id="second-link",
            version=v,
            origin=q["question_id"],
            target=second["question_id"],
            node="A",
            kind="similar",
            reason="判断中间项符号",
        )
        assert another["status"] == "draft"
        advanced = await invoke(
            "question_save",
            request_id="extra",
            subject="数学",
            question="展开 (2x−5)²",
            solution="4x²−20x+25",
        )
        harder = await invoke(
            "practice_attach",
            request_id="harder",
            version=v,
            origin=q["question_id"],
            target=advanced["question_id"],
            node="A",
            kind="advanced",
            reason="巩固完全平方公式",
            extra="同时处理非单位系数与负号",
            requires=["B"],
        )
        assert harder["status"] == "draft"
        assert len(tools) == 29, tools
        assert not {"attachment_share", "point_review", "question_revision_review"} & tools
        assert (await session.call_tool("notebook_query", {"weak": True})).isError
        snap = await invoke("graph_export", version=v)
        audit = await invoke(
            "graph_conversion_check",
            source=snap,
            target=snap,
            node_map={n["id"]: dict(targets=[n["id"]]) for n in snap["nodes"]},
            edge_map={str(i): dict(targets=[str(i)]) for i in range(len(snap["edges"]))},
        )
        assert not audit["unresolved"]
        # Five independent, answered questions with two exercises each, version known.
        calls = []

        async def counted(name, **kwargs):
            calls.append(name)
            return await invoke(name, **kwargs)

        nodes = await counted("knowledge_search", version=v, query="完全平方公式")
        point = nodes["nodes"][0]["id"]
        items = [
            dict(
                item_ref=str(i),
                subject="数学",
                question=f"展开 (x+{i})²",
                attempt=dict(answer="x²", outcome="错误"),
            )
            for i in range(10, 15)
        ]
        batch = await counted("question_bundle_preview", batch_id="卷二", items=items)
        result = await counted(
            "question_bundle_save", request_id="q-batch", preview_id=batch["preview_id"]
        )
        rows = result["items"]
        proposals = await counted(
            "diagnosis_batch_propose",
            request_id="d-batch",
            items=[
                dict(
                    attempt_id=r["attempt_id"],
                    version=v,
                    tested=[point],
                    evidence=[dict(node=point, signal="negative", confidence="medium", locator="x²")],
                )
                for r in rows
            ],
        )
        assert len(proposals["items"]) == 5
        practice = await counted(
            "practice_batch_propose",
            request_id="p-batch",
            items=[
                dict(
                    origin=r["question_id"],
                    version=v,
                    node=point,
                    question=f"展开 (x+{i})²",
                    solution=f"x²+{2 * i}x+{i * i}",
                    kind="similar",
                    reason="中间项",
                )
                for i, r in enumerate(rows * 2, 20)
            ],
        )
        assert len(practice["items"]) == 10
        summary = await counted("mastery_list", version=v, node_ids=[point])
        assert summary["items"][0]["n"] == 1
        assert len(calls) == 6
        print("M6", calls)
        qid = rows[0]["question_id"]
        await invoke(
            "feedback_record",
            request_id="feedback",
            question_id=qid,
            feedback=dict(reporter="学生", fact="有作答", quote="忘记了中间项"),
        )
        detail = await invoke("question_detail", question_id=qid)
        assert len(detail["feedback"]) == 1
        rev = await invoke(
            "question_revision_propose",
            request_id="rev",
            question_id=qid,
            base_revision=detail["revision"],
            question="展开 (x-10)²",
            reason="符号",
        )
        assert rev["status"] == "pending"
        png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        aid = (await invoke("attachment_upload", request_id="upload", question_id=qid, image=png))[
            "attachment_id"
        ]
        assert (await session.call_tool("attachment_read", dict(attachment_id=aid))).isError
        app.book.action("attachment_share", dict(attachment_id=aid, allow=True), human=True)
        assert (await invoke("attachment_read", attachment_id=aid))["image"] == png
        print("MCP stdio → HTTP → SQLite passed")


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp)
    folder = home / ".config" / "learning-review"
    folder.mkdir(parents=True)
    path = folder / "demo.password"
    password = os.urandom(24).hex()
    import hmac

    path.write_text(hmac.new(password.encode(), b"learning-review/mcp-v1", "sha256").hexdigest())
    path.chmod(0o600)
    app = serve(home / "test.db", 18731, password, "demo", "fixture")
    threading.Thread(target=app.serve_forever, daemon=True).start()
    try:
        asyncio.run(test(home))
    finally:
        app.shutdown()
