from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from paper import Paper, decision, session_bounds, validate


def request(**changes):
    return dict(dict(symbols=['005930'],model='rsi',params=dict(buy=30,sell=70),
        krw_budget='1000000',usd_budget='1000',fee_bps='10',slippage_bps='5'),**changes)


class PaperTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app=App(Path(self.directory.name)/'account.sqlite3')
        self.app.save_holdings([dict(symbol='005930'),dict(symbol='AAPL')])
        self.paper=self.app.paper
        self.close,self.expires=session_bounds('005930','2026-11-30')
        with patch('paper.time.time',return_value=self.close-10000):
            self.id=self.paper.start(request(symbols=['005930','AAPL']))['id']

    def snapshot(self,day='2026-11-30',rsi=20):
        close,_=session_bounds('005930',day)
        return dict(day=day,rsi=rsi,price='100',source='yahoo',as_of=close-1800,received_at=close+1800)

    def quote(self,price,observed=None,**changes):
        stamp=self.close+19*3600 if observed is None else observed
        q=dict(price=str(price),timestamp=stamp,received_at=stamp+300,eligible=True,source='yahoo')
        q.update(changes)
        self.paper.quote('005930',q,now=stamp+300)

    def test_signal_then_later_quote_fills_round_trip_at_observed_price_once(self):
        snap=self.snapshot()
        self.paper.daily('005930',snap,[],now=self.close+1800)
        self.paper.daily('005930',snap,[],now=self.close+1900)
        self.assertEqual(self.paper.state()['event_total'],1)
        self.assertEqual(self.paper.state()['events'][0]['observed'],self.close)
        self.quote(100,observed=self.close)
        self.assertEqual(self.paper.state()['event_total'],1)  # Same signal bar cannot fill.
        self.quote(100)
        self.quote(100)
        state=self.paper.state()
        self.assertEqual([e['kind'] for e in state['events']],['fill_buy','signal_buy'])
        p=next(p for p in state['positions'] if p['symbol']=='005930')
        qty=Decimal('1000000')/Decimal('100')
        self.assertEqual(Decimal(p['quantity']),qty)
        self.assertEqual(Decimal(p['return_pct']),0)
        self.assertEqual(state['events'][0]['details']['fee'],'0')
        self.assertEqual(state['events'][0]['details']['execution_price'],'100')
        second=self.snapshot('2026-12-01',80)
        close2,_=session_bounds('005930','2026-12-01')
        self.paper.daily('005930',second,[],now=close2+1800)
        self.quote(110,observed=close2+19*3600)
        state=self.paper.state()
        self.assertEqual(state['event_total'],4)
        fill=state['events'][0]['details']
        expected=qty*Decimal('110')
        self.assertEqual(Decimal(fill['cash_after']),expected)
        self.assertEqual(Decimal(fill['realized_pnl']),expected-1000000)
        self.assertEqual(Decimal(fill['trade_return_pct']),(expected/1000000-1)*100)
        self.assertEqual(set(state['currencies']),{'KRW','USD'})
        self.assertEqual(state['currencies']['USD']['return_pct'],'0')
        restored=Paper(self.app.database).state()
        self.assertEqual(restored['events'],state['events'])

    def test_expiry_without_quotes_is_persistent_idempotent_and_never_fills(self):
        self.paper.daily('005930',self.snapshot(),[],now=self.close+1800)
        self.assertEqual(self.paper.expire_pending(self.expires),0)
        self.assertEqual(self.paper.expire_pending(self.expires+1),1)
        self.assertEqual(Paper(self.app.database).expire_pending(self.expires+2),0)
        state=self.paper.state(self.id)
        self.assertEqual(state['progress'],dict(signal_buy=1,expired=1))
        p=next(p for p in state['positions'] if p['symbol']=='005930')
        self.assertIsNone(p['pending']);self.assertEqual(Decimal(p['cash']),1000000)
        self.assertEqual(Decimal(p['quantity']),0)
        self.assertEqual(state['events'][0]['observed'],self.expires)

    def test_old_settings_do_not_charge_future_trades_and_history_is_preserved(self):
        import json
        with closing(self.app.db()) as db,db:
            config=json.loads(db.execute('SELECT config FROM paper_strategies WHERE id=?',(self.id,)).fetchone()[0])
            config.update(fee_bps='10',slippage_bps='5')
            db.execute('UPDATE paper_strategies SET config=? WHERE id=?',(json.dumps(config),self.id))
            old=dict(execution_price='100.05',fee='999',fee_bps='10',slippage_bps='5',note='historical record')
            self.paper.event(db,self.id,'AAPL','fill_buy',self.close-10000,old,self.close-10000)
        self.paper.daily('005930',self.snapshot(),[],now=self.close+1800)
        self.quote(100)
        state=Paper(self.app.database).state(self.id)
        self.assertEqual(state['events'][-1]['details'],old)
        self.assertEqual(state['events'][0]['details']['execution_price'],'100')
        self.assertEqual(state['events'][0]['details']['fee'],'0')
        self.assertEqual(state['events'][0]['details']['cost_model'],'none')
        self.assertEqual(validate(request(fee_bps='99',slippage_bps='99'))['fee_bps'],'0')
        with self.assertRaises(ValueError):
            self.paper.start(request(symbols=['005930','AAPL'],name='duplicate without costs'))

    def test_incomplete_preregistration_stale_and_missing_data_never_trade(self):
        for snap,now in [(self.snapshot(),self.close+1799),(self.snapshot('2026-11-27'),self.close+1800),
                         (self.snapshot(),self.expires+1)]:
            self.paper.daily('005930',snap,[],now=now)
        self.paper.daily('005930',self.snapshot(rsi=None),[],now=self.close+1800)
        self.assertEqual(self.paper.state()['event_total'],0)
        self.paper.daily('005930',self.snapshot(),[],now=self.close+1800)
        self.quote(100,eligible=False)
        self.quote(100,received_at=self.close+19*3600-1)
        self.assertEqual(self.paper.state()['event_total'],1)
        self.quote(100)
        self.assertEqual(self.paper.state()['event_total'],2)

    def test_expiration_stop_history_and_duplicate_registration_concurrency(self):
        self.paper.daily('005930',self.snapshot(),[],now=self.close+1800)
        self.quote(100,observed=self.expires+1)
        self.assertEqual(self.paper.state()['events'][0]['kind'],'expired')
        self.assertEqual(self.paper.state()['positions'][0]['quantity'],'0')
        with self.assertRaises(ValueError):self.paper.start(request(symbols=['005930','AAPL']))
        self.paper.stop(self.id)
        def start(_):
            try:return self.paper.start(request())
            except ValueError:return None
        with ThreadPoolExecutor(4) as pool:results=list(pool.map(start,range(4)))
        self.assertEqual(sum(r is not None for r in results),1)
        old=self.paper.state(self.id)
        self.assertIsNone(old['strategy']['active_slot'])
        self.assertEqual(old['events'][0]['kind'],'stop')
        self.assertEqual(len(self.paper.state()['history']),2)
        with self.assertRaises(ValueError):self.paper.stop(self.id)
        self.assertEqual(len(self.paper.notifications(now=self.close+1800)),1)

    def test_validation_atomicity_account_scope_and_pagination(self):
        self.paper.stop(self.id)
        for bad in [request(symbols=['005930','NVDA']),request(symbols=['AAPL','aapl']),
                    request(params=dict(buy=80,sell=30)),request(krw_budget='NaN'),
                    request(model='ma_cross',params=dict(fast=2.5,slow=20))]:
            with self.assertRaises(ValueError):self.paper.start(bad)
        self.assertEqual(len(self.paper.state()['history']),1)
        other=App(Path(self.directory.name)/'other.sqlite3')
        with self.assertRaises(ValueError):other.paper.state(self.id)
        with self.assertRaises(ValueError):other.paper.stop(self.id)
        with closing(self.app.db()) as db,db:
            for i in range(205):self.paper.event(db,self.id,'005930','expired',self.close,dict(note='fixture'),self.close+i)
        state=self.paper.state(self.id)
        older=self.paper.state(self.id,state['next_before'])
        last=self.paper.state(self.id,older['next_before'])
        ids=[e['id'] for page in (state,older,last) for e in page['events']]
        self.assertEqual(len(ids),206)
        self.assertEqual(len(set(ids)),206)
        self.assertIsNone(last['next_before'])

    def test_multiple_strategies_have_separate_positions_signals_and_stops(self):
        with patch('paper.time.time',return_value=self.close-9000):
            second=self.paper.start(request(name='다른 매도 기준',params=dict(buy=40,sell=80)))['id']
        self.assertEqual(self.paper.state()['active_count'],2)
        self.assertEqual(set(self.paper.symbols()),{'005930','AAPL'})
        self.paper.daily('005930',self.snapshot(),[],now=self.close+1800)
        self.quote(100)
        self.assertEqual(self.paper.state(self.id)['event_total'],2)
        self.assertEqual(self.paper.state(second)['event_total'],2)
        self.assertEqual(self.paper.state(self.id)['positions'][0]['quantity'],self.paper.state(second)['positions'][0]['quantity'])
        close2,_=session_bounds('005930','2026-12-01')
        self.paper.daily('005930',self.snapshot('2026-12-01',75),[],now=close2+1800)
        self.quote(110,observed=close2+19*3600)
        first=self.paper.state(self.id);other=self.paper.state(second)
        self.assertEqual(first['positions'][0]['quantity'],'0')
        self.assertGreater(Decimal(other['positions'][0]['quantity']),0)
        self.assertEqual(first['event_total'],4)
        self.assertEqual(other['event_total'],2)
        self.paper.stop(self.id)
        self.assertEqual(self.paper.state()['active_count'],1)
        self.assertEqual(self.paper.state()['strategy']['id'],second)
        self.assertEqual(self.paper.state(second)['positions'],other['positions'])

    def test_active_limit_is_atomic_and_name_cannot_bypass_duplicates(self):
        with self.assertRaises(ValueError):
            self.paper.start(request(symbols=['AAPL','005930'],name='이름만 다름',fee_bps='10.00'))
        def start(i):
            try:return self.paper.start(request(params=dict(buy=i,sell=70)))
            except ValueError:return None
        with ThreadPoolExecutor(8) as pool:result=list(pool.map(start,range(1,14)))
        self.assertEqual(sum(r is not None for r in result),5)
        self.assertEqual(self.paper.state()['active_count'],6)
        self.paper.stop(self.id)
        self.paper.start(request(params=dict(buy=29,sell=70)))
        self.assertEqual(self.paper.state()['active_count'],6)

    def test_legacy_active_slot_migrates_without_losing_positions_or_history(self):
        self.paper.daily('005930',self.snapshot(),[],now=self.close+1800)
        self.quote(100)
        before=self.paper.state()
        with closing(self.app.db()) as db,db:
            db.execute('UPDATE paper_strategies SET active_slot=1,enabled=0 WHERE id=?',(self.id,))
            db.execute('ALTER TABLE paper_strategies DROP COLUMN enabled')
        upgraded=Paper(self.app.database)
        after=upgraded.state()
        self.assertEqual(after['active_count'],1)
        self.assertEqual(after['positions'],before['positions'])
        self.assertEqual(after['events'],before['events'])
        upgraded.start(request(params=dict(buy=20,sell=80)))
        self.assertEqual(upgraded.state()['active_count'],2)
        upgraded.stop(self.id)
        self.assertIsNone(upgraded.state(self.id)['strategy']['active_slot'])

    def test_recent_outbox_is_not_truncated_at_one_hundred_events(self):
        now=self.close+1800
        with closing(self.app.db()) as db,db:
            for i in range(301):self.paper.event(db,self.id,'005930','signal_buy',self.close,{},now)
            self.paper.event(db,self.id,'005930','signal_buy',self.close,{},now-901)
        self.assertEqual(len(self.paper.notifications(now=now)),301)

    def test_sma_crossings_use_only_past_completed_bars(self):
        bars=[dict(day=f'2026-11-{i+1:02d}',price=p) for i,p in enumerate([10,10,9,15])]
        config=validate(request(model='ma_cross',params=dict(fast=2,slow=3)))
        buy,sell,values=decision(config,dict(day='2026-11-04'),bars+[dict(day='2026-11-05',price=1)])
        self.assertTrue(buy);self.assertFalse(sell)
        self.assertEqual(values['fast'],12)
        price_config=validate(request(model='price_ma',params=dict(period=3)))
        self.assertTrue(decision(price_config,dict(day='2026-11-04'),bars)[0])
        bars[-1]['price']=5
        self.assertFalse(decision(price_config,dict(day='2026-11-04'),bars)[0])
        self.assertIsNone(decision(config,dict(day='2026-11-03'),bars[:3])[0])


if __name__=='__main__':unittest.main()
