from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from server import App


class BatchRulesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        market = type('Cache', (), {'source':'yahoo','indicator_snapshot':lambda self,symbol:{}})()
        self.app = App(Path(self.directory.name)/'portfolio.sqlite3', market=market)
        self.app.save_holdings([dict(symbol='005930',average='100000'),dict(symbol='AAPL',average='200'),dict(symbol='MSFT')])

    def test_percent_uses_each_average_and_retry_skips_active_duplicates(self):
        request = dict(symbols=['005930','AAPL'],kind='stop',value='7')
        result = self.app.save_rule_batch(request)
        self.assertEqual(len(result['created']),2)
        self.assertEqual({r['symbol']:float(r['threshold']) for r in self.app.state()['rules']}, {'005930':93000,'AAPL':186})
        retry = self.app.save_rule_batch(dict(request,value='7.00'))
        self.assertEqual(retry['created'],[])
        self.assertEqual(set(retry['skipped']),{'005930','AAPL'})

    def test_failure_never_partially_registers_and_mixed_currencies_are_rejected(self):
        for request in [dict(symbols=['005930','MSFT'],kind='stop',value='7'),
                        dict(symbols=['005930','NVDA'],kind='above',value='100'),
                        dict(symbols=['005930','AAPL'],kind='above',value='100'),
                        dict(symbols=['AAPL','aapl'],kind='above',value='200')]:
            with self.assertRaises(ValueError):
                self.app.save_rule_batch(request)
            self.assertEqual(self.app.state()['rules'],[])
        for i in range(99):
            self.app.save_rule(dict(symbol='005930',kind='above',value=str(100+i)))
        with self.assertRaises(ValueError):
            self.app.save_rule_batch(dict(symbols=['005930','AAPL'],kind='profit',value='10'))
        self.assertEqual(len(self.app.state()['rules']),99)

    def test_concurrent_indicator_batches_create_one_rule_per_stock(self):
        request = dict(symbols=['005930','AAPL'],kind='indicators',config=dict(join='all',conditions=[dict(metric='rsi',op='le',value=30)]))
        with ThreadPoolExecutor(4) as pool:
            result = list(pool.map(lambda _:self.app.save_rule_batch(request),range(4)))
        self.assertEqual(sum(len(r['created']) for r in result),2)
        self.assertEqual(len(self.app.state()['rules']),2)
        self.assertTrue(all(r['config']['conditions']==[dict(metric='rsi',op='le',value=30)] for r in self.app.state()['rules']))


if __name__=='__main__':
    unittest.main()
