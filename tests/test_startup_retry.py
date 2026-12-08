from pathlib import Path
import sys
import unittest
from unittest.mock import patch,sentinel
import psycopg
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from server import create_server


class StartupRetryTests(unittest.TestCase):
    def test_transient_connection_recovers_without_fallback_or_early_workers(self):
        with patch('server.SandboxServer',side_effect=[psycopg.OperationalError('connection timeout private-password'),sentinel.server]) as factory,patch('server.time.sleep') as sleep,patch('server.print') as log:
            self.assertIs(create_server(8080,'fixture'),sentinel.server)
        self.assertEqual(factory.call_count,2);self.assertTrue(all(call.args==(8080,'fixture') for call in factory.call_args_list))
        sleep.assert_called_once_with(2);log.assert_called_once_with('Database startup retry [DB_TIMEOUT] attempt 1/3 in 2s',flush=True)

    def test_retry_is_bounded_and_final_error_never_contains_credentials(self):
        with patch('server.SandboxServer',side_effect=psycopg.OperationalError('connection timeout private-user private-password')) as factory,patch('server.time.sleep') as sleep,patch('server.print'):
            with self.assertRaises(SystemExit) as error:create_server(8080,'fixture')
        self.assertEqual(factory.call_count,3);self.assertEqual([c.args[0] for c in sleep.call_args_list],[2,4])
        self.assertIn('[DB_TIMEOUT]',str(error.exception));self.assertNotIn('private-',str(error.exception))

    def test_auth_and_permission_errors_fail_without_retry(self):
        for problem in [psycopg.OperationalError('password authentication failed private-password'),psycopg.errors.InsufficientPrivilege('private-password')]:
            with self.subTest(problem=type(problem)),patch('server.SandboxServer',side_effect=problem) as factory,patch('server.time.sleep') as sleep:
                with self.assertRaises(SystemExit) as error:create_server(8080,'fixture')
                factory.assert_called_once();sleep.assert_not_called();self.assertNotIn('private-password',str(error.exception))


if __name__=='__main__':unittest.main()
