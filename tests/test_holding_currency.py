from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import App


class HoldingCurrencyTests(unittest.TestCase):
    def test_old_holdings_migrate_without_converting_values(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'portfolio.sqlite3'
            with closing(sqlite3.connect(path)) as db,db:
                db.execute('CREATE TABLE holdings(symbol TEXT PRIMARY KEY,name TEXT,average TEXT,quantity TEXT)')
                db.executemany('INSERT INTO holdings VALUES(?,?,?,?)',[('AAPL','Apple','200','2'),('005930','Samsung','70000','3')])
            app=App(path,kis=object())
            holdings={h['symbol']:h for h in app.state()['holdings']}
            self.assertEqual((holdings['AAPL']['average_currency'],holdings['AAPL']['average']),('USD','200'))
            self.assertEqual(holdings['005930']['average_currency'],'KRW')

    def test_won_average_for_us_stock_is_saved_and_not_compared_to_dollars(self):
        with tempfile.TemporaryDirectory() as folder:
            app=App(Path(folder)/'portfolio.sqlite3',kis=object())
            app.save_holdings([dict(symbol='AAPL',average='300000',quantity='2',average_currency='KRW',average_estimated=True)])
            h=app.state()['holdings'][0]
            self.assertEqual((h['average'],h['average_currency'],h['average_estimated']),('300000','KRW',1))
            app.save_holdings([dict(symbol='AAPL',average='300000',quantity='3')])
            self.assertEqual(app.state()['holdings'][0]['average_currency'],'KRW')
            with self.assertRaisesRegex(ValueError,'통화'):
                app.save_holdings([dict(symbol='AAPL',average='310000')])
            for kind in ('profit','stop'):
                with self.assertRaisesRegex(ValueError,'통화'):
                    app.save_rule(dict(symbol='AAPL',kind=kind,value='5'))
            app.save_rule(dict(symbol='AAPL',kind='above',value='250'))
            self.assertEqual(len(app.state()['rules']),1)
            app.save_holdings([dict(symbol='AAPL',average='205',average_currency='USD',average_estimated=False)])
            app.save_rule(dict(symbol='AAPL',kind='profit',value='10'))
            self.assertEqual(app.state()['rules'][-1]['threshold'],'225.5')
            with self.assertRaises(ValueError):
                app.save_holdings([dict(symbol='AAPL',average='1',average_currency='EUR')])


if __name__=='__main__':unittest.main()
