from base64 import urlsafe_b64encode
from contextlib import closing
from pathlib import Path
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from accounts import Accounts
from push import Push, validate_subscription
from server import App


def encode(data):
    return urlsafe_b64encode(data).rstrip(b'=').decode()


class PushTests(unittest.TestCase):
    def test_research_push_requires_opt_in_and_disable_cancels_pending(self):
        from research import Research
        from research_signals import ResearchSignals
        from types import SimpleNamespace
        service=ResearchSignals(Research(self.accounts,SimpleNamespace()),self.push)
        now=time.time()+1
        self.assertEqual(self.push.queue(self.user,4_000_000_000_001,now,'종합 신호','근거',kind='research'),0)
        service.preference(self.user['id'],True)
        self.assertEqual(self.push.queue(self.user,4_000_000_000_001,now,'종합 신호','근거',kind='research'),1)
        service.preference(self.user['id'],False)
        with closing(self.accounts.connect()) as db:self.assertEqual(db.execute('SELECT status FROM push_jobs WHERE alert_id=?',(4_000_000_000_001,)).fetchone()[0],'cancelled')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.accounts = Accounts(self.directory.name)
        self.username, self.token = self.accounts.authenticate('alice', 'only-for-tests-2026', True)
        self.user = dict(self.accounts.session(self.token))
        key = ec.generate_private_key(ec.SECP256R1())
        self.environment = patch.dict(os.environ, dict(
            VAPID_PRIVATE_KEY=encode(key.private_numbers().private_value.to_bytes(32, 'big')),
            VAPID_SUBJECT='mailto:test@example.com'))
        self.environment.start()
        self.push = Push(self.accounts)
        public = key.public_key().public_bytes(serialization.Encoding.X962,
                                               serialization.PublicFormat.UncompressedPoint)
        self.subscription = dict(endpoint='https://fcm.googleapis.com/fcm/send/test-endpoint',
                                 keys=dict(p256dh=encode(public), auth=encode(os.urandom(16))))
        self.push.register(self.user['id'], self.token, self.subscription)

    def tearDown(self):
        self.environment.stop()
        self.directory.cleanup()

    def jobs(self):
        with closing(self.accounts.connect()) as db:
            return [dict(row) for row in db.execute('SELECT * FROM push_jobs')]

    def queue(self, alert_id=1, created=None):
        self.push.queue(self.user, alert_id, created or time.time(), 'Rule reached', 'Observed price')

    def test_endpoint_validation_blocks_private_hosts_and_bad_keys(self):
        validate_subscription(dict(self.subscription, endpoint='https://jmt17.google.com/fcm/send/fixture'))
        for endpoint in ['https://jmt17.google.com.evil.example/test', 'https://eviljmt17.google.com/test', 'http://fcm.googleapis.com/test', 'https://127.0.0.1/private',
                         'https://fcm.googleapis.com.evil.example/test', 'https://fcm.googleapis.com:8443/test',
                         'https://user:password@web.push.apple.com/test']:
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                validate_subscription(dict(self.subscription, endpoint=endpoint))
        with self.assertRaises(ValueError):
            validate_subscription(dict(self.subscription, keys={'p256dh': 'bad', 'auth': 'bad'}))

    def test_paper_events_have_separate_deduplicated_push_ids_and_destination(self):
        import json
        from paper import PUSH_BASE
        created=time.time()
        self.queue(1,created)
        for _ in range(2):
            self.push.queue(self.user,PUSH_BASE+1,created,'가상 매수 시그널','Fixture',kind='paper',url='/#strategy')
        jobs=self.jobs()
        self.assertEqual(len(jobs),2)
        paper=next(j for j in jobs if j['alert_id']==PUSH_BASE+1)
        self.assertEqual(json.loads(paper['payload'])['url'],'/#strategy')
        self.assertEqual(json.loads(paper['payload'])['kind'],'paper')

    def test_rule_delivery_summary_is_account_scoped_and_never_exposes_endpoints(self):
        _, other_token = self.accounts.authenticate('alice', 'only-for-tests-2026')
        self.push.register(self.user['id'], other_token,
                           dict(self.subscription, endpoint=self.subscription['endpoint']+'-second'))
        self.queue()
        with closing(self.accounts.connect()) as db, db:
            db.execute("UPDATE push_jobs SET status='accepted' WHERE id=(SELECT min(id) FROM push_jobs)")
        summary = self.push.alert_states(self.user['id'], [1])
        self.assertEqual(summary, {'1': {'accepted': 1, 'pending': 1}})
        self.assertEqual(self.push.alert_states(self.user['id']+1, [1]), {})
        self.assertEqual(self.push.alert_states(self.user['id'], []), {})
        self.assertNotIn('endpoint', str(summary))

    def test_automatic_push_key_persists_and_is_not_exposed(self):
        with patch.dict(os.environ, {'VAPID_PRIVATE_KEY': '', 'VAPID_SUBJECT': ''}):
            first = Push(self.accounts, auto_subject='https://classroom.example')
            second = Push(self.accounts, auto_subject='https://classroom.example')
        self.assertTrue(first.enabled)
        self.assertEqual(first.public_key, second.public_key)
        self.assertNotIn(first.private_key, str(first.state(self.user['id'], self.token)))

    def test_push_is_encrypted_signed_and_redirects_are_disabled(self):
        from requests import Response
        response = Response()
        response.status_code = 201
        response._content = b''
        with patch('requests.Session.request', return_value=response) as request:
            result = self.push.send(self.subscription, '{"title":"Private stock alert"}')
        self.assertEqual(result, 'accepted')
        kwargs = request.call_args.kwargs
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['timeout'], 10)
        self.assertNotIn(b'Private stock alert', kwargs['data'])
        self.assertIn('vapid', kwargs['headers']['authorization'])

    def test_real_rule_evaluation_queues_once_and_survives_restart(self):
        app = App(Path(self.directory.name) / 'portfolio.sqlite3', kis=object())
        app.save_holdings([dict(symbol='005930', average='75000')])
        app.save_rule(dict(symbol='005930', kind='profit', value='5'))
        app.evaluate('005930', dict(price='78750', timestamp=time.time()))
        app.evaluate('005930', dict(price='80000', timestamp=time.time()))
        alerts = app.state()['alerts']
        self.assertEqual(len(alerts), 1)
        self.queue(alerts[0]['id'], alerts[0]['created'])
        self.queue(alerts[0]['id'], alerts[0]['created'])
        self.assertEqual(len(self.jobs()), 1)
        restarted = Push(self.accounts)
        with patch.object(restarted, 'send', return_value='accepted') as send:
            restarted.deliver()
            restarted.deliver()
            send.assert_called_once()
        self.assertEqual(self.jobs()[0]['status'], 'accepted')

    def test_synthetic_buy_sell_rule_flow_queues_all_devices_and_recovers(self):
        import json
        from rule_diagnostics import verify_rule_flow
        _,second=self.accounts.authenticate('alice','only-for-tests-2026')
        self.push.register(self.user['id'],second,dict(self.subscription,endpoint=self.subscription['endpoint']+'-second'))
        report=verify_rule_flow(App)
        self.assertEqual(report['events'],2)
        self.assertTrue(all(r['records']==1 and r['restart_deduplicated'] for r in report['checks']))
        for i,row in enumerate(report['checks']):
            for _ in range(2):self.push.queue(self.user,-100-i,time.time(),'[테스트] '+row['side'],'TEST-KR synthetic',kind='test')
        self.assertEqual(len(self.jobs()),4)
        restarted=Push(self.accounts)
        with patch.object(restarted,'send',return_value='accepted') as send:
            restarted.deliver();restarted.deliver()
            self.assertEqual(send.call_count,4)
        self.assertTrue(all(job['status']=='accepted' for job in self.jobs()))
        self.assertTrue(all(json.loads(job['payload'])['kind']=='test' for job in self.jobs()))
        self.assertEqual(self.push.alert_states(self.user['id'],[-100,-101]),{})
        self.assertEqual(self.push.alert_states(self.user['id'],[-100,-101],include_tests=True),{'-100':{'accepted':2},'-101':{'accepted':2}})
        self.assertEqual(self.push.alert_states(self.user['id']+1,[-100,-101],include_tests=True),{})

    def test_presentation_replay_sends_real_queued_push_once_per_event(self):
        from types import SimpleNamespace
        import presentation
        from test_trade_rules import trade_params
        from test_signals import bars
        app=App(Path(self.directory.name)/'demo.sqlite3');app.save_symbols([dict(symbol='005930')])
        rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        app.market=SimpleNamespace(daily_history=lambda symbol:bars([100]*25+[90,120,90,125],'2026-12-04'))
        result=presentation.prepare(app,rule,'005930',4)
        self.accounts.save_setting('presentation-'+str(self.user['id']),result)
        args=(self.accounts,self.push,self.user,result['presentation']['id'],result['presentation']['selected_event_ids'])
        presentation.send(*args);presentation.send(*args)
        self.assertEqual(len(self.jobs()),len(result['presentation']['selected_event_ids']))
        with patch.object(self.push,'send',return_value='accepted') as send:
            self.push.deliver();self.push.deliver()
            self.assertEqual(send.call_count,len(self.jobs()))
        report=presentation.report(self.accounts,self.push,self.user['id'],result['presentation']['id'])
        self.assertEqual(report['delivery']['accepted'],len(self.jobs()))
        self.assertEqual(app.paper.state(rule)['event_total'],0)

    def test_delete_cancels_only_owned_pending_paper_jobs(self):
        from paper import PUSH_BASE
        self.push.queue(self.user,PUSH_BASE+1,time.time(),'paper','fixture',kind='paper')
        self.push.queue(self.user,PUSH_BASE+2,time.time(),'paper','fixture',kind='paper')
        self.push.cancel_paper_events(self.user['id']+1,[1])
        self.assertTrue(all(r['status']=='pending' for r in self.jobs()))
        self.push.cancel_paper_events(self.user['id'],[1])
        self.assertEqual([r['status'] for r in self.jobs()],['cancelled','pending'])
        with patch.object(self.push,'send',return_value='accepted') as send:
            self.push.deliver();self.assertEqual(send.call_count,1)

    def test_retry_and_expired_subscription(self):
        self.queue()
        with patch.object(self.push, 'send', return_value='pending') as send:
            self.push.deliver()
            self.push.deliver()
            self.assertEqual(send.call_count, 1)
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE push_jobs SET due=0')
        with patch.object(self.push, 'send', return_value='expired'):
            self.push.deliver()
        self.assertFalse(self.push.state(self.user['id'], self.token)['subscribed'])
        self.assertEqual(self.jobs()[0]['status'], 'failed')

        self.assertEqual(self.push.state(self.user['id'], self.token)['last_error'], 'expired')
        self.assertTrue(self.push.state(self.user['id'], self.token)['recovery_required'])
        replacement = dict(self.subscription, endpoint=self.subscription['endpoint']+'-replacement')
        self.push.register(self.user['id'],self.token,replacement)
        self.assertFalse(self.push.state(self.user['id'],self.token)['recovery_required'])

    def test_automatic_sync_preserves_jobs_across_relogin_and_does_not_revive_expired_endpoint(self):
        self.queue()
        _, token = self.accounts.authenticate('alice', 'only-for-tests-2026')
        self.push.register(self.user['id'], token, self.subscription, automatic=True)
        self.assertEqual(len(self.jobs()), 1)
        self.assertFalse(self.push.state(self.user['id'], self.token)['subscribed'])
        self.assertTrue(self.push.state(self.user['id'], token)['subscribed'])

        with patch.object(self.push, 'send', return_value='expired'):
            self.push.deliver()
        self.push.register(self.user['id'], token, self.subscription, automatic=True)
        self.assertFalse(self.push.state(self.user['id'], token)['subscribed'])
        self.push.register(self.user['id'], token, self.subscription)
        self.assertTrue(self.push.state(self.user['id'], token)['subscribed'])

    def test_expired_login_stops_delivery_and_relogin_sync_receives_new_events(self):
        self.queue()
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE sessions SET expires=0 WHERE user_id=?',(self.user['id'],))
        self.assertIsNone(self.accounts.session(self.token))
        with patch.object(self.push,'send') as send:
            self.push.deliver()
            send.assert_not_called()
        with self.assertRaises(ValueError):
            self.push.register(self.user['id'],self.token,self.subscription,automatic=True)
        _,token=self.accounts.authenticate('alice','only-for-tests-2026')
        self.push.register(self.user['id'],token,self.subscription,automatic=True)
        self.assertTrue(self.push.state(self.user['id'],token)['subscribed'])
        self.assertEqual(self.jobs(),[])  # Expired-session jobs must not replay.
        self.queue(alert_id=2)
        with patch.object(self.push,'send',return_value='accepted') as send:
            self.push.deliver()
            self.push.deliver()
            self.assertEqual(send.call_count,1)
        self.assertEqual(self.jobs()[0]['status'],'accepted')

    def test_explicit_off_survives_late_sync_and_account_switch_requires_explicit_connect(self):
        self.queue()
        self.push.remove(self.user['id'], self.subscription['endpoint'])
        self.push.register(self.user['id'], self.token, self.subscription, automatic=True)
        self.assertFalse(self.push.state(self.user['id'], self.token)['subscribed'])
        self.assertFalse(self.push.state(self.user['id'], self.token)['recovery_required'])
        _, token = self.accounts.authenticate('bob', 'only-for-tests-2026', True)
        bob = self.accounts.session(token)
        self.push.register(bob['id'], token, self.subscription, automatic=True)
        self.assertFalse(self.push.state(bob['id'], token)['subscribed'])
        with patch.object(self.push, 'send') as send:
            self.push.deliver()
            send.assert_not_called()

    def test_transient_failure_recovers_after_restart_and_leased_job_is_not_duplicated(self):
        self.queue()
        with patch.object(self.push, 'send', return_value='pending'):
            self.push.deliver()
        self.assertEqual(self.push.state(self.user['id'], self.token)['last_error'], 'retrying')
        with closing(self.accounts.connect()) as db, db:
            db.execute("UPDATE push_jobs SET status='sending',due=?,lease_token='dead-process'", (time.time()+60,))
        restarted = Push(self.accounts)
        with patch.object(restarted, 'send', return_value='accepted') as send:
            restarted.deliver()
            send.assert_not_called()
            with closing(self.accounts.connect()) as db, db:
                db.execute('UPDATE push_jobs SET due=0')
            restarted.deliver()
            restarted.deliver()
            send.assert_called_once()
        self.assertEqual(self.jobs()[0]['status'], 'accepted')
        self.assertGreater(restarted.state(self.user['id'], self.token)['last_success'], 0)
        self.assertEqual(restarted.state(self.user['id'], self.token)['last_error'], '')

    def test_stale_sender_cannot_overwrite_new_lease_or_explicit_off(self):
        self.queue()
        def replaced_lease(*args):
            with closing(self.accounts.connect()) as db, db:
                db.execute("UPDATE push_jobs SET status='accepted',lease_token='new-process'")
            return 'pending'
        with patch.object(self.push, 'send', side_effect=replaced_lease):
            self.push.deliver()
        self.assertEqual(self.jobs()[0]['status'], 'accepted')
        self.queue(2)
        def disabled(*args):
            self.push.remove(self.user['id'], self.subscription['endpoint'])
            return 'accepted'
        with patch.object(self.push, 'send', side_effect=disabled):
            self.push.deliver()
        self.assertEqual(self.jobs()[1]['status'], 'failed')

    def test_logout_and_account_switch_revoke_old_deliveries(self):
        self.queue()
        username, token = self.accounts.authenticate('bob', 'only-for-tests-2026', True)
        bob = dict(self.accounts.session(token))
        self.push.register(bob['id'], token, self.subscription)
        self.assertEqual(self.jobs(), [])
        self.assertFalse(self.push.state(self.user['id'], self.token)['subscribed'])
        self.push.queue(bob, 2, time.time(), 'Bob', 'Private')
        self.accounts.logout(token)
        self.assertEqual(self.jobs(), [])
        with patch.object(self.push, 'send') as send:
            self.push.deliver()
            send.assert_not_called()

    def test_old_alert_is_not_replayed_and_expired_job_is_not_sent(self):
        self.queue(created=time.time() - 3600)
        self.assertEqual(self.jobs(), [])
        self.queue()
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE push_jobs SET expires=0')
        with patch.object(self.push, 'send') as send:
            self.push.deliver()
            send.assert_not_called()
        self.assertEqual(self.jobs()[0]['status'], 'failed')
        self.assertEqual(self.push.state(self.user['id'], self.token)['last_error'], 'delivery_failed')

    def test_test_message_status_is_scoped_to_the_current_session(self):
        self.queue()
        self.assertIsNone(self.push.state(self.user['id'], self.token)['last_test'])
        _, other_token = self.accounts.authenticate('alice', 'only-for-tests-2026')
        other_subscription = dict(self.subscription, endpoint=self.subscription['endpoint'] + '-other-device')
        self.push.register(self.user['id'], other_token, other_subscription)
        self.push.queue(self.user, -time.time_ns(), time.time(), 'Connection check', 'Fixture test')
        with closing(self.accounts.connect()) as db, db:
            db.execute("UPDATE push_jobs SET status='accepted' WHERE alert_id<0 AND subscription_id IN "
                       '(SELECT id FROM push_subscriptions WHERE endpoint=?)', (self.subscription['endpoint'],))
            db.execute("UPDATE push_jobs SET status='failed' WHERE alert_id<0 AND subscription_id IN "
                       '(SELECT id FROM push_subscriptions WHERE endpoint=?)', (other_subscription['endpoint'],))
        self.assertEqual(self.push.state(self.user['id'], self.token)['last_test']['status'], 'accepted')
        self.assertEqual(self.push.state(self.user['id'], other_token)['last_test']['status'], 'failed')
        self.assertNotIn('endpoint', self.push.state(self.user['id'], self.token)['last_test'])


if __name__ == '__main__':
    unittest.main()
