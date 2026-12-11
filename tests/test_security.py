from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from kis import KisClient, NoRedirect
from security import RateLimiter
from server import SandboxServer


class KisSecurityTests(unittest.TestCase):
    def test_allowlist_rejects_order_before_authentication(self):
        client = KisClient('secret-key', 'secret-value', 'real')
        with patch.object(client, 'authorization') as auth:
            with self.assertRaises(ValueError):
                client.query('/uapi/domestic-stock/v1/trading/order-cash', 'TTTC0802U', {})
            auth.assert_not_called()
        with self.assertRaises(ValueError):
            client.request('/oauth2/tokenP?redirect=bad', {}, b'{}')
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example'))

    def test_concurrent_accounts_share_quote_and_keep_timestamp(self):
        client = KisClient('key', 'secret', 'real')
        with patch.object(client, '_quote', return_value={'price': '80000', 'timestamp': 123}) as fetch:
            with ThreadPoolExecutor(8) as pool:
                quotes = list(pool.map(client.quote, ['005930'] * 16))
            self.assertEqual(fetch.call_count, 1)
            self.assertTrue(all(quote['timestamp'] == 123 for quote in quotes))
            quotes[0]['price'] = '1'
            self.assertEqual(client.quote('005930')['price'], '80000')

    def test_failed_quote_has_cooldown(self):
        client = KisClient('key', 'secret', 'real')
        with patch.object(client, '_quote', side_effect=ValueError('unavailable')) as fetch:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    client.quote('TSLA')
            self.assertEqual(fetch.call_count, 1)

    def test_rate_window_and_memory_bound(self):
        limiter = RateLimiter(capacity=2)
        with patch('security.time.monotonic', return_value=100):
            self.assertTrue(limiter.allow('one', 1, 60))
            self.assertFalse(limiter.allow('one', 1, 60))
        with patch('security.time.monotonic', return_value=161):
            self.assertTrue(limiter.allow('one', 1, 60))
        limiter.allow('two', 1, 60)
        limiter.allow('three', 1, 60)
        self.assertEqual(len(limiter.windows), 2)


class HttpSecurityTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {
            'MARKET_PROVIDER': 'kis',
            'KIS_APP_KEY': 'fake-server-secret', 'KIS_APP_SECRET': 'fake-server-value',
            'SANDBOX_PUBLIC_ORIGIN': 'https://classroom.example',
        })
        self.environment.start()
        self.directory = tempfile.TemporaryDirectory()
        self.server = SandboxServer(0, self.directory.name)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.directory.cleanup()
        self.environment.stop()

    def call(self, path, data=None, cookie='', origin='https://classroom.example', extra_headers=None):
        headers = {'Host': 'classroom.example', 'X-Sandbox-Request': '1',
                   'Origin': origin, 'Cookie': cookie}
        headers.update(extra_headers or {})
        with closing(HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)) as connection:
            connection.request('POST' if data is not None else 'GET', path,
                               None if data is None else json.dumps(data), headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()

    def signup(self, name):
        status, headers, body = self.call('/api/signup', dict(
            username=name, password='classroom-test-2026'))
        self.assertEqual(status, 200, body)
        self.assertIn('Secure', headers['Set-Cookie'])
        return headers['Set-Cookie'].split(';', 1)[0]

    def test_auth_busy_does_not_spend_user_attempts_or_change_security_limits(self):
        data=dict(username='queuefixture',password='queue-fixture-2026')
        self.server.auth_slots.acquire();self.server.auth_slots.acquire()
        try:
            for _ in range(12):
                code,headers,body=self.call('/api/signup',data)
                self.assertEqual(code,429);self.assertEqual(headers['Retry-After'],'5');self.assertEqual(json.loads(body)['code'],'AUTH_BUSY')
        finally:self.server.auth_slots.release();self.server.auth_slots.release()
        self.assertEqual(self.call('/api/signup',data)[0],200)
        for _ in range(9):self.assertEqual(self.call('/api/login',dict(data,password='wrong-password'),)[0],401)
        self.assertEqual(self.call('/api/login',data)[0],429)

    def test_research_is_authenticated_validated_read_only_and_secret_free(self):
        self.assertEqual(self.call('/api/research?symbol=AAPL')[0],401)
        cookie=self.signup('research_fixture')
        self.server.research.fred_key='private-fred-fixture'
        with patch.object(self.server.research,'collect') as collect:
            status,_,body=self.call('/api/research?symbol=AAPL',cookie=cookie)
            self.assertEqual(status,200,body);self.assertNotIn(b'private-fred-fixture',body);collect.assert_not_called()
            self.assertEqual(self.call('/api/research?symbol=NOPE',cookie=cookie)[0],400)

    def test_research_preferences_are_authenticated_boolean_and_account_scoped(self):
        self.assertEqual(self.call('/api/research/preferences',dict(enabled=True))[0],401)
        alice=self.signup('signalalice');bob=self.signup('signalbob')
        self.assertEqual(self.call('/api/research/preferences',dict(enabled=True),cookie=alice)[0],200)
        self.assertEqual(self.call('/api/research/preferences',dict(enabled=1),cookie=alice)[0],400)
        self.assertEqual(self.call('/api/research/preferences',dict(enabled=True,user_id=1),cookie=alice)[0],400)
        for cookie,enabled in [(alice,True),(bob,False)]:
            data=json.loads(self.call('/api/research?symbol=005930',cookie=cookie)[2]);self.assertEqual(data['signal_preferences']['enabled'],enabled)

    def test_compute_busy_does_not_consume_actual_replay_attempts(self):
        cookie=self.signup('compute_fixture')
        self.assertEqual(self.call('/api/state',cookie=cookie)[0],200)
        self.server.replay_slot.acquire()
        try:
            for _ in range(8):
                code,headers,body=self.call('/api/paper/draft-replay',dict(draft={}),cookie=cookie)
                self.assertEqual(code,429);self.assertEqual(json.loads(body)['code'],'COMPUTE_BUSY');self.assertEqual(headers['Retry-After'],'3')
        finally:self.server.replay_slot.release()
        # Once admitted, validation runs rather than a falsely exhausted 4/min budget.
        self.assertEqual(self.call('/api/paper/draft-replay',dict(draft={}),cookie=cookie)[0],400)

    def test_rule_diagnostic_is_authenticated_rate_limited_and_does_not_change_portfolio(self):
        self.assertEqual(self.call('/api/push/test',dict(scenario='rule-flow'))[0],401)
        cookie=self.signup('diagnostic_owner');other=self.signup('diagnostic_other')
        before=json.loads(self.call('/api/state',cookie=cookie)[2])
        self.assertEqual(self.call('/api/push/test',dict(scenario='rule-flow'),cookie=cookie)[0],400)
        with patch.object(self.server.push,'state',return_value=dict(subscribed=True)),patch.object(self.server.push,'queue',return_value=1) as queue:
            status,_,body=self.call('/api/push/test',dict(scenario='rule-flow'),cookie=cookie)
            self.assertEqual(status,200,body)
            report=json.loads(body)
            self.assertEqual(report['events'],2);self.assertEqual(report['queued'],2)
            self.assertEqual(queue.call_count,2)
            self.assertTrue(all(c.kwargs['kind']=='test' for c in queue.call_args_list))
            self.assertEqual(self.call('/api/push/test',dict(scenario='rule-flow'),cookie=cookie)[0],429)
        after=json.loads(self.call('/api/state',cookie=cookie)[2])
        for key in ('holdings','rules','alerts','paper'):self.assertEqual(after[key],before[key])
        self.assertTrue(after['rule_diagnostic']['synthetic'])
        self.assertIsNone(json.loads(self.call('/api/state',cookie=other)[2])['rule_diagnostic'])

    def test_app_opens_are_authenticated_owned_and_deduplicated(self):
        from uuid import uuid4
        event=dict(id=str(uuid4()),user_id=999,username='forged')
        self.assertEqual(self.call('/api/app-open',event)[0],401)
        cookie=self.signup('open_owner');other=self.signup('open_other')
        self.assertEqual(self.call('/api/app-open',event,cookie=cookie,origin='https://evil.example')[0],403)
        for _ in range(2):self.assertEqual(self.call('/api/app-open',event,cookie=cookie)[0],200)
        self.assertEqual(self.call('/api/app-open',dict(id='invalid'),cookie=cookie)[0],400)
        self.assertEqual(self.call('/api/app-open',event,cookie=other)[0],200)
        with closing(self.server.accounts.connect()) as db:
            rows=db.execute('SELECT user_id,count(*) FROM app_opens GROUP BY user_id ORDER BY user_id').fetchall()
            self.assertEqual([tuple(row) for row in rows],[(1,1),(2,1)])
        # Polling and push subscription checks must not count as visits.
        self.call('/api/session',cookie=cookie);self.call('/api/state',cookie=cookie)
        with closing(self.server.accounts.connect()) as db:self.assertEqual(db.execute('SELECT count(*) FROM app_opens').fetchone()[0],2)

    def test_rule_feedback_requires_auth_origin_and_owned_rule(self):
        from uuid import uuid4
        from test_trade_rules import trade_params
        payload=dict(id=str(uuid4()),rule_id=1,symbol='005930',rating='good',feature_request='차트 위젯')
        self.assertEqual(self.call('/api/rule-feedback',payload)[0],401)
        owner=self.signup('feedback_owner');other=self.signup('feedback_other')
        user=self.server.accounts.session(owner.split('=',1)[1]);app=self.server.portfolio(user['id'])
        app.save_symbols([dict(symbol='005930')]);payload['rule_id']=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        self.assertEqual(self.call('/api/rule-feedback',payload,cookie=other)[0],400)
        self.assertEqual(self.call('/api/rule-feedback',payload,cookie=owner,origin='https://evil.example')[0],403)
        for _ in range(2):self.assertEqual(self.call('/api/rule-feedback',payload,cookie=owner)[0],200)
        with closing(app.db()) as db:self.assertEqual(db.execute('SELECT count(*) FROM rule_feedback').fetchone()[0],1)

    def test_presentation_progress_cannot_use_another_accounts_run_or_fake_event(self):
        import presentation
        from types import SimpleNamespace
        from test_trade_rules import trade_params
        from test_signals import bars
        self.assertEqual(self.call('/api/paper/presentation',dict(action='start'))[0],401)
        cookie=self.signup('presenter');other=self.signup('audience')
        user=self.server.accounts.session(cookie.split('=',1)[1])
        app=self.server.portfolio(user['id']);app.save_symbols([dict(symbol='005930')])
        rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        app.market=SimpleNamespace(daily_history=lambda symbol:bars([100]*25+[90,120],'2026-12-04'))
        result=presentation.prepare(app,rule,'005930',4);run=result['presentation']['id']
        self.server.accounts.save_setting('presentation-'+str(user['id']),result)
        self.assertEqual(self.call('/api/paper/presentation',dict(action='report',run=run),cookie=other)[0],400)
        self.assertEqual(self.call('/api/paper/presentation',dict(action='signal',run=run,events=['fake']),cookie=cookie)[0],400)
        self.assertEqual(self.call('/api/paper/presentation',dict(action='signal',run=run,events=result['presentation']['selected_event_ids']),cookie=cookie)[0],200)
        status,_,body=self.call('/api/paper/presentation',dict(action='report',run=run),cookie=cookie)
        self.assertEqual(status,200,body);self.assertEqual(json.loads(body)['total'],len(result['events']))
        self.assertEqual(app.paper.state(rule)['event_total'],0)

    def test_rule_and_template_trash_are_recoverable_and_account_scoped(self):
        from test_trade_rules import trade_params
        self.assertEqual(self.call('/api/paper/delete',dict(id=1))[0],401)
        alice=self.signup('library_alice');bob=self.signup('library_bob')
        user=self.server.accounts.session(alice.split('=',1)[1]);app=self.server.portfolio(user['id'])
        app.save_symbols([dict(symbol='005930')])
        rule=app.paper.start(dict(model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        template=app.paper.save_template(dict(name='내 예시',params=trade_params()))
        self.assertEqual(self.call('/api/paper/delete',dict(id=rule),cookie=bob)[0],400)
        self.assertEqual(self.call('/api/paper/templates/delete',dict(id=template['id']),cookie=bob)[0],400)
        self.assertEqual(self.call('/api/paper/delete',dict(id=rule),cookie=alice)[0],200)
        state=json.loads(self.call('/api/state',cookie=alice)[2])
        self.assertIsNone(state['paper']['strategy']);self.assertEqual(state['paper']['trash'][0]['id'],rule)
        self.assertEqual(self.call('/api/paper/restore',dict(id=rule),cookie=bob)[0],400)
        self.assertEqual(self.call('/api/paper/restore',dict(id=rule),cookie=alice)[0],200)
        self.assertFalse(app.paper.state(rule)['strategy']['active_slot'])
        self.assertEqual(self.call('/api/paper/templates/delete',dict(id='trend'),cookie=alice)[0],200)
        self.assertEqual(self.call('/api/paper/templates/delete',dict(id=template['id']),cookie=alice)[0],200)
        self.assertEqual(app.paper.templates(),[])
        self.assertEqual(self.call('/api/paper/templates/restore',dict(id=template['id']),cookie=alice)[0],200)
        self.assertEqual(len(app.paper.templates()),1)

    def test_social_tracking_queries_preserve_routes_and_access_controls(self):
        baseline = self.call('/')
        for query in ('utm_source=ig&utm_medium=social&utm_content=link_in_bio',
                      'fbclid=InstagramClickId', 'utm_source=ig&fbclid=' + 'x' * 500):
            with self.subTest(query=query):
                status, headers, body = self.call('/?' + query)
                self.assertEqual(status, 200)
                self.assertEqual(body, baseline[2])
                self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
                self.assertEqual(headers['Content-Security-Policy'], baseline[1]['Content-Security-Policy'])
        self.assertEqual(self.call('/manifest.webmanifest?v=2')[0], 200)
        self.assertEqual(self.call('/api/session?utm_source=ig')[0], 200)
        self.assertEqual(self.call('/api/state?fbclid=test')[0], 401)
        self.assertEqual(self.call('/missing?utm_source=ig')[0], 404)
        self.assertEqual(self.call('/?utm_source=ig', extra_headers={'Host': 'evil.example'})[0], 403)

    def test_chart_requires_auth_and_reads_only_shared_daily_storage(self):
        from shared_market import SharedMarket
        self.assertEqual(self.call('/api/chart',dict(symbol='005930'))[0],401)
        cookie=self.signup('chartreader')
        shared=object.__new__(SharedMarket);shared.name='Stored fixture'
        self.server.market=shared
        rows=[dict(day='2026-11-30',price='100',high='110',volume='100'),dict(day='2026-12-01',price='105',high='115',volume='120')]
        with patch.object(SharedMarket,'daily_history',return_value=rows) as history:
            code,_,body=self.call('/api/chart',dict(symbol='005930'),cookie)
            self.assertEqual(code,200,body);data=json.loads(body)
            self.assertEqual(data['interval'],'1d');self.assertEqual(data['series'][-1]['price'],'105')
            history.assert_called_once_with('005930')
            self.assertEqual(self.call('/api/chart',dict(symbol='UNSUPPORTED'),cookie)[0],400)
            self.assertEqual(self.call('/api/holdings',dict(rows=[dict(symbol='005930')]),cookie)[0],200)
            self.assertEqual(self.call('/api/rules',dict(symbol='005930',kind='above',value='100'),cookie)[0],200)
            self.assertEqual(len(json.loads(self.call('/api/chart',dict(symbol='005930'),cookie)[2])['lines']),1)
            other=self.signup('otherchart')
            private=json.loads(self.call('/api/chart',dict(symbol='005930',user_id=1),other)[2])
            self.assertEqual(private['lines'],[]);self.assertEqual(private['events'],[])

    def test_batch_route_uses_only_authenticated_holdings(self):
        alice, bob = self.signup('batchalice'), self.signup('batchbob')
        self.assertEqual(self.call('/api/holdings',dict(rows=[dict(symbol='005930'),dict(symbol='006400')]),alice)[0],200)
        request=dict(symbols=['005930','006400'],kind='below',value='100000')
        self.assertEqual(self.call('/api/rules/batch',request,bob)[0],400)
        self.assertEqual(self.call('/api/rules/batch',request)[0],401)
        code,_,body=self.call('/api/rules/batch',request,alice)
        self.assertEqual(code,200,body)
        self.assertEqual(len(json.loads(body)['created']),2)
        self.assertEqual(len(json.loads(self.call('/api/rules/batch',request,alice)[2])['skipped']),2)
        self.assertEqual(json.loads(self.call('/api/state',cookie=bob)[2])['rules'],[])

    def test_paper_routes_are_account_scoped_and_one_active_only(self):
        from test_paper import request
        alice,bob=self.signup('paperalice'),self.signup('paperbob')
        self.call('/api/holdings',dict(rows=[dict(symbol='005930')]),alice)
        self.assertEqual(self.call('/api/paper/start',request())[0],401)
        self.assertEqual(self.call('/api/paper/start',request(),bob)[0],400)
        self.assertEqual(self.call('/api/paper/start',request(),alice,'https://evil.example')[0],403)
        code,_,body=self.call('/api/paper/start',request(),alice)
        self.assertEqual(code,200,body)
        strategy_id=json.loads(body)['id']
        self.assertEqual(self.call('/api/paper/start',request(),alice)[0],400)
        self.assertIsNone(json.loads(self.call('/api/state',cookie=bob)[2])['paper']['strategy'])
        self.assertEqual(self.call('/api/paper/state',dict(id=strategy_id),bob)[0],400)
        self.assertEqual(self.call('/api/paper/stop',dict(id=strategy_id),bob)[0],400)
        self.assertEqual(self.call('/api/paper/stop',dict(id=strategy_id),alice)[0],200)
        self.assertEqual(self.call('/api/paper/start',request(),alice)[0],200)

    def test_rule_update_auth_origin_and_account_scope(self):
        from test_trade_rules import trade_params
        alice,bob=self.signup('updatealice'),self.signup('updatebob')
        self.call('/api/holdings',dict(rows=[dict(symbol='005930')]),alice)
        code,_,body=self.call('/api/paper/start',dict(model='trade_rule',params=trade_params(),symbols=['005930']),alice)
        self.assertEqual(code,200)
        data=dict(id=json.loads(body)['id'],revision=0,settings=dict(name='updated',params=trade_params()),sync_simulations=False)
        self.assertEqual(self.call('/api/paper/update',data)[0],401)
        self.assertEqual(self.call('/api/paper/update',data,alice,'https://evil.example')[0],403)
        self.assertEqual(self.call('/api/paper/update',data,bob)[0],400)
        self.assertEqual(self.call('/api/paper/update',data,alice)[0],200)
        self.assertEqual(self.call('/api/paper/update',data,alice)[0],400)

    def test_rearm_route_is_account_scoped_and_retry_safe(self):
        alice, bob = self.signup('alice'), self.signup('bob')
        self.call('/api/holdings', dict(rows=[dict(symbol='005930')]), alice)
        self.assertEqual(self.call('/api/rules', dict(symbol='005930', kind='above', value='100'), alice)[0], 200)
        rule_id = json.loads(self.call('/api/state', cookie=alice)[2])['rules'][0]['id']
        self.call('/api/cancel', dict(id=rule_id), alice)
        self.assertEqual(self.call('/api/rules/rearm', dict(id=rule_id), bob)[0], 400)
        self.assertEqual(self.call('/api/rules/rearm', dict(id=rule_id), alice, 'https://evil.example')[0], 403)
        first = self.call('/api/rules/rearm', dict(id=rule_id), alice)
        again = self.call('/api/rules/rearm', dict(id=rule_id), alice)
        self.assertEqual(first[0], 200)
        self.assertEqual(json.loads(first[2]), json.loads(again[2]))
        self.assertEqual(len(json.loads(self.call('/api/state', cookie=alice)[2])['rules']), 2)

    def test_session_isolation_and_csrf(self):
        self.assertEqual(self.call('/api/state')[0], 401)
        alice = self.signup('alice')
        bob = self.signup('bob')
        holding = dict(rows=[dict(symbol='005930', average='75000')])
        self.assertEqual(self.call('/api/holdings', holding, alice, 'https://evil.example')[0], 403)
        self.assertEqual(self.call('/api/holdings', holding, alice)[0], 200)
        self.assertEqual(self.call('/api/holdings', dict(rows=[dict(symbol='QQQ')]), alice)[0], 400)
        rule = dict(symbol='005930', kind='above', value='80000')
        self.assertEqual(self.call('/api/rules', rule, alice)[0], 200)
        self.assertEqual(self.call('/api/rules', rule, bob)[0], 400)
        self.call('/api/cancel', dict(id=1), bob)
        status, headers, body = self.call('/api/state', cookie=alice)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['rules'][0]['enabled'], 1)
        self.assertNotIn(b'fake-server', body)
        self.assertEqual(json.loads(self.call('/api/state', cookie=bob)[2])['holdings'], [])
        self.assertEqual(self.call('/api/logout', {}, alice)[0], 200)
        self.assertEqual(self.call('/api/state', cookie=alice)[0], 401)

    def test_renewal_and_weekly_report_require_own_valid_session(self):
        alice, bob = self.signup('alice'), self.signup('bob')
        self.call('/api/holdings', dict(rows=[dict(symbol='005930')]), alice)
        self.assertEqual(self.call('/api/session/renew', {}, alice, 'https://evil.example')[0], 403)
        code, headers, _ = self.call('/api/session/renew', {}, alice)
        self.assertEqual(code, 200)
        self.assertIn('Max-Age=604800', headers['Set-Cookie'])
        self.assertEqual(headers['Set-Cookie'].split(';', 1)[0], alice)
        self.assertEqual(json.loads(self.call('/api/weekly-report', {}, alice)[2])['holdings'], 1)
        self.assertEqual(json.loads(self.call('/api/weekly-report', {}, bob)[2])['holdings'], 0)
        self.assertGreater(json.loads(self.call('/api/session', cookie=alice)[2])['expires'], 0)
        self.call('/api/logout', {}, alice)
        self.assertEqual(self.call('/api/session/renew', {}, alice)[0], 401)
        self.assertEqual(self.call('/api/weekly-report', {}, alice)[0], 401)

    def test_signup_needs_only_credentials_and_keeps_validation(self):
        cookie = self.signup('publicsignup')
        self.assertEqual(json.loads(self.call('/api/session', cookie=cookie)[2])['username'], 'publicsignup')
        self.assertEqual(self.call('/api/signup', dict(username='publicsignup', password='classroom-test-2026'))[0], 400)
        self.assertEqual(self.call('/api/signup', dict(username='shortpass', password='123'))[0], 400)
        self.assertEqual(self.call('/api/signup', dict(username='!', password='classroom-test-2026'))[0], 400)
        self.assertEqual(self.call('/api/login', dict(username='publicsignup', password='wrong-password'))[0], 401)
        self.assertEqual(self.call('/api/login', dict(username='publicsignup', password='classroom-test-2026'))[0], 200)
        self.assertEqual(self.call('/api/state')[0], 401)

    def test_public_signup_login_and_market_limits(self):
        cookie = self.signup('alice')
        with patch.object(self.server.market, 'quote') as quote:
            for _ in range(6):
                self.assertEqual(self.call('/api/check', {}, cookie)[0], 200)
            self.assertEqual(self.call('/api/check', {}, cookie)[0], 429)
            quote.assert_not_called()
        for _ in range(10):
            self.assertEqual(self.call('/api/login', dict(username='missing', password='test-password'))[0], 401)
        self.assertEqual(self.call('/api/login', dict(username='missing', password='test-password'))[0], 429)
        self.assertEqual(self.call('/api/holdings', [], cookie)[0], 400)

    def test_catalog_cached_reads_and_preview_never_fetch_upstream(self):
        status, _, catalog = self.call('/api/catalog')
        self.assertEqual(status, 200)
        catalog = json.loads(catalog)
        self.assertEqual(catalog['total'], 100)
        self.assertEqual(sum(stock['region'] == 'KR' for stock in catalog['stocks']), 50)
        cookie = self.signup('cachedreader')
        self.call('/api/holdings', dict(rows=[dict(symbol='NVDA')]), cookie)
        self.call('/api/rules', dict(symbol='NVDA', kind='above', value='1000'), cookie)
        with patch.object(self.server.market.provider, 'quote') as quote, \
                patch.object(self.server.market.provider, 'history') as history:
            self.assertEqual(self.call('/api/check', {}, cookie)[0], 200)
            self.assertEqual(self.call('/api/state', cookie=cookie)[0], 200)
            self.assertEqual(self.call('/api/rule-preview', dict(symbol='NVDA', kind='above', value='1000', source='market'), cookie)[0], 400)
            quote.assert_not_called()
            history.assert_not_called()

    def test_validation_history_is_authenticated_and_scoped_to_own_account(self):
        alice,bob=self.signup('alice'),self.signup('bob')
        self.call('/api/holdings',dict(rows=[dict(symbol='005930')]),alice)
        with patch.object(self.server.market,'history',return_value=[('2026-11-26','100')]):
            status,_,body=self.call('/api/rule-preview',dict(symbol='005930',kind='above',value='90',source='market'),alice)
        self.assertEqual(status,200,body)
        row_id=json.loads(body)['validation_id']
        self.assertEqual(self.call('/api/validations',{})[0],401)
        self.assertEqual(self.call('/api/validations',{},alice,origin='https://evil.example')[0],403)
        self.assertEqual(json.loads(self.call('/api/validations',{},alice)[2])['total'],1)
        self.assertEqual(json.loads(self.call('/api/validations',{},bob)[2])['total'],0)
        self.assertEqual(self.call('/api/validations/detail',dict(id=row_id),bob)[0],400)
        self.assertEqual(self.call('/api/validations/detail',dict(id=row_id),alice)[0],200)

    def test_indicator_configuration_is_scoped_and_cache_reads_never_fetch_upstream(self):
        alice, bob = self.signup('alice'), self.signup('bob')
        self.call('/api/holdings', dict(rows=[dict(symbol='005930')]), alice)
        config = dict(join='all', conditions=[dict(metric='rsi', op='le', value=30)])
        self.assertEqual(self.call('/api/rules', dict(symbol='005930',kind='indicators',config=config), bob)[0], 400)
        self.assertEqual(self.call('/api/rules', dict(symbol='005930',kind='indicators',config=config), alice)[0], 200)
        state = json.loads(self.call('/api/state',cookie=alice)[2])
        self.assertEqual(state['rules'][0]['config'], config)
        with patch.object(self.server.market.provider,'quote') as quote, patch.object(self.server.market.provider,'history') as history:
            self.assertEqual(self.call('/api/indicator-state',dict(symbol='005930'),alice)[0],200)
            self.assertEqual(self.call('/api/indicator-state',dict(symbol='005930'),bob)[0],400)
            self.assertEqual(self.call('/api/indicator-preview',dict(symbol='005930',config=config),alice)[0],400)
            quote.assert_not_called(); history.assert_not_called()
        config['conditions'][0]['value'] = float('nan')
        self.assertEqual(self.call('/api/rules',dict(symbol='005930',kind='indicators',config=config),alice)[0],400)

    def test_persisted_daily_snapshot_reconciles_once_without_upstream_fetch(self):
        import time
        cookie = self.signup('alice')
        self.call('/api/holdings',dict(rows=[dict(symbol='005930')]),cookie)
        now = time.time()
        config = dict(join='all',conditions=[dict(metric='rsi',op='le',value=30)])
        with patch('server.time.time',return_value=now-3600):
            self.assertEqual(self.call('/api/rules',dict(symbol='005930',kind='indicators',config=config),cookie)[0],200)
        snapshot = dict(price='100',rsi=28,as_of=now-60,received_at=now,source='kis',day='fixture')
        with patch.object(self.server.market,'indicator_snapshot',return_value=dict(snapshot=snapshot)), \
                patch.object(self.server.market.provider,'quote') as quote:
            self.server.reconcile_daily(now=now)
            self.server.reconcile_daily(now=now+60)
            quote.assert_not_called()
        state = json.loads(self.call('/api/state',cookie=cookie)[2])
        self.assertEqual(len(state['alerts']),1)
        self.assertEqual(state['alerts'][0]['details']['snapshot']['rsi'],28)

    def test_ocr_assets_are_streamed_and_only_allowlisted_files_are_served(self):
        status, headers, body = self.call('/assets/ocr/6.0.1/tesseract-core-lstm.wasm')
        self.assertEqual(status, 200)
        self.assertEqual(body[:4], b'\0asm')
        self.assertEqual(headers['Cross-Origin-Resource-Policy'], 'same-origin')
        self.assertIn('max-age=', headers['Cache-Control'])
        self.assertEqual(self.call('/assets/ocr/6.0.1/../../server.py')[0], 404)

    def test_shared_quote_is_applied_to_each_accounts_own_rule(self):
        import time
        cookies = [self.signup(name) for name in ('alice', 'bob')]
        for cookie, threshold in zip(cookies, ('100', '200')):
            self.assertEqual(self.call('/api/holdings', dict(rows=[dict(symbol='NVDA')]), cookie)[0], 200)
            self.assertEqual(self.call('/api/rules', dict(symbol='NVDA', kind='above', value=threshold), cookie)[0], 200)
        stamp = time.time()
        quote = dict(price='150', timestamp=stamp, received_at=stamp, eligible=True)
        with patch.object(self.server.market.provider, 'quote') as upstream:
            self.server.apply_market_quote('NVDA', quote)
            self.server.apply_market_quote('NVDA', quote)
            upstream.assert_not_called()
        states = [json.loads(self.call('/api/state', cookie=cookie)[2]) for cookie in cookies]
        self.assertEqual(len(states[0]['alerts']), 1)
        self.assertEqual(len(states[1]['alerts']), 0)
        self.assertEqual(states[1]['rules'][0]['enabled'], 1)

    def test_ai_correction_requires_consent_auth_and_is_limited_without_saving(self):
        cookie = self.signup('aifixture')
        self.assertEqual(self.call('/api/capture-quota')[0], 401)
        quota_code, _, quota_body = self.call('/api/capture-quota', cookie=cookie)
        self.assertEqual(quota_code, 200)
        self.assertEqual(json.loads(quota_body)['remaining'], 3)
        self.assertNotIn(b'GEMINI_API_KEY', quota_body)
        data = dict(fragments=['AMD'])
        consent = {'X-AI-Consent': 'gemini-names-v1'}
        self.assertEqual(self.call('/api/capture-ai', data)[0], 401)
        self.assertEqual(self.call('/api/capture-ai', data, cookie)[0], 400)
        self.assertEqual(self.call('/api/capture-ai', data, cookie, 'https://evil.example', consent)[0], 403)
        self.assertEqual(self.call('/api/capture-ai', data, cookie, extra_headers=consent)[0], 503)
        result = dict(matches=[dict(index=0, symbol='AMD', certainty='clear')])
        with patch.object(self.server.vision, 'enabled', True), patch.object(self.server.vision, 'generate', return_value=result) as generate:
            self.assertEqual(self.call('/api/capture-ai', dict(fragments=['123456원']), cookie, extra_headers=consent)[0], 400)
            code, _, body = self.call('/api/capture-ai', data, cookie, extra_headers=consent)
            self.assertEqual(code, 200, body)
            self.assertEqual(json.loads(body)['rows'][0]['symbol'], 'AMD')
            for _ in range(2):
                self.assertEqual(self.call('/api/capture-ai', data, cookie, extra_headers=consent)[0], 200)
            self.assertEqual(self.call('/api/capture-ai', data, cookie, extra_headers=consent)[0], 429)
            self.assertEqual(generate.call_count, 3)
        state = json.loads(self.call('/api/state', cookie=cookie)[2])
        self.assertEqual(state['capture_ai']['remaining'], 0)
        self.assertEqual(json.loads(self.call('/api/capture-quota', cookie=cookie)[2])['remaining'], 0)
        self.assertEqual(state['holdings'], [])

    def test_direct_image_requires_new_consent_and_auth_without_writing_holdings(self):
        from test_capture_image import payload
        cookie=self.signup('imagefixture');data=payload();consent={'X-AI-Consent':'gemini-stock-image-v1'}
        self.assertEqual(self.call('/api/capture-image',data)[0],401)
        self.assertEqual(self.call('/api/capture-image',data,cookie)[0],400)
        self.assertEqual(self.call('/api/capture-image',data,cookie,extra_headers={'X-AI-Consent':'gemini-names-v1'})[0],400)
        self.assertEqual(self.call('/api/capture-image',data,cookie,'https://evil.example',consent)[0],403)
        self.assertEqual(self.call('/api/capture-image',data,cookie,extra_headers=consent)[0],503)
        with patch.object(self.server.vision,'enabled',True),patch.object(self.server.vision,'generate_image',return_value=dict(names_only=True,matches=[dict(name='AMD',symbol='AMD',certainty='clear')])):
            self.assertEqual(self.call('/api/capture-image',dict(data,names_only_confirmed=False),cookie,extra_headers=consent)[0],400)
            code,_,body=self.call('/api/capture-image',data,cookie,extra_headers=consent)
            self.assertEqual(code,200,body);self.assertEqual(json.loads(body)['rows'],[dict(symbol='AMD',name='AMD')])
        state=json.loads(self.call('/api/state',cookie=cookie)[2]);self.assertEqual(state['holdings'],[]);self.assertEqual(state['capture_ai']['remaining'],2)

    def test_busy_image_upload_drains_body_without_provider_or_quota_use(self):
        from test_capture_image import payload
        cookie=self.signup('busy_image_fixture');data=payload();consent={'X-AI-Consent':'gemini-stock-image-v1'}
        self.server.vision.slot.acquire()
        try:
            with patch.object(self.server.vision,'enabled',True),patch.object(self.server.vision,'analyze_image') as analyze:
                code,headers,body=self.call('/api/capture-image',data,cookie,extra_headers=consent)
                self.assertEqual(code,429);self.assertEqual(json.loads(body)['code'],'AI_BUSY');self.assertEqual(headers['Retry-After'],'3');analyze.assert_not_called()
        finally:self.server.vision.slot.release()
        state=json.loads(self.call('/api/capture-quota',cookie=cookie)[2]);self.assertEqual(state['remaining'],3)

    def test_html_headers_and_no_secret_file_routes(self):
        status, headers, body = self.call('/')
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertIn('sha256-', headers['Content-Security-Policy'])
        self.assertIn("img-src 'self' blob:", headers['Content-Security-Policy'])
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
        self.assertIn('max-age=', headers['Strict-Transport-Security'])
        self.assertNotIn(b'fake-server', body)
        self.assertEqual(self.call('/app/data/accounts.sqlite3')[0], 404)
        self.assertEqual(self.call('/.env')[0], 404)

    def test_hosted_container_requires_explicit_https_origin(self):
        with patch.dict(os.environ, {'SANDBOX_HOSTED': '1', 'SANDBOX_PUBLIC_ORIGIN': '', 'RENDER_EXTERNAL_URL': ''}):
            with self.assertRaises(ValueError):
                SandboxServer(0, self.directory.name)


if __name__ == '__main__':
    unittest.main()
