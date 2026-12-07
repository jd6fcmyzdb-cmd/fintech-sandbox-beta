from contextlib import closing
from pathlib import Path
from unittest.mock import patch, MagicMock
from uuid import uuid4
import hashlib,hmac,json,sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from accounts import Accounts
from server import App
from sheets_sync import SheetsSync, HEADERS
from test_trade_rules import trade_params


class SheetsSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.accounts=Accounts(self.tmp.name);self.apps={}
        for name in ('owner','other'):
            _,token=self.accounts.authenticate(name,'test-password',signup=True)
            user=self.accounts.session(token)
            self.apps[user['id']]=App(Path(self.tmp.name)/f"portfolio-{user['id']}.sqlite3")
        self.sync=SheetsSync(self.accounts,self.apps.__getitem__,endpoint='https://script.google.com/macros/s/example/exec',secret='a'*48)

    def test_counts_are_idempotent_persistent_and_do_not_export_private_data(self):
        event=str(uuid4());self.accounts.record_open(1,event);self.accounts.record_open(1,event)
        self.accounts.record_open(2,event)
        app=self.apps[1];app.save_symbols([dict(symbol='005930')])
        rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        for rating in ('good','poor','good'):
            app.feedback.save(dict(id=str(uuid4()),rule_id=rule,symbol='005930',rating=rating,feature_request='private email and financial details'))
        snapshot=self.sync.snapshot();owner,other=snapshot['rows']
        self.assertEqual(snapshot['headers'],HEADERS)
        self.assertEqual(owner[:2],['owner',1]);self.assertEqual(owner[3:8],[3,2,0,1,'좋아요'])
        self.assertEqual(other[1],1);self.assertEqual(other[3:8],[0,0,0,0,''])
        self.assertNotIn('private email',json.dumps(snapshot));self.assertNotIn('password',json.dumps(snapshot))
        reopened=Accounts(self.tmp.name)
        self.assertEqual(SheetsSync(reopened,self.apps.__getitem__).snapshot()['rows'][0][1],1)
        with self.assertRaises(ValueError):self.accounts.record_open(1,'not-an-event')

    def test_signed_retry_and_interval_keep_database_authoritative(self):
        response=MagicMock();response.__enter__.return_value=response
        response.read.side_effect=[b'{"ok":false}',b'{"ok":true}']
        with patch('sheets_sync.urlopen',return_value=response) as send:
            with self.assertRaises(ValueError):self.sync.cycle()
            self.assertEqual(self.sync.next_sync,0)
            self.sync.cycle();self.sync.cycle();self.assertEqual(send.call_count,2)
            request=send.call_args.args[0];envelope=json.loads(request.data)
            self.assertEqual(envelope['signature'],hmac.new(b'a'*48,envelope['payload'].encode(),hashlib.sha256).hexdigest())
        self.assertEqual(self.accounts.setting('sheets-sync-status')['accounts'],2)
        self.assertEqual(self.sync.snapshot()['rows'][0][1],0)

    def test_preview_and_saved_feedback_share_totals_without_exporting_details(self):
        app=self.apps[1];app.save_symbols([dict(symbol='005930')])
        rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        app.feedback.save(dict(id=str(uuid4()),rule_id=rule,symbol='005930',rating='good'))
        app.feedback.save(dict(id=str(uuid4()),context='rule_preview',symbol='005930',rating='neutral',feature_request='private note'))
        snapshot=self.sync.snapshot();self.assertEqual(snapshot['rows'][0][3:8],[2,1,1,0,'보통이에요'])
        self.assertEqual(snapshot['rows'][1][3],0)
        self.assertNotIn('private note',json.dumps(snapshot));self.assertNotIn('005930',json.dumps(snapshot))

    def test_unconfigured_or_untrusted_endpoint_is_disabled(self):
        for endpoint,secret in [('', 'x'*48),('http://127.0.0.1/', 'x'*48),('https://example.com/', 'x'*48),(self.sync.endpoint,'short')]:
            mirror=SheetsSync(self.accounts,self.apps.__getitem__,endpoint=endpoint,secret=secret)
            self.assertFalse(mirror.enabled)
            with patch('sheets_sync.urlopen') as send:mirror.cycle();send.assert_not_called()

if __name__=='__main__':unittest.main()
