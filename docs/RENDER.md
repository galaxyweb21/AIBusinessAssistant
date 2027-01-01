# Deploying on Render (step by step)

1. **Rotate the secrets first.** New Groq key, new Gmail app password, new `SECRET_KEY` (Render can generate one). The database is new on Render, so it gets a new password automatically.
2. **Put the project on GitHub** (private repository). `.env`, `db.sqlite3`, `backups/` and `media/` are already ignored by `.gitignore`.
   ```
   cd C:\django\venv\projects\AIBusinessAssistant
   git init            (skip if it is already a git repository)
   git add .
   git status          (check .env is NOT listed)
   git commit -m "Deploy"
   git branch -M main
   git remote add origin https://github.com/YOUR_NAME/YOUR_REPO.git
   git push -u origin main
   ```
3. **Database.** Render allows only one free Postgres per workspace, so use an external one (next section) or Render's own paid/free one. Have its connection string ready.
4. **Render dashboard:** New > **Blueprint**, connect GitHub, choose the repository. Render reads `render.yaml` and proposes the web service `ai-business-assistant`. Fill in the variables it asks for:
   | Variable | Value |
   |---|---|
   | `DATABASE_URL` | the Postgres connection string (see below) |
   | `ALLOWED_HOSTS` | your service host without https, e.g. `ai-business-assistant.onrender.com` |
   | `CSRF_TRUSTED_ORIGINS` | `https://ai-business-assistant.onrender.com` |
   | `GROQ_API_KEY` | your new key |
   | `DJANGO_SUPERUSER_USERNAME`, `_EMAIL`, `_PASSWORD` | the platform operator account (needed for the Backups page) |
   | `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | see the email note below |
   If Render gives the service a different name or host, use the host it shows at the top of the service page and change the two variables under Environment.
5. Click **Apply**. The build installs the packages, runs the migrations, collects static files and creates the operator account. The first build takes several minutes. Watch the **Logs** tab; when it says "Build completed successfully" and the service shows **Live**, open the address.
6. **Check:** `https://<host>/healthz` shows OK; the login page opens; log in with the operator account; register your first business; make a test sale.
7. **Remove the three `DJANGO_SUPERUSER_*` variables** (Environment tab) once the account exists, then **Save, rebuild and deploy**.
8. **Phone:** open the address, use the Install app button, open the till once, then try the offline test.

## Using a free Postgres from another provider (Neon)
1. Create a free project at neon.com. Make it a **separate project for this app**: never point two apps at the same database, their tables (`auth_user`, `django_migrations`, ...) would collide. Choose the region closest to your Render service.
2. In the project's **Connect** dialog turn **Connection pooling off** and copy the **direct** connection string (`postgresql://user:password@ep-....neon.tech/dbname?sslmode=require`).
3. Paste it as `DATABASE_URL` on Render. The app already requires SSL and now checks a connection is alive before using it, so a database that went to sleep wakes without errors (the first request after a pause is slower).
Supabase also works (use the direct or session connection, not the transaction pooler), but it pauses a free project after a week without use and you must resume it by hand. Free limits change; check the provider's pricing page.
- The app's own daily backup uses `pg_dump`, which Render's Python environment does not have, so on Render it will log a backup error. Use the provider's restore feature and export from your own PC when you need a copy (`pg_dump "<connection string>" > backup.sql`).

## Free plan limits you must know
- The service **sleeps after 15 minutes without visits** and takes about a minute to wake. Scheduled jobs (daily backup, summary email, debtor reminders) only run while it is awake.
- Render's own free **database expires after 30 days** and has no backups. An external free database has its own limits (see above). Use free tiers for trying the app, not for real shop records.
- The **disk is erased** on every restart or deploy: product photos and other uploads are lost unless you configure the S3 settings (`requirements-s3.txt`), and the app's own backups in `backups/` disappear too.
- **Email through Gmail (SMTP ports 465/587) is blocked on the free plan:** password reset, emailed backups, summary emails and debtor reminders will not send. Paid plans allow SMTP.
- No shell access: the operator account comes from the `DJANGO_SUPERUSER_*` variables above.

## For real use
Move the service to a paid instance (always on) and the database to a paid Postgres plan (backups, no expiry), and add object storage for uploads. The app needs no code change for this: change the plans in the dashboard.

## If something fails
- `DisallowedHost`: `ALLOWED_HOSTS` does not match the host in the address bar.
- Login or forms give "CSRF verification failed": `CSRF_TRUSTED_ORIGINS` is missing `https://` or the exact host.
- Build fails at `migrate`: the `DATABASE_URL` variable is missing; check it is linked to `ai-business-assistant-db`.
- Blank or unstyled pages: check the build log for `collectstatic` errors.

## Build error "No matching distribution found for psycopg-binary==3.2.13"
Render built with the newest Python (the log says "Using Python version 3.15.x via environment variable PYTHON_VERSION"). The app is tested on Python 3.12. In the service's **Environment** tab set `PYTHON_VERSION` to `3.12.10` (or delete the variable, the repository's `.python-version` file says 3.12.10), then **Manual Deploy > Clear build cache & deploy**.

## Backups on Render

`pg_dump` is not available on Render, so the app makes a portable JSON backup instead (`db-*.json.gz`). Turn on `BACKUP_AUTO=True` and set `BACKUP_EMAIL_TO=you@example.com` so every backup is emailed to you. The disk is erased on each deploy, so an emailed or downloaded copy is the only safe one. Restore with `python manage.py restore_database <file> --yes` in the Render shell, or on your own computer against any database.
