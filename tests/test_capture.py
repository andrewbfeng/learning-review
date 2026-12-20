import unittest
import tempfile
import json
from pathlib import Path
from app.server import Notebook, Conflict

PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
SAMPLE = json.loads((Path(__file__).resolve().parents[1] / "examples/grade8-math.json").read_text())


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = Notebook(Path(tmp.name) / "test.db")
        self.v = self.publish(SAMPLE)
        self.items = [
            dict(
                item_ref=str(i),
                group_ref=str(i % 2),
                subject="数学",
                material=str(i % 2),
                question=f"展开 (x-{i})²",
            )
            for i in range(5)
        ]

    def call(self, op, **kw):
        return self.b.action(op, kw)

    def web(self, op, **kw):
        return self.b.action(op, kw, True)

    def publish(self, doc):
        return self.web("graph_publish", preview_id=self.call("graph_preview", **doc)["preview_id"])[
            "version"
        ]

    def preview(self):
        return self.call("question_bundle_preview", batch_id="卷一", items=self.items)

    def save(self, **decisions):
        return self.call(
            "question_bundle_save",
            request_id="save",
            preview_id=self.preview()["preview_id"],
            decisions=decisions,
        )["items"]

    def answers(self):
        for item in self.items:
            item["attempt"] = dict(answer="x²", outcome="错误")
        return self.save()

    def diagnoses(self, rows):
        return [
            dict(
                attempt_id=r["attempt_id"],
                version=self.v,
                tested=["A"],
                evidence=[dict(node="A", signal="negative", locator="x²", confidence="high")],
            )
            for r in rows
        ]

    def test_26_weak(self):
        for i in range(5):
            self.b.save(dict(subject="数学", question=str(i), request_id=str(i)), True)
        draft = self.call("graph_preview", **(SAMPLE | dict(course="另一册")))["preview_id"]
        for agent in (True, False):
            for args in ({}, dict(node="A"), dict(version=draft, node="A")):
                with self.assertRaisesRegex(ValueError, "已发布"):
                    self.b.listing(weak=True, agent=agent, **args)
            self.assertFalse(self.b.listing(weak=True, agent=agent, node="A", version=self.v))
            self.assertEqual(len(self.b.listing("待补录", agent=agent)), 5)

    def test_27_feedback(self):
        for item in self.items:
            item["feedback"] = dict(
                reporter="家长",
                fact="不会做",
                quote="孩子说不会做",
                reported_at="2026-08-01T10:00:00+08:00",
            )
        for item in self.items[:3]:
            item["points"] = [dict(version=self.v, node="A", source="单元卷")]
        rows = self.save()
        for r in rows[:3]:
            args = dict(point_id=r["point_ids"][0], approve=True)
            with self.assertRaises(ValueError):
                self.call("point_review", **args)
            self.web("point_review", **args)
        self.assertEqual(len(self.b.listing("待核实")), 5)
        self.assertEqual(len(self.b.listing("未挂载")), 2)
        self.assertEqual(len(self.b.listing(node="A", version=self.v, agent=True)), 3)
        self.assertFalse(self.b.listing(node="A", version=self.v, weak=True))
        self.assertEqual(
            self.call("mastery_list", version=self.v, level="未知", node_ids=["A"])["items"][0][
                "feedback_count"
            ],
            3,
        )
        self.assertFalse(self.call("mastery_list", version=self.v, level="待巩固")["items"])
        self.assertTrue(all(r["attempt_id"] is None for r in rows))
        a = self.b.save(
            dict(request_id="redo", question_id=rows[0]["question_id"], answer="x²", outcome="错误"),
            True,
        )
        self.call("diagnosis_propose", **self.diagnoses([dict(attempt_id=a["id"])])[0])
        self.assertEqual(self.call("mastery_get", version=self.v, node="A")["n"], 0)
        self.web("diagnosis_review", attempt_id=a["id"], revision=1, decision="accept")
        self.assertEqual(self.call("mastery_get", version=self.v, node="A")["n"], 1)
        self.assertEqual(
            self.b.listing(question_id=a["question_id"])[0]["feedback"][0]["quote"], "孩子说不会做"
        )

    def test_27_28_no_graph(self):
        self.b = Notebook(self.b.path.with_name("blank.db"))
        for item, fact in zip(self.items, ["不会做", "不会做", "交白卷", "未提供原答", "有作答"]):
            item["feedback"] = dict(
                reporter="学生" if item is self.items[1] else "家长", fact=fact, quote=fact
            )
        self.items[-1]["attempt"] = dict(answer="x²")
        result = self.save()
        self.assertTrue(all(r["status"] == "待挂载" for r in result))
        self.assertEqual(len(self.b.listing("待补录")), 4)
        self.assertEqual(len(self.b.listing("待复核")), 0)
        self.assertEqual(
            len({(r["feedback"][0]["reporter"], r["feedback"][0]["fact"]) for r in self.b.listing()}), 5
        )

    def test_28_duplicate(self):
        for i in (1, 2):
            item = self.items[i]
            self.b.save(
                dict(
                    request_id=str(i),
                    subject="数学",
                    question=item["question"],
                    material=item["material"],
                ),
                i == 2,
            )
        self.items[2]["attempt"] = dict(answer="新版")
        p = self.preview()
        self.assertFalse(p["items"][1]["duplicates"])
        self.assertEqual(p["items"][2]["duplicates"][0]["question_id"], 2)
        self.assertEqual(len(self.b.listing()), 2)
        with self.assertRaises(ValueError):
            self.call("question_bundle_save", request_id="save", preview_id=p["preview_id"])
        r = self.save(**{"2": 2})
        self.assertEqual(r[2]["question_id"], 2)
        self.assertIsNotNone(r[2]["attempt_id"])
        self.assertEqual(len(self.b.listing()), 6)

    def test_28_atomic(self):
        self.items[-1]["attempt"] = dict(answer="x", score=6, total=5, outcome="正确")
        with self.assertRaisesRegex(ValueError, "4.*attempt.score"):
            self.preview()
        self.items[-1]["attempt"]["score"] = 5
        p = self.preview()
        args = dict(request_id="save", preview_id=p["preview_id"])
        with self.b.connect() as db:
            db.execute(
                "CREATE TRIGGER fail BEFORE INSERT ON attempts BEGIN SELECT RAISE(ABORT,'interrupted'); END"
            )
        import sqlite3

        with self.assertRaises(sqlite3.IntegrityError):
            self.call("question_bundle_save", **args)
        with self.b.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM materials").fetchone()[0], 0)
            db.execute("DROP TRIGGER fail")
        saved = self.call("question_bundle_save", **args)
        self.assertEqual(saved, self.call("question_bundle_save", **args))
        self.assertEqual(len(self.b.listing()), 5)
        self.assertEqual(len({r["group_id"] for r in saved["items"]}), 2)
        with self.assertRaises(Conflict):
            self.call("question_bundle_save", **args, decisions={"2": "new"})

    def test_29_roundtrip(self):
        doc = self.call("graph_export", version=self.v)
        p = self.call("graph_preview", **doc)
        self.assertFalse(any(p["nodes"].values()) or any(p["edges"].values()))
        doc["nodes"][0]["aliases"].append("别名")
        self.assertEqual(self.call("graph_preview", **doc)["nodes"]["modified"], 1)
        doc.update(nodes=doc["nodes"][:1], edges=[])
        p = self.call("graph_preview", **doc)
        self.assertEqual(len(p["removed_nodes"]), 5)
        self.assertEqual(len(p["removed_edges"]), 11)
        self.assertEqual(len(self.call("graph_export", version=self.v)["nodes"]), 6)

    def test_30_attachments(self):
        q = self.b.save(dict(request_id="q", subject="数学", question="题目", image=PNG), True)[
            "question_id"
        ]
        a = self.web("question_detail", question_id=q)["attachments"][0]["attachment_id"]
        other = self.call("attachment_upload", request_id="img", question_id=q, image=PNG, label="原卷")[
            "attachment_id"
        ]
        self.web("attachment_share", attachment_id=a, allow=True)
        self.assertEqual(self.call("attachment_read", attachment_id=a)["image"], PNG)
        self.web("attachment_share", attachment_id=a, allow=False)
        for aid in (a, other):
            with self.assertRaises(ValueError):
                self.call("attachment_read", attachment_id=aid)
            with self.assertRaises(ValueError):
                self.call("attachment_share", attachment_id=aid, allow=True)

    def test_30_revise(self):
        r = self.answers()[0]
        self.call("diagnosis_propose", **self.diagnoses([r])[0])
        self.web("diagnosis_review", attempt_id=r["attempt_id"], revision=1, decision="accept")
        q = r["question_id"]
        args = dict(question_id=q, base_revision=1, question="改后", reason="OCR")
        rev = self.call("question_revision_propose", request_id="rev", **args)
        self.web("question_revision_review", proposal_id=rev["proposal_id"], approve=True)
        with self.assertRaises(Conflict):
            self.call("question_revision_propose", request_id="stale", **args)
        self.assertEqual(len(self.b.listing("待复核")), 1)
        self.assertEqual(self.b.listing("待复核")[0]["answer"], "x²")
        self.assertEqual(
            self.web("question_detail", question_id=q)["revisions"][0]["before_text"],
            self.items[0]["question"],
        )
        self.assertEqual(len(self.b.listing()), 5)
        self.assertEqual(self.call("mastery_get", version=self.v, node="A")["n"], 0)

    def test_31_pages(self):
        nodes = [dict(id=str(i), kind="chapter" if i < 37 else "point", name=str(i)) for i in range(177)]
        v = self.publish(
            dict(
                subject="数学",
                course="整册",
                nodes=nodes,
                edges=[["0", "contains", str(i)] for i in range(37, 177)],
            )
        )
        cursor = 0
        seen = set()
        while cursor is not None:
            page = self.call("mastery_list", version=v, chapter="0", limit=23, cursor=cursor)
            self.assertEqual(sum(page["counts"].values()), 140)
            for x in page["items"]:
                self.assertNotIn(x["node"], seen)
                seen.add(x["node"])
                self.assertEqual(
                    x["level"], self.call("mastery_get", version=v, node=x["node"])["level"]
                )
                self.assertNotIn("evidence", x)
            cursor = page["next_cursor"]
        self.assertEqual(len(seen), 140)

    def test_32_batches(self):
        rows = self.answers()
        d = self.call("diagnosis_batch_propose", request_id="d", items=self.diagnoses(rows))
        self.assertEqual(len(d["items"]), 5)
        self.assertEqual(self.call("mastery_get", version=self.v, node="A")["n"], 0)
        exercises = [
            dict(
                origin=r["question_id"],
                version=self.v,
                node="A",
                question=f"练习{i}",
                solution="参考",
                kind="similar",
                reason="巩固",
            )
            for i, r in enumerate(rows * 2)
        ]
        del exercises[-1]["solution"]
        args = dict(request_id="p", items=exercises)
        with self.assertRaises(ValueError):
            self.call("practice_batch_propose", **args)
        self.assertEqual(len(self.b.listing()), 5)
        exercises[-1]["solution"] = "参考"
        result = self.call("practice_batch_propose", **args)
        self.assertEqual(result, self.call("practice_batch_propose", **args))
        self.assertEqual(len(self.b.listing("练习题")), 10)
        self.assertEqual(len(self.b.listing("待复核")), 5)
        self.assertTrue(all(r["status"] == "draft" for r in result["items"]))
        with self.assertRaises(ValueError):
            self.call("practice_open", link_id=result["items"][0]["link_id"])

    def test_28_stale_and_private(self):
        q = self.b.save(
            dict(request_id="q", subject="数学", question=self.items[0]["question"], material="0"), True
        )
        p = self.preview()
        self.web("share", question_id=q["question_id"], attempt_id=0, scope="private")
        with self.assertRaises(Conflict):
            self.call(
                "question_bundle_save",
                request_id="save",
                preview_id=p["preview_id"],
                decisions={"0": q["question_id"]},
            )
        self.assertFalse(self.b.listing(agent=True))
        p = self.preview()
        with self.b.connect() as db:
            db.execute("UPDATE bundle_previews SET expires=0")
        with self.assertRaisesRegex(ValueError, "过期"):
            self.call("question_bundle_save", request_id="expired", preview_id=p["preview_id"])
        self.assertEqual(len(self.b.listing()), 1)

    def test_27_private_web_feedback_and_check(self):
        q = self.save()[0]["question_id"]
        r = self.web(
            "feedback_record",
            request_id="fb",
            question_id=q,
            feedback=dict(reporter="家长", fact="不会做", quote="私有备注"),
        )
        self.assertFalse(self.call("question_detail", question_id=q)["feedback"])
        self.assertFalse(self.b.listing("待核实", agent=True))
        self.assertEqual(len(self.b.listing("待核实")), 1)
        with self.assertRaises(ValueError):
            self.call("feedback_check", feedback_id=r["feedback_id"])
        self.web("feedback_check", feedback_id=r["feedback_id"])
        self.assertFalse(self.b.listing("待核实"))
        self.assertTrue(self.web("question_detail", question_id=q)["feedback"][0]["checked_at"])

    def test_30_competing_revisions(self):
        q = self.save()[0]["question_id"]
        base = dict(question_id=q, base_revision=1, reason="OCR")
        a, b = [
            self.call("question_revision_propose", request_id=t, question=t, **base)["proposal_id"]
            for t in ("甲", "乙")
        ]
        with self.assertRaises(ValueError):
            self.call("question_revision_review", proposal_id=a, approve=True)
        self.web("question_revision_review", proposal_id=a, approve=True)
        with self.assertRaises(Conflict):
            self.web("question_revision_review", proposal_id=b, approve=True)
        self.assertEqual(self.call("question_detail", question_id=q)["question"], "甲")

    def test_32_each_attempt_authorized(self):
        rows = self.answers()
        self.web(
            "share",
            question_id=rows[-1]["question_id"],
            attempt_id=rows[-1]["attempt_id"],
            scope="private",
        )
        with self.assertRaisesRegex(ValueError, "未授权"):
            self.call("diagnosis_batch_propose", request_id="d", items=self.diagnoses(rows))
        self.assertFalse(self.b.listing("待复核"))
        with self.assertRaisesRegex(ValueError, "未授权"):
            self.call(
                "practice_batch_propose",
                request_id="p",
                items=[
                    dict(
                        origin=r["question_id"],
                        version=self.v,
                        node="A",
                        question="题",
                        solution="答",
                        reason="练习",
                        kind="similar",
                    )
                    for r in rows
                ],
            )
        self.assertFalse(self.b.listing("练习题"))


