from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App


class FixtureMarket:
    source='yahoo'
    name='Yahoo fixture'
    def __init__(self):
        self.history_rows=[('2026-11-25','100'),('2026-11-26','120')]
        self.bars=[]
    def history(self,symbol):return self.history_rows
    def daily_history(self,symbol):return self.bars
    def indicator_snapshot(self,symbol):return {}


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path=Path(self.directory.name)/'portfolio.sqlite3'
        self.market=FixtureMarket()
        self.app=App(self.path,market=self.market)
        self.app.save_holdings([dict(symbol='005930',average='100')])

    def preview(self):
        return self.app.preview_rule(dict(symbol='005930',kind='profit',value='10',source='market'))

    def test_snapshot_is_immutable_across_holding_changes_and_restart(self):
        result=self.preview()
        self.assertEqual(result['matched_days'],1)
        self.app.save_holdings([dict(symbol='005930',average='200')])
        self.market.history_rows=[('2026-11-27','500')]
        restarted=App(self.path,market=self.market)
        detail=restarted.validation_detail(result['validation_id'])
        self.assertEqual(detail['request']['threshold'],'110.0')
        self.assertEqual(detail['summary']['first_day'],'2026-11-26')
        self.assertEqual(detail['result']['points'][0]['price'],'100')
        self.assertEqual(detail['result']['provider_id'],'yahoo')
        self.assertEqual(restarted.validation_history()['total'],1)

    def test_every_successful_run_is_recorded_but_reads_do_not_add_runs(self):
        for _ in range(23): self.preview()
        first=self.app.validation_history()
        second=self.app.validation_history(first['next_before'])
        self.assertEqual((first['total'],len(first['items']),len(second['items'])),(23,20,3))
        self.assertFalse(set(row['id'] for row in first['items']) & set(row['id'] for row in second['items']))
        self.assertIsNone(second['next_before'])
        self.app.validation_detail(first['items'][0]['id'])
        self.assertEqual(self.app.validation_history()['total'],23)
        self.assertNotIn('result',first['items'][0])
        for invalid in [True,-1,'1',0,2**100]:
            with self.assertRaises(ValueError):self.app.validation_history(invalid)
            with self.assertRaises(ValueError):self.app.validation_detail(invalid)

    def test_failed_validation_does_not_claim_a_completed_result_and_accounts_are_separate(self):
        with self.assertRaises(ValueError):
            self.app.preview_rule(dict(symbol='005930',kind='above',value='bad',source='market'))
        self.assertEqual(self.app.validation_history()['total'],0)
        row_id=self.preview()['validation_id']
        other=App(Path(self.directory.name)/'other.sqlite3',market=self.market)
        self.assertEqual(other.validation_history()['total'],0)
        with self.assertRaises(ValueError):other.validation_detail(row_id)

    def test_indicator_summary_distinguishes_insufficient_data_from_no_match(self):
        self.market.bars=[dict(day='2026-11-25',price='100',high='110',volume='100')]
        result=self.app.preview_indicators(dict(symbol='005930',config=dict(join='all',conditions=[dict(metric='rsi',op='le',value=30)])))
        summary=self.app.validation_detail(result['validation_id'])['summary']
        self.assertEqual((summary['evaluated'],summary['matched_days'],summary['first_day']),(0,0,None))
