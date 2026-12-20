"""Single-user notebook, reachable only over the operator's loopback/SSH tunnel."""

import base64
import hashlib
import hmac
import json
import math
import secrets
import time
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone, timedelta
from graphlib import TopologicalSorter, CycleError
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

SUBJECTS = ("语文", "数学", "物理", "历史", "化学", "英语", "道法")
OUTCOMES = ("正确", "错误", "部分正确", "待判定")
ROOT = Path(__file__).resolve().parent


class Invalid(ValueError):
    pass


class Conflict(ValueError):
    pass


def require(ok, message="请检查输入"):
    if not ok:
        raise Invalid(message)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


# Additive tables keep the existing notebook readable after an application rollback.
SCHEMA = """
CREATE TABLE IF NOT EXISTS graphs(
 version INTEGER PRIMARY KEY, subject TEXT NOT NULL, course TEXT NOT NULL,
 base INTEGER, digest TEXT NOT NULL, document TEXT NOT NULL, published TEXT,
 UNIQUE(subject,course,base,digest));
CREATE INDEX IF NOT EXISTS course_lookup ON graphs(subject,course,version);
CREATE TABLE IF NOT EXISTS diagnoses(
 did INTEGER PRIMARY KEY, attempt_id INTEGER NOT NULL REFERENCES attempts,
 version INTEGER NOT NULL REFERENCES graphs, revision INTEGER NOT NULL,
 detail TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL,
 reviewed TEXT, reviewer TEXT, decision TEXT,
 UNIQUE(attempt_id,revision));
CREATE UNIQUE INDEX IF NOT EXISTS single_active ON diagnoses(attempt_id) WHERE status='accepted';
CREATE TABLE IF NOT EXISTS practice(
 link_id INTEGER PRIMARY KEY, origin INTEGER NOT NULL REFERENCES questions,
 target INTEGER NOT NULL REFERENCES questions, version INTEGER NOT NULL REFERENCES graphs,
 node TEXT NOT NULL, kind TEXT NOT NULL, reason TEXT NOT NULL, extra TEXT NOT NULL,
 prerequisites TEXT NOT NULL, status TEXT NOT NULL,
 UNIQUE(origin,target,kind,version,node));
CREATE INDEX IF NOT EXISTS target_question ON practice(target);
CREATE TABLE IF NOT EXISTS transfers(
 did INTEGER NOT NULL REFERENCES diagnoses, source_node TEXT NOT NULL,
 version INTEGER NOT NULL REFERENCES graphs, node TEXT NOT NULL,
 PRIMARY KEY(did,source_node,version));
CREATE TABLE IF NOT EXISTS delays(
 version INTEGER NOT NULL REFERENCES graphs,node TEXT NOT NULL,until TEXT NOT NULL,
 PRIMARY KEY(version,node));
CREATE TABLE IF NOT EXISTS images(
 question_id INTEGER PRIMARY KEY REFERENCES questions, mime TEXT NOT NULL, content BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS approvals(
 version INTEGER PRIMARY KEY REFERENCES graphs,digest TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS grants(
 question_id INTEGER NOT NULL REFERENCES questions, attempt_id INTEGER NOT NULL,
 scope TEXT NOT NULL, stem TEXT NOT NULL, PRIMARY KEY(question_id,attempt_id));
CREATE TABLE IF NOT EXISTS bundle_previews(
 token TEXT PRIMARY KEY, human INTEGER NOT NULL, expires INTEGER NOT NULL,
 batch_id TEXT NOT NULL, items TEXT NOT NULL, candidates TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feedback(
 feedback_id INTEGER PRIMARY KEY, question_id INTEGER NOT NULL REFERENCES questions,
 reporter TEXT NOT NULL, fact TEXT NOT NULL, quote TEXT NOT NULL, reported_at TEXT NOT NULL, checked_at TEXT,
 shared INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS by_feedback_question ON feedback(question_id);
CREATE TABLE IF NOT EXISTS question_points(
 point_id INTEGER PRIMARY KEY, question_id INTEGER NOT NULL REFERENCES questions,
 version INTEGER NOT NULL REFERENCES graphs, node TEXT NOT NULL, source TEXT NOT NULL,
 status TEXT NOT NULL, shared INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS by_point_question ON question_points(question_id);
CREATE INDEX IF NOT EXISTS by_point_version ON question_points(version,node,status);
CREATE TABLE IF NOT EXISTS attachments(
 attachment_id INTEGER PRIMARY KEY, question_id INTEGER NOT NULL REFERENCES questions,
 label TEXT NOT NULL, mime TEXT NOT NULL, content BLOB, shared INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS legacy_image ON attachments(question_id) WHERE content IS NULL;
INSERT OR IGNORE INTO attachments(question_id,label,mime)
 SELECT question_id,'原题图片',mime FROM images;
CREATE TABLE IF NOT EXISTS question_revisions(
 proposal_id INTEGER PRIMARY KEY, question_id INTEGER NOT NULL REFERENCES questions,
 base_revision INTEGER NOT NULL, before_text TEXT NOT NULL, after_text TEXT NOT NULL,
 reason TEXT NOT NULL, status TEXT NOT NULL, created TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_revision_question ON question_revisions(question_id);
CREATE TABLE IF NOT EXISTS operations(
 key TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT NOT NULL);
"""

LOCAL = timezone(timedelta(hours=8))
LEVELS = ("初步掌握", "较熟练")


def now():
    return datetime.now(timezone.utc).isoformat()


def plain(value, size=500):
    return (
        isinstance(value, str)
        and 0 < len(value.strip()) <= size
        and len(value) <= size
        and "\0" not in value
    )


def unique_strings(values):
    return isinstance(values, list) and all(plain(v) for v in values) and len(values) == len(set(values))


def array(text):
    return json.loads(text)


def dump(value):
    return encode(value).decode()


def local_day(instant):
    return datetime.fromisoformat(instant).astimezone(LOCAL).date()


def validate_graph(nodes, edges):
    require(
        isinstance(nodes, list) and 1 <= len(nodes) <= 3000 and isinstance(edges, list),
        "需要 1–3000 个节点和关系列表",
    )
    index = {}
    for i, n in enumerate(nodes):
        require(
            isinstance(n, dict)
            and n.keys() <= {"id", "name", "kind", "aliases", "description"}
            and plain(n.get("id"), 80)
            and plain(n.get("name"), 200)
            and n.get("kind", "point") in ("chapter", "point")
            and unique_strings(n.get("aliases", []))
            and isinstance(n.get("description", ""), str),
            f"节点 {i + 1} 的编号、名称、类型或别名不正确",
        )
        require(n["id"] not in index, f"节点 {i + 1} 的 ID 重复")
        index[n["id"]] = dict({"kind": "point", "aliases": []}, **n)
    relations = set()
    graphs = {"contains": {}, "requires_before": {}}
    for i, e in enumerate(edges):
        label = f"第 {i + 1} 条边"
        require(isinstance(e, list) and len(e) == 3 and all(plain(x) for x in e), label + " 格式错误")
        src, kind, dst = e
        require(src in index and dst in index, label + " 引用了不存在的节点")
        require(src != dst and kind in (*graphs, "related"), label + " 自环或关系类型错误")
        if kind == "contains":
            require(index[src]["kind"] == "chapter", label + " 包含关系应从章节出发")
        if kind == "requires_before":
            require(
                index[src]["kind"] == index[dst]["kind"] == "point", label + " 前置关系只能连接知识点"
            )
        if kind == "related" and src > dst:
            src, dst = dst, src
        require((src, kind, dst) not in relations, label + " 重复")
        relations.add((src, kind, dst))
        if kind in graphs:
            graphs[kind].setdefault(src, set()).add(dst)
    for kind, adjacency in graphs.items():
        try:
            list(TopologicalSorter(adjacency).static_order())
        except CycleError as exc:
            raise Invalid(f"{kind} 出现环路，涉及节点 " + str(exc.args[1][0])) from None
    return dict(nodes=index, edges=[list(e) for e in sorted(relations)])


def relatives(doc, ids, relation, reverse=False, deep=False):
    adjacent = defaultdict(set)
    for a, k, b in doc["edges"]:
        if k == relation:
            if reverse:
                a, b = b, a
            adjacent[a].add(b)
    return reachable(adjacent, ids, deep)


def reachable(adjacent, ids, deep):
    result = set()
    pending = list(ids)
    while pending:
        new = adjacent[pending.pop()] - result
        result.update(new)
        if deep:
            pending.extend(new)
    return sorted(result)


def diff(before, after):
    return {
        "added": len(after.keys() - before.keys()),
        "removed": len(before.keys() - after.keys()),
        "modified": sum(before[k] != after[k] for k in before.keys() & after.keys()),
    }


