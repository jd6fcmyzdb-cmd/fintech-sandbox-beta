# Database backup and isolated recovery

## Hosted automatic snapshots (configured 2026-12-01)

The Northflank `fintech-db` addon now has a saved weekly Snapshot schedule:
Sunday 22:00 UTC, equivalent to **Monday 07:00 Asia/Seoul**, retained for
28 days. The Free account rejected a daily schedule; no paid upgrade was made.
The first scheduled run after setup is 2026-12-07 07:00 KST. A separate initial
disk snapshot, `fintech-baseline-20261201`, completed successfully on setup day
(6 GB volume, about 40 seconds). The schedule is managed by Northflank and does
not depend on this PC or a Codex automation.

Check Addons → fintech-db → Backup schedules for the saved policy, and Backups
for completion/failure status. Weekly snapshots can lose up to a week's changes
if the database fails just before the next backup. They stay with the same
provider/account; they are not an independent offsite export. Do not use the
production Restore control as a test: it replaces the running database.
The baseline disk snapshot has **not** been restored over production. The
isolated recovery verification below applies to the separate encrypted logical
archive format, not to this provider's disk snapshot format.

On setup day, a fresh provider-native logical dump was also restored into an
isolated local PostgreSQL 17 database. Its CREATE DATABASE/reconnect wrapper was
removed so the dump could only target the test database, and the provider's
`pg_stat_kcache` monitoring extension was excluded. All **49 application tables
and 25,122 rows** were then encrypted with the existing operator recipient,
re-exported into an independent drill archive, and restored into a second empty
local database. Canonical row hashes and application schemas matched. The durable
operator copy is outside the repository at
`E:/fintech-private-backups/fintech-production-20261201.age`; the private recovery
identity remains separate. The temporary unencrypted download was removed after
archive checksum verification. No restored workers or push jobs were executed.

## Encrypted logical exports and isolated recovery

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
- This command remains a **manual encrypted export and local recovery drill**.
  The hosted weekly disk snapshots above are a separate mechanism. A local-only
  export cannot protect against losing the whole computer; independent automatic
  offsite exports still need a destination and separate recovery-key custody.
- Restore into production is intentionally not supported by this command.
  Disaster recovery needs a separately reviewed empty cloud database, secure
  Secrets transfer, verification, and controlled service cutover.
