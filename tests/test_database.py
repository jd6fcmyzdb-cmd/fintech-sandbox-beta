from pathlib import Path
import os
import sys
import tempfile
import unittest
import subprocess
from unittest.mock import patch

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from accounts import Accounts
from database import Database, failure_hint
from server import SandboxServer


class DatabaseSecurityTests(unittest.TestCase):
    def test_diagnostics_classify_failures_without_exposing_connection_details(self):
        secret = 'private-user:private-password@private-host'
        failures = [
            (psycopg.OperationalError('password authentication failed ' + secret), 'DB_AUTH'),
            (psycopg.OperationalError('could not translate host name ' + secret), 'DB_DNS'),
            (psycopg.OperationalError('connection timeout expired ' + secret), 'DB_TIMEOUT'),
            (psycopg.OperationalError('connection refused ' + secret), 'DB_NETWORK'),
            (psycopg.OperationalError('server does not support SSL, but SSL was required ' + secret), 'DB_TLS'),
            (psycopg.ProgrammingError('missing "=" after ' + secret), 'DB_URL_FORMAT'),
            (psycopg.errors.InsufficientPrivilege(secret), 'DB_PERMISSION'),
            (psycopg.errors.InsufficientPrivilege('permission denied for schema public ' + secret), 'DB_TABLE_PERMISSION'),
            (psycopg.OperationalError(secret), 'DB_UNAVAILABLE'),
        ]
        for error, expected in failures:
            with self.subTest(expected=expected):
                code, hint = failure_hint(error)
                self.assertEqual(code, expected)
                for part in ('private-user', 'private-password', 'private-host'):
                    self.assertNotIn(part, code + hint)

    def test_startup_emits_safe_actionable_database_error(self):
        with tempfile.TemporaryDirectory() as directory:
            environment = dict(os.environ, MARKET_PROVIDER='yahoo', PYTHONUTF8='1', PYTHONIOENCODING='utf-8',
                               SANDBOX_DATA_DIR=directory, SANDBOX_REQUIRE_DATABASE='1',
                               SANDBOX_PUBLIC_ORIGIN='https://classroom.example',
                               SANDBOX_INVITE_CODE='classroom-test-invite',
                               DATABASE_URL='postgresql://private-user:private-password@127.0.0.1:1/fixture?sslmode=disable')
            result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'app/server.py')],
                                    env=environment, capture_output=True, timeout=15, encoding='utf-8')
            self.assertNotEqual(result.returncode, 0)
            output = result.stdout + result.stderr
            self.assertRegex(output, r'\[DB_(NETWORK|TIMEOUT)\]')
            self.assertNotIn('private-password', output)
            self.assertNotIn('private-user', output)
            self.assertNotIn('Traceback', output)

    def test_remote_database_requires_tls_and_valid_server_namespace(self):
        with tempfile.TemporaryDirectory() as directory:
            for namespace in ('public', 'fintech_user_0', 'fintech_user_1;DROP SCHEMA public', '../accounts'):
                with self.subTest(namespace=namespace), self.assertRaises(ValueError):
                    Database(Path(directory) / 'unused.sqlite3', namespace)
            for mode in ('disable', 'prefer', 'allow'):
                database = Database(None, 'fintech_accounts',
                                    f'postgresql://test:fixture@db.example/app?sslmode={mode}')
                with patch('database.psycopg.connect') as connect:
                    with self.assertRaises(ValueError):
                        database.connect()
                    connect.assert_not_called()

    def test_remote_failure_never_falls_back_to_a_local_database(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch('database.psycopg.connect', side_effect=psycopg.OperationalError('fixture failure')):
                with self.assertRaises(psycopg.OperationalError):
                    Accounts(directory, 'postgresql://fixture:only@db.example/app?sslmode=require')
            self.assertFalse(list(Path(directory).glob('*.sqlite3')))

    def test_required_database_rejects_missing_configuration(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'SANDBOX_REQUIRE_DATABASE': '1', 'DATABASE_URL': '',
            'MARKET_PROVIDER': 'yahoo', 'SANDBOX_PUBLIC_ORIGIN': 'https://classroom.example',
            'SANDBOX_INVITE_CODE': 'classroom-test-invite',
        }):
            with self.assertRaises(ValueError):
                SandboxServer(0, directory)
            self.assertFalse(list(Path(directory).glob('*.sqlite3')))


if __name__ == '__main__':
    unittest.main()