def parse_image(image):
    require(isinstance(image, str) and len(image) <= 2800000 and "," in image, "需要图片数据")
    mime, raw = image.split(",", 1)
    img = base64.b64decode(raw, validate=True)
    require(
        len(img) <= 2000000
        and (
            (mime == "data:image/png;base64" and img.startswith(b"\x89PNG\r\n\x1a\n"))
            or (mime == "data:image/jpeg;base64" and img.startswith(b"\xff\xd8\xff"))
        ),
        "请使用小于 2MB 的 PNG 或 JPEG",
    )
    return mime[5:-7], img


class Learning:
    """One request, one consistent DB snapshot. No model or network calls in a transaction."""

    READ = {
        "graph_export",
        "mastery_list",
        "attachment_read",
        "question_detail",
        "graph_list",
        "knowledge_search",
        "diagnosis_history",
        "mastery_get",
        "practice_links",
        "practice_next",
        "review_plan",
        "review_report",
        "migration_preview",
        "practice_open",
    }
    CAPTURE = {
        "question_bundle_save",
        "attachment_upload",
        "question_revision_propose",
        "diagnosis_batch_propose",
        "practice_batch_propose",
        "feedback_record",
    }
    WRITE = {
        "graph_preview",
        "diagnosis_propose",
        "practice_attach",
        "question_bundle_preview",
    } | CAPTURE
    HUMAN = {
        "feedback_check",
        "point_review",
        "attachment_share",
        "question_revision_review",
        "attempt_get",
        "dashboard",
        "grade",
        "diagnosis_review",
        "practice_review",
        "graph_approve",
        "share",
        "migration_apply",
        "review_delay",
        "graph_publish",
    }

    def __init__(self, db):
        self.db = db
        self.cache = {}
        self.human = False

    def run(self, op, args, human):
        require(isinstance(args, dict) and op in self.READ | self.WRITE | self.HUMAN, "不支持的操作")
        if not human and op == "graph_publish":
            g = self.graph(args.get("preview_id"), True)
            approval = args.get("approval", "")
            row = self.one("SELECT * FROM approvals WHERE version=?", g["version"])
            require(
                plain(approval)
                and row
                and row["expires"] >= time.time()
                and hmac.compare_digest(row["digest"], hashlib.sha256(approval.encode()).hexdigest()),
                "需要当前预览的有效授权码",
            )
            return self.graph_publish(g["version"])
        require(human or op not in self.HUMAN, "请在网页复核后操作")
        self.human = human
        args = args.copy()
        key = args.pop("request_id", None)
        if op in self.CAPTURE:
            require(plain(key, 128), "需要请求编号")
        if op == "question_bundle_preview":
            require(key is None, "预检使用 batch_id")
        if key is not None and op in self.WRITE:
            require(plain(key, 128))
            digest = hashlib.sha256(encode([op, args, human])).hexdigest()
            old = self.one("SELECT * FROM operations WHERE key=?", key)
            if old:
                if old["digest"] != digest:
                    raise Conflict("请求编号已用于其他内容")
                return array(old["result"])
        if not human and op == "knowledge_search":
            require(not args.get("preview"), "仅网页可查看未发布图谱")
        if not human and op == "practice_attach":
            for role in ("origin", "target"):
                require(
                    self.one(
                        "SELECT 1 FROM grants WHERE question_id=? AND scope='full'", args.get(role)
                    ),
                    "请先授权原题和练习题",
                )
        result = getattr(self, op)(**args)
        if key and op in self.WRITE:
            self.db.execute("INSERT INTO operations VALUES(?,?,?)", (key, digest, dump(result)))
        return result

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def graph(self, v, preview=False):
        require(type(v) is int, "需要图谱版本号")
        if v not in self.cache:
            row = self.one("SELECT * FROM graphs WHERE version=?", v)
            require(row, "图谱版本不存在")
            self.cache[v] = dict(row) | array(row["document"])
        g = self.cache[v]
        require(preview or g["published"], "图谱尚未发布")
        return g

    def current(self, subject, course):
        return self.one(
            "SELECT coalesce(max(version),0) FROM graphs WHERE subject=? AND course=? AND published IS NOT NULL",
            subject,
            course,
        )[0]

    def graph_list(self):
        rows = self.db.execute("""SELECT subject,course,version,base,published FROM graphs
              WHERE published IS NOT NULL OR base=(SELECT coalesce(max(g.version),0) FROM graphs g
              WHERE g.subject=graphs.subject AND g.course=graphs.course AND g.published IS NOT NULL)
              ORDER BY version DESC""")
        return dict(graphs=[dict(r) for r in rows])

    def graph_export(self, version):
        g = self.graph(version)
        return dict(
            subject=g["subject"], course=g["course"], nodes=list(g["nodes"].values()), edges=g["edges"]
        )

    def graph_preview(self, subject, course, nodes, edges):
        require(subject in SUBJECTS and plain(course, 100), "请填写学科和课程")
        doc = validate_graph(nodes, edges)
        raw = encode(doc)
        digest = hashlib.sha256(raw).hexdigest()
        base = self.current(subject, course)
        old = self.graph(base) if base else dict(nodes={}, edges=[])
        if old.get("digest") == digest:
            pid = base
        else:
            self.db.execute(
                """INSERT OR IGNORE INTO graphs(subject,course,base,digest,document)
                            VALUES(?,?,?,?,?)""",
                (subject, course, base, digest, raw.decode()),
            )
            pid = self.one(
                "SELECT version FROM graphs WHERE subject=? AND course=? AND base=? AND digest=?",
                subject,
                course,
                base,
                digest,
            )[0]

        def edges_map(g):
            return dict.fromkeys(map(tuple, g["edges"]))

        return dict(
            preview_id=pid,
            base=base,
            digest=digest,
            replacement=True,
            removed_nodes=sorted(old["nodes"].keys() - doc["nodes"].keys()),
            removed_edges=sorted(edges_map(old).keys() - edges_map(doc).keys()),
            nodes=diff(old["nodes"], doc["nodes"]),
            edges=diff(edges_map(old), edges_map(doc)),
        )

    def graph_approve(self, preview_id):
        g = self.graph(preview_id, True)
        require(not g["published"])
        code = secrets.token_urlsafe(16)
        self.db.execute(
            "INSERT OR REPLACE INTO approvals VALUES(?,?,?)",
            (preview_id, hashlib.sha256(code.encode()).hexdigest(), int(time.time()) + 600),
        )
        return dict(approval=code)

    def graph_publish(self, preview_id):
        g = self.graph(preview_id, True)
        if not g["published"]:
            current = self.current(g["subject"], g["course"])
            if current != g["base"]:
                raise Conflict(f"当前图谱已为 V{current}，请重新预检")
            self.db.execute("UPDATE graphs SET published=? WHERE version=?", (now(), preview_id))
        self.db.execute("DELETE FROM approvals WHERE version=?", (preview_id,))
        return dict(version=preview_id, subject=g["subject"], course=g["course"])

    def knowledge_search(self, version, query="", preview=False):
        g = self.graph(version, preview)
        require(isinstance(query, str))
        # Index once for a whole course rather than rescanning all edges per node.
        chapters, prerequisites = defaultdict(set), defaultdict(set)
        for src, kind, dst in g["edges"]:
            if kind == "contains":
                chapters[dst].add(src)
            elif kind == "requires_before":
                prerequisites[dst].add(src)
        result = []
        for k, n in g["nodes"].items():
            if (
                not query
                or k == query
                or any(query.casefold() in s.casefold() for s in [n["name"], *n["aliases"]])
            ):
                result.append(
                    n
                    | dict(
                        chapters=reachable(chapters, [k], True),
                        prerequisites=sorted(prerequisites[k]),
                    )
                )
        return dict(
            **(
                dict(
                    removed_nodes=sorted(self.graph(g["base"])["nodes"].keys() - g["nodes"].keys()),
                    removed_edges=sorted(
                        set(map(tuple, self.graph(g["base"])["edges"])) - set(map(tuple, g["edges"]))
                    ),
                )
                if preview and g["base"]
                else {}
            ),
            version=version,
            subject=g["subject"],
            course=g["course"],
            nodes=result,
            edges=g["edges"]
            if not query
            else [e for e in g["edges"] if any(n["id"] in (e[0], e[2]) for n in result)],
        )

    def point(self, v, node):
        g = self.graph(v)
        require(plain(node) and g["nodes"].get(node, {}).get("kind") == "point", "需要有效的可测知识点")
        return g["nodes"][node]

    def dashboard(self, version, query=""):
        data = self.knowledge_search(version, query)
        for node in data["nodes"]:
            if node["kind"] == "point":
                node.update(self.mastery_get(version, node["id"]))
        return data

    def attempt_get(self, attempt_id):
        row = self.one(
            "SELECT * FROM attempts JOIN questions USING(question_id) JOIN materials USING(group_id) WHERE id=?",
            attempt_id,
        )
        require(row, "作答不存在")
        return dict(row=dict(row))

    def grade(self, attempt_id, outcome):
        require(outcome in ("正确", "错误", "部分正确"))
        result = self.db.execute(
            "UPDATE attempts SET outcome=? WHERE id=? AND outcome='待判定'", (outcome, attempt_id)
        )
        if result.rowcount != 1:
            raise Conflict("作答已评分或不存在，请刷新")
        return dict(outcome=outcome)

    def diagnosis_propose(
        self,
        attempt_id,
        version,
        tested,
        evidence,
        cause="",
        pending=None,
        follow_up="",
        expected_revision=None,
    ):
        if not self.human:
            require(
                self.one(
                    "SELECT 1 FROM grants WHERE attempt_id=? AND scope='full' AND attempt_id>0",
                    attempt_id,
                ),
                "该作答尚未授权",
            )
        g = self.graph(version)
        a = self.one(
            """SELECT * FROM attempts JOIN questions USING(question_id)
                   JOIN materials USING(group_id) WHERE id=?""",
            attempt_id,
        )
        require(a and a["subject"] == g["subject"], "作答不存在或学科不匹配")
        pending = [] if pending is None else pending
        require(
            unique_strings(tested)
            and unique_strings(pending)
            and isinstance(evidence, list)
            and isinstance(cause, str)
            and isinstance(follow_up, str)
            and (tested or pending or cause.strip())
        )
        for node in tested:
            self.point(version, node)
        seen = set()
        for ev in evidence:
            require(
                isinstance(ev, dict)
                and set(ev) == {"node", "signal", "locator", "confidence"}
                and ev["node"] in tested
                and ev["node"] not in seen
                and ev["signal"] in ("positive", "negative", "uncertain")
                and ev["confidence"] in ("low", "medium", "high")
                and plain(ev["locator"]),
                "每个考点最多一条证据，需注明位置和把握程度",
            )
            seen.add(ev["node"])
            if ev["signal"] != "uncertain":
                require(ev["locator"] in a["answer"], "证据需引用原答中的实际片段")
        detail = dict(
            tested=tested, evidence=evidence, cause=cause, pending=pending, follow_up=follow_up
        )
        last = self.one("SELECT max(revision) FROM diagnoses WHERE attempt_id=?", attempt_id)[0] or 0
        if expected_revision is not None and expected_revision != last:
            raise Conflict(f"诊断已更新，当前修订 {last}，请重新读取")
        self.db.execute(
            "UPDATE diagnoses SET status='superseded' WHERE attempt_id=? AND status='pending'",
            (attempt_id,),
        )
        self.db.execute(
            """INSERT INTO diagnoses(attempt_id,version,revision,detail,status,created)
                        VALUES(?,?,?,?,'pending',?)""",
            (attempt_id, version, last + 1, dump(detail), now()),
        )
        return dict(attempt_id=attempt_id, revision=last + 1, status="pending")

    def diagnosis_review(self, attempt_id, revision, decision):
        require(decision in ("accept", "reject", "withdraw"))
        latest = self.one(
            "SELECT * FROM diagnoses WHERE attempt_id=? ORDER BY revision DESC LIMIT 1", attempt_id
        )
        if not latest or latest["revision"] != revision:
            raise Conflict("修订冲突，请重新读取。当前修订 " + str(latest["revision"] if latest else 0))
        if decision == "withdraw":
            target = self.one(
                "SELECT * FROM diagnoses WHERE attempt_id=? AND status='accepted'", attempt_id
            )
            require(target and latest["status"] != "pending", "请先处理待复核提案")
            # Retain the accepted revision and actor, append a separate withdrawal event.
            self.db.execute("UPDATE diagnoses SET status='superseded' WHERE did=?", (target["did"],))
            self.db.execute(
                """INSERT INTO diagnoses(attempt_id,version,revision,detail,status,created,reviewed,reviewer,decision)
                VALUES(?,?,?,?,'withdrawn',?,?,'review','withdraw')""",
                (attempt_id, target["version"], revision + 1, target["detail"], now(), now()),
            )
            status = "withdrawn"
        else:
            require(latest["status"] == "pending", "提案已处理")
            status = "accepted" if decision == "accept" else "rejected"
            if decision == "accept":
                self.db.execute(
                    "UPDATE diagnoses SET status='superseded' WHERE attempt_id=? AND status='accepted'",
                    (attempt_id,),
                )
            self.db.execute(
                """UPDATE diagnoses SET status=?,reviewed=?,reviewer='review',decision=?,
                            revision=revision+1 WHERE did=?""",
                (status, now(), decision, latest["did"]),
            )
        return dict(attempt_id=attempt_id, revision=revision + 1, status=status)

    def diagnosis_history(self, attempt_id):
        return dict(
            history=[
                dict(r)
                | dict(
                    detail=array(r["detail"]),
                    titles={
                        k: self.graph(r["version"])["nodes"][k]["name"]
                        for k in array(r["detail"])["tested"]
                    },
                )
                for r in self.db.execute(
                    "SELECT * FROM diagnoses WHERE attempt_id=? ORDER BY revision DESC", (attempt_id,)
                )
            ]
        )

    def signals(self, version):
        """Map each confirmed observation to at most one vote per attempt and point."""
        if ("signals", version) in self.cache:
            return self.cache["signals", version]
        votes = defaultdict(list)
        moved = {
            (r["did"], r["source_node"]): r["node"]
            for r in self.db.execute("SELECT * FROM transfers WHERE version=?", (version,))
        }
        rows = self.db.execute(
            """SELECT d.*,a.question_id,a.occurred_at,a.outcome,a.help
            FROM diagnoses d JOIN attempts a ON a.id=d.attempt_id
            WHERE d.status='accepted' AND (version=? OR did IN (SELECT did FROM transfers WHERE version=?))
            ORDER BY a.occurred_at,a.id""",
            (version, version),
        )
        for r in rows:
            items = defaultdict(set)
            for e in array(r["detail"])["evidence"]:
                node = e["node"] if r["version"] == version else moved.get((r["did"], e["node"]))
                if node and e["signal"] != "uncertain":
                    items[node].add(e["signal"])
            for node, items_set in items.items():
                if len(items_set) == 1:
                    votes[node].append(
                        dict(
                            attempt_id=r["attempt_id"],
                            question_id=r["question_id"],
                            signal=items_set.pop(),
                            time=r["occurred_at"],
                            help=r["help"],
                            source_version=r["version"],
                            rated=r["outcome"] != "待判定",
                        )
                    )
        self.cache["signals", version] = votes
        return votes

    def mastery_get(self, version, node):
        title = self.point(version, node)["name"]
        history = [x for x in self.signals(version)[node] if x["rated"] and x["help"] == "独立"]
        latest = {}
        for item in history:
            latest.pop(item["question_id"], None)
            latest[item["question_id"]] = item
        window = list(latest.values())[-3:]
        streak = 0
        for item in reversed(window):
            if item["signal"] == "negative":
                break
            streak += 1
        level = "未知" if not window else ("待巩固", "验证中", "初步掌握", "初步掌握")[streak]
        if streak == 3 and len({local_day(x["time"]) for x in window}) >= 2:
            level = "较熟练"
        return dict(
            node=node,
            name=title,
            level=level,
            n=len(window),
            total=len(history),
            rule="v0",
            last_at=window[-1]["time"] if window else None,
            evidence=window,
            attempt_ids=[x["attempt_id"] for x in window],
        )

    def share(self, question_id, attempt_id, scope, stem=""):
        require(scope in ("private", "stem", "full") and (scope != "stem" or plain(stem, 20000)))
        require(self.one("SELECT 1 FROM questions WHERE question_id=?", question_id))
        if scope != "full":
            self.db.execute("DELETE FROM grants WHERE question_id=? AND attempt_id=0", (question_id,))
        if attempt_id:
            require(
                self.one("SELECT 1 FROM attempts WHERE id=? AND question_id=?", attempt_id, question_id)
            )
        self.db.execute(
            "INSERT OR REPLACE INTO grants VALUES(?,?,?,?)",
            (question_id, attempt_id or 0, scope, stem if scope == "stem" else ""),
        )
        return dict(scope=scope)

    def authorized_question(self, qid):
        require(type(qid) is int and qid > 0)
        row = self.one(
            """SELECT q.*,m.subject,m.material FROM questions q JOIN materials m USING(group_id)
            WHERE question_id=? AND (? OR EXISTS(SELECT 1 FROM grants WHERE question_id=q.question_id AND scope='full'))""",
            qid,
            self.human,
        )
        require(row, "题目不可用或未授权")
        return row

    def annotations(self, qid, agent):
        return dict(
            feedback=[
                dict(r)
                for r in self.db.execute(
                    "SELECT feedback_id,reporter,fact,quote,reported_at,checked_at FROM feedback WHERE question_id=? AND (shared OR ?) ORDER BY feedback_id",
                    (qid, not agent),
                )
            ],
            points=[
                dict(r)
                for r in self.db.execute(
                    "SELECT point_id,version,node,source,status FROM question_points WHERE question_id=? AND (shared OR ?) ORDER BY point_id",
                    (qid, not agent),
                )
            ],
        )

    def feedback_record(self, question_id, feedback=None, points=None):
        row = self.authorized_question(question_id)
        require(feedback is not None or points, "请填写反馈或候选考点")
        fid = None
        if feedback is not None:
            require(
                isinstance(feedback, dict)
                and feedback.keys() <= {"reporter", "fact", "quote", "reported_at"}
                and feedback.get("reporter") in ("家长", "学生", "老师", "其他")
                and feedback.get("fact") in ("不会做", "交白卷", "未提供原答", "有作答")
                and plain(feedback.get("quote"), 2000),
                "请核对反馈来源、事实及原话",
            )
            instant = datetime.fromisoformat(feedback.get("reported_at", now()))
            require(instant.tzinfo, "反馈时间需要时区")
            fid = self.db.execute(
                """INSERT INTO feedback(question_id,reporter,fact,quote,reported_at,shared)
                VALUES(?,?,?,?,?,?)""",
                (
                    question_id,
                    feedback["reporter"],
                    feedback["fact"],
                    feedback["quote"],
                    instant.isoformat(),
                    not self.human,
                ),
            ).lastrowid
        ids = []
        if points is not None:
            require(isinstance(points, list) and 0 < len(points) <= 100)
            for item in points:
                require(
                    isinstance(item, dict)
                    and set(item) == {"version", "node", "source"}
                    and plain(item["source"]),
                    "请注明考点版本、编号、来源",
                )
                v, node = item["version"], item["node"]
                self.point(v, node)
                require(self.graph(v)["subject"] == row["subject"], "考点学科不符")
                ids.append(
                    self.db.execute(
                        """INSERT INTO question_points(question_id,version,node,source,status,shared)
                    VALUES(?,?,?,?,'pending',?)""",
                        (question_id, v, node, item["source"], not self.human),
                    ).lastrowid
                )
        return dict(feedback_id=fid, point_ids=ids, status="待复核" if ids else "待挂载")

    def feedback_check(self, feedback_id):
        require(
            self.db.execute(
                "UPDATE feedback SET checked_at=? WHERE feedback_id=? AND checked_at IS NULL",
                (now(), feedback_id),
            ).rowcount,
            "反馈已处理或不存在",
        )
        return dict(checked=True)

    def point_review(self, point_id, approve):
        require(type(approve) is bool)
        status = "accepted" if approve else "rejected"
        require(
            self.db.execute(
                "UPDATE question_points SET status=? WHERE point_id=? AND status='pending'",
                (status, point_id),
            ).rowcount,
            "候选已处理或不存在",
        )
        return dict(status=status)

    def mastery_list(self, version, chapter=None, node_ids=None, level=None, cursor=0, limit=150):
        graph = self.graph(version)
        require(type(cursor) is int and cursor >= 0 and type(limit) is int and 1 <= limit <= 500)
        counts = dict.fromkeys(["未知", "待巩固", "验证中", *LEVELS], 0)
        require(level is None or level in counts, "熟练度等级无效")
        ids = {k for k, n in graph["nodes"].items() if n["kind"] == "point"}
        if chapter is not None:
            require(graph["nodes"].get(chapter, {}).get("kind") == "chapter", "需要章节编号")
            ids.intersection_update(relatives(graph, [chapter], "contains", deep=True))
        if node_ids is not None:
            require(unique_strings(node_ids))
            for k in node_ids:
                self.point(version, k)
            ids.intersection_update(node_ids)
        reports = dict(
            self.db.execute(
                """SELECT p.node,count(distinct f.feedback_id) FROM question_points p
            JOIN feedback f USING(question_id) WHERE p.version=? AND p.status='accepted' AND f.checked_at IS NULL AND
            (? OR (p.shared AND f.shared AND EXISTS(SELECT 1 FROM grants WHERE question_id=p.question_id AND scope='full')))
            GROUP BY p.node""",
                (version, self.human),
            )
        )
        items = []
        for k in sorted(ids):
            m = self.mastery_get(version, k)
            if level and level != m["level"]:
                continue
            counts[m["level"]] += 1
            items.append(
                {key: m[key] for key in ("node", "name", "level", "n", "total", "last_at")}
                | dict(feedback_count=reports.get(k, 0))
            )
        end = cursor + limit
        return dict(
            version=version,
            counts=counts,
            total=len(items),
            items=items[cursor:end],
            next_cursor=end if end < len(items) else None,
        )

    @staticmethod
    def batch(items):
        require(
            isinstance(items, list)
            and 1 <= len(items) <= 100
            and all(isinstance(i, dict) for i in items),
            "每批需 1–100 项",
        )
        return items

    def candidates(self, items):
        def signature(row):
            return (row["subject"], " ".join(row["question"].split()).casefold())

        # Keep only matching authorized candidates in memory, even with a large archive.
        wanted = set()
        for item in self.batch(items):
            ref = item.get("item_ref")
            require(
                plain(item.get("question"), 20000) and item.get("subject") in SUBJECTS,
                f"{ref}.question 或 subject 不正确",
            )
            wanted.add(signature(item))
        lookup = defaultdict(list)
        for r in self.db.execute(
            """SELECT q.question_id,q.question,m.subject,m.material FROM questions q JOIN materials m USING(group_id)
            WHERE ? OR EXISTS(SELECT 1 FROM grants WHERE question_id=q.question_id AND scope='full') ORDER BY q.question_id""",
            (self.human,),
        ):
            key = signature(r)
            if key in wanted:
                lookup[key].append(dict(question_id=r["question_id"], material=r["material"]))
        out = {}
        for item in items:
            ref = item.get("item_ref")
            require(plain(ref, 100) and ref not in out, "item_ref 需非空且批内唯一")
            matches = lookup[signature(item)]
            out[ref] = [
                dict(
                    question_id=x["question_id"],
                    reason="同学科题干一致",
                    can_reuse=x["material"] == item.get("material", ""),
                )
                for x in matches
            ]
            for earlier in items[: len(out) - 1]:
                if signature(earlier) == signature(item):
                    out[ref].append(
                        dict(item_ref=earlier["item_ref"], reason="批内题干一致", can_reuse=False)
                    )
        return out

    def question_bundle_preview(self, batch_id, items):
        require(plain(batch_id, 128))
        candidates = self.candidates(items)
        # Run the same insert path in a savepoint. Only expiring preview metadata survives.
        self.db.execute("SAVEPOINT dry_run")
        self.insert_bundle(items, {})
        self.db.execute("ROLLBACK TO dry_run")
        self.db.execute("RELEASE dry_run")
        self.db.execute("DELETE FROM bundle_previews WHERE expires<=?", (time.time(),))
        require(self.one("SELECT count(*) FROM bundle_previews")[0] < 100, "待提交预览过多，请稍后重试")
        token = secrets.token_urlsafe(24)
        self.db.execute(
            "INSERT INTO bundle_previews VALUES(?,?,?,?,?,?)",
            (token, self.human, int(time.time()) + 900, batch_id, dump(items), dump(candidates)),
        )
        return dict(
            preview_id=token,
            batch_id=batch_id,
            items=[
                dict(
                    item_ref=i["item_ref"],
                    duplicates=candidates[i["item_ref"]],
                    has_attempt="attempt" in i,
                    has_points=bool(i.get("points")),
                )
                for i in items
            ],
        )

    def question_bundle_save(self, preview_id, decisions=None):
        p = self.one(
            "SELECT * FROM bundle_previews WHERE token=? AND human=? AND expires>?",
            preview_id,
            self.human,
            time.time(),
        )
        require(p, "预览已过期或已提交，请重新预检")
        items = array(p["items"])
        candidates = self.candidates(items)
        if dump(candidates) != p["candidates"]:
            raise Conflict("候选已变化，请重新预检")
        decisions = {} if decisions is None else decisions
        require(
            isinstance(decisions, dict) and decisions.keys() == {k for k, v in candidates.items() if v},
            "请逐项确认重复候选，选择 new 或可复用题号",
        )
        for ref, value in decisions.items():
            require(
                value == "new"
                or (
                    type(value) is int
                    and any(x["can_reuse"] and x["question_id"] == value for x in candidates[ref])
                ),
                f"{ref} 不可复用",
            )
        results = self.insert_bundle(items, decisions)
        self.db.execute("DELETE FROM bundle_previews WHERE token=?", (preview_id,))
        return dict(batch_id=p["batch_id"], items=results)

    def insert_bundle(self, items, decisions):
        groups = {}
        result = []
        for item in items:
            qid = decisions.get(item["item_ref"], "new")
            if qid != "new" and item.get("group_ref"):
                group = item["group_ref"]
                gid = self.authorized_question(qid)["group_id"]
                require(groups.setdefault(group, gid) == gid, "复用题来自不同材料组")
        for item in items:
            ref = item["item_ref"]
            group = item.get("group_ref")
            require(group is None or plain(group, 100), f"{ref}.group_ref")
            require(item.get("points") is None or isinstance(item["points"], list), f"{ref}.points")
            require(
                item.keys()
                <= {
                    "item_ref",
                    "group_ref",
                    "subject",
                    "material",
                    "source",
                    "solution",
                    "question",
                    "attempt",
                    "feedback",
                    "points",
                },
                f"{ref} 包含未知字段",
            )
            meta = {
                k: item[k]
                for k in ("subject", "material", "source", "solution", "question")
                if k in item
            }
            attempt = item.get("attempt", {})
            require(
                isinstance(attempt, dict)
                and attempt.keys()
                <= {"answer", "score", "total", "outcome", "help", "occurred_at", "reason"}
                and ("attempt" not in item or "answer" in attempt),
                f"{ref}.attempt.answer 缺少原答",
            )
            qid = decisions.get(ref, "new")
            field = (
                "attempt.score"
                if {"score", "total"} & attempt.keys()
                else "attempt"
                if attempt
                else "question"
            )
            try:
                if qid == "new":
                    if group in groups:
                        meta["group_id"] = groups[group]
                    r = Notebook.insert_record(self.db, meta | attempt, not self.human)
                    qid, gid, aid = r["question_id"], r["group_id"], r["id"]
                else:
                    gid = self.authorized_question(qid)["group_id"]
                    aid = (
                        Notebook.insert_record(
                            self.db, dict(question_id=qid, **attempt), not self.human
                        )["id"]
                        if attempt
                        else None
                    )
                if group:
                    groups[group] = gid
                annotation = dict(feedback_id=None, point_ids=[], status="待挂载")
                if item.get("feedback") is not None or item.get("points"):
                    field = "feedback/points"
                    annotation = self.feedback_record(
                        qid, item.get("feedback"), item.get("points") or None
                    )
                result.append(
                    dict(
                        item_ref=ref,
                        group_ref=group,
                        group_id=gid,
                        question_id=qid,
                        attempt_id=aid,
                        **annotation,
                    )
                )
            except (ValueError, TypeError, KeyError) as exc:
                raise Invalid(f"{ref}.{field} · {exc}") from None
        return result

    def diagnosis_batch_propose(self, items):
        result = []
        seen = set()
        for i, item in enumerate(self.batch(items)):
            require(
                type(item.get("attempt_id")) is int and item["attempt_id"] not in seen,
                "同一作答只能提案一次",
            )
            seen.add(item["attempt_id"])
            try:
                result.append(self.diagnosis_propose(**item))
            except (TypeError, Invalid) as e:
                raise Invalid(f"诊断 {i + 1} · {e}") from None
        return dict(items=result)

    def practice_batch_propose(self, items):
        results = []
        for i, item in enumerate(self.batch(items)):
            require(
                {"origin", "version", "node", "kind", "question", "solution", "reason"} <= item.keys()
                and plain(item["solution"], 20000),
                f"练习 {i + 1} 缺少题干、参考答案或关联字段",
            )
            origin = self.authorized_question(item["origin"])
            relation = item.copy()
            data = {
                k: relation.pop(k) for k in ("question", "solution", "material", "source") if k in item
            }
            data["subject"] = origin["subject"]
            target = Notebook.insert_record(self.db, data, not self.human)["question_id"]
            try:
                link = self.practice_attach(target=target, **relation)
            except (TypeError, Invalid) as e:
                raise Invalid(f"练习 {i + 1} · {e}") from None
            results.append(dict(target=target, **link))
        return dict(items=results)

    def question_detail(self, question_id):
        q = self.authorized_question(question_id)
        revision = (
            1
            + self.one(
                "SELECT count(*) FROM question_revisions WHERE question_id=? AND status='accepted'",
                question_id,
            )[0]
        )
        files = [
            dict(r)
            for r in self.db.execute(
                "SELECT attachment_id,label,mime,shared FROM attachments WHERE question_id=? AND (shared OR ?) ORDER BY attachment_id",
                (question_id, self.human),
            )
        ]
        data = dict(
            question_id=question_id,
            question=q["question"],
            revision=revision,
            attachments=files,
            **self.annotations(question_id, not self.human),
        )
        if self.human:
            data["revisions"] = [
                dict(r)
                for r in self.db.execute(
                    "SELECT * FROM question_revisions WHERE question_id=? ORDER BY proposal_id DESC",
                    (question_id,),
                )
            ]
        return data

    def attachment_upload(self, question_id, image, label="题图"):
        self.authorized_question(question_id)
        require(plain(label, 100))
        mime, raw = parse_image(image)
        aid = self.db.execute(
            "INSERT INTO attachments(question_id,label,mime,content) VALUES(?,?,?,?)",
            (question_id, label, mime, raw),
        ).lastrowid
        return dict(attachment_id=aid, shared=False)

    def attachment_share(self, attachment_id, allow):
        require(
            type(allow) is bool
            and self.db.execute(
                "UPDATE attachments SET shared=? WHERE attachment_id=?", (allow, attachment_id)
            ).rowcount
        )
        return dict(shared=allow)

    def attachment_read(self, attachment_id):
        require(type(attachment_id) is int)
        a = self.one(
            """SELECT a.label,a.mime,coalesce(a.content,i.content) AS data FROM attachments a
        LEFT JOIN images i USING(question_id) WHERE a.attachment_id=? AND (a.shared OR ?)""",
            attachment_id,
            self.human,
        )
        require(a, "附件不可用或未授权")
        return dict(
            label=a["label"],
            image="data:" + a["mime"] + ";base64," + base64.b64encode(a["data"]).decode(),
        )

    def question_revision_propose(self, question_id, base_revision, question, reason):
        q = self.question_detail(question_id)
        if type(base_revision) is not int or base_revision != q["revision"]:
            raise Conflict("题干已更新，请重新核对修订号")
        require(
            plain(question, 20000) and question != q["question"] and plain(reason),
            "请修改题干并注明原因",
        )
        pid = self.db.execute(
            """INSERT INTO question_revisions(question_id,base_revision,before_text,after_text,reason,status,created)
           VALUES(?,?,?,?,?,'pending',?)""",
            (question_id, base_revision, q["question"], question, reason, now()),
        ).lastrowid
        return dict(proposal_id=pid, status="pending")

    def question_revision_review(self, proposal_id, approve):
        r = self.one("SELECT * FROM question_revisions WHERE proposal_id=?", proposal_id)
        if not r or r["status"] != "pending":
            raise Conflict("修订已处理或不存在")
        require(type(approve) is bool)
        status = "accepted" if approve else "rejected"
        qid = r["question_id"]
        if approve:
            if self.question_detail(qid)["revision"] != r["base_revision"]:
                raise Conflict("题干已更新")
            self.db.execute(
                "UPDATE questions SET question=? WHERE question_id=?", (r["after_text"], qid)
            )
            self.db.execute(
                "UPDATE question_revisions SET status='superseded' WHERE question_id=? AND status='pending'",
                (qid,),
            )
            self.db.execute(
                "UPDATE practice SET status='draft' WHERE (target=? OR origin=?) AND status='verified'",
                (qid, qid),
            )
            # Preserve original diagnosis evidence. Require a fresh human decision for the new wording.
            active = self.db.execute(
                """SELECT d.* FROM diagnoses d JOIN attempts a ON a.id=d.attempt_id
               WHERE a.question_id=? AND d.status IN ('pending','accepted') ORDER BY d.revision""",
                (qid,),
            ).fetchall()
            latest = {r["attempt_id"]: r for r in active}
            for aid, d in latest.items():
                self.db.execute(
                    "UPDATE diagnoses SET status='superseded' WHERE attempt_id=? AND status IN ('accepted','pending')",
                    (aid,),
                )
                self.db.execute(
                    """INSERT INTO diagnoses(attempt_id,version,revision,detail,status,created)
                  SELECT ?,?,max(revision)+1,?,'pending',? FROM diagnoses WHERE attempt_id=?""",
                    (aid, d["version"], d["detail"], now(), aid),
                )
        self.db.execute(
            "UPDATE question_revisions SET status=? WHERE proposal_id=?", (status, proposal_id)
        )
        return dict(status=status)

    def practice_attach(self, version, origin, target, node, kind, reason, extra="", requires=None):
        self.point(version, node)
        requires = [] if requires is None else requires
        require(
            kind in ("similar", "advanced", "diagnostic")
            and plain(reason)
            and unique_strings(requires)
            and isinstance(extra, str)
            and (kind != "advanced" or plain(extra)),
            "请注明练习类型、理由及拔高新增要求",
        )
        require(type(origin) is int and type(target) is int and origin != target, "不能关联自身")
        for k in requires:
            self.point(version, k)
        for qid in (origin, target):
            q = self.one(
                "SELECT subject FROM questions JOIN materials USING(group_id) WHERE question_id=?", qid
            )
            require(q and q[0] == self.graph(version)["subject"], "原题或练习题不存在或学科不符")
        params = (origin, target, version, node, kind)
        old = self.one(
            "SELECT * FROM practice WHERE origin=? AND target=? AND version=? AND node=? AND kind=?",
            *params,
        )
        if old:
            require(
                (old["reason"], old["extra"], old["prerequisites"]) == (reason, extra, dump(requires)),
                "关系已存在，不能覆盖",
            )
            return dict(link_id=old["link_id"], status=old["status"])
        lid = self.db.execute(
            """INSERT INTO practice(origin,target,version,node,kind,reason,extra,prerequisites,status)
              VALUES(?,?,?,?,?,?,?,?,'draft')""",
            (*params, reason, extra, dump(requires)),
        ).lastrowid
        return dict(link_id=lid, status="draft")

    def practice_review(self, link_id, approve):
        row = self.one(
            "SELECT * FROM practice JOIN questions ON question_id=target WHERE link_id=?", link_id
        )
        require(row and type(approve) is bool)
        require(not approve or row["solution"].strip(), "核验前需要参考答案或评分要点")
        status = "verified" if approve else "rejected"
        self.db.execute("UPDATE practice SET status=? WHERE link_id=?", (status, link_id))
        return dict(link_id=link_id, status=status)

    def practice_links(self, question_id, kind=None):
        rows = self.db.execute(
            """SELECT p.*,q.source FROM practice p JOIN questions q ON p.target=q.question_id
            WHERE (origin=? OR target=?) ORDER BY link_id""",
            (question_id, question_id),
        )
        links = []
        for r in rows:
            if kind and r["kind"] != kind:
                continue
            if not self.human and not self.one(
                "SELECT 1 FROM grants WHERE question_id=? AND scope='full'", question_id
            ):
                continue
            link = dict(r) | dict(prerequisites=array(r["prerequisites"]))
            if not self.human and not self.one(
                "SELECT 1 FROM grants WHERE question_id=? AND scope='full'", r["target"]
            ):
                link.pop("source")
            links.append(link)
        return dict(links=links)

    def practice_open(self, link_id):
        q = self.one(
            """SELECT q.question_id,q.question,m.material,m.subject FROM practice p
            JOIN questions q ON q.question_id=p.target JOIN materials m USING(group_id)
            WHERE link_id=? AND status='verified'""",
            link_id,
        )
        require(q, "练习尚未核验")
        return dict(question=dict(q), link_id=link_id)

    def practice_next(self, version, node, exclude=None, review=False):
        m = self.mastery_get(version, node)
        require(exclude is None or isinstance(exclude, list))
        kinds = {
            "未知": ["diagnostic"],
            "待巩固": ["similar"],
            "验证中": ["similar"],
            "初步掌握": ["advanced", "similar"],
            "较熟练": ["advanced", "similar"],
        }[m["level"]]
        if review:
            kinds = ["similar", "diagnostic", "advanced"]
        candidates = list(
            self.db.execute(
                """SELECT * FROM practice p WHERE version=? AND node=? AND status='verified'
                  AND NOT EXISTS(SELECT 1 FROM attempts a WHERE a.question_id=p.target)
                  ORDER BY target,link_id""",
                (version, node),
            )
        )
        reason = {
            "未知": "缺少独立证据，先诊断",
            "待巩固": "上次失分，巩固同一技能",
            "验证中": "已做对一道，换题验证",
            "初步掌握": "已连续做对不同题",
            "较熟练": "跨日独立做对不同题",
        }[m["level"]]
        blocked = set()
        for kind in kinds:
            for c in candidates:
                if c["kind"] != kind or c["target"] in (exclude or []):
                    continue
                needs = set(array(c["prerequisites"]))
                if kind == "advanced":
                    needs.update(relatives(self.graph(version), [node], "requires_before", True, True))
                    if m["level"] not in LEVELS:
                        needs.add(node)
                missing = [self.mastery_get(version, k) for k in sorted(needs)]
                gaps = [x["name"] for x in missing if x["level"] not in LEVELS]
                if gaps:
                    blocked.update(gaps)
                    continue
                return self.practice_open(c["link_id"]) | dict(
                    kind=kind,
                    reason=reason + ("，前置条件满足" if kind == "advanced" else ""),
                    attempt_ids=m["attempt_ids"],
                )
        if blocked:
            reason += "，需先验证" + "、".join(sorted(blocked))
        return dict(
            question=None, reason=reason + "，暂无合适新题，待补题", attempt_ids=m["attempt_ids"]
        )

    def migration_preview(self, source, version, mapping):
        a, b = self.graph(source), self.graph(version)
        require(
            source < version
            and (a["subject"], a["course"]) == (b["subject"], b["course"])
            and isinstance(mapping, dict),
            "仅允许同课程从旧版迁往新版",
        )
        counts = defaultdict(int)
        for k, targets in mapping.items():
            self.point(source, k)
            require(unique_strings(targets))
            for n in targets:
                self.point(version, n)
                counts[n] += 1
        changes = {}
        for k, targets in mapping.items():
            kind = (
                "删除"
                if not targets
                else "拆分"
                if len(targets) > 1
                else "合并"
                if counts[targets[0]] > 1
                else (
                    "改名"
                    if targets == [k] and a["nodes"][k]["name"] != b["nodes"][k]["name"]
                    else "映射"
                )
            )
            changes[k] = dict(kind=kind, targets=targets, questions=set(), evidence=0)
        items = []
        for r in self.db.execute(
            """SELECT d.*,a.question_id FROM diagnoses d JOIN attempts a ON a.id=d.attempt_id
                                  WHERE version=? AND status='accepted' ORDER BY attempt_id""",
            (source,),
        ):
            for e in array(r["detail"])["evidence"]:
                k = e["node"]
                if k in changes:
                    changes[k]["questions"].add(r["question_id"])
                    changes[k]["evidence"] += 1
                    old = self.one(
                        "SELECT node FROM transfers WHERE did=? AND source_node=? AND version=?",
                        r["did"],
                        k,
                        version,
                    )
                    items.append(
                        dict(
                            attempt_id=r["attempt_id"],
                            did=r["did"],
                            node=k,
                            signal=e["signal"],
                            destination=old[0] if old else None,
                        )
                    )
        for x in changes.values():
            x["questions"] = len(x["questions"])
        return dict(changes=changes, items=items, attempts=sorted({x["attempt_id"] for x in items}))

    def migration_apply(self, source, version, mapping, choices, expected=None):
        preview = self.migration_preview(source, version, mapping)
        if expected is not None and preview["items"] != expected:
            raise Conflict("迁移依据已变更，请重新预览")
        require(isinstance(choices, dict))
        available = {(str(x["attempt_id"]), x["node"]): x["did"] for x in preview["items"]}
        for (aid, k), did in available.items():
            self.db.execute(
                "DELETE FROM transfers WHERE did=? AND source_node=? AND version=?", (did, k, version)
            )
        count = 0
        for aid, selected in choices.items():
            require(isinstance(selected, dict))
            for k, dest in selected.items():
                require((aid, k) in available and dest in mapping[k], "必须逐条选择有效的映射目标")
                self.db.execute(
                    "INSERT INTO transfers VALUES(?,?,?,?)", (available[aid, k], k, version, dest)
                )
                count += 1
        return dict(mapped=count, pending=len(available) - count)

    def review_delay(self, version, node, until):
        self.point(version, node)
        self.db.execute(
            "INSERT OR REPLACE INTO delays VALUES(?,?,?)",
            (version, node, date.fromisoformat(until).isoformat()),
        )
        return dict(until=until)

    def review_plan(self, version, limit=1, interval=3, today=None):
        self.graph(version)
        require(
            type(limit) is int and 1 <= limit <= 50 and type(interval) is int and 1 <= interval <= 365
        )
        day = date.fromisoformat(today) if today else datetime.now(LOCAL).date()
        # Count distinct exercises, including manual practice, to avoid refilling on refresh.
        completed = self.one(
            """SELECT count(DISTINCT a.question_id) FROM attempts a
            JOIN practice p ON p.target=a.question_id WHERE p.version=? AND p.status='verified'
            AND date(a.occurred_at,'+8 hours')=?""",
            version,
            str(day),
        )[0]
        due = []
        for k in list(self.signals(version)):
            m = self.mastery_get(version, k)
            if not m["last_at"]:
                continue
            last = local_day(m["last_at"])
            when = last + timedelta(days=interval)
            delay = self.one("SELECT until FROM delays WHERE version=? AND node=?", version, k)
            if delay:
                when = max(when, date.fromisoformat(delay[0]))
            if when <= day:
                due.append(
                    dict(node=k, name=m["name"], last=str(last), interval=interval, due=str(when))
                )
        due.sort(key=lambda x: (x["due"], x["node"]))
        tasks = []
        missing = []
        excluded = []
        for item in due:
            if len(tasks) + completed >= limit:
                break
            suggestion = self.practice_next(version, item["node"], exclude=excluded, review=True)
            if suggestion["question"]:
                tasks.append(item | suggestion)
                excluded.append(suggestion["question"]["question_id"])
            else:
                missing.append(item["name"])
        return dict(due=due, tasks=tasks, missing=missing, completed=completed)

    def review_report(self, version, node, baseline, interval=3):
        self.point(version, node)
        day = date.fromisoformat(baseline)
        require(type(interval) is int and 1 <= interval <= 365)
        fresh = correct = retries = retry_ok = helped = unknown = 0
        gaps = []
        rows = self.db.execute(
            """SELECT id,question_id,occurred_at,help,outcome FROM attempts
            WHERE question_id IN (SELECT target FROM practice WHERE version=? AND node=? AND status='verified')
            OR question_id IN (SELECT origin FROM practice WHERE version=? AND node=? AND status='verified')
            ORDER BY occurred_at,id""",
            (version, node, version, node),
        )
        seen = set()
        originals = set()
        for r in rows:
            gap = (local_day(r["occurred_at"]) - day).days
            q = r["question_id"]
            first = q not in seen
            seen.add(q)
            if gap <= 0:
                originals.add(q)
            if gap < interval:
                continue
            if r["outcome"] == "待判定":
                unknown += 1
            elif q in originals:
                retries += 1
                retry_ok += r["outcome"] == "正确"
            elif first and r["help"] != "独立":
                helped += 1
            elif first:
                gaps.append(gap)
                fresh += 1
                correct += r["outcome"] == "正确"
        return dict(
            new_total=fresh,
            new_correct=correct,
            rate=correct / fresh if fresh else None,
            repeat_total=retries,
            repeat_correct=retry_ok,
            assisted=helped,
            unknown=unknown,
            days=gaps,
        )


