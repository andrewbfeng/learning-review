import tempfile
import unittest
import json
from pathlib import Path
from app.server import Notebook
from deploy.archive import snapshot, restore, erase


class PrivateData(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "a.db"
        self.b = Notebook(self.db)
        self.r = self.b.save(
            dict(
                request_id="a",
                subject="物理",
                material="PRIVATE",
                answer="PRIVATE",
                question="PRIVATE",
                image="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
            )
        )
        self.scope = dict(question_id=self.r["question_id"], attempt_id=self.r["id"])

    def test_lr04_private_and_redacted(self):
        self.assertFalse(self.b.listing(agent=True))
        with self.assertRaises(ValueError):
            self.b.action("share", dict(self.scope, scope="full"))
        self.b.action("share", dict(self.scope, scope="stem", stem="求速度"), human=True)
        data = self.b.listing(agent=True)
        self.assertNotIn("PRIVATE", json.dumps(data))
        self.assertEqual(data[0]["question"], "求速度")
        self.b.action("share", dict(self.scope, scope="full"), human=True)
        self.assertEqual(self.b.listing(agent=True)[0]["answer"], "PRIVATE")
        self.b.action("share", dict(self.scope, scope="private"), human=True)
        self.assertFalse(self.b.listing(agent=True))

    def test_lr04_restore_and_deletion(self):
        self.b.save(dict(request_id="b", question_id=self.r["question_id"], answer="v=1"))
        v = self.b.action(
            "graph_preview",
            dict(subject="物理", course="初中", nodes=[dict(id="x", name="速度")], edges=[]),
        )["preview_id"]
        self.b.action("graph_publish", dict(preview_id=v), True)
        self.b.action(
            "diagnosis_propose",
            dict(attempt_id=self.r["id"], tested=["x"], version=v, evidence=[]),
            True,
        )
        self.b.action(
            "diagnosis_review", dict(attempt_id=self.r["id"], revision=1, decision="accept"), True
        )
        folder = self.root / "archive"
        other = self.root / "other.db"
        Notebook(other).save(dict(request_id="a", subject="物理", question="乙"))
        backup = snapshot(self.db, folder, 7)
        restored = self.root / "restore.db"
        restore(backup, restored)
        self.assertEqual(Notebook(restored).listing(), self.b.listing())
        self.assertEqual(len(Notebook(restored).listing(version=v, node="x")), 2)
        for db in (self.db, restored):
            with Notebook(db).connect() as conn:
                self.assertEqual(conn.execute("SELECT length(content) FROM images").fetchone()[0], 68)
        erase(self.db, folder)
        self.assertEqual(Notebook(self.db).listing(), [])
        self.assertEqual(Notebook(other).listing()[0]["question"], "乙")
        with self.assertRaises(ValueError):
            restore(backup, self.root / "old.db")

    def test_role_cannot_approve_or_read_other_answers(self):
        for op in [
            "grade",
            "share",
            "practice_review",
            "migration_apply",
            "diagnosis_review",
            "graph_approve",
            "attempt_get",
        ]:
            with self.assertRaisesRegex(ValueError, "网页复核"):
                self.b.action(op, {})
        self.b.action("share", dict(self.scope, scope="full"), True)
        a = self.b.save(
            dict(question_id=self.r["question_id"], answer="SECOND-PRIVATE", request_id="second")
        )
        self.assertEqual(len(self.b.listing(agent=True)), 1)
        with self.assertRaises(ValueError):
            self.b.action("diagnosis_history", dict(attempt_id=a["id"]))
        self.b.action("share", dict(self.scope, scope="private"), True)
        with self.assertRaises(ValueError):
            self.b.save(dict(request_id="no", question_id=a["question_id"], answer="test"), agent=True)
        self.assertEqual(len(self.b.listing()), 2)

    def test_upgrade_keeps_existing_rows_and_repeat_install(self):
        import sqlite3

        legacy = self.root / "legacy.db"
        with sqlite3.connect(legacy) as db:
            db.executescript("""
            CREATE TABLE materials(group_id INTEGER PRIMARY KEY, subject TEXT, material TEXT);
            CREATE TABLE questions(question_id INTEGER PRIMARY KEY, group_id INTEGER,
                                 question TEXT, source TEXT, solution TEXT);
            CREATE TABLE attempts(id INTEGER PRIMARY KEY, question_id INTEGER,
                answer TEXT, outcome TEXT, score REAL, total REAL, reason TEXT, occurred_at TEXT);
            INSERT INTO materials VALUES(7,'语文','原文');
            INSERT INTO questions VALUES(9,7,'概括','教材','要点');
            INSERT INTO attempts VALUES(3,9,'原答','错误',0,2,'未引用','2026-06-01T00:00:00+00:00');
            """)
        for _ in range(2):
            b = Notebook(legacy)
            r = b.listing("错题")[0]
            self.assertEqual(
                (r["question_id"], r["id"], r["answer"], r["reason"]), (9, 3, "原答", "未引用")
            )
            self.assertFalse(b.listing(agent=True))
