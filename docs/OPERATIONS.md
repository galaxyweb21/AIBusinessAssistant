# Operations runbook

## Environments and required settings
Production needs: `DEBUG=False`, `SECRET_KEY`, `DATABASE_URL` (Postgres), `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `GROQ_API_KEY`, and `EMAIL_HOST*` (password reset). See `.env.example` for everything else. Never commit `.env`.

## Health and monitoring
- `GET /healthz` returns 200 `{"status":"ok"}` when the database is reachable, 503 otherwise. Point the platform health check and an uptime monitor (e.g. UptimeRobot) at it.
- Every response carries `X-Request-ID`; the same id is in log lines (`[request-id]`). Quote it when investigating an error.
- Error tracking: `pip install sentry-sdk` and set `SENTRY_DSN` (PII is not sent).
- Logs of interest: `rbac` (would-deny / deny), `csp` (violations), `django.request` (errors).

## Backups
- Managed Postgres (Render, RDS, ...): enable the provider's automated backups / point-in-time recovery. That is the primary backup.
- Extra, portable copy: `python manage.py backup_database --keep-days 14` (or `./backup.sh`). Needs `pg_dump` for Postgres. Files are gzip, mode 600, in `backups/` (or `BACKUP_DIR`). **Copy them off the server**; the Render disk is ephemeral.
- Restore (Postgres): `gunzip -c db-<stamp>.sql.gz | psql "$DATABASE_URL"` into an empty database. Restore (SQLite): `gunzip -c db-<stamp>.sqlite3.gz > db.sqlite3`.
- **Test a restore at least quarterly**; an untested backup is a hope, not a backup.

## Releases
**Running the tests:** `python run_tests.py` is the quick mode (everything except the browser tests, about 20 seconds: use it after every small change); `python run_tests.py full` runs everything including the browser tests (about 4 minutes: run it before you deliver); `python run_tests.py browser` runs only the browser tests. Anything else is passed to `manage.py test` (for example `python run_tests.py AIBusinessAssistant.tests.test_stocktake`).

CI (`.github/workflows/ci.yml`) runs lint, `check`, `check --deploy`, a migration-drift check, the tests and `pip-audit`. Deploy only from green builds. `build.sh` runs `migrate` and `collectstatic`; it never runs `makemigrations`.

## Access control rollout (`RBAC_MODE`)
1. Run in `audit` (default) and watch the `rbac` log for `WOULD-DENY` lines for a few days.
2. Adjust the policy table in `accounts/rbac.py` if a legitimate user would be blocked.
3. Set `RBAC_MODE=enforce`. Roll back by setting it to `audit`. No redeploy of code is needed.

## Secrets rotation
Rotate `SECRET_KEY` (logs everyone out), the database password, `GROQ_API_KEY` and the email password if they were ever shared, committed or zipped. After rotating, redeploy and check `/healthz`.

## Incident quick checks
- Site down: `/healthz` (503 = database), platform logs, recent deploy.
- Users locked out of login: the lockout is per username+IP for 15 minutes (`LOGIN_MAX_FAILURES`, `LOGIN_FAILURE_WINDOW_SECONDS`); set `CACHE_URL` (Redis) if you run several workers.
- Voice control misbehaving: `VOICE_CONTROL_ENABLED=False` removes it for everyone instantly.

## Backups: local copy + email (works offline)

`python manage.py backup_database` always writes a compressed backup to `backups/` first (mode 600, old ones pruned after `BACKUP_KEEP_DAYS`). If `BACKUP_EMAIL_TO` is set (or `--email a@x.com,b@y.com`) it is also emailed:

- **No internet / mail server down / bad password:** nothing fails. The backup stays in `backups/outbox/` as *pending* and the command still exits 0. The next run delivers it. Only the newest pending backup is sent (older ones are superseded; their files stay on disk).
- **Retry often, cheaply:** schedule `python manage.py backup_database --flush-outbox` every 15-30 minutes alongside the daily backup. It does nothing when the outbox is empty.
- **Large databases:** files over `BACKUP_EMAIL_MAX_MB` are not attached; the email says so and the file stays on disk.
- **Privacy:** a backup contains all business data. Set `BACKUP_ENCRYPTION_KEY` to encrypt the attachment, and decrypt with `BACKUP_ENCRYPTION_KEY=... python manage.py backup_database --decrypt db-....gz.enc`. Keep the key somewhere other than your mailbox.
- **Restore (SQLite):** `gunzip db-....sqlite3.gz` and replace the database file. **PostgreSQL:** `gunzip -c db-....sql.gz | psql DATABASE_URL`.

Scheduling:
- Linux/macOS (cron): `0 2 * * *  cd /path/to/app && ./backup.sh` and `*/20 * * * *  cd /path/to/app && ./backup.sh --flush-outbox`
- Windows: Task Scheduler -> run `scripts\backup.bat` daily (and `scripts\backup.bat --flush-outbox` every 20 minutes).
- Render: a Cron Job service with the same commands (use a bucket or email, since the web disk is ephemeral).

## Automatic backups, backup page and restore

**Automatic:** with `BACKUP_AUTO=True` (default) the web process runs a daily backup at `BACKUP_AUTO_TIME` (default 02:00, server time). If the app was off at that time it backs up as soon as it is running again; a failed run is retried after 30 minutes; pending emails are retried every 10 minutes. Several workers are safe (lock file + shared `status.json`). It never starts for `manage.py` commands or tests. Set `BACKUP_AUTO=False` if you prefer cron / Task Scheduler (see above). It needs the app to be running: a host that sleeps when idle (e.g. free tiers) will only back up while awake.

**MySQL / MariaDB (XAMPP):** backups work on MySQL. The app looks for `mysqldump` on the PATH, in `MYSQLDUMP_PATH`, and in the usual XAMPP, WAMP, Laragon, MariaDB and MySQL folders (for XAMPP: `C:\xampp\mysql\bin`). If it is not found, or it fails, the app writes the backup itself (structure and rows as a `.sql` file), so a backup is made either way. The database password is never put on a command line. Restore uses the `mysql` program (`MYSQL_PATH` to point at it) and falls back to running the file itself when it was made by the built-in backup. Restore needs the tool-free path only for backups the app wrote; rehearse a restore on a copy of the database first, because the MySQL restore has not been run against a real server here.

**Backup page:** *Backups* in the sidebar (`/accounts/backups/`) shows health, the schedule, email status, pending emails and saved files, with **Back up now**, **Retry email now** and downloads. It is limited to **superusers**: a backup contains every business's data, so tenant admins cannot see or download them. Downloads are written to the audit log. Create a platform operator with `python manage.py createsuperuser`.

**Restore:**
```
python manage.py restore_database --latest            # newest backup
python manage.py restore_database db-20260101-020000.sqlite3.gz
python manage.py restore_database FILE.enc            # encrypted email attachment (needs BACKUP_ENCRYPTION_KEY)
```
It validates the file, saves a `db-pre-restore-...` snapshot of the current data, asks you to type `yes` (or pass `--yes`), restores, then runs `migrate`. To undo a restore, restore the pre-restore snapshot. Stop the app during a restore. The SQLite path is tested; the PostgreSQL path (needs `psql`; drops and recreates the `public` schema) is not tested here, so rehearse it on a copy first.

## Browser tests

`AIBusinessAssistant/tests/test_browser.py` drives real headless Chromium against a live server with the CSP **enforced**: screens load without JS errors or policy violations, voice consent/navigation/help, destructive phrases ignored, the POS cart by click and by voice (including the confirm dialog), and a full voice-driven sale that opens the receipt in a new tab. They skip themselves when Chromium is missing: `pip install -r requirements-dev.txt && playwright install chromium`.

## Local development server

Use a development `.env` (`DEBUG=True`, blank `DATABASE_URL`) and open **http://127.0.0.1:8000** (plain `http`). `runserver` never enforces HTTPS, even if `DEBUG=False` is copied from production. If the browser insists on `https://localhost` ("You're accessing the development server over HTTPS"), it remembered an old HSTS/redirect: open `http://127.0.0.1:8000` instead, or clear it (Chrome/Edge: `chrome://net-internals/#hsts` -> *Delete domain security policies* -> `localhost` and `127.0.0.1`; Firefox: Clear history -> *Site settings* for localhost).


