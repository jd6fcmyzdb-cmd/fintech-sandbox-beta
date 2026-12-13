from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from accounts import Accounts
from catalog import CATALOG, supported_symbol
from server import App
from shared_market import SharedMarket, next_quote_time, next_history_time, session_open, INTERVAL

BASE = datetime(2026, 11, 23, 1, 0, tzinfo=timezone.utc).timestamp()


class SharedMarketTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.accounts = Accounts(self.directory.name)
        self.feed = Mock(name='fixture-provider')
        self.feed.name = 'Fixture feed'
        self.feed.source = 'yahoo'
        self.feed.quote.return_value = dict(price='100', timestamp=BASE, received_at=BASE, eligible=True)
        self.feed.history.return_value = (('2026-11-20', '95'),)
        self.market = SharedMarket(self.accounts, self.feed, now=BASE)

    def only_samsung_due(self):
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET next_quote=?,next_history=?', (BASE + 100000, BASE + 100000))
            db.execute('UPDATE market_symbols SET next_quote=? WHERE symbol=?', (BASE, '005930'))

    def test_common_display_cache_shares_reads_but_returns_isolated_copies(self):
        with patch.object(self.market.database,'connect',wraps=self.market.database.connect) as connect:
            with ThreadPoolExecutor(10) as pool:rows=list(pool.map(lambda _:self.market._public_rows(),range(30)))
            self.assertEqual(connect.call_count,1)
            rows[0][0]['price']='forged'
            self.assertNotEqual(rows[1][0]['price'],'forged')
            self.market._invalidate_cache('005930');self.market._public_rows()
            self.assertEqual(connect.call_count,2)

    def test_display_cache_does_not_stale_actual_quote_evaluation(self):
        self.only_samsung_due();self.market.step(now=BASE);self.market._public_rows()
        with closing(self.accounts.connect()) as db,db:db.execute('UPDATE market_symbols SET price=? WHERE symbol=?',('123','005930'))
        self.assertEqual(self.market.quote('005930',now=BASE)['price'],'123')

    def test_curated_catalog_is_exactly_50_per_market_and_rejects_other_tickers(self):
        self.assertEqual(len(CATALOG), 100)
        self.assertEqual(len({stock['symbol'] for stock in CATALOG}), 100)
        self.assertEqual(sum(stock['region'] == 'KR' for stock in CATALOG), 50)
        self.assertEqual(sum(stock['region'] == 'US' for stock in CATALOG), 50)
        self.assertEqual(supported_symbol('brk-b'), 'BRK.B')
        app = App(Path(self.directory.name) / 'portfolio.sqlite3')
        with self.assertRaises(ValueError):
            app.save_holdings([dict(symbol='QQQ')])
        app.save_holdings([dict(symbol='NVDA', name='arbitrary name')])
        self.assertEqual(app.state()['holdings'][0]['name'], '엔비디아')

    def test_readers_never_call_provider_and_shared_cache_survives_restart(self):
        with self.assertRaises(ValueError):
            self.market.quote('005930', now=BASE)
        with self.assertRaises(ValueError):
            self.market.history('005930')
        self.feed.quote.assert_not_called()
        self.feed.history.assert_not_called()
        self.only_samsung_due()
        self.market.step(now=BASE)
        for _ in range(20):
            self.assertEqual(self.market.quote('005930', now=BASE)['price'], '100')
        self.feed.quote.assert_called_once_with('005930')
        restarted = SharedMarket(self.accounts, self.feed, now=BASE + 1)
        self.assertEqual(restarted.quote('005930', now=BASE + 1)['price'], '100')
        self.assertIsNone(restarted.step(now=BASE + 1))
        self.feed.quote.assert_called_once()

    def test_concurrent_workers_claim_only_once_and_all_100_are_polled(self):
        with ThreadPoolExecutor(4) as executor:
            list(executor.map(lambda _: self.market.step(now=BASE), range(4)))
        self.feed.quote.assert_called_once()
        for index in range(1, 100):
            stamp = BASE + index * 10
            self.feed.quote.return_value = dict(price='100', timestamp=stamp, received_at=stamp, eligible=True)
            self.market.step(now=stamp)
        self.assertEqual(self.feed.quote.call_count, 100)
        self.assertEqual(sum(stock['price'] is not None for stock in self.market.catalog()), 100)

    def test_daily_history_is_persisted_and_never_fetched_by_preview(self):
        self.only_samsung_due()
        self.market.step(now=BASE)
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET next_history=? WHERE symbol=?', (BASE, '005930'))
        self.market.step(now=BASE + 10)
        with patch('shared_market.time.time', return_value=BASE):
            for _ in range(10):
                self.assertEqual(self.market.history('005930'), (('2026-11-20', '95'),))
        self.feed.history.assert_called_once_with('005930')
        self.feed.quote.assert_called_once()

    def test_failure_preserves_price_and_expired_price_is_ineligible(self):
        self.only_samsung_due()
        self.market.step(now=BASE)
        self.feed.quote.side_effect = ValueError('private provider detail')
        self.assertIsNone(self.market.step(now=BASE + 600))
        self.market.step(now=BASE + 3600)
        self.assertEqual(self.market.quote('005930', now=BASE + 3601)['price'], '100')
        self.assertFalse(self.market.quote('005930', now=BASE + 1801)['eligible'])
        stock = next(stock for stock in self.market.catalog() if stock['symbol'] == '005930')
        self.assertNotIn('private', stock['error'])
        self.assertTrue(stock['error'])

    def test_view_distinguishes_waiting_open_stale_error_and_holiday(self):
        with patch('shared_market.time.time', return_value=BASE):
            waiting = self.market.view(['005930'])['quotes'][0]
        self.assertEqual(waiting['status'], 'waiting')
        self.assertFalse(waiting['indicators_ready'])
        self.assertIsNone(waiting['indicator_day'])
        self.assertFalse(waiting['history_error'])
        self.only_samsung_due()
        self.market.step(now=BASE)
        with patch('shared_market.time.time', return_value=BASE+1):
            ready = self.market.view(['005930'])['quotes'][0]
        self.assertEqual(ready['status'], 'ready')
        self.assertEqual(ready['market']['state'], 'open')
        self.assertFalse(ready['indicators_ready'])
        self.assertFalse(ready['history_error'])
        with patch('shared_market.time.time', return_value=BASE+1801):
            self.assertEqual(self.market.view(['005930'])['quotes'][0]['status'], 'stale')
            self.assertFalse(self.market.view(['005930'])['quotes'][0]['eligible'])
        with patch('shared_market.time.time', return_value=BASE+3661):
            self.assertEqual(self.market.view(['005930'])['quotes'][0]['status'], 'stale')
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET error=?,history_error=? WHERE symbol=?', ('fixture failure', 'history timeout', '005930'))
        with patch('shared_market.time.time', return_value=BASE+2):
            failed = self.market.view(['005930'])['quotes'][0]
        self.assertEqual(failed['status'], 'error')
        self.assertFalse(failed['eligible'])
        self.assertFalse(failed['indicators_ready'])
        self.assertTrue(failed['history_error'])
        holiday = datetime(2026,11,26,16,tzinfo=timezone.utc).timestamp()
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET price=?,timestamp=?,received_at=? WHERE symbol=?', ('100',holiday-86400,holiday-86400,'AMD'))
        with patch('shared_market.time.time', return_value=holiday):
            self.assertEqual(self.market.view(['AMD'])['quotes'][0]['status'], 'holiday')

    def test_rich_history_update_emits_daily_snapshot_and_survives_restart(self):
        from datetime import date, timedelta
        last = date(2026,11,20)
        bars = [dict(day=(last-timedelta(days=499-i)).isoformat(),price='100',high='200',low='50',volume='100') for i in range(500)]
        bars[-1]['volume'] = '300'
        bars[-1]['adjusted_close'] = '97'
        close = datetime(2026,11,20,4,0,tzinfo=timezone.utc).timestamp()  # Explicit early-close fixture.
        bars[-1]['as_of'] = close
        class RichFeed:
            name, source = 'rich fixture', 'yahoo'
            def daily_bars(self, symbol):
                return bars
        self.only_samsung_due()
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET next_quote=?,next_history=? WHERE symbol=?',(BASE+10000,BASE,'005930'))
        self.market.provider = RichFeed()
        symbol, event = self.market.step(now=BASE)
        self.assertEqual((symbol,event['event']),('005930','daily'))
        self.assertEqual(event['snapshot']['volume'],3)
        self.assertEqual(event['snapshot']['as_of'],close)
        self.assertEqual(event['snapshot']['drawdown'],50)
        restarted = SharedMarket(self.accounts,RichFeed(),now=BASE+1)
        self.assertEqual(restarted.indicator_snapshot('005930')['snapshot']['volume'],3)
        self.assertEqual(len(restarted.daily_history('005930')),500)
        self.assertEqual(restarted.daily_history('005930')[-1]['adjusted_close'],'97')
        self.assertEqual(restarted.daily_history('005930')[-1]['low'],'50')
        with closing(self.accounts.connect()) as db:
            self.assertEqual(db.execute('SELECT history_version FROM market_symbols WHERE symbol=?',('005930',)).fetchone()['history_version'],2)
        self.assertEqual(next(row for row in restarted.catalog() if row['symbol']=='005930')['indicators_ready'],True)
        view_row = restarted.view(['005930'])['quotes'][0]
        self.assertTrue(view_row['indicators_ready'])
        self.assertEqual(view_row['indicator_day'], '2026-11-20')
        self.assertFalse(view_row['history_error'])
        bars[-1]['high'] = None
        bars[-1]['low'] = None
        with closing(self.accounts.connect()) as db, db:
            db.execute('UPDATE market_symbols SET next_history=? WHERE symbol=?',(BASE+10,'005930'))
        self.market.step(now=BASE+10)
        partial = restarted.indicator_snapshot('005930')
        self.assertEqual(partial['snapshot']['drawdown'],50)
        self.assertEqual(partial['snapshot']['rsi'],50)
        self.assertEqual(partial['snapshot']['volume'],3)
        self.assertFalse(partial['error'])
        self.assertEqual(restarted.daily_history('005930')[-1]['low'],'50')
        # A changed close can indicate a different adjustment basis: do not retain its old high.
        bars[-1]['price']='150'
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE market_symbols SET next_history=? WHERE symbol<>?',(BASE+100000,'005930'))
            db.execute('UPDATE market_symbols SET next_history=? WHERE symbol=?',(BASE+20,'005930'))
        self.assertEqual(self.market.step(now=BASE+20)[0],'005930')
        self.assertIsNone(restarted.indicator_snapshot('005930')['snapshot']['drawdown'])
        self.assertIsNone(restarted.daily_history('005930')[-1]['low'])

    def test_partial_history_uses_provider_repair_and_preserves_recovered_fields(self):
        from datetime import date,timedelta
        last=date(2026,11,20)
        bars=[dict(day=(last-timedelta(days=499-i)).isoformat(),price='100',high='200',volume='100') for i in range(500)]
        bars[-10]['high']=None
        repaired=[dict(b,high='200') for b in bars]
        class RepairFeed:
            name,source='repair fixture','yahoo'
            calls=0
            def daily_bars(self,symbol):return bars
            def repair_daily_bars(self,symbol):self.calls+=1;return repaired
        feed=RepairFeed();self.market.provider=feed;self.only_samsung_due()
        for stamp in (BASE,BASE+300,BASE+600):
            with closing(self.accounts.connect()) as db,db:
                db.execute('UPDATE market_symbols SET next_quote=?,next_history=? WHERE symbol=?',(BASE+10000,stamp,'005930'))
            event=self.market.step(now=stamp)
            self.assertIsNotNone(event)
            if stamp==BASE:self.assertIsNone(event[1]['snapshot']['drawdown'])
            else:self.assertEqual(event[1]['snapshot']['drawdown'],50)
        self.assertEqual(feed.calls,1)

    def test_market_hours_weekends_and_us_daylight_saving(self):
        friday_close = datetime(2026, 11, 20, 7, 30, tzinfo=timezone.utc).timestamp()
        monday_open = datetime(2026, 11, 23, 0, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(next_quote_time('005930', friday_close), monday_open)
        self.assertTrue(session_open('005930', BASE))
        self.assertFalse(session_open('TSLA', BASE))
        us_open = datetime(2026, 11, 23, 14, 30, tzinfo=timezone.utc).timestamp()
        self.assertTrue(session_open('TSLA', us_open))
        self.assertEqual(INTERVAL,600)
        self.assertEqual(next_quote_time('TSLA', us_open), us_open + 600)

    def test_upgrade_shortens_only_open_market_schedule_with_stagger(self):
        with closing(self.accounts.connect()) as db,db:
            db.execute("DELETE FROM market_clock WHERE name='quote-interval'")
            db.execute('UPDATE market_symbols SET price=?,received_at=?,next_quote=?',('100',BASE-1200,BASE+3600))
        SharedMarket(self.accounts,self.feed,now=BASE)
        with closing(self.accounts.connect()) as db:
            rows={r['symbol']:r['next_quote'] for r in db.execute('SELECT symbol,next_quote FROM market_symbols')}
        self.assertEqual(rows['005930'],BASE)
        self.assertEqual(rows['000660'],BASE+10)
        self.assertEqual(rows['TSLA'],BASE+3600)
        self.assertEqual(next_quote_time('005930',BASE),BASE+600)
        self.assertEqual(next_history_time('005930', BASE),
                         datetime(2026, 11, 23, 7, 15, tzinfo=timezone.utc).timestamp())

    def test_invalid_daily_close_preserves_snapshot_then_recovers_on_retry(self):
        bars=[dict(day=f'2026-11-{day}',price='100',high='110',volume='100') for day in (18,19,20)]
        class RichFeed:
            name,source='missing-close fixture','yahoo'
            def daily_bars(self,symbol):return bars
        self.only_samsung_due()
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE market_symbols SET next_quote=?,next_history=? WHERE symbol=?',(BASE+10000,BASE,'005930'))
        self.market.provider=RichFeed()
        self.assertIsNotNone(self.market.step(now=BASE))
        initial=self.market.indicator_snapshot('005930')['snapshot']
        bars[-1]['price']='NaN'
        with closing(self.accounts.connect()) as db,db:
            db.execute('UPDATE market_symbols SET next_history=? WHERE symbol=?',(BASE+10,'005930'))
        self.assertIsNone(self.market.step(now=BASE+10))
        failed=self.market.indicator_snapshot('005930')
        self.assertEqual(failed['snapshot'],initial)
        self.assertTrue(failed['error'])
        self.assertEqual(self.market.daily_history('005930')[-1]['price'],'100')
        bars[-1]['price']='105'
        restarted=SharedMarket(self.accounts,RichFeed(),now=BASE+310)
        self.assertIsNotNone(restarted.step(now=BASE+310))
        self.assertEqual(restarted.indicator_snapshot('005930')['snapshot']['price'],'105')


if __name__ == '__main__':
    unittest.main()
