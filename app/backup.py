"""Operator-only encrypted PostgreSQL backup; never exposed through HTTP.

Restore intentionally supports only an empty local fintech_restore_test DB.
The private age identity belongs on the operator's computer, never the server.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from database import TABLES


def app_table(name):
    match = re.fullmatch(r'fintech_(?:accounts|user_[0-9]+)_(.+)', name)
    return bool(match and match[1] in TABLES)


def connection_options(url, restore=False):
    options = conninfo_to_dict(url)
    local = options.get('host') in ('localhost', '127.0.0.1', '::1')
    if restore and (not local or options.get('dbname') != 'fintech_restore_test'
                    or options.get('hostaddr') or options.get('service')):
        raise ValueError('Restore requires the local fintech_restore_test database')
    if not local:
        options['sslmode'] = 'require'
    options['connect_timeout'] = '10'
    return options


def pg_env(options):
    # Do not inherit libpq overrides, or put a password/URI in process arguments.
    env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
    names = dict(host='PGHOST', port='PGPORT', dbname='PGDATABASE', user='PGUSER',
                 password='PGPASSWORD', sslmode='PGSSLMODE', connect_timeout='PGCONNECT_TIMEOUT')
    for key, value in options.items():
        if key not in names:
            raise ValueError('Unsupported database connection option')
        env[names[key]] = str(value)
    return env


def run(command, *, env=None, output=None):
    result = subprocess.run(command, env=env, stdout=output or subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=600)
    if result.returncode:
        raise RuntimeError('Backup command failed (details suppressed to protect credentials)')
    return result.stdout


def table_names(conn):
    return [row[0] for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")]


def inventory(conn):
    result = {}
    for name in table_names(conn):
        if not name.startswith('fintech_'):
            continue
        if not app_table(name):
            raise ValueError('Unknown application table; update backup coverage first')
        columns = list(conn.execute("SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position", (name,)))
        # Sorting canonical JSON text is independent of physical row order.
        digest, count = hashlib.sha256(), 0
        with conn.cursor(name='backup_rows') as cursor:
            cursor.execute(sql.SQL('SELECT to_jsonb(t)::text FROM public.{} t ORDER BY to_jsonb(t)::text COLLATE "C"').format(sql.Identifier(name)))
            for row in cursor:
                digest.update((row[0] + '\n').encode())
                count += 1
        rls = conn.execute("SELECT relrowsecurity FROM pg_class WHERE oid=%s::regclass", ('public.' + name,)).fetchone()[0]
        result[name] = dict(rows=count, sha256=digest.hexdigest(), columns=columns, rls=rls)
    return result


def create(url, recipient, destination):
    if not re.fullmatch(r'age1[0-9a-z]{58}', recipient):
        raise ValueError('An age public recipient key is required')
    destination = Path(destination)
    options = connection_options(url)
    with tempfile.TemporaryDirectory(prefix='fintech-backup-') as directory:
        root = Path(directory)
        dump = root / 'database.dump'
        with psycopg.connect(**options) as conn:
            conn.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
            snapshot = conn.execute('SELECT pg_export_snapshot()').fetchone()[0]
            tables = inventory(conn)
            if not tables:
                raise ValueError('No application tables found')
            command = ['pg_dump', '-Fc', '--no-owner', '--no-acl', '--no-publications',
                       '--no-subscriptions', '--lock-wait-timeout=5s', '--snapshot=' + snapshot,
                       '--file', str(dump)]
            for name in tables:
                command += ['--table', 'public.' + name]
            run(command, env=pg_env(options))
        manifest = dict(version=1, created_at=datetime.now(timezone.utc).isoformat(), tables=tables,
                        dump_sha256=hashlib.sha256(dump.read_bytes()).hexdigest())
        (root / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        archive = root / 'backup.tar'
        with tarfile.open(archive, 'w') as tar:
            for name in ('manifest.json', 'database.dump'):
                tar.add(root / name, arcname=name)
        # Exclusive create prevents accidentally overwriting an earlier backup.
        with destination.open('xb') as output:
            os.chmod(destination, 0o600)
            try:
                run(['age', '-r', recipient, str(archive)], output=output)
                output.flush()
                os.fsync(output.fileno())
            except Exception:
                destination.unlink(missing_ok=True)
                raise
    return dict(file=str(destination), bytes=destination.stat().st_size,
                sha256=hashlib.sha256(destination.read_bytes()).hexdigest(),
                tables=len(tables), rows=sum(t['rows'] for t in tables.values()))


def restore(url, source, identity):
    options = connection_options(url, restore=True)
    with tempfile.TemporaryDirectory(prefix='fintech-restore-') as directory:
        root = Path(directory)
        with (root / 'backup.tar').open('xb') as output:
            run(['age', '-d', '-i', str(identity), str(source)], output=output)
        with tarfile.open(root / 'backup.tar') as tar:
            members = tar.getmembers()
            if len(members) != 2 or {m.name for m in members} != {'manifest.json', 'database.dump'} or any(not m.isfile() for m in members):
                raise ValueError('Unexpected backup contents')
            for member in members:
                with tar.extractfile(member) as stream, (root / member.name).open('xb') as output:
                    import shutil
                    shutil.copyfileobj(stream, output)
        manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
        if manifest.get('version') != 1 or not manifest.get('tables') or not all(app_table(n) for n in manifest['tables']):
            raise ValueError('Unsupported backup manifest')
        dump = root / 'database.dump'
        if hashlib.sha256(dump.read_bytes()).hexdigest() != manifest['dump_sha256']:
            raise ValueError('Backup content checksum mismatch')
        with psycopg.connect(**options) as conn:
            if conn.execute("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%' AND c.relkind IN ('r','p','v','m','S','f')").fetchone()[0]:
                raise ValueError('Restore target must be empty')
        run(['pg_restore', '--single-transaction', '--exit-on-error', '--no-owner', '--no-acl',
             '--dbname', options['dbname'], str(dump)], env=pg_env(options))
        with psycopg.connect(**options) as conn:
            conn.execute('BEGIN ISOLATION LEVEL REPEATABLE READ')
            restored = inventory(conn)
            if json.loads(json.dumps(restored)) != manifest['tables']:
                raise ValueError('Restored rows or schema do not match the snapshot')
            for name in restored:
                identities = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s AND is_identity='YES'", (name,)).fetchall()
                for (column,) in identities:
                    sequence = conn.execute('SELECT pg_get_serial_sequence(%s,%s)', ('public.' + name, column)).fetchone()[0]
                    last, called = conn.execute(sql.SQL('SELECT last_value,is_called FROM {}').format(sql.Identifier(*sequence.split('.')))).fetchone()
                    maximum = conn.execute(sql.SQL('SELECT max({}) FROM public.{}').format(sql.Identifier(column), sql.Identifier(name))).fetchone()[0]
                    if maximum is not None and (last < maximum or (last == maximum and not called)):
                        raise ValueError('Restored identity sequence would reuse an existing ID')
                conn.execute(sql.SQL('REVOKE ALL ON TABLE public.{} FROM PUBLIC').format(sql.Identifier(name)))
        return dict(verified=True, tables=len(restored), rows=sum(t['rows'] for t in restored.values()),
                    created_at=manifest['created_at'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    backup = commands.add_parser('create')
    backup.add_argument('--recipient', required=True)
    backup.add_argument('--output', required=True)
    recovery = commands.add_parser('restore')
    recovery.add_argument('--input', required=True)
    recovery.add_argument('--identity', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'create':
            result = create(os.environ['DATABASE_URL'], args.recipient, args.output)
        else:
            result = restore(os.environ['RESTORE_DATABASE_URL'], args.input, args.identity)
        print(json.dumps(result))
    except Exception:
        parser.exit(1, 'Backup operation failed; check tools, connection, recipient and empty local restore target. No credentials printed.\n')


if __name__ == '__main__':
    main()
