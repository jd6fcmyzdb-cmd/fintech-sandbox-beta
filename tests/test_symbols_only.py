from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from server import App, SandboxServer
from accounts import Accounts


class SymbolsOnlyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = App(Path(self.directory.name) / 'fixture.sqlite3', allow_mail=False)

    def test_legacy_client_cannot_restore_financial_values(self):
        self.app.save_symbols([dict(symbol='AMD', average='12345', quantity='11', average_currency='KRW', average_estimated=True)])
        with closing(self.app.db()) as db:
            row = db.execute('SELECT * FROM holdings').fetchone()
        self.assertEqual(row['symbol'], 'AMD')
        self.assertIsNone(row['average'])
        self.assertIsNone(row['quantity'])
        self.assertEqual(row['average_currency'], '')
        self.assertEqual(row['average_estimated'], 0)
        self.app.save_symbols([dict(symbol='AMD')])
        self.assertEqual(len(self.app.state()['holdings']), 1)

    def test_purge_preserves_fixed_alert_targets_and_simulated_trades(self):
        self.app.save_holdings([dict(symbol='005930', average='100', quantity='5')])
        self.app.save_rule(dict(symbol='005930', kind='stop', value='7'))
        rule = self.app.state()['rules'][0]['id']
        with closing(self.app.db()) as db:
            before = db.execute('SELECT * FROM rules WHERE id=?', (rule,)).fetchone()
            paper_before = [tuple(row) for row in db.execute('SELECT * FROM paper_strategies')]
        self.app.clear_holding_financials()
        self.app.clear_holding_financials()  # Safe across restarts and rolling deploys.
        with closing(self.app.db()) as db:
            row = db.execute('SELECT * FROM holdings').fetchone()
            after = db.execute('SELECT * FROM rules WHERE id=?', (rule,)).fetchone()
            paper_after = [tuple(row) for row in db.execute('SELECT * FROM paper_strategies')]
        self.assertIsNone(row['average'])
        self.assertIsNone(row['quantity'])
        self.assertEqual(after['kind'], 'below')
        self.assertEqual(after['value'], before['threshold'])
        self.assertEqual(after['threshold'], before['threshold'])
        self.assertEqual(after['enabled'], before['enabled'])
        self.assertEqual(paper_before, paper_after)

    def test_stock_allowlist_and_duplicates_are_enforced(self):
        for rows in [[dict(symbol='NOTREAL')], [dict(symbol='AMD'), dict(symbol='AMD')], [], [None]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.app.save_symbols(rows)

    def test_server_startup_cleans_accounts_even_without_active_rules(self):
        accounts = Accounts(self.directory.name)
        ids = []
        for username in ('first', 'second'):
            _, token = accounts.authenticate(username, 'symbols-fixture-only', True)
            user = accounts.session(token)['id']
            ids.append(user)
            App(Path(self.directory.name) / f'portfolio-{user}.sqlite3', allow_mail=False).save_holdings(
                [dict(symbol='AMD', average='123', quantity='7')])
        server = SandboxServer(0, self.directory.name)
        self.addCleanup(server.server_close)
        for user in ids:
            row = server.portfolio(user).state()['holdings'][0]
            self.assertIsNone(row['average'])
            self.assertIsNone(row['quantity'])


if __name__ == '__main__':
    unittest.main()
