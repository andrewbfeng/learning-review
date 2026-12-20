import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from deploy import delivery as d

A, B = 'a'*40, 'b'*40


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.root = root
        self.enterContext(patch.object(d,'ROOT',root))
        self.restart = self.enterContext(patch.object(d,'restart'))
        self.enterContext(patch.object(d,'backup'))
        self.check = self.enterContext(patch.object(d,'health'))
        self.enterContext(patch.object(d,'descendant'))
        for sha in (A,B):
            path = root/'releases'/sha
            path.mkdir(parents=True)
            for f in d.FILES:
                (path/f).write_text(sha)
        self.enterContext(patch.object(d,'fetch',return_value=(B,{f:B.encode() for f in d.FILES})))

    def test_ci_gate(self):
        run = dict(head_sha=B, event='push', head_branch='main', conclusion='success',
                   status='completed',path='.github/workflows/ci.yml',head_repository={'full_name':d.REPO})
        self.assertTrue(d.passed(run,B))
        for change in [dict(head_sha=A),dict(event='pull_request'),dict(head_branch='other'),
                       dict(conclusion='failure'),dict(status='queued'),dict(path='other.yml'),
                       dict(head_repository={'full_name':'another/repo'})]:
            self.assertFalse(d.passed(run | change,B))

    def test_demo_then_manual_exact_promotion(self):
        d.apply('demo',B)
        self.assertFalse((self.root/'prod').exists())
        d.apply('demo',B)
        self.restart.assert_called_once_with('demo')
        with self.assertRaises(RuntimeError):
            d.apply('prod',A)
        d.apply('prod',B)
        self.assertEqual(d.current('prod'), B)
        self.assertEqual(d.current('demo'), B)
        (self.root/'releases'/B/'index.html').write_text('changed')
        with self.assertRaises(RuntimeError):
            d.apply('prod',B)

    def test_rollback(self):
        d.switch('demo',A)
        self.check.side_effect = [RuntimeError('failed'),None]
        with self.assertRaises(RuntimeError):
            d.apply('demo',B)
        self.assertEqual(d.current('demo'), A)
        self.assertIsNone(d.current('prod'))
        self.assertEqual(self.restart.call_count,2)

    def test_tampered_download_rejected(self):
        with self.assertRaises(RuntimeError):
            d.verify_blob(b'wrong',d.blob_id(b'correct'))
