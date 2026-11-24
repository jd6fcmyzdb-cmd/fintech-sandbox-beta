from contextlib import closing
from hashlib import sha256
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_push
from accounts import SESSION_SECONDS
from reporting import alert_message, WEEKLY_ID_BASE
from server import App, SandboxServer


class ReportingTests(unittest.TestCase):
    setUp = test_push.PushTests.setUp
    tearDown = test_push.PushTests.tearDown
    jobs = test_push.PushTests.jobs

    def test_renew_keeps_subscription_and_cannot_revive_expired_session(self):
        now = int(time.time())
        with patch('accounts.time.time', return_value=now + 3600):
            expires = self.accounts.renew(self.token)
        self.assertEqual(expires, now + 3600 + SESSION_SECONDS)
        self.assertTrue(self.push.state(self.user['id'], self.token)['subscribed'])
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE sessions SET expires=0')
        with self.assertRaises(ValueError):
            self.accounts.renew(self.token)
        self.assertIsNone(self.accounts.session(self.token))

    def test_test_targets_current_session_and_confirmation_is_scoped(self):
        _, other = self.accounts.authenticate('alice', 'only-for-tests-2026')
        second = dict(self.subscription, endpoint='https://fcm.googleapis.com/fcm/send/second-fixture')
        self.push.register(self.user['id'], other, second)
        self.push.queue(self.user, -123, time.time(), 'Test', 'Fixture',
                        session_digest=sha256(self.token.encode()).digest(), kind='test')
        self.assertEqual(len(self.jobs()), 1)
        job = self.jobs()[0]['id']
        with self.assertRaises(ValueError):
            self.push.confirm_test(self.user['id'], self.token, job)
        with patch.object(self.push, 'send', return_value='accepted'):
            self.push.deliver()
        with self.assertRaises(ValueError):
            self.push.confirm_test(self.user['id'], other, job)
        self.push.confirm_test(self.user['id'], self.token, job)
        state = self.push.state(self.user['id'], self.token)
        self.assertGreater(state['last_test']['confirmed_at'], 0)
        self.assertGreater(state['last_test']['requested_at'], 0)
        self.assertNotIn('payload', state['last_test'])

    def test_weekly_due_deduplicates_across_restart_and_after_renewal(self):
        now = time.time()
        app = App(self.accounts.directory / 'portfolio.sqlite3', kis=object())
        app.save_holdings([dict(symbol='005930', average='75000')])
        app.save_rule(dict(symbol='005930', kind='profit', value='5'))
        server = SimpleNamespace(accounts=self.accounts, push=self.push,
                                 next_weekly_scan=0, portfolio=lambda _: app)
        SandboxServer.queue_weekly_reports(server, now)
        self.assertEqual(self.jobs(), [])
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE sessions SET expires=?', (now+3600,))
        server.next_weekly_scan = 0
        SandboxServer.queue_weekly_reports(server, now)
        self.assertEqual(len(self.jobs()), 1)
        payload = json.loads(self.jobs()[0]['payload'])
        self.assertEqual(payload['kind'], 'weekly')
        self.assertGreater(self.jobs()[0]['alert_id'], WEEKLY_ID_BASE)
        self.assertIsNone(self.push.state(self.user['id'], self.token)['last_test'])
        report = self.accounts.setting(f"weekly-report-{self.user['id']}")
        self.assertEqual((report['holdings'],report['active_rules'],report['new_rules']), (1,1,1))
        self.assertEqual(report['alerts'],0)
        server.next_weekly_scan = 0
        SandboxServer.queue_weekly_reports(server, now+601)
        self.assertEqual(len(self.jobs()),1)
        self.accounts.renew(self.token)
        server.next_weekly_scan = 0
        SandboxServer.queue_weekly_reports(server, now+1202)
        self.assertEqual(len(self.jobs()),1)

    def test_observation_time_is_not_claimed_as_exact_touch_time(self):
        alert = dict(kind='above',source='yahoo',price='80000',threshold='79000',
                     timestamp=0,created=600)
        body = alert_message(alert,'삼성전자','목표가 이상')
        self.assertIn('시세 봉 기준 01/01 09:00:00 KST · 5분봉',body)
        self.assertIn('서버 조건 확인 01/01 09:10:00 KST',body)
        self.assertNotIn('도달 시각',body)


if __name__ == '__main__':
    unittest.main()
