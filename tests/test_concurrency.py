from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
import sys, threading, unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import SandboxServer, PortfolioBusy

class PortfolioConcurrencyTests(unittest.TestCase):
    def fixture(self):
        return SimpleNamespace(market=None,portfolio_lock=threading.Lock(),portfolio_init_slot=threading.BoundedSemaphore(1),portfolio_initializing=set(),portfolios={1:object()},accounts=SimpleNamespace(directory=Path('fixture'),database=SimpleNamespace(url='')))

    def test_new_account_initialization_does_not_block_existing_users(self):
        server=self.fixture();entered=threading.Event();release=threading.Event();created=Mock()
        def build(*args,**kwargs):entered.set();release.wait(3);return created
        with patch('server.Database'),patch('server.App',side_effect=build),ThreadPoolExecutor(1) as pool:
            pending=pool.submit(SandboxServer.portfolio,server,2)
            try:
                self.assertTrue(entered.wait(2))
                self.assertIs(SandboxServer.portfolio(server,1),server.portfolios[1])
                for user in (2,3):
                    with self.assertRaises(PortfolioBusy):SandboxServer.portfolio(server,user)
            finally:release.set()
            self.assertIs(pending.result(3),created)
        self.assertEqual(server.portfolio_initializing,set());created.clear_holding_financials.assert_called_once()

    def test_failed_initialization_releases_slot_and_never_caches_partial_state(self):
        server=self.fixture()
        with patch('server.Database'),patch('server.App',side_effect=OSError('fixture')):
            with self.assertRaises(OSError):SandboxServer.portfolio(server,2)
        self.assertNotIn(2,server.portfolios);self.assertFalse(server.portfolio_initializing)
        self.assertTrue(server.portfolio_init_slot.acquire(False));server.portfolio_init_slot.release()
