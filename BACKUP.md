# Database backup and isolated recovery

This is an operator command, not a web endpoint. It does not change production
tables or stop quote monitoring. PostgreSQL 17 `pg_dump` uses the same exported
read-only snapshot as the row-count/schema/SHA-256 inventory. All known app
tables in `public` are included; unknown `fintech_` tables cause failure.

## Encryption key

On the operator's computer, run `age-keygen -o identity.txt`. Protect that file
with user-only filesystem permissions and keep a second private offline copy.
Only the public `age1...` recipient goes to the server. Losing the private key
means encrypted backups cannot be recovered. Never commit keys or archives.

## Create on the running server

The Docker image includes PostgreSQL 17 client tools and age. In the authorized
Northflank service Shell, using its existing DATABASE_URL environment variable:

```sh
umask 077
python app/backup.py create --recipient age1YOUR_PUBLIC_KEY --output /data/fintech-YYYYMMDD-HHMM.age
```

Record the returned archive SHA-256, timestamp, table and row counts. Download
the encrypted archive through an authenticated operator transfer, or an
operator-controlled one-time receiver. Compare SHA-256 after transfer. Keep it
outside the repository, separately from the decryption identity. The service
filesystem is ephemeral: an archive left only in `/data` is not a durable backup.

## Isolated recovery drill

Use **only backups created by this project and verified against the recorded
checksum**. PostgreSQL dumps can execute SQL; age encryption is not a sender
signature. Never restore untrusted archives.

Start a fresh local PostgreSQL 17 database called `fintech_restore_test`.
Set RESTORE_DATABASE_URL in the operator process environment (do not paste a
production URI into command arguments). Then:

```sh
python app/backup.py restore --input /private/fintech-YYYYMMDD-HHMM.age --identity /private/identity.txt
```

The command rejects remote databases, other database names, and targets with
existing tables/views/sequences. It verifies the encrypted file before any
database writes and restores in one transaction without DROP/--clean. It checks
every restored table's row count, canonical row hash, columns and RLS flag,
checks that identity sequences will not reuse IDs, and removes PUBLIC table
privileges. It never starts app background workers: restored push jobs must not
send duplicate notifications. Discard the isolated test environment after the
drill when no longer needed.

## Coverage and limitations

- Includes account password hashes/sessions, holdings, rules, quote cache,
  alerts, validation history, push subscriptions/jobs, app settings/DB-stored
  VAPID keys, AI quota records, and shared market tables if present.
- Does **not** include Northflank Secrets/environment variables, keys stored
  only in those Secrets, source code, deployment configuration, or external
  services. Keep those separately through the platform's secure management.
- This command is a **manual encrypted backup and local recovery drill**, not
  a scheduled or offsite backup service. A local-only copy cannot protect
  against losing the whole computer. Automatic offsite retention needs a
  destination, schedule and separate recovery-key custody plan.
- Restore into production is intentionally not supported by this command.
  Disaster recovery needs a separately reviewed empty cloud database, secure
  Secrets transfer, verification, and controlled service cutover.
