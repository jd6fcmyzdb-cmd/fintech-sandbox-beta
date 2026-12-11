from contextlib import closing
from copy import deepcopy
from datetime import date, timedelta, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import json
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App
from rule_replay import replay, portfolio_path
from test_trade_rules import trade_params
from test_signals import bars
import signals

class ReplayTests(unittest.TestCase):
    def test_buy_hold_same_window_drawdown_and_excess_are_not_alpha(self):
        from rule_replay import portfolio_path,buy_hold_path
        points=[dict(day=str(i),price=str(p)) for i,p in enumerate([100,120,60,150])]
        result=portfolio_path(points,[],'USD');c=result['comparison']
        self.assertEqual(Decimal(c['buy_hold_return_pct']),50);self.assertEqual(Decimal(c['buy_hold_max_drawdown_pct']),-50)
        self.assertEqual(Decimal(c['strategy_return_pct']),0);self.assertEqual(Decimal(c['excess_return_pp']),-50)
        self.assertEqual(c['start'],'0');self.assertEqual(c['end'],'3');self.assertFalse(c['dividends'])
        self.assertEqual(Decimal(result['points'][1]['buy_hold']['return_pct']),20)
        self.assertIsNone(buy_hold_path([],'KRW')['summary'])
        with self.assertRaises(ValueError):buy_hold_path([dict(day='0',price='0')],'KRW')

    def test_virtual_assets_follow_signals_with_no_duplicate_buys_or_empty_sells(self):
        points=[dict(day=str(i),price=str(p)) for i,p in enumerate([100,110,120,90])]
        events=[dict(day=str(i),kind=k,id=str(i)) for i,k in enumerate(['signal_buy','signal_buy','signal_sell','signal_sell'])]
        result=portfolio_path(points,events,'KRW')
        accounts=[p['account'] for p in result['points']]
        self.assertEqual([Decimal(a['equity']) for a in accounts],list(map(Decimal,['1000000','1100000','1200000','1200000'])))
        self.assertEqual([a['trades'] for a in accounts],[1,1,2,2])
        self.assertEqual(Decimal(accounts[-1]['return_pct']),Decimal(20))
        self.assertIn('추가 매수 생략',result['events'][1]['account']['action'])
        self.assertEqual(Decimal(accounts[-1]['quantity']),0)
        usd=portfolio_path(points,events,'USD');self.assertEqual(Decimal(usd['points'][-1]['account']['equity']),1200)
        conflict=portfolio_path(points,[dict(day='0',kind='signal_buy'),dict(day='0',kind='signal_sell')],'KRW')
        self.assertTrue(all(Decimal(p['account']['equity'])==1000000 for p in conflict['points']))
        self.assertEqual(conflict['points'][-1]['account']['trades'],0)
        loss=portfolio_path(points,[dict(day='0',kind='signal_buy'),dict(day='3',kind='signal_sell')],'KRW')
        self.assertEqual(Decimal(loss['points'][-1]['account']['return_pct']),-10)

    def test_saved_rule_only_no_lookahead_and_no_record_mutations(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'a.sqlite3');app.save_symbols([dict(symbol='005930')])
            params=trade_params()
            rule=app.paper.start(dict(name='검증',model='trade_rule',params=params,symbols=['005930']))['id']
            rows=bars([100]*25+[90,120,90,125],'2026-12-04')
            app.market=SimpleNamespace(daily_history=lambda symbol:rows)
            before=app.paper.state(rule)
            result=replay(app,rule,today=date(2026,12,5))
            expected=[]
            for i,row in enumerate(rows):
                buy,sell,_=signals.trade_decision(signals.validate_trade(params),dict(day=row['day']),rows[:i+1])
                if buy:expected.append((row['day'],'signal_buy'))
                if sell:expected.append((row['day'],'signal_sell'))
            self.assertEqual([(e['day'],e['kind']) for e in result['events']],expected)
            self.assertTrue(result['partial']);self.assertGreater(result['warmup_missing'],0)
            self.assertEqual(app.paper.state(rule),before)
            prefix=deepcopy(rows[:-1]);app.market.daily_history=lambda symbol:prefix
            earlier=replay(app,rule,today=date(2026,12,5))
            self.assertEqual(earlier['events'],[e for e in result['events'] if e['day']<=prefix[-1]['day']])
            with self.assertRaises(ValueError):replay(app,rule,symbol='AAPL')
            other=App(Path(directory)/'other.sqlite3');other.market=app.market
            with self.assertRaises(ValueError):replay(other,rule)

    def test_return_band_crossing_warmup_and_actual_records_are_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'a.sqlite3');app.save_symbols([dict(symbol='005930')])
            params=trade_params();params['sell']['rsi']['enabled']=False
            params['sell']['returns']=dict(enabled=True,take_profit=10,stop_loss=5,profit_enabled=True,loss_enabled=True)
            rule=app.paper.start(dict(model='trade_rule',params=params,symbols=['005930'],reference_average='100'))['id']
            rows=bars([100]*25+[110,111,100,95,94],'2026-12-04')
            app.market=SimpleNamespace(daily_history=lambda symbol:rows)
            result=replay(app,rule,today=date(2026,12,5))
            sells=[e for e in result['events'] if e['kind']=='signal_sell']
            self.assertEqual([e['price'] for e in sells],['110','95'])
            stamp=datetime(2026,12,4,15,30,tzinfo=ZoneInfo('Asia/Seoul')).timestamp()
            with closing(app.db()) as db,db:
                app.paper.event(db,rule,'005930','signal_sell',stamp,dict(snapshot=dict(price='95'),summary='실제 관측 조건'),stamp+10)
            records=replay(app,rule,mode='records',today=date(2026,12,5))
            self.assertEqual(len(records['events']),1);self.assertEqual(records['events'][0]['summary'],'실제 관측 조건')
            self.assertEqual(records['events'][0]['observed'],stamp)
            app.market.daily_history=lambda symbol:[]
            empty=replay(app,rule,today=date(2026,12,5));self.assertEqual(empty['points'],[])
            self.assertEqual(app.paper.state(rule)['event_total'],1)

    def test_drawdown_and_completed_cycles_track_equity_not_price_alone(self):
        points=[dict(day=str(i),price=str(p)) for i,p in enumerate([100,120,90,110,70])]
        events=[dict(day='0',kind='signal_buy'),dict(day='3',kind='signal_sell')]
        result=portfolio_path(points,events,'KRW')
        final=result['points'][-1]['account']
        self.assertEqual(Decimal(final['max_drawdown_pct']),-25)
        self.assertEqual(final['completed_cycles'],1)
        self.assertEqual(final['trades'],2)
        self.assertEqual(Decimal(final['equity']),1100000)

    def test_one_sided_replay_has_signals_without_virtual_asset_results(self):
        for active in ('buy','sell'):
            with self.subTest(active=active),tempfile.TemporaryDirectory() as directory:
                app=App(Path(directory)/'a.sqlite3');app.save_symbols([dict(symbol='005930')])
                params=trade_params();params['sell' if active=='buy' else 'buy']['enabled']=False
                rule=app.paper.start(dict(model='trade_rule',params=params,symbols=['005930']))['id']
                app.market=SimpleNamespace(daily_history=lambda symbol:bars([100]*25+[90,120,90,125],'2026-12-04'))
                result=replay(app,rule,today=date(2026,12,5))
                self.assertTrue(result['events'])
                self.assertTrue(all(e['kind']=='signal_'+active for e in result['events']))
                self.assertNotIn('simulation',result)
                self.assertTrue(all('account' not in p for p in result['points']))
                self.assertEqual(app.paper.state(rule)['event_total'],0)

    def test_one_year_window_keeps_earlier_warmup_and_excludes_future(self):
        with tempfile.TemporaryDirectory() as directory:
            app=App(Path(directory)/'a.sqlite3');app.save_symbols([dict(symbol='005930')])
            params=trade_params();params['buy']['rsi']['enabled']=False;params['buy']['ma_cross']=dict(enabled=True,fast=20,slow=250)
            rule=app.paper.start(dict(model='trade_rule',params=params,symbols=['005930']))['id']
            rows=bars([100+i%70 for i in range(600)],'2026-12-08')
            app.market=SimpleNamespace(daily_history=lambda symbol:rows)
            result=replay(app,rule,today=date(2026,12,5))
            self.assertGreaterEqual(result['start'],'2025-12-05');self.assertLessEqual(result['end'],'2026-12-05')
            self.assertFalse(result['partial']);self.assertEqual(result['warmup_missing'],0)
            self.assertTrue(all(e['day']<=result['end'] for e in result['events']))

if __name__=='__main__':unittest.main()
