from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from yahoo import YahooClient
from server import App


class YahooTests(unittest.TestCase):
    def test_repair_request_is_provider_backed_separately_cached_and_validated(self):
        frame=pd.DataFrame({'Close':[100.0],'High':[110.0],'Volume':[1000.0]},index=pd.DatetimeIndex(['2026-11-20'],tz='Asia/Seoul'))
        with patch('yfinance.Ticker') as ticker:
            ticker.return_value.history.return_value=frame
            ticker.return_value.get_history_metadata.return_value={'symbol':'005930.KS','currency':'KRW'}
            client=YahooClient();self.assertEqual(client.repair_daily_bars('005930')[0]['high'],'110.0')
            client.repair_daily_bars('005930')
            self.assertEqual(ticker.return_value.history.call_count,1)
            self.assertTrue(ticker.return_value.history.call_args.kwargs['repair'])
            self.assertEqual(ticker.return_value.history.call_args.kwargs['period'],'2y')

    def test_mapping_and_symbol_validation(self):
        self.assertEqual(YahooClient.ticker('005930'), '005930.KS')
        self.assertEqual(YahooClient.ticker('TSLA'), 'TSLA')
        self.assertEqual(YahooClient.ticker('BRK.B'), 'BRK-B')
        with self.assertRaises(ValueError):
            YahooClient.ticker('https://private.example')

    def test_intraday_pandas_metadata_and_staleness(self):
        now = time.time()
        frame = pd.DataFrame({'Close': [100, 101]}, index=pd.to_datetime([now - 1200, now - 900], unit='s', utc=True))
        metadata = dict(symbol='005930.KS', currency='KRW', currentTradingPeriod=dict(regular=dict(
            start=pd.Timestamp(now - 3600, unit='s', tz='UTC'), end=pd.Timestamp(now + 3600, unit='s', tz='UTC'))))
        with patch('yfinance.Ticker') as ticker:
            ticker.return_value.history.return_value = frame
            ticker.return_value.get_history_metadata.return_value = metadata
            client = YahooClient()
            quote = client.quote('005930')
            self.assertTrue(quote['eligible'])
            self.assertAlmostEqual(quote['timestamp'], now - 900, places=3)
            self.assertGreater(quote['received_at'], quote['timestamp'])
            frame.index = pd.to_datetime([now - 4000, now - 3600], unit='s', utc=True)
            self.assertFalse(YahooClient().quote('005930')['eligible'])
            metadata['currentTradingPeriod']['regular']['end'] = pd.Timestamp(now - 60, unit='s', tz='UTC')
            self.assertFalse(YahooClient().quote('005930')['eligible'])

    def test_concurrent_cache_and_failure_cooldown(self):
        client = YahooClient()
        with patch.object(client, 'fetch', return_value=dict(price='100', timestamp=time.time(),
                                                            received_at=time.time(), eligible=True)) as fetch:
            with ThreadPoolExecutor(8) as pool:
                quotes = list(pool.map(client.quote, ['005930'] * 8))
            fetch.assert_called_once()
            quotes[0]['price'] = '1'
            self.assertEqual(client.quote('005930')['price'], '100')
        with patch.object(client, 'fetch', side_effect=ValueError('unavailable')) as fetch:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    client.quote('TSLA')
            self.assertEqual(fetch.call_count, 1)

    def test_daily_cache_excludes_in_progress_and_includes_settled_close(self):
        day = pd.Timestamp.now(tz='Asia/Seoul').normalize()
        end = day + pd.Timedelta(hours=15, minutes=30)
        frame = pd.DataFrame({'Close': [99, 101]}, index=[day - pd.Timedelta(days=1), day])
        metadata = dict(symbol='005930.KS', currency='KRW',
                        currentTradingPeriod=dict(regular=dict(end=end)))
        with patch('yfinance.Ticker') as ticker:
            ticker.return_value.history.return_value = frame
            ticker.return_value.get_history_metadata.return_value = metadata
            with patch('yahoo.time.time', return_value=end.timestamp() - 60):
                self.assertEqual(len(YahooClient().history('005930')), 1)
            with patch('yahoo.time.time', return_value=end.timestamp() + 2700):
                rows = YahooClient().history('005930')
                self.assertEqual(rows[-1], (day.date().isoformat(), '101'))

    def test_rich_daily_bars_use_two_years_and_keep_high_and_volume(self):
        day = pd.Timestamp.now(tz='Asia/Seoul').normalize()
        frame = pd.DataFrame({'Close':[100,110], 'Adj Close':[95,105], 'High':[105,120], 'Low':[95,101], 'Volume':[200,900]},
                             index=[day-pd.Timedelta(days=1),day])
        end = day+pd.Timedelta(hours=15,minutes=30)
        metadata = dict(symbol='005930.KS',currency='KRW',currentTradingPeriod=dict(regular=dict(end=end)))
        with patch('yfinance.Ticker') as ticker, patch('yahoo.time.time', return_value=end.timestamp()+2700):
            ticker.return_value.history.return_value = frame
            ticker.return_value.get_history_metadata.return_value = metadata
            result = YahooClient().daily_bars('005930')
            self.assertEqual(ticker.return_value.history.call_args.kwargs['period'], '2y')
            self.assertEqual(result[-1]['high'], '120.0')
            self.assertEqual(result[-1]['adjusted_close'], '105.0')
            self.assertEqual(result[-1]['low'], '101.0')
            self.assertEqual(result[-1]['volume'], '900.0')
            self.assertEqual(result[-1]['as_of'],end.timestamp())

    def test_early_close_metadata_is_preserved_for_daily_registration_cutoff(self):
        day = pd.Timestamp.now(tz='America/New_York').normalize()
        end = day+pd.Timedelta(hours=13)
        frame = pd.DataFrame({'Close':[100], 'High':[105], 'Volume':[200]},index=[day])
        with patch('yfinance.Ticker') as ticker, patch('yahoo.time.time',return_value=end.timestamp()+2700):
            ticker.return_value.history.return_value = frame
            ticker.return_value.get_history_metadata.return_value = dict(symbol='TSLA',currency='USD',currentTradingPeriod=dict(regular=dict(end=end)))
            self.assertEqual(YahooClient().daily_bars('TSLA')[-1]['as_of'],end.timestamp())

    def test_missing_high_and_volume_do_not_invent_values_or_lose_valid_close(self):
        day = pd.Timestamp.now(tz='Asia/Seoul').normalize()
        end = day+pd.Timedelta(hours=15,minutes=30)
        frame = pd.DataFrame({'Close':[82300], 'High':[0], 'Volume':[float('nan')]},index=[day])
        with patch('yfinance.Ticker') as ticker, patch('yahoo.time.time',return_value=end.timestamp()+2700):
            ticker.return_value.history.return_value=frame
            ticker.return_value.get_history_metadata.return_value=dict(symbol='055550.KS',currency='KRW',currentTradingPeriod=dict(regular=dict(end=end)))
            point=YahooClient().daily_bars('055550')[0]
            self.assertEqual(point['price'],'82300.0')
            self.assertIsNone(point['high']); self.assertIsNone(point['volume'])

    def test_delayed_price_triggers_once_and_new_rule_can_use_same_bar(self):
        with tempfile.TemporaryDirectory() as directory:
            app = App(Path(directory) / 'portfolio.sqlite3', market=YahooClient())
            app.save_holdings([dict(symbol='005930')])
            rule = dict(symbol='005930', kind='above', value='100')
            app.save_rule(rule)
            quote = dict(price='101', timestamp=time.time() - 1200, received_at=time.time(), eligible=True)
            app.evaluate('005930', quote)
            app.evaluate('005930', quote)
            self.assertEqual(len(app.state()['alerts']), 1)
            self.assertEqual(app.state()['alerts'][0]['timestamp'], quote['timestamp'])
            app.save_rule(rule)
            # A cached observation made before rule creation must not trigger it.
            app.evaluate('005930', quote)
            self.assertEqual(len(app.state()['alerts']), 1)
            quote['received_at'] = time.time()
            app.evaluate('005930', quote)
            self.assertEqual(len(app.state()['alerts']), 2)
            app.save_rule(rule)
            quote.update(timestamp=time.time(), received_at=time.time(), eligible=False)
            app.evaluate('005930', quote)
            self.assertEqual(len(app.state()['alerts']), 2)
            self.assertTrue(app.state()['rules'][-1]['enabled'])

    def test_legacy_quote_schema_migrates_without_data_loss(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'portfolio.sqlite3'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE quotes(symbol TEXT,mode TEXT,price TEXT,timestamp REAL,PRIMARY KEY(symbol,mode))')
                db.execute("INSERT INTO quotes VALUES('005930','market','99',100)")
            app = App(path, market=YahooClient())
            self.assertEqual(app.state()['quotes'][0]['price'], '99')
            app.save_holdings([dict(symbol='005930')])
            app.save_rule(dict(symbol='005930', kind='above', value='100'))
            app.evaluate('005930', dict(price='101', timestamp=time.time() - 600,
                                       received_at=time.time(), eligible=True))
            self.assertEqual(app.state()['quotes'][0]['source'], 'yahoo')
            self.assertEqual(len(app.state()['alerts']), 1)


if __name__ == '__main__':
    unittest.main()