## Content Security Policy and nicknames

- CSP is **enforced** by default. If a page misbehaves after a customisation, set `CSP_MODE=report-only` in `.env` and restart to get the old log-only behaviour, then fix the offending inline script/style source and switch back to `enforce`.
- Product nicknames are managed at Inventory → Voice Nicknames (management roles only). They are included in the database backups like any other data.

**MySQL: convert old MyISAM tables to InnoDB.** `python manage.py migrate` (or `check --database default`) warns "N table(s) are not InnoDB" when the database still uses MyISAM, the old XAMPP default. MyISAM cannot roll back a half-finished sale or stock change and its tables are the ones that get "marked as crashed" after a power cut. Make a backup, then run `python manage.py convert_innodb` (lists what would change), then `python manage.py convert_innodb --apply` (converts one table at a time, keeps going if one fails, and says what is left). Afterwards put `default-storage-engine=InnoDB` under `[mysqld]` in `my.ini` and restart MySQL so tables created later match. A table reported as crashed must be repaired first (`REPAIR TABLE <name>;`). Note that the test database is created with the server's default engine, so the same warning shows during tests until that setting is changed.

**Upgrading by copying files over an old folder** leaves stale files behind (for example an old `tests` folder next to `manage.py`, which breaks a plain `manage.py test` with "module incorrectly imported"). Prefer extracting the new zip to a fresh folder and copying only your `.env`, `media/` and local settings into it.

