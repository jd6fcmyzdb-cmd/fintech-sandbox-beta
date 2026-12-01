from contextlib import closing
from datetime import datetime
from io import StringIO
from unittest.mock import patch, Mock
import unittest
import subprocess
import sys
from pathlib import Path

import test_push
from server import SandboxServer
from workers import Worker


class WorkerTests(unittest.TestCase):
    def test_concurrent_cold_calendar_initialization_in_fresh_process(self):
        source = """
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
sys.path.insert(0, 'app')
from market_schedule import schedule
stamp = datetime.fromisoformat('2026-11-27T01:00:00+00:00').timestamp()
with ThreadPoolExecutor(12) as pool:
    rows = list(pool.map(lambda _: schedule('005930', stamp), range(36)))
assert all(row['state'] == 'open' for row in rows)
"""
        result = subprocess.run([sys.executable,'-W','ignore','-c',source], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stderr[-2000:])

    def test_exception_does_not_end_worker_or_print_private_message(self):
        worker = Worker('fixture', Mock(side_effect=[RuntimeError('secret-url'), None]), 1)
        with patch('sys.stdout', new_callable=StringIO) as log:
            worker.cycle()
            self.assertEqual(worker.failures, 1)
            worker.cycle()
        self.assertNotIn('secret-url', log.getvalue())
        self.assertEqual(worker.failures, 0)
        self.assertGreater(worker.last_success, 0)

    def test_stalled_dead_and_persistently_failing_worker_are_unhealthy(self):
        worker = Worker('fixture', lambda: None, 1)
        with patch.object(worker.thread, 'is_alive', return_value=True):
            self.assertTrue(worker.state()['healthy'])
            worker.progress -= 301
            self.assertFalse(worker.state()['healthy'])
            worker.progress += 301
            worker.success_progress -= 301
            self.assertFalse(worker.state()['healthy'])
        self.assertFalse(worker.state()['healthy'])


