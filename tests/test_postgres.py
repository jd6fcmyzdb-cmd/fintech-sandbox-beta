"""Integration checks against a disposable local PostgreSQL 17 database.

Set TEST_DATABASE_URL to the local database named fintech_test. Never use a
hosted/production URL: these tests reset the app tables in their fixture DB.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from accounts import Accounts
from database import Database
from push import Push
from server import App, SandboxServer
from shared_market import SharedMarket
from test_push import encode
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'), 'Local PostgreSQL fixture not configured')
class PostgresTests(unittest.TestCase):
    def setUp(self):
        self.url = os.environ['TEST_DATABASE_URL']
        details = conninfo_to_dict(self.url)
        if details.get('host') not in ('127.0.0.1', 'localhost', '::1') or details.get('dbname') != 'fintech_test':
            raise RuntimeError('Tests require a disposable local database named fintech_test.')
        with psycopg.connect(self.url, autocommit=True) as connection:
            tables = connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' "
                "AND tablename ~ '^fintech_(accounts|user_[1-9][0-9]*)_'").fetchall()
            for (name,) in tables:
                connection.execute(sql.SQL('DROP TABLE {} CASCADE').format(sql.Identifier('public', name)))
        self.directory = tempfile.TemporaryDirectory()
        self.accounts = Accounts(self.directory.name, self.url)
        self.addCleanup(self.directory.cleanup)

    def app(self, user_id):
        path = Path(self.directory.name) / f'portfolio-{user_id}.sqlite3'
        return App(path, market=type('Market', (), {'source': 'yahoo'})(),
                   database=Database(path, f'fintech_user_{user_id}', self.url))

    def test_trade_rule_group_and_owned_simulator_copy_are_persistent(self):
        from test_trade_rules import trade_params
        _,token=self.accounts.authenticate('traderule','postgres-fixture-only',True)
        app=self.app(self.accounts.session(token)['id'])
        app.save_symbols([dict(symbol=s) for s in ['005930','000660']])
        rule=app.paper.start(dict(name='두 종목 한 룰',model='trade_rule',params=trade_params(),symbols=['005930']))['id']
        def clone(_):
            try:return app.paper.simulate_rule(dict(id=rule))['id']
            except ValueError:return None
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(clone,range(2)))
        self.assertEqual(sum(r is not None for r in results),1)
        restored=self.app(self.accounts.session(token)['id'])
        state=restored.paper.state(next(r for r in results if r is not None))
        self.assertEqual(state['strategy']['config']['source_rule_id'],rule)
        self.assertEqual(state['strategy']['config']['params'],restored.paper.state(rule)['strategy']['config']['params'])
        self.assertEqual(state['active_rule_count'],1);self.assertEqual(state['active_simulation_count'],1)
        self.assertEqual(len(state['positions']),1)
        result=app.save_rule_batch(dict(symbols=['005930','000660'],kind='above',value='100'))
        rows=restored.state()['rules'];self.assertEqual(rows[0]['group_id'],rows[1]['group_id'])
        restored.cancel_rule_batch(dict(ids=[r['id'] for r in result['created']]))
        self.assertTrue(all(not r['enabled'] for r in restored.state()['rules']))

    def test_private_templates_and_percent_threshold_state_persist(self):
        from test_trade_rules import trade_params
        _,token=self.accounts.authenticate('privatefixture','postgres-fixture-only',True)
        user=self.accounts.session(token);app=self.app(user['id']);app.save_symbols([dict(symbol='005930')])
        params=trade_params();params['sell']['rsi']['enabled']=False
        params['sell']['returns']=dict(enabled=True,take_profit=10,stop_loss=5,profit_enabled=True,loss_enabled=True)
        template=app.paper.save_template(dict(name='개인 기준',params=params))
        rule=app.paper.start(dict(model='trade_rule',params=params,symbols=['005930'],reference_average='100'))['id']
        stamp=time.time()+1
        app.paper.quote('005930',dict(price='110',timestamp=stamp,received_at=stamp,eligible=True),now=stamp)
        restored=self.app(user['id'])
        self.assertEqual(restored.paper.templates()[0]['id'],template['id'])
        restored.paper.quote('005930',dict(price='111',timestamp=stamp+1,received_at=stamp+1,eligible=True),now=stamp+1)
        self.assertEqual(restored.paper.state(rule)['event_total'],1)
        _,other_token=self.accounts.authenticate('otherfixture','postgres-fixture-only',True)
        self.assertEqual(self.app(self.accounts.session(other_token)['id']).paper.templates(),[])

    def test_batch_registration_is_atomic_and_deduplicated_across_instances(self):
        _, token = self.accounts.authenticate('batchfixture','postgres-fixture-only',True)
        user_id = self.accounts.session(token)['id']
        first, second = self.app(user_id), self.app(user_id)
        first.save_holdings([dict(symbol='005930',average='100000'),dict(symbol='AAPL',average='200'),dict(symbol='MSFT')])
        with self.assertRaises(ValueError):
            first.save_rule_batch(dict(symbols=['005930','MSFT'],kind='stop',value='7'))
        self.assertEqual(first.state()['rules'],[])
        request = dict(symbols=['005930','AAPL'],kind='stop',value='7')
        with ThreadPoolExecutor(4) as pool:
            results=list(pool.map(lambda i:(first if i%2 else second).save_rule_batch(request),range(4)))
        self.assertEqual(sum(len(r['created']) for r in results),2)
        self.assertEqual({r['symbol']:float(r['threshold']) for r in first.state()['rules']},{'005930':93000,'AAPL':186})

    def test_paper_strategy_serialization_fills_and_restart(self):
        from test_paper import request
        from paper import session_bounds
        _,token=self.accounts.authenticate('paperfixture','postgres-fixture-only',True)
        user_id=self.accounts.session(token)['id']
        first,second=self.app(user_id),self.app(user_id)
        first.save_holdings([dict(symbol='005930'),dict(symbol='AAPL')])
        close,_=session_bounds('005930','2026-11-30')
        def start(_):
            try:return first.paper.start(request(symbols=['005930','AAPL']))
            except ValueError:return None
        with patch('paper.time.time',return_value=close-10000),ThreadPoolExecutor(4) as pool:
            results=list(pool.map(start,range(4)))
        self.assertEqual(sum(r is not None for r in results),1)
        snap=dict(day='2026-11-30',rsi=20,price='100',source='yahoo',as_of=close,received_at=close+1800)
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i:(first if i%2 else second).paper.daily('005930',snap,[],now=close+1800),range(4)))
        stamp=close+19*3600
        quote=dict(price='100',timestamp=stamp,received_at=stamp+300,eligible=True,source='yahoo')
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i:(first if i%2 else second).paper.quote('005930',quote,now=stamp+300),range(4)))
        state=self.app(user_id).paper.state()
        self.assertEqual([e['kind'] for e in state['events']],['fill_buy','signal_buy'])
        self.assertEqual(set(state['currencies']),{'KRW','USD'})
        second.paper.stop(state['strategy']['id'])
        self.assertIsNone(first.paper.state()['strategy']['active_slot'])
        self.assertEqual(first.paper.state()['event_total'],3)

    def test_multiple_paper_strategies_migrate_legacy_and_enforce_limit_concurrently(self):
        from test_paper import request
        _,token=self.accounts.authenticate('multi_fixture','postgres-fixture-only',True)
        user_id=self.accounts.session(token)['id']
        first=self.app(user_id)
        first.save_holdings([dict(symbol='005930')])
        legacy=first.paper.start(request())['id']
        with closing(first.db()) as db,db:
            db.execute('UPDATE paper_strategies SET active_slot=1,enabled=0 WHERE id=?',(legacy,))
            db.execute('ALTER TABLE paper_strategies DROP COLUMN enabled')
        second=self.app(user_id)
        self.assertEqual(second.paper.state()['active_count'],1)
        self.assertEqual(second.paper.state()['strategy']['id'],legacy)
        def start(i):
            try:return (first if i%2 else second).paper.start(request(params=dict(buy=i,sell=70)))
            except ValueError:return None
        with ThreadPoolExecutor(8) as pool:result=list(pool.map(start,range(1,13)))
        self.assertEqual(sum(r is not None for r in result),5)
        self.assertEqual(first.paper.state()['active_count'],6)
        second.paper.stop(legacy)
        self.assertEqual(first.paper.state()['active_count'],5)
        self.assertEqual(first.paper.state(legacy)['positions'][0]['cash'],'1000000')

    def test_push_lease_and_endpoint_recovery_across_instances(self):
        from threading import Event
        _, token = self.accounts.authenticate('pushfixture', 'postgres-fixture-only', True)
        user = dict(self.accounts.session(token))
        first = Push(self.accounts, auto_subject='https://fixture.example')
        second = Push(Accounts(self.directory.name, self.url), auto_subject='https://fixture.example')
        key = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        subscription = dict(endpoint='https://fcm.googleapis.com/fcm/send/fixture-recovery', keys=dict(p256dh=encode(key),auth=encode(os.urandom(16))))
        first.register(user['id'], token, subscription)
        first.queue(user, 1, time.time(), 'Fixture', 'Fixture')
        entered, release = Event(), Event()
        def send(*args):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('Fixture timed out')
            return 'pending'
        with patch.object(first,'send',side_effect=send), patch.object(second,'send') as duplicate, ThreadPoolExecutor(2) as pool:
            task = pool.submit(first.deliver)
            try:
                self.assertTrue(entered.wait(5))
                second.deliver()
                duplicate.assert_not_called()
            finally:
                release.set()
            task.result()
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE push_jobs SET due=0')
        with patch.object(second,'send',return_value='expired'):
            second.deliver()
        first.register(user['id'],token,subscription,automatic=True)
        self.assertTrue(first.state(user['id'],token)['recovery_required'])
        first.register(user['id'],token,subscription)
        first.queue(user,2,time.time(),'Fixture','Fixture')
        with patch.object(second,'send',return_value='accepted'):
            second.deliver()
        self.assertEqual(first.alert_states(user['id'],[1,2]), {'1':{'failed':1},'2':{'accepted':1}})

    def test_ai_daily_quota_is_persistent_and_atomic_across_instances(self):
        from capture_ai import CaptureAI, CaptureLimit
        _, token = self.accounts.authenticate('aifixture', 'postgres-fixture-only', True)
        user = self.accounts.session(token)['id']
        first = CaptureAI(self.accounts)
        second = CaptureAI(Accounts(self.directory.name, self.url))
        now = 1795503599.0  # Fixed synthetic quota day.
        def reserve(index):
            try:
                (first if index % 2 else second).reserve(user, now)
                return 1
            except CaptureLimit:
                return 0
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(pool.map(reserve, range(12))), 3)
        self.assertEqual(second.state(user, now)['remaining'], 0)
        self.assertEqual(second.state(user, now+86400)['remaining'], 3)

    def test_symbol_only_cleanup_and_legacy_payload_on_postgres(self):
        app = self.app(1)
        app.save_holdings([dict(symbol='AMD',average='123',quantity='11')])
        app.save_rule(dict(symbol='AMD',kind='profit',value='10'))
        app.clear_holding_financials()
        app.save_symbols([dict(symbol='AMD',average='999',quantity='99'),dict(symbol='005930')])
        restarted = self.app(1)
        rows = restarted.state()['holdings']
        self.assertEqual(len(rows),2)
        self.assertTrue(all(row['average'] is None and row['quantity'] is None for row in rows))
        rule = restarted.state()['rules'][0]
        self.assertEqual(rule['kind'],'above')
        self.assertEqual(rule['threshold'],'135.3')

    def test_schema_creation_is_not_required_and_tables_have_rls(self):
        with closing(self.accounts.connect()) as db:
            user = db.execute('SELECT current_user').fetchone()[0]
            tables = db.execute("SELECT tablename,tableowner,rowsecurity FROM pg_tables "
                                "WHERE schemaname='public' AND tablename LIKE 'fintech_accounts_%'").fetchall()
            self.assertTrue(tables)
            self.assertTrue(all(row['tableowner'] == user and row['rowsecurity'] for row in tables))
            self.assertFalse(db.execute("SELECT 1 FROM pg_namespace WHERE nspname='fintech_accounts'").fetchone())
            # Fixed SQL string literals must not be interpreted as identifiers.
            self.assertEqual(db.execute("SELECT 'users' AS label").fetchone()['label'], 'users')

    def test_custom_signal_alerts_are_atomic_and_persist_without_virtual_positions(self):
        from test_signals import settings, bars
        from paper import session_bounds
        first,second=self.app(1),self.app(1)
        first.save_symbols([dict(symbol='005930')])
        close,_=session_bounds('005930','2026-11-30')
        with patch('paper.time.time',return_value=close-10000):
            first.paper.start(dict(symbols=['005930'],model='signals',params=settings()))
        snapshot=dict(day='2026-11-30',price='110',received_at=close+1800,source='yahoo')
        rows=bars([100]*25+[110])
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda i:(first if i%2 else second).paper.daily('005930',snapshot,rows,now=close+1800),range(8)))
        state=self.app(1).paper.state()
        self.assertEqual(state['event_total'],1)
        self.assertEqual(state['events'][0]['kind'],'signal_buy')
        self.assertEqual(state['positions'][0]['quantity'],'0')
        self.assertEqual(state['positions'][0]['initial'],'0')
        self.assertFalse(state['strategy']['config']['simulate'])

    def test_validation_results_persist_in_own_account_tables(self):
        first,second=self.app(1),self.app(2)
        first.save_holdings([dict(symbol='005930',average='100')])
        with patch.object(first.market.__class__,'history',create=True,return_value=[('2026-11-26','120')]):
            result=first.preview_rule(dict(symbol='005930',kind='profit',value='10',source='market'))
        restarted=self.app(1)
        self.assertEqual(restarted.validation_history()['total'],1)
        self.assertEqual(restarted.validation_detail(result['validation_id'])['summary']['first_day'],'2026-11-26')
        self.assertEqual(second.validation_history()['total'],0)
        with self.assertRaises(ValueError):second.validation_detail(result['validation_id'])

    def test_ai_test_account_repeats_still_respect_atomic_global_cap(self):
        from capture_ai import CaptureAI, CaptureLimit
        _, token = self.accounts.authenticate('85213', 'postgres-fixture-only', True)
        user = self.accounts.session(token)['id']
        with patch.dict(os.environ, {'AI_CAPTURE_TEST_USERNAME': '85213', 'AI_CAPTURE_GLOBAL_DAILY_LIMIT': '3'}):
            instances = [CaptureAI(self.accounts), CaptureAI(Accounts(self.directory.name, self.url))]
        def reserve(index):
            try:
                instances[index % 2].reserve(user, 1795503599.0)
                return 1
            except CaptureLimit:
                return 0
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(pool.map(reserve, range(12))), 3)
        state = instances[1].state(user, 1795503599.0)
        self.assertTrue(state['daily_exempt'])
        self.assertFalse(state['capacity_available'])

    def test_shared_catalog_quote_and_daily_cache_persist_with_restricted_role(self):
        stamp = 1795395600.0  # 2026-11-23 01:00 UTC; fixture observation only.
        feed = Mock()
        feed.name, feed.source = 'Fixture feed', 'yahoo'
        feed.quote.return_value = dict(price='100', timestamp=stamp, received_at=stamp, eligible=True)
        feed.history.return_value = (('2026-11-20', '95'),)
        market = SharedMarket(self.accounts, feed, now=stamp)
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET next_quote=?,next_history=?', (stamp + 100000, stamp + 100000))
            db.execute('UPDATE market_symbols SET next_quote=? WHERE symbol=?', (stamp, '005930'))
        market.step(now=stamp)
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET next_history=? WHERE symbol=?', (stamp, '005930'))
        market.step(now=stamp + 10)
        restarted = SharedMarket(self.accounts, feed, now=stamp + 11)
        self.assertEqual(len(restarted.catalog()), 100)
        self.assertEqual(restarted.quote('005930', now=stamp + 11)['price'], '100')
        with patch('shared_market.time.time', return_value=stamp):
            self.assertEqual(restarted.history('005930'), (('2026-11-20', '95'),))
        feed.quote.assert_called_once()
        feed.history.assert_called_once()

    def test_indicator_config_and_alert_snapshot_persist_with_account_isolation(self):
        market = SharedMarket(self.accounts, type('Feed',(),{'name':'fixture','source':'yahoo'})())
        apps = []
        now = time.time()
        for name, threshold in [('alice',30),('bob',20)]:
            _, token = self.accounts.authenticate(name,'fixture-password-only',signup=True)
            user = self.accounts.session(token)
            path = Path(self.directory.name)/f"portfolio-{user['id']}.sqlite3"
            app = App(path,market=market,database=Database(path,f"fintech_user_{user['id']}",self.url))
            app.save_holdings([dict(symbol='005930')])
            with patch('server.time.time',return_value=now-3600):
                app.save_rule(dict(symbol='005930',kind='indicators',config=dict(join='all',conditions=[dict(metric='rsi',op='le',value=threshold)])))
            apps.append(app)
        snapshot = dict(price='100',rsi=28,as_of=now-60,received_at=now,source='yahoo',day='fixture')
        for app in apps:
            app.evaluate_indicators('005930',snapshot)
        self.assertEqual(len(apps[0].state()['alerts']),1)
        self.assertEqual(len(apps[1].state()['alerts']),0)
        restarted = App(apps[0].path,market=market,database=apps[0].database)
        restarted.evaluate_indicators('005930',snapshot)
        self.assertEqual(len(restarted.state()['alerts']),1)
        self.assertEqual(restarted.state()['alerts'][0]['details']['snapshot']['rsi'],28)

    def test_accounts_and_transactions_survive_new_local_directory(self):
        _, token = self.accounts.authenticate('alice', 'postgres-fixture-only', True)
        with self.assertRaises(ValueError):
            self.accounts.authenticate('alice', 'postgres-fixture-only', True)
        with tempfile.TemporaryDirectory() as replacement:
            restarted = Accounts(replacement, self.url)
            user = restarted.session(token)
            self.assertEqual(user['username'], 'alice')
            self.assertIsNotNone(restarted.authenticate('alice', 'postgres-fixture-only'))
            self.assertIsNone(restarted.authenticate('alice', 'incorrect-password'))
            restarted.logout(token)
            self.assertIsNone(restarted.session(token))
            self.assertFalse(list(Path(replacement).glob('*.sqlite3')))
        with closing(self.accounts.connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM users').fetchone()[0], 1)
            self.assertIsInstance(db.execute('SELECT salt FROM users').fetchone()['salt'], bytes)
        with self.assertRaises(RuntimeError):
            with closing(self.accounts.connect()) as db, db:
                db.execute('INSERT INTO app_settings VALUES(?,?)', ('rollback-check', '{}'))
                raise RuntimeError('Abort transaction')
        self.assertIsNone(self.accounts.setting('rollback-check'))

    def test_portfolios_are_isolated_and_trigger_once_under_concurrency(self):
        alice, bob = self.app(1), self.app(2)
        alice.save_holdings([dict(symbol='005930', average='75000')])
        alice.save_holdings([dict(symbol='005930', average='76000')])
        alice.save_rule(dict(symbol='005930', kind='profit', value='5'))
        self.assertEqual(bob.state()['holdings'], [])
        quote = dict(price='80000', timestamp=time.time(), received_at=time.time())
        with ThreadPoolExecutor(4) as executor:
            list(executor.map(lambda _: alice.evaluate('005930', quote), range(8)))
        restarted = self.app(1)
        self.assertEqual(len(restarted.state()['alerts']), 1)
        self.assertEqual(restarted.state()['rules'][0]['enabled'], 0)
        self.assertEqual(restarted.state()['holdings'][0]['average'], '76000')
        self.assertEqual(bob.state()['alerts'], [])
        with closing(alice.db()) as db, db:
            db.execute('DELETE FROM holdings WHERE symbol=?', ('005930',))
        self.assertEqual(alice.state()['rules'], [])

    def test_rearm_is_atomic_and_preserves_original_alert_in_postgres(self):
        alice, bob = self.app(1), self.app(2)
        alice.save_holdings([dict(symbol='005930')])
        alice.save_rule(dict(symbol='005930', kind='above', value='100'))
        old = alice.state()['rules'][0]['id']
        alice.evaluate('005930', dict(price='110', timestamp=time.time(), received_at=time.time()))
        with ThreadPoolExecutor(4) as pool:
            ids = list(pool.map(lambda _: alice.rearm_rule(old), range(8)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(alice.state()['alerts']), 1)
        self.assertEqual(len(self.app(1).state()['rules']), 2)
        with self.assertRaises(ValueError):
            bob.rearm_rule(old)

    def test_push_keys_subscriptions_queue_and_logout_persist(self):
        _, token = self.accounts.authenticate('alice', 'postgres-fixture-only', True)
        user = dict(self.accounts.session(token))
        with patch.dict(os.environ, {'VAPID_PRIVATE_KEY': '', 'VAPID_SUBJECT': ''}):
            with ThreadPoolExecutor(2) as executor:
                pushes = list(executor.map(lambda _: Push(self.accounts, 'https://classroom.example'), range(2)))
            self.assertEqual(pushes[0].public_key, pushes[1].public_key)
            push = pushes[0]
            with tempfile.TemporaryDirectory() as replacement:
                restarted = Push(Accounts(replacement, self.url), 'https://classroom.example')
                self.assertEqual(restarted.public_key, push.public_key)
                self.assertFalse((Path(replacement) / 'push-config.json').exists())
        key = ec.generate_private_key(ec.SECP256R1()).public_key()
        subscription = dict(endpoint='https://fcm.googleapis.com/fcm/send/postgres-fixture',
                            keys=dict(p256dh=encode(key.public_bytes(serialization.Encoding.X962,
                                                       serialization.PublicFormat.UncompressedPoint)),
                                      auth=encode(os.urandom(16))))
        push.register(user['id'], token, subscription)
        created = time.time()
        alert_id = -time.time_ns()
        for _ in range(2):
            push.queue(user, alert_id, created, 'Fixture alert', 'Synthetic fixture price')
        self.assertEqual(push.state(user['id'], token)['jobs'], {'pending': 1})
        push.queue(user, 100, created, 'Fixture rule', 'Synthetic fixture price')
        self.assertEqual(push.alert_states(user['id'], [100]), {'100': {'pending': 1}})
        self.assertEqual(push.alert_states(user['id']+1, [100]), {})
        with closing(self.accounts.connect()) as db, db:
            db.execute('DELETE FROM push_jobs WHERE alert_id=?', (100,))
        self.assertNotIn(push.private_key, json.dumps(push.state(user['id'], token)))
        with patch.object(push, 'send', return_value='accepted') as send:
            push.deliver()
            push.deliver()
            send.assert_called_once()
        self.assertEqual(push.state(user['id'], token)['jobs'], {'accepted': 1})
        state = push.state(user['id'], token)
        push.confirm_test(user['id'], token, state['last_test']['id'])
        self.assertGreater(push.state(user['id'], token)['last_test']['confirmed_at'], 0)
        self.assertGreater(self.accounts.renew(token), time.time())
        self.assertEqual(push.queue(user, 2**62+1, time.time(), 'Weekly', 'Fixture',
                         session_digest=__import__('hashlib').sha256(token.encode()).digest(),
                         kind='weekly', expires=time.time()+3600), 1)
        self.accounts.save_setting('weekly-fixture', {'alerts': 1})
        self.assertEqual(self.accounts.setting('weekly-fixture'), {'alerts': 1})
        self.accounts.logout(token)
        self.assertEqual(push.state(user['id'], token)['jobs'], {})

    def test_http_restart_preserves_account_rule_and_public_push_key(self):
        environment = dict(DATABASE_URL=self.url, MARKET_PROVIDER='yahoo', SANDBOX_AUTO_PUSH='1',
                           SANDBOX_PUBLIC_ORIGIN='https://classroom.example',
                           VAPID_PRIVATE_KEY='', VAPID_SUBJECT='')

        def request(server, route, data=None, cookie=''):
            with closing(HTTPConnection('127.0.0.1', server.server_port, timeout=10)) as connection:
                connection.request('GET' if data is None else 'POST', route,
                                   None if data is None else json.dumps(data),
                                   dict(Host='classroom.example', Origin='https://classroom.example',
                                        Cookie=cookie, **{'X-Sandbox-Request': '1'}))
                response = connection.getresponse()
                return response.status, dict(response.getheaders()), json.loads(response.read())

        with patch.dict(os.environ, environment):
            for attempt in range(2):
                with tempfile.TemporaryDirectory() as directory:
                    server = SandboxServer(0, directory)
                    thread = threading.Thread(target=server.serve_forever, daemon=True)
                    thread.start()
                    try:
                        self.assertEqual(request(server, '/healthz')[2]['storage'], 'postgresql')
                        if attempt == 0:
                            status, headers, body = request(server, '/api/signup', dict(
                                username='alice', password='postgres-fixture-only'))
                            self.assertEqual(status, 200, body)
                            cookie = headers['Set-Cookie'].split(';')[0]
                            self.assertEqual(request(server, '/api/holdings', dict(rows=[dict(symbol='TSLA')]), cookie)[0], 200)
                            self.assertEqual(request(server, '/api/rules', dict(symbol='TSLA', kind='above', value='400'), cookie)[0], 200)
                        status, _, state = request(server, '/api/state', cookie=cookie)
                        self.assertEqual(status, 200, state)
                        self.assertEqual(state['holdings'][0]['symbol'], 'TSLA')
                        self.assertEqual(len(state['rules']), 1)
                        if attempt == 0:
                            public_key = state['push']['public_key']
                        else:
                            self.assertEqual(state['push']['public_key'], public_key)
                        self.assertFalse(list(Path(directory).glob('*.sqlite3')))
                        server.workers = [Mock(name='fixture-worker')]
                        server.workers[0].state.return_value = dict(healthy=False)
                        self.assertEqual(request(server, '/healthz'), (503, unittest.mock.ANY, {'ok': False}))
                        server.workers = []
                        with patch.object(server.accounts.database, 'health', side_effect=psycopg.OperationalError('private-detail')):
                            self.assertEqual(request(server, '/healthz'), (503, unittest.mock.ANY, {'ok': False}))
                    finally:
                        server.shutdown()
                        server.server_close()
                        thread.join()


if __name__ == '__main__':
    unittest.main()
