import tempfile
import unittest
from pathlib import Path

from app.server import Notebook, SUBJECTS, Conflict


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book = Notebook(Path(tmp.name) / 'test.db')

    def save(self, key='first', **changes):
        payload = dict(request_id=key, subject='语文', material='他把伞往孩子那边挪了挪。',
                       question='他是怎样的人？', answer='关爱孩子', outcome='正确', score=2, total=2)
        return self.book.save(payload | changes)

    def test_lr01_ac01_ac02(self):
        a = self.save()
        b = self.save('second', question='从哪句话看出来？', answer='他很善良',
                      score=0, outcome='错误', reason='未引用原文', group_id=a['group_id'])
        self.assertEqual(b['group_id'], a['group_id'])
        self.assertNotEqual(b['question_id'], a['question_id'])
        wrong = self.book.listing('错题')
        self.assertEqual([r['id'] for r in wrong], [b['id']])
        group = self.book.listing(group_id=a['group_id'])
        self.assertEqual([(r['answer'], r['score'], r['reason']) for r in group],
                         [('他很善良', 0, '未引用原文'), ('关爱孩子', 2, '')])
        self.assertEqual(len({r['material'] for r in group}), 1)

    def test_lr01_ac03_ac04_ac05(self):
        samples = ['挪了挪', '2(x−3)', 'fig-1', '材料甲', 'H₂O', 'goes', '维权措施']
        for subject, sample in zip(SUBJECTS, samples, strict=True):
            self.save(subject, subject=subject, material='', question=sample, answer='一\n二\n三',
                      outcome='待判定', score=None, total=None)
        rows = self.book.listing()
        self.assertEqual(len({r['question_id'] for r in rows}), 7)
        self.assertEqual({r['subject']:r['question'] for r in rows}, dict(zip(SUBJECTS, samples)))
        self.assertTrue(all(r['answer']=='一\n二\n三' and r['score'] is None for r in rows))
        self.assertEqual(self.book.listing('错题'), [])

    def test_lr03_retry_conflict_and_redo(self):
        first = self.save(outcome='错误', score=0, source='练习一', occurred_at='2026-06-01T00:00:00Z')
        self.assertEqual(self.save(outcome='错误', score=0, source='练习一',
                                   occurred_at='2026-06-01T00:00:00Z'), first)
        with self.assertRaises(Conflict):
            self.save(answer='其他答案')
        self.book.save(dict(request_id='redo', question_id=first['question_id'], answer='重做',
                            outcome='正确', occurred_at='2026-06-02T00:00:00Z'))
        self.assertEqual(len(self.book.listing()), 2)
        self.assertEqual([r['source'] for r in self.book.listing('错题')], ['练习一'])
        self.assertEqual(self.book.listing()[0]['answer'], '重做')

    def test_lr03_ac04(self):
        q = self.book.save(dict(request_id='q',subject='数学',question='2x=6'))
        self.assertIsNone(q['id'])
        self.assertEqual(self.book.listing('待补录')[0]['question_id'], q['question_id'])
        self.book.save(dict(request_id='a',question_id=q['question_id'],answer='x=3'))
        self.assertEqual(self.book.listing('待补录'), [])
        self.assertEqual(self.book.listing('待判定')[0]['answer'], 'x=3')
        self.assertEqual(self.book.listing('错题'), [])

    def test_reject_invalid_records(self):
        for changes in [dict(score=3),dict(subject='未知'),dict(group_id=22),dict(question=' '),
                        dict(occurred_at='yesterday'),dict(score=-1),dict(outcome='正确',answer='')]:
            with self.assertRaises(ValueError):
                self.save(**changes)
        self.assertEqual(self.book.listing(), [])