class ReconcileTests(unittest.TestCase):
    setUp = test_push.PushTests.setUp
    tearDown = test_push.PushTests.tearDown
    jobs = test_push.PushTests.jobs

    def test_paper_cycle_recovers_committed_signal_and_fills_after_restart_once(self):
        import json
        from paper import session_bounds, PUSH_BASE
        from market_schedule import calendar
        from test_paper import request
        server=SandboxServer(0,self.directory.name)
        self.addCleanup(server.server_close)
        app=server.portfolio(self.user['id'])
        app.save_holdings([dict(symbol='005930')])
        close,_=session_bounds('005930','2026-11-30')
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE push_subscriptions SET created=?',(close-10000,))
        with patch('server.time.time',return_value=close-1000):
            app.paper.start(request())
        def snapshot(day,rsi):
            stamp,_=session_bounds('005930',day)
            return dict(day=day,rsi=rsi,price='100000',source='yahoo',as_of=stamp,received_at=stamp+1800)
        def cache_snapshot(target,snap):
            with closing(target.accounts.connect()) as db,db:
                db.execute('UPDATE market_symbols SET indicator_snapshot=? WHERE symbol=?',(json.dumps(snap),'005930'))
        first=snapshot('2026-11-30',20)
        cache_snapshot(server,first)
        with patch('server.time.time',return_value=close+1800),patch.object(server,'queue_alerts'):
            server.apply_market_quote('005930',dict(event='daily',snapshot=first))
        self.assertEqual(app.paper.state()['event_total'],1)
        self.assertEqual(self.jobs(),[])  # Crash after DB commit, before outbox enqueue.
        restarted=SandboxServer(0,self.directory.name)
        self.addCleanup(restarted.server_close)
        with patch('server.time.time',return_value=close+1900),patch.object(restarted.push,'send',return_value='accepted'):
            restarted.reconcile_daily(close+1900)
            restarted.reconcile_daily(close+1960)
            restarted.push.deliver()
        self.assertEqual(len(self.jobs()),1)
        self.assertEqual(self.jobs()[0]['status'],'accepted')
        cal=calendar('KR',2026)
        def quote(day,price):
            opening=cal.session_open(day).timestamp()
            return dict(price=price,timestamp=opening+60,received_at=opening+300,eligible=True,source='yahoo')
        buy=quote('2026-12-01','100000')
        with closing(restarted.accounts.connect()) as db,db:
            db.execute('UPDATE market_symbols SET price=?,timestamp=?,received_at=?,eligible=1,error=? WHERE symbol=?',
                (buy['price'],buy['timestamp'],buy['received_at'],'','005930'))
        with patch('server.time.time',return_value=buy['received_at']),patch.object(restarted.push,'send',return_value='accepted'):
            restarted.reconcile_daily(buy['received_at'])
            restarted.reconcile_daily(buy['received_at']+60)
            restarted.push.deliver()
        second=snapshot('2026-12-01',80)
        cache_snapshot(restarted,second)
        with patch('server.time.time',return_value=second['received_at']),patch.object(restarted.push,'send',return_value='accepted'):
            restarted.apply_market_quote('005930',dict(event='daily',snapshot=second))
            restarted.push.deliver()
        again=SandboxServer(0,self.directory.name)
        self.addCleanup(again.server_close)
        sell=quote('2026-12-02','110000')
        with patch('server.time.time',return_value=sell['received_at']),patch.object(again.push,'send',return_value='accepted'):
            again.apply_market_quote('005930',sell)
            again.apply_market_quote('005930',sell)
            again.push.deliver()
        state=again.portfolio(self.user['id']).paper.state()
        self.assertEqual([e['kind'] for e in state['events']],['fill_sell','signal_sell','fill_buy','signal_buy'])
        self.assertEqual(state['positions'][0]['quantity'],'0')
        self.assertGreater(float(state['currencies']['KRW']['return_pct']),0)
        jobs=self.jobs()
        self.assertEqual(len(jobs),4)
        self.assertTrue(all(job['status']=='accepted' and job['alert_id']>PUSH_BASE for job in jobs))
        self.assertTrue(all(json.loads(job['payload'])['url']=='/#strategy/'+str(state['strategy']['id']) for job in jobs))

    def test_committed_alert_and_quote_recover_after_interruption_without_upstream_or_duplicate(self):
        server = SandboxServer(0, self.directory.name)
        self.addCleanup(server.server_close)
        app = server.portfolio(self.user['id'])
        app.save_holdings([dict(symbol='005930')])
        now = datetime.fromisoformat('2026-11-27T01:00:00+00:00').timestamp()
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE push_subscriptions SET created=?', (now-120,))
        with patch('server.time.time', return_value=now-60):
            app.save_rule(dict(symbol='005930',kind='above',value='100'))
        quote = dict(price='110',timestamp=now-30,received_at=now,eligible=True)
        with patch('server.time.time', return_value=now):
            app.evaluate('005930',quote)  # Simulate a crash before queue_alerts.
        self.assertEqual(self.jobs(), [])
        with patch('server.time.time', return_value=now), patch('shared_market.time.time',return_value=now), \
                patch.object(server.market.provider,'quote') as upstream:
            server.reconcile_daily(now)
            server.reconcile_daily(now+60)
            self.assertEqual(len(self.jobs()),1)
            with patch('server.time.time', return_value=now-60):
                app.save_rule(dict(symbol='005930',kind='above',value='200'))
            with closing(self.accounts.connect()) as db, db:
                db.execute("UPDATE market_symbols SET price='220',timestamp=?,received_at=?,eligible=1 WHERE symbol='005930'", (now-10,now))
            server.reconcile_daily(now+120)
            server.reconcile_daily(now+180)
            upstream.assert_not_called()
        self.assertEqual(len(app.state()['alerts']),2)
        self.assertEqual(len(self.jobs()),2)

    def test_one_broken_account_does_not_block_another(self):
        server = SandboxServer(0, self.directory.name)
        self.addCleanup(server.server_close)
        self.accounts.authenticate('bob', 'only-for-tests-2026', True)
        with patch.object(server,'reconcile_user', side_effect=[ValueError('fixture'),None]) as reconcile, patch('sys.stdout'):
            server.reconcile_daily()
        self.assertEqual(reconcile.call_count,2)
