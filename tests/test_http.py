import base64
import json
import secrets
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.server import serve


class Access(unittest.TestCase):
    def test_environment_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            servers = {}
            auth = {}
            for stage in ('demo','prod'):
                secret = secrets.token_hex(24)
                srv = serve(Path(tmp)/(stage+'.db'),0,secret,stage,'abc')
                self.addCleanup(srv.server_close)
                self.addCleanup(srv.shutdown)
                threading.Thread(target=srv.serve_forever,daemon=True).start()
                servers[stage] = 'http://127.0.0.1:%d' % srv.server_port
                auth[stage] = 'Basic '+base64.b64encode(('review:'+secret).encode()).decode()

            def request(stage, user=None, data=None, **extra):
                headers = {'Content-Type':'application/json',**extra}
                if user:
                    headers['Authorization']=auth[user]
                req = Request(servers[stage]+'/api/records',headers=headers,
                              data=json.dumps(data).encode() if data else None)
                with urlopen(req, timeout=3) as res:
                    return json.load(res)
            payload = dict(request_id='test',subject='数学',question='2x=6')
            for stage,user,body,status in [('demo',None,None,401),('prod','demo',None,401),
                                           ('demo','prod',None,401),('demo','demo',payload,400)]:
                with self.assertRaises(HTTPError) as err:
                    request(stage,user,body)
                self.assertEqual(err.exception.code,status)
            request('demo','demo',payload,**{'X-Notebook':'1'})
            self.assertEqual(len(request('demo','demo')['rows']),1)
            self.assertEqual(request('prod','prod')['rows'],[])