class Notebook:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS materials(
              group_id INTEGER PRIMARY KEY, subject TEXT NOT NULL, material TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS questions(
              question_id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES materials,
              question TEXT NOT NULL, source TEXT NOT NULL, solution TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS attempts(
              id INTEGER PRIMARY KEY, question_id INTEGER NOT NULL REFERENCES questions,
              answer TEXT NOT NULL, outcome TEXT NOT NULL, score REAL, total REAL,
              reason TEXT NOT NULL, occurred_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS history ON attempts(question_id, occurred_at);
            CREATE TABLE IF NOT EXISTS requests(
              key TEXT PRIMARY KEY, digest TEXT NOT NULL, result TEXT NOT NULL);
            """)

            db.executescript(SCHEMA)
            if "help" not in {r["name"] for r in db.execute("PRAGMA table_info(attempts)")}:
                db.execute("ALTER TABLE attempts ADD COLUMN help TEXT NOT NULL DEFAULT '独立'")

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def save(self, data, agent=False):
        require(isinstance(data, dict))
        key = data.get("request_id", "")
        require(plain(key, 128), "需要请求编号")
        digest = hashlib.sha256(encode(["mcp", data] if agent else data)).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM requests WHERE key=?", (key,)).fetchone()
            if old:
                if old["digest"] != digest:
                    raise Conflict("请求编号已用于不同内容")
                return json.loads(old["result"])
            result = self.insert_record(db, data, agent)
            db.execute("INSERT INTO requests VALUES(?,?,?)", (key, digest, encode(result).decode()))
            return result

    @staticmethod
    def insert_record(db, data, agent):
        require(isinstance(data, dict))
        fields = {
            "request_id",
            "subject",
            "material",
            "question",
            "source",
            "solution",
            "answer",
            "outcome",
            "reason",
            "occurred_at",
            "group_id",
            "question_id",
            "score",
            "total",
            "help",
            "image",
        }
        require(data.keys() <= fields, "包含未知字段")
        for k, v in data.items():
            if k == "image":
                require(isinstance(v, str) and len(v) <= 2800000)
            elif k in ("question_id", "group_id"):
                require(type(v) is int and 0 < v < 2**63)
            elif k in ("score", "total"):
                require(v is None or type(v) in (int, float) and 0 <= v <= 100000 and math.isfinite(v))
            else:
                require(isinstance(v, str) and len(v) <= 20000 and "\x00" not in v)
        qid, gid = data.get("question_id"), data.get("group_id")
        subject, material = data.get("subject"), data.get("material", "")
        if agent and gid:
            require(
                db.execute(
                    "SELECT 1 FROM questions JOIN grants USING(question_id) WHERE group_id=? AND scope='full'",
                    (gid,),
                ).fetchone(),
                "请先授权同组题目",
            )
        if qid:
            require(
                not {"group_id", "subject", "question", "material", "source", "solution"} & data.keys(),
                "重做时不能修改原题",
            )
            row = db.execute("SELECT group_id FROM questions WHERE question_id=?", (qid,)).fetchone()
            require(row, "找不到原题")
            gid = row[0]
        else:
            require(subject in SUBJECTS and data.get("question", "").strip(), "请选择学科并填写题干")
            if gid:
                row = db.execute("SELECT * FROM materials WHERE group_id=?", (gid,)).fetchone()
                require(row and row["subject"] == subject and row["material"] == material, "材料不匹配")
            else:
                gid = db.execute(
                    "INSERT INTO materials(subject,material) VALUES(?,?)", (subject, material)
                ).lastrowid
            qid = db.execute(
                "INSERT INTO questions(group_id,question,source,solution) VALUES(?,?,?,?)",
                (gid, data["question"], data.get("source", ""), data.get("solution", "")),
            ).lastrowid
        if "image" in data:
            require("question_id" not in data)
            mime, img = parse_image(data["image"])
            db.execute("INSERT INTO images VALUES(?,?,?)", (qid, mime, img))
            db.execute(
                "INSERT INTO attachments(question_id,label,mime) VALUES(?,?,?)", (qid, "原题图片", mime)
            )
        aid = None
        if "answer" in data:
            require(
                not db.execute("SELECT 1 FROM practice WHERE target=?", (qid,)).fetchone()
                or db.execute(
                    "SELECT 1 FROM practice WHERE target=? AND status='verified'", (qid,)
                ).fetchone(),
                "请先核验练习题",
            )
            require(data.get("help", "独立") in ("独立", "提示", "猜测", "看过答案"))
            require(data["answer"].strip(), "请填写原答，未作答请仅保存题目")
            outcome = data.get("outcome", "待判定")
            require(outcome in OUTCOMES)
            score, total = data.get("score"), data.get("total")
            if score is not None or total is not None:
                require(
                    None not in (score, total) and total > 0 and score <= total,
                    "请同时填写得分和满分，得分不能超过满分",
                )
                require(
                    outcome == ("正确" if score == total else "错误" if score == 0 else "部分正确"),
                    "得分和作答结果不一致",
                )
            at = (
                datetime.fromisoformat(data["occurred_at"])
                if "occurred_at" in data
                else datetime.now(timezone.utc)
            )
            require(at.tzinfo is not None, "时间需要时区")
            aid = db.execute(
                """INSERT INTO attempts(question_id,answer,outcome,score,total,reason,occurred_at)
                         VALUES(?,?,?,?,?,?,?)""",
                (
                    qid,
                    data["answer"],
                    outcome,
                    score,
                    total,
                    data.get("reason", ""),
                    at.astimezone(timezone.utc).isoformat(),
                ),
            ).lastrowid
            db.execute("UPDATE attempts SET help=? WHERE id=?", (data.get("help", "独立"), aid))
        else:
            require(
                not {"question_id", "outcome", "score", "total", "reason", "occurred_at"} & data.keys(),
                "缺少原答",
            )
        if agent:
            # Only echo records created by this caller. A later web answer stays private.
            if "question_id" in data:
                require(
                    db.execute(
                        "SELECT 1 FROM grants WHERE question_id=? AND scope='full'", (qid,)
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM practice WHERE target=? AND status='verified'", (qid,)
                    ).fetchone(),
                    "当前题目未授权",
                )
            db.execute("INSERT INTO grants VALUES(?,?,?,?)", (qid, aid or 0, "full", ""))
        result = dict(id=aid, group_id=gid, question_id=qid)
        return result

    def action(self, op, args, human=False):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN" if op in Learning.READ else "BEGIN IMMEDIATE")
            require(isinstance(args, dict))
            if not human and op == "diagnosis_history":
                require(
                    db.execute(
                        "SELECT 1 FROM grants WHERE attempt_id=? AND scope='full' AND attempt_id>0",
                        (args.get("attempt_id"),),
                    ).fetchone(),
                    "该作答尚未授权",
                )
            return Learning(db).run(op, args, human)

    def listing(
        self,
        mode="全部",
        group_id=None,
        subject=None,
        offset=0,
        *,
        version=None,
        node=None,
        weak=False,
        since=None,
        until=None,
        question_id=None,
        agent=False,
    ):
        sql = """SELECT m.*,q.*,a.*,q.question_id AS qid,coalesce(g.scope,'private') AS sharing,g.stem AS shared_stem,
            EXISTS(SELECT 1 FROM question_revisions r WHERE r.question_id=q.question_id AND status='pending') AS pending_revision,
            EXISTS(SELECT 1 FROM images i WHERE i.question_id=q.question_id) AS has_image,
            EXISTS(SELECT 1 FROM diagnoses d WHERE d.attempt_id=a.id AND status='pending') AS pending_review,
            EXISTS(SELECT 1 FROM practice p WHERE p.target=q.question_id) AS exercise
            FROM materials m JOIN questions q USING(group_id)
            LEFT JOIN attempts a USING(question_id)
            LEFT JOIN grants g ON g.question_id=q.question_id AND g.attempt_id=coalesce(a.id,0) WHERE 1"""
        args = []
        if agent:
            sql += " AND g.scope IN ('stem','full')"
            if mode != "全部" or since or until or weak or node:
                sql += " AND g.scope='full'"
        if mode == "错题":
            sql += " AND outcome IN ('错误','部分正确')"
        elif mode == "待补录":
            sql += " AND a.id IS NULL"
        elif mode == "未诊断":
            sql += " AND reason='' AND NOT EXISTS(SELECT 1 FROM diagnoses d WHERE d.attempt_id=a.id AND status IN ('pending','accepted'))"
        elif mode == "待复核":
            sql += " AND pending_review"
        elif mode == "待核实":
            sql += " AND EXISTS(SELECT 1 FROM feedback f WHERE f.question_id=q.question_id AND f.checked_at IS NULL AND (f.shared OR ?))"
            args.append(not agent)
        elif mode == "未挂载":
            sql += """ AND NOT EXISTS(SELECT 1 FROM question_points qp WHERE qp.question_id=q.question_id AND qp.status='accepted' AND (qp.shared OR ?))
                AND NOT EXISTS(SELECT 1 FROM diagnoses d WHERE d.attempt_id=a.id AND status='accepted' AND json_array_length(detail,'$.tested')>0)"""
            args.append(not agent)
        elif mode == "待匹配":
            sql += " AND EXISTS(SELECT 1 FROM diagnoses d WHERE d.attempt_id=a.id AND status IN ('pending','accepted') AND json_array_length(detail,'$.pending')>0)"
        elif mode == "练习题":
            sql += " AND exercise"
        elif mode in OUTCOMES:
            sql += " AND outcome=?"
            args.append(mode)
        else:
            require(mode == "全部")
        for column, value in [
            ("m.group_id", group_id),
            ("m.subject", subject),
            ("q.question_id", question_id),
        ]:
            if value is not None and value != "":
                sql += " AND " + column + "=?"
                args.append(value)
        for op, day in [(">=", since), ("<=", until)]:
            if day:
                sql += " AND date(a.occurred_at,'+8 hours') " + op + " ?"
                args.append(date.fromisoformat(day).isoformat())
        require(0 <= offset < 2**63)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            if weak:
                require(
                    plain(node)
                    and type(version) is int
                    and version > 0
                    and db.execute(
                        "SELECT 1 FROM graphs WHERE version=? AND published IS NOT NULL", (version,)
                    ).fetchone(),
                    "查失分需要选择知识点和已发布的图谱版本",
                )
            if node:
                logic = Learning(db)
                graph = logic.graph(version)
                require(node in graph["nodes"], "节点不存在")
                ids = [node, *relatives(graph, [node], "contains", deep=True)]
                if weak:
                    attempts = {
                        x["attempt_id"]
                        for k in ids
                        for x in logic.signals(version)[k]
                        if x["signal"] == "negative"
                    }
                    sql += " AND a.id IN (SELECT value FROM json_each(?))"
                    args.append(dump(sorted(attempts)))
                else:
                    sql += """ AND (q.question_id IN (
                        SELECT t.question_id FROM diagnoses d JOIN attempts t ON t.id=d.attempt_id,
                        json_each(d.detail,'$.tested') j WHERE d.status='accepted' AND d.version=?
                        AND j.value IN (SELECT value FROM json_each(?))
                        UNION SELECT question_id FROM question_points WHERE version=? AND node IN (SELECT value FROM json_each(?))
                        AND status='accepted' AND (shared OR ?)
                        UNION SELECT target FROM practice WHERE version=? AND status='verified'
                        AND node IN (SELECT value FROM json_each(?)))
                        OR a.id IN (SELECT d.attempt_id FROM transfers t JOIN diagnoses d USING(did)
                        WHERE d.status='accepted' AND t.version=? AND t.node IN (SELECT value FROM json_each(?))))"""
                    args.extend([version, dump(ids)] * 2 + [not agent] + [version, dump(ids)] * 2)
            rows = []
            for r in db.execute(
                sql + " ORDER BY occurred_at DESC,a.id DESC,q.question_id DESC LIMIT 50 OFFSET ?",
                [*args, offset],
            ):
                record = dict(r)
                record["question_id"] = record.pop("qid")
                if agent:
                    record.pop("has_image", None)
                    record.pop("pending_revision", None)
                if agent and record["sharing"] == "stem":
                    record = dict(
                        question_id=record["question_id"],
                        subject=record["subject"],
                        question=record["shared_stem"],
                        sharing="stem",
                    )
                else:
                    record.update(Learning(db).annotations(record["question_id"], agent))
                rows.append(record)
            return rows


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data, kind="application/json", challenge=False):
        body = data if isinstance(data, bytes) else encode(data)
        self.send_response(status)
        if challenge:
            self.send_header("WWW-Authenticate", 'Basic realm="Learning Review"')
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        host = self.headers.get("Host", "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return self.reply(403, {})
        uri = urlsplit(self.path)
        if uri.path == "/health" and self.command == "GET":
            self.server.book.listing("待补录")
            return self.reply(200, self.server.info)
        auth = self.headers.get("Authorization", "").encode()
        agent = hmac.compare_digest(auth, self.server.agent_auth)
        if not agent and not hmac.compare_digest(auth, self.server.auth):
            return self.reply(401, {}, challenge=True)
        if self.command == "POST" and uri.path in ("/api/records", "/api/learn"):
            length = int(self.headers.get("Content-Length", "0"))
            require(
                self.headers.get("X-Notebook") == "1"
                and self.headers.get_content_type() == "application/json"
                and 0 < length <= 3000000
            )
            body = json.loads(self.rfile.read(length))
            if uri.path == "/api/learn":
                require(
                    isinstance(body, dict)
                    and set(body) == {"op", "args"}
                    and isinstance(body["op"], str)
                )
                return self.reply(
                    200, self.server.book.action(body["op"], body["args"], human=not agent)
                )
            return self.reply(200, self.server.book.save(body, agent=agent))
        if self.command == "GET":
            if uri.path == "/api/records":
                q = dict((k, v[0]) for k, v in parse_qs(uri.query).items())
                rows = self.server.book.listing(
                    q.get("mode", "全部"),
                    q.get("group_id"),
                    q.get("subject"),
                    int(q.get("offset", "0")),
                    node=q.get("node"),
                    version=int(q.get("version", 0)),
                    weak=q.get("weak") == "1",
                    since=q.get("since"),
                    until=q.get("until"),
                    question_id=q.get("question_id"),
                    agent=agent,
                )
                return self.reply(200, dict(rows=rows, subjects=SUBJECTS, **self.server.info))
            if agent:
                return self.reply(403, {})
            if uri.path.startswith("/attachment/"):
                with closing(self.server.book.connect()) as db:
                    row = db.execute(
                        """SELECT a.mime,coalesce(a.content,i.content) AS content FROM attachments a
                        LEFT JOIN images i USING(question_id) WHERE attachment_id=?""",
                        (int(uri.path.split("/")[-1]),),
                    ).fetchone()
                    if row:
                        return self.reply(200, row["content"], row["mime"])
            if uri.path.startswith("/image/"):
                with closing(self.server.book.connect()) as db:
                    row = db.execute(
                        "SELECT mime,content FROM images WHERE question_id=?",
                        (int(uri.path.split("/")[-1]),),
                    ).fetchone()
                    if row:
                        return self.reply(200, row["content"], row["mime"])
            if uri.path in ("/", "/ui.js"):
                name, kind = (
                    ("index.html", "text/html") if uri.path == "/" else ("ui.js", "text/javascript")
                )
                return self.reply(200, (ROOT / name).read_bytes(), kind)
        self.reply(404, {})

    def do_GET(self):
        try:
            self.handle_request()
        except Conflict as e:
            self.reply(409, dict(error=str(e)))
        except Invalid as e:
            self.reply(400, dict(error=str(e)))
        except (
            ValueError,
            TypeError,
            KeyError,
            OverflowError,
            RecursionError,
            sqlite3.ProgrammingError,
        ):
            self.reply(400, dict(error="请核对输入字段、编号或日期格式"))
        except (sqlite3.Error, OSError):
            self.reply(503, dict(error="服务暂不可用"))

    do_POST = do_GET


def agent_auth(password):
    return (
        b"Bearer "
        + hmac.new(password.encode(), b"learning-review/mcp-v1", "sha256").hexdigest().encode()
    )


def serve(path, port, password, stage, version):
    require(len(password) >= 16 and stage in ("demo", "prod", "test"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.auth = b"Basic " + base64.b64encode(("review:" + password).encode())
    server.agent_auth = agent_auth(password)
    server.book = Notebook(path)
    server.info = dict(stage=stage, version=version)
    return server


if __name__ == "__main__":
    stage = os.environ["STAGE"]
    port = {"demo": 18731, "prod": 18732}[stage]
    password = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "password").read_text().strip()
    serve(
        Path(os.environ["STATE_DIRECTORY"]) / "notebook.db", port, password, stage, ROOT.name
    ).serve_forever()
