from contextlib import closing
from pathlib import Path
from uuid import uuid4
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from test_trade_rules import trade_params


class FeedbackTests(unittest.TestCase):
    def test_preview_feedback_needs_owned_stock_without_creating_rule_or_trade(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'owner.sqlite3');app.save_symbols([dict(symbol='005930')])
            payload=dict(id=str(uuid4()),rule_id=None,context='rule_preview',symbol='005930',rating='neutral')
            app.feedback.save(payload);app.feedback.save(payload)
            with closing(app.db()) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM rule_preview_feedback').fetchone()[0],1)
                self.assertEqual(db.execute('SELECT count(*) FROM paper_strategies').fetchone()[0],0)
                self.assertEqual(db.execute('SELECT count(*) FROM paper_events').fetchone()[0],0)
            for change in [dict(context=''),dict(symbol='AAPL'),dict(rating=''),dict(rule_id=True)]:
                with self.subTest(change=change),self.assertRaises(ValueError):app.feedback.save(dict(payload,**change))
            with self.assertRaises(ValueError):app.feedback.save(dict(payload,rating='poor'))
            other=App(Path(directory)/'other.sqlite3')
            with self.assertRaises(ValueError):other.feedback.save(payload)

    def test_feedback_is_account_private_idempotent_and_preserves_rule_history(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'owner.sqlite3');app.save_symbols([dict(symbol='005930')])
            rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
            before=app.paper.state(rule)
            payload=dict(id=str(uuid4()),rule_id=rule,symbol='005930',rating='good',feature_request='  위젯이 있으면 좋겠어요  ')
            app.feedback.save(payload);app.feedback.save(payload)
            with closing(app.db()) as db:
                rows=[dict(r) for r in db.execute('SELECT * FROM rule_feedback')]
            self.assertEqual(len(rows),1);self.assertEqual(rows[0]['feature_request'],'위젯이 있으면 좋겠어요')
            self.assertEqual(app.paper.state(rule),before)
            reopened=App(Path(directory)/'owner.sqlite3')
            with closing(reopened.db()) as db:self.assertEqual(db.execute('SELECT count(*) FROM rule_feedback').fetchone()[0],1)
            other=App(Path(directory)/'other.sqlite3')
            with self.assertRaises(ValueError):other.feedback.save(payload)
            with closing(other.db()) as db:self.assertEqual(db.execute('SELECT count(*) FROM rule_feedback').fetchone()[0],0)
            with self.assertRaises(ValueError):app.feedback.save(dict(payload,rating='poor'))
            app.paper.delete(rule)
            with closing(app.db()) as db:self.assertEqual(db.execute('SELECT count(*) FROM rule_feedback').fetchone()[0],1)

    def test_feedback_requires_owned_rule_stock_rating_and_bounded_text(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'owner.sqlite3');app.save_symbols([dict(symbol='005930')])
            rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
            payload=dict(id=str(uuid4()),rule_id=rule,symbol='005930',rating='neutral')
            for change in [dict(rating=''),dict(rating=['good']),dict(symbol='AAPL'),dict(symbol='UNKNOWN'),dict(rule_id=True),dict(rule_id=2**65),dict(id='not-a-uuid'),dict(feature_request='x'*1001),dict(feature_request=None)]:
                with self.subTest(change=change),self.assertRaises(ValueError):app.feedback.save(dict(payload,**change))
            app.feedback.save(payload)
            with closing(app.db()) as db:self.assertEqual(db.execute('SELECT feature_request FROM rule_feedback').fetchone()[0],'')

if __name__=='__main__':unittest.main()
