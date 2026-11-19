from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from kis import KisClient, NoRedirect
from security import RateLimiter
from server import SandboxServer


class KisSecurityTests(unittest.TestCase):
    def test_allowlist_rejects_order_before_authentication(self):
        client = KisClient('secret-key', 'secret-value', 'real')
        with patch.object(client, 'authorization') as auth:
            with self.assertRaises(ValueError):
                client.query('/uapi/domestic-stock/v1/trading/order-cash', 'TTTC0802U', {})
            auth.assert_not_called()
        with self.assertRaises(ValueError):
            client.request('/oauth2/tokenP?redirect=bad', {}, b'{}')
        self.assertIsNone(NoRedirect().redirect_request(None, None, 302, '', {}, 'https://other.example'))

    def test_concurrent_accounts_share_quote_and_keep_timestamp(self):
        client = KisClient('key', 'secret', 'real')
        with patch.object(client, '_quote', return_value={'price': '80000', 'timestamp': 123}) as fetch:
            with ThreadPoolExecutor(8) as pool:
                quotes = list(pool.map(client.quote, ['005930'] * 16))
            self.assertEqual(fetch.call_count, 1)
            self.assertTrue(all(quote['timestamp'] == 123 for quote in quotes))
            quotes[0]['price'] = '1'
            self.assertEqual(client.quote('005930')['price'], '80000')

    def test_failed_quote_has_cooldown(self):
        client = KisClient('key', 'secret', 'real')
        with patch.object(client, '_quote', side_effect=ValueError('unavailable')) as fetch:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    client.quote('TSLA')
            self.assertEqual(fetch.call_count, 1)

    def test_rate_window_and_memory_bound(self):
        limiter = RateLimiter(capacity=2)
        with patch('security.time.monotonic', return_value=100):
            self.assertTrue(limiter.allow('one', 1, 60))
            self.assertFalse(limiter.allow('one', 1, 60))
        with patch('security.time.monotonic', return_value=161):
            self.assertTrue(limiter.allow('one', 1, 60))
        limiter.allow('two', 1, 60)
        limiter.allow('three', 1, 60)
        self.assertEqual(len(limiter.windows), 2)


class HttpSecurityTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {
            'MARKET_PROVIDER': 'kis',
            'KIS_APP_KEY': 'fake-server-secret', 'KIS_APP_SECRET': 'fake-server-value',
            'SANDBOX_PUBLIC_ORIGIN': 'https://classroom.example',
            'SANDBOX_INVITE_CODE': 'invitation-test-only-2026',
        })
        self.environment.start()
        self.directory = tempfile.TemporaryDirectory()
        self.server = SandboxServer(0, self.directory.name)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.directory.cleanup()
        self.environment.stop()

    def call(self, path, data=None, cookie='', origin='https://classroom.example'):
        headers = {'Host': 'classroom.example', 'X-Sandbox-Request': '1',
                   'Origin': origin, 'Cookie': cookie}
        with closing(HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)) as connection:
            connection.request('POST' if data is not None else 'GET', path,
                               None if data is None else json.dumps(data), headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()

    def signup(self, name):
        status, headers, body = self.call('/api/signup', dict(
            username=name, password='classroom-test-2026', invite='invitation-test-only-2026'))
        self.assertEqual(status, 200, body)
        self.assertIn('Secure', headers['Set-Cookie'])
        return headers['Set-Cookie'].split(';', 1)[0]

    def test_session_isolation_and_csrf(self):
        self.assertEqual(self.call('/api/state')[0], 401)
        alice = self.signup('alice')
        bob = self.signup('bob')
        holding = dict(rows=[dict(symbol='005930', average='75000')])
        self.assertEqual(self.call('/api/holdings', holding, alice, 'https://evil.example')[0], 403)
        self.assertEqual(self.call('/api/holdings', holding, alice)[0], 200)
        rule = dict(symbol='005930', kind='above', value='80000')
        self.assertEqual(self.call('/api/rules', rule, alice)[0], 200)
        self.assertEqual(self.call('/api/rules', rule, bob)[0], 400)
        self.call('/api/cancel', dict(id=1), bob)
        status, headers, body = self.call('/api/state', cookie=alice)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['rules'][0]['enabled'], 1)
        self.assertNotIn(b'fake-server', body)
        self.assertEqual(json.loads(self.call('/api/state', cookie=bob)[2])['holdings'], [])
        self.assertEqual(self.call('/api/logout', {}, alice)[0], 200)
        self.assertEqual(self.call('/api/state', cookie=alice)[0], 401)

    def test_invite_login_and_market_limits(self):
        self.assertEqual(self.call('/api/signup', dict(
            username='badinvite', password='test-password', invite='wrong'))[0], 403)
        cookie = self.signup('alice')
        with patch.object(self.server.market, 'quote') as quote:
            for _ in range(6):
                self.assertEqual(self.call('/api/check', {}, cookie)[0], 200)
            self.assertEqual(self.call('/api/check', {}, cookie)[0], 429)
            quote.assert_not_called()
        for _ in range(10):
            self.assertEqual(self.call('/api/login', dict(username='missing', password='test-password'))[0], 401)
        self.assertEqual(self.call('/api/login', dict(username='missing', password='test-password'))[0], 429)
        self.assertEqual(self.call('/api/holdings', [], cookie)[0], 400)

    def test_html_headers_and_no_secret_file_routes(self):
        status, headers, body = self.call('/')
        self.assertEqual(status, 200)
        self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
        self.assertIn('sha256-', headers['Content-Security-Policy'])
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
        self.assertIn('max-age=', headers['Strict-Transport-Security'])
        self.assertNotIn(b'fake-server', body)
        self.assertEqual(self.call('/app/data/accounts.sqlite3')[0], 404)
        self.assertEqual(self.call('/.env')[0], 404)

    def test_hosted_container_requires_explicit_https_origin(self):
        with patch.dict(os.environ, {'SANDBOX_HOSTED': '1', 'SANDBOX_PUBLIC_ORIGIN': '', 'RENDER_EXTERNAL_URL': ''}):
            with self.assertRaises(ValueError):
                SandboxServer(0, self.directory.name)


if __name__ == '__main__':
    unittest.main()