class Audit(unittest.TestCase):
    def test_29_conversion(self):
        from client.graph_audit import reconcile

        nodes = [dict(id=str(i), kind="chapter" if i < 37 else "point", name=str(i)) for i in range(222)]
        edges = [[str(i // 140), "contains", str(37 + i % 140)] for i in range(376)]
        target = dict(nodes=nodes[:177], edges=edges)
        source = dict(nodes=nodes, edges=edges + edges[:235] + [["0", "extension", "37"]])
        nm = {str(i): dict(targets=[str(i % 177)]) for i in range(222)}
        em = {str(i): dict(targets=[str(i % 376)]) for i in range(611)}
        report = reconcile(source, target, nm, em)
        self.assertEqual(len(report["unresolved"]), 1)
        self.assertEqual(report["unsupported"][0]["edge"], source["edges"][-1])
        em["611"] = dict(targets=[], reason="暂不导入，保留原类型")
        report = reconcile(
            source,
            target,
            nm,
            em,
            [dict(item_ref=str(i), node=k) for i, k in enumerate(["37", "38", "39", "0", "missing"])],
        )
        self.assertFalse(report["unresolved"])
        self.assertEqual(len(report["node_origins"]), 177)
        self.assertEqual(len(report["edge_origins"]), 376)
        self.assertEqual([r["status"] for r in report["candidates"]], ["可测点"] * 3 + ["待匹配"] * 2)