**MySQL: add the missing database foreign keys.** Tables that were created as MyISAM never received their foreign keys, and converting to InnoDB does not add them. Without them the database cannot refuse a row that points at nothing. After `convert_innodb --apply`, make a backup and run `python manage.py add_foreign_keys` (a dry run: it lists the links already in place, the ones that are missing and safe, and any "orphan" rows that point at a record that no longer exists, with example ids). Then `python manage.py add_foreign_keys --apply` adds only the safe links, one at a time, and keeps going if one fails. Orphan rows are never deleted or changed by the command: look at the ids it shows, restore or remove those rows yourself, then run it again. A failure usually means the two columns have different types. Use `--app sales` to do one app at a time; adding a link to a very large table locks it for a moment, so do it when the shop is closed.

**MySQL: clear the orphan rows that block a foreign key.** `python manage.py fix_orphans` (a dry run) lists every row that points at something that no longer exists: the table and column, the ids, a few of the row's values, whether the fix is "set the link empty" (columns that may be empty) or "remove the row", and what else removing it would take with it. Look at them first: rows left behind by test data are safe to remove. Make a database backup, then `python manage.py fix_orphans --apply` saves a copy of every affected row (and anything removed with it) to a JSON file in the backups folder, then fixes them in one all-or-nothing step; `python manage.py loaddata <that file>` puts them back. Add `--then-add-keys` to run `add_foreign_keys --apply` straight afterwards.

**Switching permissions to enforce (go-live checklist).**
1. Keep `RBAC_MODE=audit` through a normal working week and open the Permissions check page (Admin only). Wait for "Ready to enforce", or deal with each person it lists (usually: give them the right role under Staff).
2. Make sure the owner is an active Admin and at least one other Admin exists (the page warns if not).
3. In `.env` set `RBAC_MODE=enforce` and restart. Sidebar links a role cannot open disappear; a blocked page sends the person back to the dashboard with a message, and the attempt is logged.
4. To go back instantly, set `RBAC_MODE=audit` and restart. The automated test suite includes a dress rehearsal that opens every page as every role under enforce.


## Trying the app on a phone before deploying

- **Same Wi-Fi (layout, touch, scrolling):** set `ALLOWED_HOSTS=<your PC's address>` in `.env` (for example `192.168.1.20`; `ipconfig` shows it), run `python manage.py runserver 0.0.0.0:8000`, open `http://192.168.1.20:8000` on the phone and allow Python through the Windows firewall. Plain http is not a "secure context", so the installable app, the offline till and the microphone do **not** work this way.
- **HTTPS tunnel (everything, including offline till and voice):** keep running `runserver`, then start a tunnel (`cloudflared tunnel --url http://localhost:8000` or `ngrok http 8000`). Put the https host it prints in `.env` as `ALLOWED_HOSTS=<host>` and `CSRF_TRUSTED_ORIGINS=https://<host>`, restart `runserver`, open the https address on the phone. It uses your local database.
- **Render / Docker:** `render.yaml` and the `Dockerfile` are ready. Both run with `DEBUG=False`, which forces https and secure cookies, so they need a real https address in front. Set the variables listed in `render.yaml` in the dashboard (`DATABASE_URL`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, ...). A free Render service sleeps when idle and its disk is erased on redeploy: fine for a trial, not for real shop data. The offline till can be tested on Render because Render serves https.

### Backup formats
SQLite: `.sqlite3.gz`. MySQL/Postgres with client tools: `.sql.gz`. PostgreSQL without `pg_dump` (Render), or `BACKUP_FORMAT=json`: `.json.gz` (data only, structure rebuilt by `migrate`; restorable on any engine).
