# Backups

The optional `backup` service dumps the database every day, encrypts the dump with
[age](https://github.com/FiloSottile/age) to a **public** key and keeps a bounded history. The
server only ever holds the public key, so a stolen server or volume cannot decrypt the backups,
and the server cannot either: keep the private key somewhere else, and test a restore once.

## Set up

1. On your own computer (not the server) create a key pair:

   ```bash
   age-keygen -o finpilot-backup.key      # prints "Public key: age1..."
   ```

   Keep `finpilot-backup.key` in a password manager or on another machine. Without it the backups
   are unreadable.
2. On the server set `BACKUP_AGE_RECIPIENT=age1...` (the public key) in `.env`. The service refuses
   to start with a private key (`AGE-SECRET-KEY-...`) or no key.
3. Start it: `docker compose --profile backup up -d`.

| variable | default | meaning |
|---|---|---|
| `BACKUP_AGE_RECIPIENT` | none | age public key the dumps are encrypted to (required) |
| `BACKUP_HOUR` | `2` | hour of the day (UTC, 0-23) of the daily dump |
| `BACKUP_KEEP_DAILY` | `14` | newest dump of each of the last N days is kept |
| `BACKUP_KEEP_WEEKLY` | `8` | newest dump of each of the last N weeks (Monday based) |
| `BACKUP_KEEP_MONTHLY` | `12` | newest dump of each of the last N months |
| `BACKUP_RUN_ON_START` | `false` | also run one backup when the service starts |

Files are named `finpilot-YYYYmmdd-HHMM.dump.age` and live in the `backups` volume
(`<project>_backups`, `docker volume ls`). The marker file `.last_success` holds the time of the last
good dump. Read the log with `docker compose logs backup`. A dump is a `pg_dump --format=custom`
stream piped straight into age: no plaintext copy is written to disk. To keep backups on another
disk, replace the volume in a `docker-compose.override.yml`:

```yaml
services:
  backup:
    volumes:
      - /mnt/external/finpilot-backups:/backups   # must be writable by uid 70 (postgres)
```

Backups cover the database only. Also keep `.env` (above all `TOKEN_ENCRYPTION_KEY`, without it
stored Gmail, AI and agent credentials cannot be decrypted) in a safe place.

## Restore

Do this on a trusted machine that has the private key, with the stack from the same repository.

1. Copy a dump out of the volume (newest is last in `ls`):

   ```bash
   docker compose exec backup ls /backups
   docker compose cp backup:/backups/finpilot-20260101-0200.dump.age .
   ```
2. Decrypt it with the private key:

   ```bash
   age -d -i finpilot-backup.key -o finpilot.dump finpilot-20260101-0200.dump.age
   ```
3. Stop the app so nothing writes during the restore, then load the dump into the database. For a
   fresh install start only the database first (`docker compose up -d db`); on an existing install
   `--clean --if-exists` replaces the current tables:

   ```bash
   docker compose stop web api
   docker compose exec -T db sh -c 'pg_restore --clean --if-exists --no-owner --role="$APP_DB_USER" -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < finpilot.dump
   ```
4. Start everything: `docker compose up -d`. The API applies any newer migrations on start. Use the
   same `TOKEN_ENCRYPTION_KEY` as the backed-up installation.
5. Delete `finpilot.dump` (it is not encrypted).

The backup service connects as the read-only `BACKUP_DB_USER` (it can dump, not change anything), so a
restore runs as the superuser inside the `db` container; `--role` makes the application role the owner
of the restored tables, which the api needs to apply migrations. The self-test below creates throwaway
databases and therefore needs superuser credentials (`-e PGUSER=... -e PGPASSWORD=...`, as
`scripts/smoke.sh` does).

The script has a built-in check, also run by `scripts/smoke.sh`: `docker compose --profile backup run
--rm --no-deps backup --self-test` tests retention and a dump, encrypt, decrypt, restore round trip on
throwaway databases.
