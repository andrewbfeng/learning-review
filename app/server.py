"""Single-user notebook, reachable only over the operator's loopback/SSH tunnel."""
import base64
import hashlib
import hmac
import json
import math
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

SUBJECTS = ('语文', '数学', '物理', '历史', '化学', '英语', '道法')
OUTCOMES = ('正确', '错误', '部分正确', '待判定')
ROOT = Path(__file__).resolve().parent


class Conflict(ValueError):
    pass


def require(ok, message='请检查输入'):
    if not ok:
        raise ValueError(message)


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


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

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db

    def save(self, data):
        require(isinstance(data, dict))
        fields = {'request_id','subject','material','question','source','solution','answer',
                  'outcome','reason','occurred_at','group_id','question_id','score','total'}
        require(data.keys() <= fields, '包含未知字段')
        for k, v in data.items():
            if k in ('question_id', 'group_id'):
                require(type(v) is int and 0 < v < 2**63)
            elif k in ('score', 'total'):
                require(v is None or type(v) in (int, float) and 0 <= v <= 100000 and math.isfinite(v))
            else:
                require(isinstance(v, str) and len(v) <= 20000 and '\x00' not in v)
        key = data.get('request_id', '')
        require(key.strip() and len(key) <= 128, '需要请求编号')
        digest = hashlib.sha256(encode(data)).hexdigest()
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM requests WHERE key=?', (key,)).fetchone()
            if old:
                if old['digest'] != digest:
                    raise Conflict('请求编号已用于不同内容')
                return json.loads(old['result'])
            qid, gid = data.get('question_id'), data.get('group_id')
            subject, material = data.get('subject'), data.get('material', '')
            if qid:
                require(not {'group_id','subject','question','material','source','solution'} & data.keys(),
                        '重做时不能修改原题')
                row = db.execute('SELECT group_id FROM questions WHERE question_id=?', (qid,)).fetchone()
                require(row, '找不到原题')
                gid = row[0]
            else:
                require(subject in SUBJECTS and data.get('question', '').strip(), '请选择学科并填写题干')
                if gid:
                    row = db.execute('SELECT * FROM materials WHERE group_id=?', (gid,)).fetchone()
                    require(row and row['subject']==subject and row['material']==material, '材料不匹配')
                else:
                    gid = db.execute('INSERT INTO materials(subject,material) VALUES(?,?)',
                                     (subject, material)).lastrowid
                qid = db.execute('INSERT INTO questions(group_id,question,source,solution) VALUES(?,?,?,?)',
                                 (gid, data['question'], data.get('source',''),
                                  data.get('solution',''))).lastrowid
            aid = None
            if 'answer' in data:
                require(data['answer'].strip(), '请填写原答，未作答请仅保存题目')
                outcome = data.get('outcome', '待判定')
                require(outcome in OUTCOMES)
                score, total = data.get('score'), data.get('total')
                if score is not None or total is not None:
                    require(None not in (score, total) and total > 0 and score <= total,
                            '请同时填写得分和满分，得分不能超过满分')
                    require(outcome == ('正确' if score == total else '错误' if score == 0 else '部分正确'),
                            '得分和作答结果不一致')
                at = datetime.fromisoformat(data['occurred_at']) if 'occurred_at' in data else datetime.now(timezone.utc)
                require(at.tzinfo is not None, '时间需要时区')
                aid = db.execute('''INSERT INTO attempts(question_id,answer,outcome,score,total,reason,occurred_at)
                             VALUES(?,?,?,?,?,?,?)''', (qid,data['answer'],outcome,score,total,
                             data.get('reason',''), at.astimezone(timezone.utc).isoformat())).lastrowid
            else:
                require(not {'question_id','outcome','score','total','reason','occurred_at'} & data.keys(),
                        '缺少原答')
            result = dict(id=aid, group_id=gid, question_id=qid)
            db.execute('INSERT INTO requests VALUES(?,?,?)', (key,digest,encode(result).decode()))
            return result

    def listing(self, mode='全部', group_id=None, subject=None, offset=0):
        sql = '''SELECT * FROM materials JOIN questions USING(group_id)
                 LEFT JOIN attempts USING(question_id) WHERE 1'''
        args = []
        if mode == '错题':
            sql += " AND outcome IN ('错误','部分正确')"
        elif mode == '待补录':
            sql += ' AND id IS NULL'
        elif mode == '未诊断':
            sql += " AND reason=''"
        elif mode in OUTCOMES:
            sql += ' AND outcome=?'
            args.append(mode)
        else:
            require(mode == '全部')
        if group_id is not None:
            sql += ' AND group_id=?'
            args.append(group_id)
        if subject:
            require(subject in SUBJECTS)
            sql += ' AND subject=?'
            args.append(subject)
        require(0 <= offset < 2**63)
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(sql+''' ORDER BY occurred_at DESC,id DESC,
                    question_id DESC LIMIT 50 OFFSET ?''', [*args,offset])]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data, kind='application/json', challenge=False):
        body = data if isinstance(data, bytes) else encode(data)
        self.send_response(status)
        if challenge:
            self.send_header('WWW-Authenticate', 'Basic realm="Learning Review"')
        self.send_header('Content-Type', kind+'; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self):
        host = self.headers.get('Host','').split(':')[0]
        if host not in ('127.0.0.1','localhost'):
            return self.reply(403, {})
        uri = urlsplit(self.path)
        if uri.path == '/health' and self.command == 'GET':
            self.server.book.listing('待补录')
            return self.reply(200, self.server.info)
        if not hmac.compare_digest(self.headers.get('Authorization','').encode(), self.server.auth):
            return self.reply(401, {}, challenge=True)
        if self.command == 'POST' and uri.path == '/api/records':
            length = int(self.headers.get('Content-Length','0'))
            require(self.headers.get('X-Notebook')=='1' and self.headers.get_content_type()=='application/json'
                    and 0 < length <= 256000)
            return self.reply(200,self.server.book.save(json.loads(self.rfile.read(length))))
        if self.command == 'GET':
            if uri.path == '/api/records':
                q = dict((k,v[0]) for k,v in parse_qs(uri.query).items())
                rows = self.server.book.listing(q.get('mode','全部'),q.get('group_id'),
                                                q.get('subject'), int(q.get('offset','0')))
                return self.reply(200,dict(rows=rows, subjects=SUBJECTS, **self.server.info))
            if uri.path in ('/', '/ui.js'):
                name, kind = ('index.html','text/html') if uri.path=='/' else ('ui.js','text/javascript')
                return self.reply(200,(ROOT/name).read_bytes(),kind)
        self.reply(404, {})

    def do_GET(self):
        try:
            self.handle_request()
        except Conflict as e:
            self.reply(409,dict(error=str(e)))
        except (ValueError, OverflowError, RecursionError):
            self.reply(400,dict(error='请核对题目、原答、分数和作答结果'))
        except (sqlite3.Error, OSError):
            self.reply(503,dict(error='服务暂不可用'))

    do_POST = do_GET


def serve(path, port, password, stage, version):
    require(len(password)>=16 and stage in ('demo','prod','test'))
    server = ThreadingHTTPServer(('127.0.0.1',port), Handler)
    server.auth = b'Basic '+base64.b64encode(('review:'+password).encode())
    server.book = Notebook(path)
    server.info = dict(stage=stage,version=version)
    return server


if __name__ == '__main__':
    stage = os.environ['STAGE']
    port = {'demo':18731,'prod':18732}[stage]
    password = (Path(os.environ['CREDENTIALS_DIRECTORY'])/'password').read_text().strip()
    serve(Path(os.environ['STATE_DIRECTORY'])/'notebook.db',port,password,stage,ROOT.name).serve_forever()
