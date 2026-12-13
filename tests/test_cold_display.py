from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import market_schedule
from shared_market import quote_eligible,SharedMarket
from accounts import Accounts
from types import SimpleNamespace

NOW=datetime(2026,12,13,8,tzinfo=timezone.utc).timestamp()

class ColdDisplayTests(unittest.TestCase):
    def test_display_never_waits_for_calendar_construction(self):
        market_schedule._calendar_lock.acquire()
        try:
            with patch('market_schedule._calendar') as build:
                result=market_schedule.display_schedule('MSFT',NOW)
                self.assertEqual(result['state'],'preparing');build.assert_not_called()
        finally:market_schedule._calendar_lock.release()

    def test_stale_quotes_cannot_trigger_calendar_or_become_eligible(self):
        with patch('shared_market.schedule') as full:
            self.assertFalse(quote_eligible('MSFT',NOW-10000,NOW-10000,True,NOW));full.assert_not_called()

    def test_saved_prices_stay_visible_but_alert_eligibility_is_off_until_ready(self):
        with tempfile.TemporaryDirectory() as root:
            accounts=Accounts(root);market=SharedMarket(accounts,SimpleNamespace(name='fixture',source='yahoo'),now=NOW)
            with closing(accounts.connect()) as db,db:
                db.execute('UPDATE market_symbols SET price=?,timestamp=?,received_at=? WHERE symbol=?',('100',NOW-10,NOW-5,'MSFT'))
            market_schedule._calendar_lock.acquire()
            try:
                with patch('shared_market.time.time',return_value=NOW),patch('shared_market.schedule') as full:
                    row=market.view(['MSFT'])['quotes'][0]
                    self.assertEqual(row['price'],'100');self.assertEqual(row['status'],'preparing');self.assertEqual(row['eligible'],0);full.assert_not_called()
            finally:market_schedule._calendar_lock.release()

if __name__=='__main__':unittest.main()
