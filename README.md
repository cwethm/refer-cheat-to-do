ls
# refer-cheat-to-do

API-first foundation for a web-first information continuity, ToDo, research, and knowledge-refinement application.

## Current MVP scope

This repository currently contains **MVP 1** work in progress:

- CakePHP 5 application skeleton with PostgreSQL-first configuration
- JSON API conventions and a health-check endpoint
- session-based authentication (`/api/auth/*`)
- ToDo capture and inbox endpoints (`/api/todos`)
- tags and todo/tag association endpoints (`/api/tags`, `/api/todos/{id}/tags/{tagId}`)
- database migrations for `users`, `todos`, `tags`, and `todos_tags`
- PHPUnit, coding standards, and static analysis setup
- devcontainer/Docker-compatible development environment
- GitHub Actions CI

There is no public self-registration. The first account is created from the
console with `bin/cake set_user_password`
(see [Step 9](#9-create-the-first-user-account)); after that, a signed-in user can
invite someone by email from the **Account** view, and a locked-out user can reset
their password by email. Both need outgoing mail (`EMAIL_TRANSPORT_DEFAULT_URL`).

## Technology stack

- PHP 8.3+
- CakePHP 5
- PostgreSQL
- REST/JSON API
- PHPUnit
- Composer
- Docker/devcontainer
- GitHub Actions

## Repository structure

```text
.
├── .devcontainer/
├── .github/
│   └── workflows/
├── bin/
├── config/
│   └── Migrations/
├── docs/
│   ├── adr/
│   └── slices/
├── plugins/
├── src/
├── templates/
├── tests/
│   ├── e2e/
│   └── js/
├── webroot/
├── composer.json
├── package.json
├── playwright.config.mjs
├── phpcs.xml
├── phpstan.neon
├── phpunit.xml.dist
└── README.md
```

## Authoritative design documents

- [docs/application-design.md](docs/application-design.md)
- [docs/plan-nextcloud-huginn.md](docs/plan-nextcloud-huginn.md) (current direction)
- [docs/adr/](docs/adr/)

The previous roadmap, slice contracts and intended-use documents are retired and live in
[docs/archive/](docs/archive/). Do not consult them unless specifically asked.

## Shared folder viewer

The `/app` workspace has a set of **From the share** views that read a shared folder of Markdown files
(tasks, research threads, proposals, jobs) through `index.json`: **Active tasks**, **Research threads**,
**Search**, **Proposals** and **Queue**. The folder is either a local directory (`SHARE_SOURCE=local`,
`SHARE_LOCAL_PATH`, which defaults to `samples/RCT-test`) or a Nextcloud folder over WebDAV
(`SHARE_SOURCE=webdav` with `SHARE_WEBDAV_BASE_URL`, `SHARE_WEBDAV_USER`, `SHARE_WEBDAV_ROOT` and
`SHARE_PASSWORD_FILE`). The password is read from that file on the server and never reaches the browser.

Since slice V2 the viewer can also **ask for changes**. It never edits a task, thread or proposal itself.
Each action creates one new file in the share's `jobs/` folder, which the worker picks up on its next poll
(about two minutes) and applies. The page says the action is *queued*, not done, until the worker has run.

| Where | Action | Job queued |
| --- | --- | --- |
| A pending proposal | **Accept** or **Reject** | `apply` or `reject` for that proposal |
| A task | **Mark done** (or **Reopen** on a finished task) | `edit` with `set_status` |
| A task or thread | **Add a note** (up to 2,000 characters) | `edit` with `append_note` |
| A thread | **Ask local AI** (up to 4,000 characters) | `prompt`; the answer returns later as a proposal |

The **Queue** view lists recent jobs (queued, running and failed ones, and those finished in the last 14 days)
with what each asks for, which record it concerns, its status and, for a failure, the reason. Failed jobs are
listed first. It refreshes itself every 20 seconds while it is open. A job still queued after ten minutes is
flagged, because the worker may not be running.

The endpoint is `POST /api/share/jobs`. It checks the request strictly, allows 60 jobs per user per hour
(`RateLimit.share_job_account`), and writes `jobs/j-NNNN.md` with the front matter built on the server; text
the user typed is only ever the body of the file. Writing needs edit rights on the shared folder: see
`docs/huginn-setup.md`. `tests/e2e` runs against a throwaway copy of `samples/RCT-test`, never the sample itself.

## Installing an instance on a new server

The steps below install a production instance on a single Linux host running
nginx + PHP-FPM, with PostgreSQL either on the same host or as a managed
service. Commands use Ubuntu 24.04 LTS package names; adapt them for other
distributions. Replace `todo.example.com`, paths, and credentials with your own
values.

### 0. Requirements

| Component | Version | Notes |
| --- | --- | --- |
| PHP (CLI + FPM) | 8.3 or newer | extensions `intl`, `mbstring`, `pdo_pgsql` are required by `composer.json` |
| Composer | 2.x | used to install PHP dependencies |
| PostgreSQL | 14 or newer (16 is used in CI and the devcontainer) | local or managed |
| Web server | nginx, or Apache with `mod_rewrite` | document root must be the `webroot/` directory |
| Git | any recent version | used to deploy and update the code |
| Outbound HTTPS | — | required so Composer can reach packagist.org |

### 1. Install system packages

```bash
sudo apt update
sudo apt install -y git unzip curl nginx postgresql postgresql-client \
  php8.3-cli php8.3-fpm php8.3-intl php8.3-mbstring php8.3-pgsql php8.3-xml php8.3-curl
```

Omit the `postgresql` package when you use a managed database. Replace `nginx`
with `apache2 libapache2-mod-fcgid` if you plan to use Apache2 (see
[Step 8, Option B](#option-b-apache2--php-fpm)). Install
Composer 2 following the instructions on <https://getcomposer.org/download/>,
then confirm the toolchain:

```bash
php -v
php -m | grep -E 'intl|mbstring|pdo_pgsql'
composer --version
```

### 2. Deploy the code

```bash
sudo mkdir -p /var/www/refer-cheat-to-do
sudo chown "$USER":www-data /var/www/refer-cheat-to-do
git clone https://github.com/cwethm/refer-cheat-to-do.git /var/www/refer-cheat-to-do
cd /var/www/refer-cheat-to-do
```

### 3. Create the PostgreSQL role and database

For a PostgreSQL instance on the same host:

```bash
sudo -u postgres createuser --pwprompt refer_cheat_to_do
sudo -u postgres createdb --owner=refer_cheat_to_do refer_cheat_to_do
```

Making the application role the database owner matters on PostgreSQL 15 and
newer, where non-owners cannot create objects in the `public` schema. If the
role does not own the database, grant schema rights explicitly:

```sql
GRANT ALL ON SCHEMA public TO refer_cheat_to_do;
```

For a managed database, create the database through the provider console and
note the host, port, database name, credentials, and whether TLS is mandatory
(see `DATABASE_URL` in the [environment variable reference](#environment-variable-reference)).

### 4. Configure environment variables

All runtime configuration is read from environment variables by `config/app.php`
and `config/app_local.php`. There are two supported ways to supply them:

- **Process environment (recommended for servers).** Set the variables in the
  PHP-FPM pool for web requests and export them in the shell/systemd unit used
  for console commands.
- **`.env` file in the repository root.** `config/bootstrap.php` loads
  `.env` only when `APP_NAME` is not already present in the environment *and*
  the `josegonzalez/dotenv` package is installed. That package is a **dev**
  dependency, so a `.env` file combined with a `--no-dev` install (and no
  `APP_NAME` exported) fails with a missing-class error. Use the process
  environment for `--no-dev` installs, or install dev dependencies if you
  prefer `.env`.

Generate a unique application salt:

```bash
php -r 'echo bin2hex(random_bytes(32)), PHP_EOL;'
```

Add the variables to the PHP-FPM pool, for example in
`/etc/php/8.3/fpm/pool.d/www.conf`:

```ini
env[APP_NAME] = refer-cheat-to-do
env[APP_ENV] = production
env[DEBUG] = false
env[SECURITY_SALT] = paste-the-generated-salt-here
env[APP_FULL_BASE_URL] = https://todo.example.com
env[DB_HOST] = 127.0.0.1
env[DB_PORT] = 5432
env[DB_DATABASE] = refer_cheat_to_do
env[DB_USERNAME] = refer_cheat_to_do
env[DB_PASSWORD] = the-database-password
```

`APP_FULL_BASE_URL` is mandatory whenever `DEBUG=false`: `HostHeaderMiddleware`
returns a 500 error when it is missing and rejects requests whose `Host` header
does not match it.

For console commands (migrations, maintenance), keep the same values in a
root-owned file such as `/etc/refer-cheat-to-do.env` (`chmod 600`) and load it
before running `bin/cake`:

```bash
set -a; . /etc/refer-cheat-to-do.env; set +a
```

### 5. Install PHP dependencies

```bash
composer install --no-dev --no-interaction --optimize-autoloader
```

The `post-install-cmd` hook (`App\Console\Installer`) copies
`config/app_local.example.php` to `config/app_local.php` when that file is
missing and creates the writable `logs/` and `tmp/` directories.
`config/app_local.php` only reads environment variables, so it needs no manual
editing. Drop `--no-dev` if you also want to run the test suite or use a `.env`
file on this server.

### 6. Run database migrations

```bash
bin/cake migrations migrate -c default
bin/cake migrations status -c default
```

This creates the `users`, `todos`, `tags`, and `todos_tags` tables.

If this step reports `password authentication failed`, PostgreSQL was reached,
but rejected the database login; no migrations can run until that login works.
Test the same host, port, database, and role configured for the application,
entering the configured database password at the prompt:

```bash
psql -h 127.0.0.1 -p 5432 -U refer_cheat_to_do -d refer_cheat_to_do -W \
  -c 'SELECT current_user, current_database();'
```

Substitute your configured connection details if they differ. If this also
fails, check the role and password with your database administrator. For a
local instance, an administrator can reset an existing role's password
interactively without putting it in shell history:

```bash
sudo -u postgres psql -d postgres
```

At the PostgreSQL prompt, run `\password refer_cheat_to_do`, then `\q`. Update
the application's database password to match, including the PHP-FPM environment
if used.

If `psql` succeeds but CakePHP fails, check the environment of the shell running
`bin/cake`, any `DATABASE_URL` override, and `config/app_local.php`. An exported
`APP_NAME` skips `.env` loading, so export all required database variables in
that case. PHP-FPM pool variables do not automatically reach console commands.
When sourcing a shell environment file, single-quote password values containing
`$` or other shell metacharacters, for example `DB_PASSWORD='your-password'`;
do not source the application's `.env` as a shell script. Retry migration status
to verify authentication before running migrations.

### 7. Set ownership and permissions

```bash
sudo chown -R "$USER":www-data /var/www/refer-cheat-to-do
sudo chmod -R g+w /var/www/refer-cheat-to-do/logs /var/www/refer-cheat-to-do/tmp
```

Only `logs/` and `tmp/` need to be writable by the PHP-FPM user; application
code does not. Authentication state is kept in PHP sessions, so PHP's
`session.save_path` must also be writable by the PHP-FPM user.

### 8. Configure the web server

The document root must be the `webroot/` directory. Use either the nginx or the
Apache2 instructions below — not both on the same host, because they would
compete for ports 80 and 443.

#### Option A: nginx + PHP-FPM

Create `/etc/nginx/sites-available/refer-cheat-to-do`:

```nginx
server {
    listen 80;
    server_name todo.example.com;

    root /var/www/refer-cheat-to-do/webroot;
    index index.php;

    location / {
        try_files $uri $uri/ /index.php?$query_string;
    }

    location ~ \.php$ {
        try_files $uri =404;
        include snippets/fastcgi-php.conf;
        fastcgi_pass unix:/run/php/php8.3-fpm.sock;
    }

    location ~ /\.(?!well-known) {
        deny all;
    }
}
```

Enable it and reload the services:

```bash
sudo ln -s /etc/nginx/sites-available/refer-cheat-to-do /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
sudo systemctl restart php8.3-fpm
```

With Apache, point the virtual host at either `webroot/` or the repository root
(the committed `.htaccess` files rewrite requests into `webroot/`), enable
`mod_rewrite` with `sudo a2enmod rewrite`, and set `AllowOverride All` for the
directory.

#### Option B: Apache2 + PHP-FPM

Install Apache2 and the FastCGI proxy module (skip `nginx` in
[Step 1](#1-install-system-packages) if you choose Apache):

```bash
sudo apt install -y apache2 libapache2-mod-fcgid
sudo a2enmod rewrite proxy_fcgi setenvif headers
sudo a2enconf php8.3-fpm
```

Create `/etc/apache2/sites-available/refer-cheat-to-do.conf`:

```apache
<VirtualHost *:80>
    ServerName todo.example.com

    DocumentRoot /var/www/refer-cheat-to-do/webroot

    <Directory /var/www/refer-cheat-to-do/webroot>
        Options FollowSymLinks
        AllowOverride All
        Require all granted
        DirectoryIndex index.php
    </Directory>

    <FilesMatch \.php$>
        SetHandler "proxy:unix:/run/php/php8.3-fpm.sock|fcgi://localhost"
    </FilesMatch>

    # Deny dotfiles except ACME challenges.
    <DirectoryMatch "/\.(?!well-known)">
        Require all denied
    </DirectoryMatch>

    ErrorLog ${APACHE_LOG_DIR}/refer-cheat-to-do-error.log
    CustomLog ${APACHE_LOG_DIR}/refer-cheat-to-do-access.log combined
</VirtualHost>
```

`AllowOverride All` is required so the committed `webroot/.htaccess` rewrite
rules are applied; without it every route except `/` returns 404. Alternatively,
set `AllowOverride None` and copy the rewrite rules from `webroot/.htaccess`
into the `<Directory>` block.

You can also point `DocumentRoot` at the repository root
(`/var/www/refer-cheat-to-do`) instead; the top-level `.htaccess` rewrites
requests into `webroot/`. Serving `webroot/` directly is preferred because it
keeps `config/`, `src/`, and `vendor/` outside the document root.

Enable the site and reload the services:

```bash
sudo a2dissite 000-default
sudo a2ensite refer-cheat-to-do
sudo apache2ctl configtest
sudo systemctl reload apache2
sudo systemctl restart php8.3-fpm
```

If you run PHP through `mod_php` rather than PHP-FPM, omit the `<FilesMatch>`
block and the `proxy_fcgi`/`php8.3-fpm` steps, and install
`libapache2-mod-php8.3` instead.

Terminate TLS in front of the application (for example
`sudo certbot --nginx -d todo.example.com`, `sudo certbot --apache -d
todo.example.com`, or at a load balancer) and make sure
`APP_FULL_BASE_URL` matches the public HTTPS URL.

### 9. Create the first user account

The API has no public registration endpoint, so create the first account from the
console. Further accounts can be invited from the **Account** view once outgoing
mail is configured (`EMAIL_TRANSPORT_DEFAULT_URL`, `EMAIL_FROM`). The command validates the password, hashes it the way the `User` entity
does, and lowercases the email like the login endpoint:

```bash
bin/cake set_user_password owner@example.com --create
```

The command prompts for the password twice when `--password` is omitted, which
keeps it out of the shell history. Use `--password 'a-strong-password'` for
unattended runs, and the same command without `--create` to reset a forgotten
password later. Setting a password this way signs the account out everywhere.

Passwords must be at least eight characters. Only the plain password is a valid
credential: the stored hash is not accepted by `/api/auth/login`.

### 10. Verify the installation

```bash
curl -s https://todo.example.com/api/health
```

Expected response:

```json
{
  "data": {
    "status": "ok",
    "application": {
      "name": "refer-cheat-to-do",
      "environment": "production",
      "debug": false
    }
  }
}
```

Run an end-to-end smoke test of the session-based API. The `password` value is
the plain password, never the hash stored in the `users` table:

```bash
curl -s -c /tmp/cookies.txt -H 'Content-Type: application/json' \
  -d '{"email":"owner@example.com","password":"replace-with-a-strong-password"}' \
  https://todo.example.com/api/auth/login

curl -s -b /tmp/cookies.txt https://todo.example.com/api/auth/me

curl -s -b /tmp/cookies.txt -H 'Content-Type: application/json' \
  -d '{"title":"First todo"}' https://todo.example.com/api/todos

rm -f /tmp/cookies.txt
```

A 500 response from `/api/auth/login` points at the database rather than the
credentials; see [Diagnosing schema reflection failures](#diagnosing-schema-reflection-failures).
A 401 means the account or the password does not match.

### 11. Harden the instance

- keep `DEBUG=false` and `APP_ENV=production`
- use a unique `SECURITY_SALT` per environment and never commit it
- restrict environment files to `chmod 600` and keep credentials out of shell history
- serve the application over HTTPS only and set `session.cookie_secure=1` in `php.ini`;
  the application itself sets `HttpOnly`, `SameSite=Strict` and strict session ids
- limit PostgreSQL network access to the application host, or require TLS for managed databases
- add log rotation for `logs/*.log` and schedule database backups
- apply updates as described below

## Updating an existing deployment

```bash
cd /var/www/refer-cheat-to-do
git pull --ff-only
composer install --no-dev --no-interaction --optimize-autoloader
bin/cake migrations migrate -c default
bin/cake cache clear_all
sudo systemctl reload php8.3-fpm
```

Run these as the user that owns `tmp/` and `logs/` (normally the PHP-FPM user). Run as another
user, the composer post-install step fails with `chmod(): Operation not permitted` and `bin/cake`
warns that `tmp/cache/models/` is not writable. If that already happened, hand the folders back and
reload PHP-FPM:

```bash
ps -eo user,args | grep '[p]hp-fpm: pool'      # the pool's user, usually www-data
sudo chown -R www-data: tmp logs
sudo systemctl reload php8.3-fpm
```

A release with no new migration needs neither the migration nor the cache clear.

## Maintenance commands

Run these with the same environment variables the application uses:

```bash
bin/cake database_doctor                     # explain why the ORM cannot read the schema
bin/cake set_user_password owner@example.com # reset a password; add --create for a new account
bin/cake cache clear_all                     # drop cached table metadata
bin/cake migrations status -c default        # list applied migrations
```

## Environment variable reference

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_NAME` | `refer-cheat-to-do` | application name, cache prefixes, health payload |
| `APP_ENV` | `production` | environment label reported by `/api/health` |
| `DEBUG` | `false` | enables debug output; must be `false` in production |
| `SECURITY_SALT` | placeholder value | secret used for hashing/signing; set a unique value |
| `APP_FULL_BASE_URL` | none | public base URL; required when `DEBUG=false` |
| `APP_ENCODING` / `APP_DEFAULT_LOCALE` / `APP_DEFAULT_TIMEZONE` | `UTF-8` / `en_US` / `UTC` | localization defaults |
| `DB_HOST` / `DB_PORT` / `DB_DATABASE` / `DB_USERNAME` / `DB_PASSWORD` | `localhost` / `5432` / `refer_cheat_to_do` / `refer_cheat_to_do` / `refer_cheat_to_do` | primary PostgreSQL connection; `DB_DATABASE` must be the name `current_database()` reports, not a connection pool name |
| `DATABASE_URL` | none | full DSN that overrides the individual `DB_*` values; query arguments become driver options, so a TLS-only managed database can use `...?ssl_mode=require` |
| `TEST_DB_HOST` / `TEST_DB_PORT` / `TEST_DB_DATABASE` / `TEST_DB_USERNAME` / `TEST_DB_PASSWORD` | fall back to the `DB_*` values, database defaults to `<DB_DATABASE>_test` | PHPUnit connection |
| `DATABASE_TEST_URL` | none | full DSN for the test connection |
| `EMAIL_TRANSPORT_DEFAULT_URL` | none (PHP `mail()`) | outgoing mail for invitation and password reset links, e.g. `smtp://mail.example.com:587?tls=true` (credentials go in the URL user part) |
| `EMAIL_FROM` | `noreply@localhost.localdomain` | sender address of invitation and password reset messages |

`.env.example` contains a development-oriented starting point for these values.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| 500 error mentioning `App.fullBaseUrl is not configured` | `APP_FULL_BASE_URL` is unset while `DEBUG=false`; set it and reload PHP-FPM |
| 400 `Invalid Host header` | the request `Host` does not match the host in `APP_FULL_BASE_URL`; fix the value or the proxy configuration |
| `Class "josegonzalez\Dotenv\Loader" not found` | a `.env` file exists but dev dependencies are not installed; remove `.env` and use process environment variables, or run `composer install` without `--no-dev` |
| `could not find driver` | `php8.3-pgsql` is missing, or PHP-FPM was not restarted after installing it |
| `FATAL: password authentication failed for user "refer_cheat_to_do"` | the role does not exist on that server or its password differs from `DB_PASSWORD`; PostgreSQL uses the same message for both. Run `bin/cake database_doctor` to see the host, port, and user the app resolved, then create or reset the role (`ALTER ROLE refer_cheat_to_do WITH LOGIN PASSWORD '...'`). If `.env` looks right but is not applied, `APP_NAME` is already exported in the shell, which disables `.env` loading |
| Migrations fail with permission errors | the database role lacks rights on the `public` schema; make it the database owner or grant them |
| `relation "cake_migrations" already exists`, or a 500 error saying the column `id` was not found in table `users` | CakePHP cannot read the schema even though it exists; run `bin/cake database_doctor` for the exact cause and repair steps, then `bin/cake cache clear_all` |
| Writes fail with permission errors | `logs/` and `tmp/` are not writable by the PHP-FPM user |
| Every authenticated request returns 401 | session cookies are not being sent back, or PHP's session save path is not writable |
| `/api/auth/login` returns 401 for a known account | the request sent the stored hash instead of the plain password, or the email does not match after trimming and lowercasing; reset it with `bin/cake set_user_password` |

### Diagnosing schema reflection failures

CakePHP reads columns from the privilege-filtered `information_schema` views but
reads primary keys, indexes, and foreign keys from `pg_catalog`, which is not
privilege-filtered. When the two disagree, the ORM aborts with
`Columns used in constraints must be added to the Table schema first. The column
id was not found in table users`, which surfaces as a 500 response on the first
query an endpoint makes.

Run the diagnosis with the same environment the application uses:

```bash
bin/cake database_doctor            # or: bin/cake database_doctor -c test
```

It prints the connection identity, a table with the catalog and reflected column
counts, and the repair steps for one of three causes:

| Diagnosis | Meaning | Fix |
| --- | --- | --- |
| `catalog_mismatch` | the configured database name differs from `current_database()`, so the catalog filter in the column query matches nothing | [fix the connection database name](#fixing-a-database-name-mismatch) |
| `missing_privileges` | the tables exist but the connecting role cannot see them in `information_schema` | [repair database privileges](#repairing-database-privileges) |
| `missing_schema` | the database really is empty | run `bin/cake migrations migrate -c default` as the role the application connects with |

The same facts can be gathered by hand with the credentials from `DATABASE_URL`:

```sql
SELECT current_database(), current_user, current_schema();
SELECT column_name FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name = 'users';
SELECT attname FROM pg_attribute
  WHERE attrelid = 'public.users'::regclass AND attnum > 0 AND NOT attisdropped;
SELECT tableowner FROM pg_tables WHERE tablename = 'users';
```

An empty second result with a populated third result is the privilege case.
`logs/error.log` holds structured, redacted error reports, correlated by request identifier;
exception messages and trace arguments are deliberately excluded. See
[operational logging and asset caching](docs/application-design.md#operational-maturity-slice-20).

Always finish with `bin/cake cache clear_all`, otherwise the cached (broken)
table metadata keeps being served.

### Fixing a database name mismatch

CakePHP filters `information_schema.columns` on the database name from the
connection configuration (`table_catalog`), while indexes and constraints are
read from `pg_catalog` without that filter. If the two names differ, every
column lookup returns nothing while the constraints still resolve — exactly the
`users.id` error above.

This happens with managed databases that are reached through a connection
pooler: the pool name is used to connect, but queries run against the pooled
database, so `current_database()` reports the real name. Set the database in
`DATABASE_URL` (or `DB_DATABASE`) to the value `current_database()` reports,
connect to the database port instead of the pooler port, or name the pool
exactly like the database. Then clear the metadata cache.

### Repairing database privileges

Both `relation "cake_migrations" already exists` and
`The column "id" was not found in table "users"` have the same cause: the schema was created by one role
(often the database owner or a restored dump) while the application connects as
another role that holds no privileges on those objects. PostgreSQL filters
`information_schema.tables` and `information_schema.columns` by privilege, so
CakePHP sees an empty schema and tries to create tables that already exist.

Confirm it by connecting with the exact credentials from `DATABASE_URL`:

```sql
SELECT current_database(), current_user, current_schema();
SELECT table_name FROM information_schema.tables WHERE table_schema = 'public';
SELECT relname FROM pg_class c
  JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public' AND c.relkind = 'r';
```

If the first list is empty while the second is not, grant the missing rights as
the owner. `bin/cake database_doctor` prints these statements with the role and
schema names of the instance filled in. `ALTER DEFAULT PRIVILEGES` affects
objects created by the role that runs it unless you add `FOR ROLE <owner_role>`:

```sql
GRANT USAGE ON SCHEMA public TO refer_cheat_to_do;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO refer_cheat_to_do;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO refer_cheat_to_do;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO refer_cheat_to_do;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO refer_cheat_to_do;
```

Transferring ownership works as well, for example
`REASSIGN OWNED BY <owner_role> TO refer_cheat_to_do` run as a role that is a
member of both.

Then clear the cached table metadata, which otherwise keeps serving the broken
reflection:

```bash
bin/cake cache clear_all
```

Running `bin/cake migrations migrate` as the same role the application connects
with avoids the problem entirely.

## Local development

Open the repository in the devcontainer for PHP 8.3 and PostgreSQL that are
already configured, or install the same prerequisites natively. Then:

1. Copy the environment template and adjust the values:
   ```bash
   cp .env.example .env
   ```
2. Install dependencies (including dev dependencies, which provide the `.env`
   loader, PHPUnit, and the static analysis tools):
   ```bash
   composer install
   ```
3. Create the database role and the application and test databases. Outside
   the devcontainer no `refer_cheat_to_do` role exists yet, and PostgreSQL
   reports a missing role as `password authentication failed`, so create it
   with the password from `.env` (the template uses `refer_cheat_to_do`):
   ```bash
   sudo -u postgres psql -c "CREATE ROLE refer_cheat_to_do LOGIN PASSWORD 'refer_cheat_to_do';"
   sudo -u postgres createdb --owner=refer_cheat_to_do refer_cheat_to_do
   sudo -u postgres createdb --owner=refer_cheat_to_do refer_cheat_to_do_test
   ```
   Set `DB_HOST`/`TEST_DB_HOST` in `.env` to `127.0.0.1` for a native
   PostgreSQL (`db` is the devcontainer service name).
4. Apply migrations to both connections:
   ```bash
   bin/cake migrations migrate -c default
   bin/cake migrations migrate -c test
   ```
5. Start the development server:
   ```bash
   bin/cake server -H 0.0.0.0 -p 8765
   ```
6. Verify the API:
   ```bash
   curl http://localhost:8765/api/health
   ```

## Test, lint, and static analysis commands

```bash
composer lint
composer cs-check
composer stan
composer test
composer ui-test
composer check
```


### Browser, accessibility and responsive tests

Playwright drives the real `/app` page in Chromium against a live PHP server and
PostgreSQL. `tests/e2e/smoke.spec.mjs` is one end-to-end journey over the
integration seam that the PHP API tests and the `tests/js` unit tests cannot
reach: sign in, quick capture, create and attach a tag, filter, page, review
queue, sign out. `tests/e2e/app.spec.mjs` adds the narrower client regressions
(empty states, pagination boundaries, API error surfacing, expired sessions), and
`tests/e2e/accessibility.spec.mjs` runs an axe WCAG 2.1 A/AA audit of every view
plus horizontal-overflow assertions at 320, 375, 768 and 1280 CSS pixels.

The run owns a **dedicated database and its own account**. Never point it at the
`default` or PHPUnit `test` connection: it drops and recreates its database on
every run, which would destroy data and race PHPUnit fixtures.

```bash
npm ci
npx playwright install --with-deps chromium
npm run test:e2e
```

Playwright starts `php -S 127.0.0.1:8765 -t webroot webroot/index.php` itself,
waits for `/api/health`, recreates `refer_cheat_to_do_e2e`, migrates it, creates
the account with `bin/cake set_user_password`, and seeds more ToDos than fit on
one client page. It also starts a local SMTP sink on `127.0.0.1:8766`
(`E2E_SMTP_PORT`) that receives invitation and reset messages, so the account
specs can follow the emailed links. The PostgreSQL role only needs permission to create databases.

Override any default through the environment, for example `E2E_PORT`,
`E2E_DB_DATABASE`, `E2E_USER_EMAIL`, or `E2E_USER_PASSWORD`; see
`tests/e2e/environment.mjs`.

To debug a failure locally:

```bash
npm run test:e2e:ui
npx playwright show-trace test-results/<failed-test>/trace.zip
```

Because the built-in PHP server is not Apache, these tests do not exercise the
`.htaccess` rewrites described in *Configure the web server*; that layer still
has to be verified by hand after a deployment.

`docs/front-end-testing-policy.md` records which layer each kind of client change
belongs in, the supported browser baseline, the offline and slow-network
expectations, and the standing client security checklist.


## Development workflow

- keep controllers thin and JSON-oriented
- place business rules in services/entities/tables/policies as the domain is added
- enforce authorization and validation in backend code
- build MVP in small vertical slices following the roadmap

## Current project status

The previous roadmap is archived in [docs/archive/](docs/archive/). The project direction is now
[docs/plan-nextcloud-huginn.md](docs/plan-nextcloud-huginn.md); the existing code is kept as a
base to salvage from.
