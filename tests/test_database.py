from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from accounts import Accounts
from database import Database
from server import SandboxServer


class DatabaseSecurityTests(unittest.TestCase):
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
