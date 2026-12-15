# Render staging deployment (manual review required)

This is an authenticated dry-run pilot, NOT a production launch. The static React
build is already tracked in Git; the Python build installs backend dependencies.
If frontend source changes later, rebuild and commit the static assets first.

## Before deploying

- Rotate exposed credentials including Neon password and Flask secret, and make
  the GitHub repository private. Verify the latest branch with the backend,
  frontend and PostgreSQL tests. Keep local database backups.
- Obtain company authorization for hosted staging. Use a dedicated approved
  staging database with synthetic data; do not expose real lead/contact data.
  The existing migrated test database may be used only if approved and verified
  to contain no real outreach data.
- Create a named admin account locally if none exists using
  `python manage_users.py stagingadmin admin` with a unique password.
  Use a staging-specific accounts file if desired by setting ACCOUNTS_FILE to a
  private local path before running manage_users.py; do not commit it.
- Create a new independent session secret using
  `python -c "import secrets; print(secrets.token_hex(32))"`.
  Transfer privately into Render, never chat or Git.

## Render dashboard

Create a New Web Service using the connected private GitHub repository, select
the reviewed feature branch for staging (main only after review), Python runtime,
Singapore, Free plan for testing, automatic deploys Off. Leave root directory
empty (project files are at repository root). Set:

- Build: `python -m pip install -r requirements.txt`
- Start: `python app.py` (Waitress + existing guarded workers)
- Health check path: `/healthz` (liveness only, does not query Neon)

Set all environment values from render.yaml manually. For DATABASE_URL use the
rotated direct TLS connection string for the approved test database. For
SECRET_KEY use the new secret. Keep ACCOUNTS_FILE=/etc/secrets/accounts.json.
Do not override Render's PORT. Add the file accounts.json under Environment >
Secret Files, using only its private contents. Never commit it.

Do not copy the entire local .env. Keep all integration keys absent initially;
add rotated provider keys only as needed for explicit approved diagnostics.
Keep test mode, page fetching, live sends, reply sync and automation disabled.

If using the optional Blueprint instead, add the named accounts secret file
before expecting startup to succeed; an initial deploy without it fails closed.

## Verify

Check Render logs for successful startup and visit /healthz ({"status":"ok"}).
Verify unauthenticated /api/status returns 401, HTTPS login with named admin,
dashboard, lead and draft history, audit, logout and no real emails. Verify the
database manually with check_postgres.py from the approved local environment.
Do not use the health endpoint as proof of database or provider availability.

Free instances can sleep and have ephemeral files; they are not suitable for
reliable scheduled work or company production. Secret files are provisioned by
Render on deploy and user changes to runtime files are not persistent. Before
production, review access controls, backup/restore, monitoring, concurrency,
rate limiting, account lifecycle and worker hosting; use a suitable paid service
and an approved separate production database. Never enable live sending on the
basis of this staging configuration alone.
