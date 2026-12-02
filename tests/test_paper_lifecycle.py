"""Synthetic lifecycle fixtures: these are not claims of live market fills."""
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from paper import session_bounds
from market_schedule import calendar
from catalog import BY_SYMBOL


class AllModelLifecycleTests(unittest.TestCase):
    def test_three_models_two_markets_round_trip_and_restart(self):
        models=[('rsi',dict(buy=30,sell=70)),('ma_cross',dict(fast=2,slow=3)),('price_ma',dict(period=3))]
        for symbol in ('005930','AAPL'):
            for model,params in models:
                with self.subTest(symbol=symbol,model=model),tempfile.TemporaryDirectory() as directory:
                    path=Path(directory)/'account.sqlite3'
                    app=App(path);app.save_holdings([dict(symbol=symbol)])
                    close,_=session_bounds(symbol,'2026-11-30')
                    with patch('paper.time.time',return_value=close-10000):
                        sid=app.paper.start(dict(symbols=[symbol],model=model,params=params,krw_budget='1000000',usd_budget='1000'))['id']
                    bars=[dict(day=day,price=str(price)) for day,price in zip(
                        ['2026-11-24','2026-11-25','2026-11-27','2026-11-30'],[10,10,9,15])]
                    app.paper.daily(symbol,dict(day='2026-11-30',rsi=20,received_at=close+1800),bars,now=close+1800)
                    pending=app.paper.state(sid)
                    self.assertEqual(pending['progress'],{'signal_buy':1})
                    cal=calendar(BY_SYMBOL[symbol]['region'],2026)
                    opening=cal.session_open('2026-12-01').timestamp()
                    self.assertEqual(pending['positions'][0]['next_session_open'],opening)
                    quote=dict(price='100',timestamp=opening,received_at=opening+300,eligible=True,source='synthetic-test')
                    app.paper.quote(symbol,quote,now=opening+300)
                    # Re-open storage before the sell: no in-memory-only position or counters.
                    app=App(path)
                    close2,_=session_bounds(symbol,'2026-12-01')
                    app.paper.daily(symbol,dict(day='2026-12-01',rsi=80,received_at=close2+1800),bars+[dict(day='2026-12-01',price='1')],now=close2+1800)
                    opening2=cal.session_open('2026-12-02').timestamp()
                    sell=dict(price='110',timestamp=opening2,received_at=opening2+300,eligible=True,source='synthetic-test')
                    app.paper.quote(symbol,sell,now=opening2+300)
                    app.paper.quote(symbol,sell,now=opening2+300)
                    state=App(path).paper.state(sid)
                    self.assertEqual(state['progress'],dict(signal_buy=1,fill_buy=1,signal_sell=1,fill_sell=1))
                    self.assertEqual([e['kind'] for e in state['events']],['fill_sell','signal_sell','fill_buy','signal_buy'])
                    for fill,signal in [(state['events'][0],state['events'][1]),(state['events'][2],state['events'][3])]:
                        self.assertEqual(fill['details']['signal_id'],signal['id'])
                        self.assertGreater(fill['observed'],signal['observed'])
                    initial=Decimal('1000000' if symbol=='005930' else '1000')
                    self.assertEqual(Decimal(state['events'][0]['details']['realized_pnl']),initial/10)
                    self.assertEqual(Decimal(state['events'][0]['details']['trade_return_pct']),10)
                    position=state['positions'][0]
                    self.assertEqual(Decimal(position['cash']),initial*Decimal('1.1'))
                    self.assertEqual(Decimal(position['quantity']),0)
                    self.assertEqual(Decimal(position['return_pct']),10)
                    self.assertIsNone(position['pending'])
                    # Counters describe the full strategy history, even on an older event page.
                    self.assertEqual(app.paper.state(sid,before=state['events'][2]['id'])['progress'],state['progress'])


if __name__=='__main__':unittest.main()
