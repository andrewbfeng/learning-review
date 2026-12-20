"""Synthetic acceptance fixtures shared by graph, review, evidence and practice scenarios."""

import json
import tempfile
import unittest
from pathlib import Path
from itertools import count

from app.server import Notebook, Conflict

NODES = [
    dict(id="C", name="整式", kind="chapter"),
    dict(id="A", name="去括号", aliases=["展开括号"]),
    dict(id="B", name="移项"),
]
EDGES = [["C", "contains", "A"], ["C", "contains", "B"], ["A", "requires_before", "B"]]


class Learning(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        self.b = Notebook(self.path)
        self.ids = count(1)
        self.preview = self.plan()
        self.v = self.publish(self.preview)

    def call(self, op, human=True, **args):
        return self.b.action(op, args, human=human)

    def plan(self, nodes=NODES, edges=EDGES, subject="数学"):
        return self.call("graph_preview", subject=subject, course="七上", nodes=nodes, edges=edges)

    def publish(self, p):
        return self.call("graph_publish", preview_id=p["preview_id"])["version"]

    def save(self, q=None, day=1, outcome="正确", help="独立", **kw):
        i = next(self.ids)
        data = dict(question_id=q) if q else dict(subject="数学", question=f"题{i}", solution="SECRET")
        return self.b.save(
            dict(
                data,
                request_id=str(i),
                answer="第一步\n第二步",
                outcome=outcome,
                help=help,
                occurred_at=f"2026-06-{day:02}T08:00:00+08:00",
                **kw,
            )
        )

    def propose(self, a, node="A", signal="positive", **kw):
        args = dict(
            attempt_id=a["id"],
            version=self.v,
            tested=[node],
            evidence=[dict(node=node, signal=signal, locator="第一步", confidence="high")],
        )
        return self.call("diagnosis_propose", True, **(args | kw))

    def review(self, d, decision="accept", **kw):
        return self.call(
            "diagnosis_review",
            attempt_id=d["attempt_id"],
            revision=d["revision"],
            decision=decision,
            **kw,
        )

    def record(self, node="A", signal="positive", **kw):
        a = self.save(**kw)
        self.review(self.propose(a, node, signal))
        return a

    def level(self, node="A", v=None):
        return self.call("mastery_get", version=v or self.v, node=node)

    def exercise(self, origin, kind="similar", node="A", ready=True, **kw):
        key = str(next(self.ids))
        q = self.b.save(
            dict(
                request_id=key, subject="数学", question="练习" + key, solution="SECRET", source="Agent"
            )
        )
        link = self.call(
            "practice_attach",
            True,
            version=self.v,
            node=node,
            origin=origin["question_id"],
            target=q["question_id"],
            kind=kind,
            reason="同技能",
            **kw,
        )
        if ready:
            self.call("practice_review", link_id=link["link_id"], approve=True)
        return q["question_id"]

    def pick(self, node="A", **kw):
        return self.call("practice_next", version=self.v, node=node, **kw)

    def test_lr02_preview_publish_conflict(self):
        self.assertEqual(self.preview["nodes"]["added"], 3)
        self.assertEqual(self.preview["edges"]["added"], 3)
        self.assertEqual(self.publish(self.preview), self.v)
        self.assertEqual(self.publish(self.plan(subject="物理")) != self.v, True)
        results = self.call("knowledge_search", version=self.v, query="展开括号")["nodes"]
        self.assertEqual([(x["id"], x["chapters"]) for x in results], [("A", ["C"])])
        self.assertEqual(
            self.call("knowledge_search", version=self.v, query="移项")["nodes"][0]["prerequisites"],
            ["A"],
        )
        for nodes, edges in [
            (NODES * 2, EDGES),
            (NODES, [["A", "related", "Z"]]),
            (NODES, EDGES + [["B", "requires_before", "A"]]),
            (
                [dict(id=x, name=x, kind="chapter") for x in "XY"],
                [["X", "contains", "Y"], ["Y", "contains", "X"]],
            ),
        ]:
            with self.assertRaises(ValueError):
                self.plan(nodes, edges)
        stale = self.plan(edges=[])
        self.publish(self.plan(edges=EDGES[:2]))
        with self.assertRaises(Conflict):
            self.publish(stale)

    def test_lr05_06_review_and_correction(self):
        a = self.save(outcome="错误")
        d = self.propose(a, signal="negative", tested=["A", "B"])
        self.assertEqual(self.level()["n"], 0)
        with self.assertRaises(ValueError):
            self.call(
                "diagnosis_review",
                False,
                attempt_id=a["id"],
                revision=1,
                decision="accept",
                confirmed=True,
            )
        self.review(d, "reject")
        self.assertEqual(self.level()["n"], 0)
        d = self.propose(a, signal="negative")
        self.review(d)
        self.assertEqual(self.level()["level"], "待巩固")
        with self.assertRaises(Conflict):
            self.review(d, "reject")
        fix = self.propose(a, "B", "negative")
        self.assertEqual(self.level()["n"], 1)
        self.review(fix)
        self.assertEqual((self.level()["n"], self.level("B")["n"]), (0, 1))
        self.assertEqual(len(self.call("diagnosis_history", attempt_id=a["id"])["history"]), 3)
        for bad in [
            dict(version=987),
            dict(version=self.publish(self.plan(subject="英语"))),
            dict(tested=["Z"]),
        ]:
            with self.assertRaises(ValueError):
                self.propose(a, **bad)

    def test_lr05_uncertain_and_nonknowledge(self):
        a = self.save(outcome="错误")
        self.review(
            self.propose(a, signal="uncertain", follow_up="能给出第一步吗？", pending=["含参分类讨论"])
        )
        self.assertEqual(self.level()["n"], 0)
        self.assertEqual(len(self.b.listing("待匹配")), 1)
        self.review(self.propose(a, tested=[], evidence=[], cause="抄写错误"))
        self.assertEqual(self.level()["level"], "未知")
        self.assertFalse(self.b.listing("待匹配"))

    def test_lr07_evidence_window(self):
        self.assertEqual(self.level()["level"], "未知")
        self.record(signal="negative", outcome="错误")
        q = self.record()
        for _ in range(2):
            self.record(q=q["question_id"])
        self.record(help="提示")
        self.record(help="猜测")
        self.assertEqual((self.level()["level"], self.level()["n"]), ("验证中", 2))
        a = self.record()
        self.record()
        self.assertEqual(self.level()["level"], "初步掌握")
        self.record(day=2)
        self.assertEqual(self.level()["level"], "较熟练")
        self.review(dict(attempt_id=a["id"], revision=2), "withdraw")
        self.assertNotIn(a["id"], self.level()["attempt_ids"])

    def test_lr07_order(self):
        fourth = self.record(day=4)
        second = self.record(day=2)
        self.record(day=1, signal="negative", outcome="错误")
        third = self.record(day=3)
        self.assertEqual(self.level()["attempt_ids"], [second["id"], third["id"], fourth["id"]])
        self.assertEqual(self.level()["level"], "较熟练")
        self.review(dict(attempt_id=third["id"], revision=2), "withdraw")
        self.assertEqual(self.level()["level"], "初步掌握")

    def test_lr09_multinode_filters(self):
        a = self.save(outcome="部分正确")
        self.review(
            self.propose(
                a,
                tested=["A", "B"],
                evidence=[
                    dict(node="A", signal="positive", locator="第一步", confidence="high"),
                    dict(node="B", signal="negative", locator="第二步", confidence="medium"),
                ],
            )
        )
        self.record("A", "negative", day=2, outcome="错误")
        self.assertEqual(self.level("B")["level"], "待巩固")
        filters = dict(version=self.v, node="A")
        self.assertEqual(len(self.b.listing(**filters)), 2)
        self.assertEqual(len(self.b.listing(weak=True, **filters)), 1)
        self.assertEqual(len(self.b.listing(version=self.v, node="C", until="2026-06-01")), 1)
        self.assertEqual(self.b.listing(since="2026-07-01"), [])
        self.assertFalse(self.b.listing("未挂载"))

    def test_lr08_lr10_adapt(self):
        q = self.record(signal="negative", outcome="错误")
        self.exercise(q, ready=False)
        s1 = self.exercise(q)
        s2 = self.exercise(q)
        h = self.exercise(q, "advanced", extra="双侧移项", requires=["B"])
        self.assertNotIn("SECRET", json.dumps(self.pick()))
        self.assertEqual(self.pick()["question"]["question_id"], s1)
        self.assertEqual(self.pick(exclude=[s1])["question"]["question_id"], s2)
        self.record(q=s1)
        self.assertEqual(self.pick()["question"]["question_id"], s2)
        self.record(q=s2)
        self.assertIsNone(self.pick()["question"])
        self.assertIn("移项", self.pick()["reason"])
        self.record("B")
        self.record("B")
        self.assertEqual(self.pick()["question"]["question_id"], h)
        self.assertEqual(
            self.call("practice_links", question_id=h)["links"][0]["origin"], q["question_id"]
        )
        a = self.record("B", "negative", q=h, outcome="错误")
        self.assertEqual(self.level()["level"], "初步掌握")
        s3 = self.exercise(a, node="B")
        self.assertEqual(self.pick("B")["question"]["question_id"], s3)

    def test_lr08_validation(self):
        q = self.save()
        s = self.exercise(q, "diagnostic")
        self.assertEqual(self.pick()["question"]["question_id"], s)
        args = dict(
            origin=q["question_id"],
            target=s,
            kind="diagnostic",
            reason="同技能",
            node="A",
            version=self.v,
        )
        for changes in [dict(target=q["question_id"]), dict(node="Z"), dict(kind="advanced")]:
            with self.assertRaises(ValueError):
                self.call("practice_attach", **(args | changes))
        self.call("practice_attach", **args)
        self.call("practice_attach", **(args | {"origin": self.save()["question_id"]}))
        self.assertEqual(len(self.call("practice_links", question_id=s)["links"]), 2)

    def test_lr11_migration(self):
        q = self.record(signal="negative")
        p = self.plan([dict(id=k, name=k) for k in "XY"], [])
        v = self.publish(p)
        args = dict(source=self.v, version=v, mapping={"A": ["X", "Y"]})
        preview = self.call("migration_preview", **args)
        self.assertEqual(preview["attempts"], [q["id"]])
        self.assertEqual(self.level("Y", v)["n"], 0)
        for _ in range(2):
            self.call("migration_apply", **args, choices={str(q["id"]): {"A": "Y"}})
        self.assertEqual((self.level("X", v)["n"], self.level("Y", v)["n"]), (0, 1))
        self.call("migration_apply", **args, choices={})
        self.assertEqual((self.level("Y", v)["n"], self.level()["n"]), (0, 1))

    def test_lr12_review_schedule(self):
        a = self.record(day=1)
        b = self.record("B", day=1)
        s = self.exercise(a)
        self.exercise(b, node="B")

        def plan(date, limit=1):
            return self.call("review_plan", version=self.v, today="2026-06-0" + str(date), limit=limit)

        self.assertEqual(len(plan(3)["due"]), 0)
        self.assertEqual(
            (len(plan(4)["due"]), len(plan(4)["tasks"]), len(plan(4, 2)["tasks"])), (2, 1, 2)
        )
        self.call("review_delay", version=self.v, node="B", until="2026-06-06")
        self.assertEqual(len(plan(5)["due"]), 1)
        self.assertEqual(len(plan(6)["due"]), 2)
        self.record(day=4, q=s)
        self.assertIsNone(self.pick()["question"])

    def test_lr11_rename_merge_and_remove(self):
        a = self.save(outcome="错误")
        ev = [dict(node=k, signal="negative", locator="第一步", confidence="medium") for k in "AB"]
        self.review(self.propose(a, tested=["A", "B"], evidence=ev))
        dest = self.publish(self.plan([dict(id="A", name="展开括号"), dict(id="Z", name="解方程")], []))
        args = dict(source=self.v, version=dest)
        r = self.call("migration_preview", **args, mapping={"A": ["A"], "B": []})
        self.assertEqual([x["kind"] for x in r["changes"].values()], ["改名", "删除"])
        args.update(mapping={"A": ["Z"], "B": ["Z"]})
        r = self.call("migration_preview", **args)
        self.assertEqual(r["changes"]["A"]["kind"], "合并")
        self.call("migration_apply", **args, choices={str(a["id"]): {"A": "Z", "B": "Z"}})
        self.assertEqual(self.level("Z", dest)["n"], 1)
        with self.assertRaises(Conflict):
            self.call("migration_apply", **args, choices={}, expected=r["items"])

    def test_lr12_transfer_report(self):
        a = self.record(day=1)
        new = [self.exercise(a) for _ in range(3)]

        def report():
            return self.call("review_report", version=self.v, node="A", baseline="2026-06-01")

        self.assertIsNone(report()["rate"])
        self.record(day=4, q=a["question_id"])
        self.record(day=4, q=new[0])
        self.record(day=4, q=new[1], signal="negative", outcome="错误")
        self.record(day=5, q=new[1])
        self.record(day=4, q=new[2], help="提示")
        r = report()
        self.assertEqual(
            (r["repeat_correct"], r["repeat_total"], r["new_correct"], r["new_total"], r["assisted"]),
            (1, 1, 1, 2, 1),
        )
        self.assertEqual(r["days"], [3, 3])
        plan = self.call("review_plan", version=self.v, today="2026-06-09")
        self.assertEqual(plan["missing"], ["去括号"])
        self.assertEqual(plan["tasks"], [])

    def test_daily_budget_not_refilled_by_refresh(self):
        a = self.record(day=1)
        b = self.record("B", day=1)
        self.record(day=4, q=self.exercise(a))
        self.exercise(b, node="B")
        plan = self.call("review_plan", version=self.v, today="2026-06-04")
        self.assertEqual(plan["tasks"], [])
        self.assertEqual(plan["completed"], 1)

    def test_lr08_draft_does_not_score(self):
        a = self.save()
        draft = self.exercise(a, ready=False)
        with self.assertRaises(ValueError):
            self.save(q=draft)
        self.assertEqual(len(self.b.listing("待补录")), 1)
        self.assertEqual(self.level()["n"], 0)

    def test_lr02_approval_bound_to_preview(self):
        p = self.plan(edges=EDGES[:1])["preview_id"]
        code = self.call("graph_approve", preview_id=p)["approval"]
        other = self.plan(edges=[])["preview_id"]
        with self.assertRaises(ValueError):
            self.call("graph_publish", False, preview_id=other, approval=code)
        self.call("graph_publish", False, preview_id=p, approval=code)
        with self.assertRaises(ValueError):
            self.call("graph_publish", False, preview_id=p, approval=code)
