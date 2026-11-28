# Folio

Folio is a full-stack educational PDF library with a public catalogue, a personal student library, and a separate administration portal. Six optional original, two-page study resources are included. Each contains notes, a worked example, exercises, and answers.

## Run locally

Use Python 3.12. From this directory, run the following in PowerShell.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:MAIL_MODE = 'console'
.\.venv\Scripts\python app.py init
.\.venv\Scripts\python app.py seed
.\.venv\Scripts\python app.py create-admin
.\.venv\Scripts\python app.py serve
```

Open **http://127.0.0.1:8040**. The administrator portal is at **/admin/login**. The initialization command prompts privately for a password and never prints it. No administrator credentials are shipped. The seed command is optional and idempotent.

On Linux or macOS, use `python3.12 -m venv .venv`, `.venv/bin/python`, and `export MAIL_MODE=console`. In local console mode, open verification, password reset, and admin second-factor links from the server terminal. Use the same browser session for both steps of administrator login. Console messages contain authentication tokens. Use SMTP in production.

## Architecture and configuration

Flask and Jinja render the interface. Plain JavaScript handles uploads, accessible form controls, suggestions, theme selection, and PDF navigation. Waitress serves the WSGI application. SQLite runs with foreign keys and write-ahead logging. PDFium renders pages and extracts searchable text, and Pillow generates the images. A process lock serializes PDFium operations for thread safety.

| Source | Responsibility |
| --- | --- |
| `app.py` | Application entry point, migrations, seed, backup and administrator initialization |
| `core.py` | Database lifecycle, authorization, CSRF, sessions, request controls and settings |
| `auth.py`, `integrations.py` | Registration, verification, recovery, administrator second factor, optional Google and Twilio integrations |
| `library.py` | Catalogue, private file delivery, reader, accounts, feedback and sitemap |
| `manage.py` | Admin workflows, analytics, exports, uploads and publication settings |
| `migrations/` | Ordered schema migrations, applied transactionally at startup |
| `templates/`, `static/` | Responsive frontend, icons, artwork and reader controls |
| `tests/` | Isolated integration tests |
| `seed/` | Optional editable catalogue and original PDFs |

The application reads process environment variables. **.env.example** lists the names. Export them in the shell or load them through your host or Docker. An ordinary local Python invocation does not automatically read a .env file.

**FOLIO_DATA** holds the SQLite database, session signing key and private files. Keep this directory outside the web root on a persistent local disk owned by the service account. Files are addressed by SHA-256 and accessible only through authorization-aware routes. Uploaded cover art is re-encoded. The first page supplies a default cover. A configured scanner executable receives each candidate PDF path before storage and must return exit status zero for a clean file.

## Student and administrator workflows

- **Students** can browse without an account. Sign up with an email address and password to bookmark resources and retain reading position and download history. The profile includes password changes and optional announcement email preferences.
- **Upload** accepts a single PDF or a batch, shows local previews and upload progress, and supports cancellation and retry. A batch shares metadata, with filenames supplying individual titles. A failed batch rolls back its catalogue changes. Individual PDFs default to a 30 MB limit. The admin may change it up to 250 MB. The entire request including metadata must fit within 260 MB.
- **Organize** materials using editable subjects, categories, parent groups, courses, branches, chapters, semesters, tags, icons and ordering. Assign a subject and category to each resource. Set course and unit metadata in the editor. Category and subject group references prevent deletion while in use.
- **Publish** by choosing Published and a UTC time. The public query includes the resource when that time arrives. Members-only materials require an active verified account. Private, draft, hidden, archived and deleted resources are visible to administrators. Archive or soft-delete through Manage content. Restore by changing status. Permanent deletion requires a separate confirmed action from Recently Deleted.
- **Read** with page navigation, thumbnails, zoom, fit modes, full screen, text search, accessible page text and continuous scrolling. Signed-in readers resume on their last recorded page. Images render on demand. Image-only scans have no searchable text unless OCR has already been applied. The print link opens the PDF in the browser’s native PDF viewer.
- **Control access** under Security settings. The PDF file endpoint enforces the global download setting, per-document permission, visibility and guest policy. When downloads are disabled the reader serves authorized page images. Anyone able to see a page can still capture it.
- **Manage** accounts, reports, announcements, branding, contact and policy text from the dashboard. Promoting a student switches their next login to the admin portal and invalidates previous sessions. Suspending, blocking or deleting an account revokes its restricted access. Logout and password changes invalidate prior sessions for the account.
- **Analytics** come from database events. Visits count browser sessions reaching the homepage, so the figure is approximate. Views count reader opens. Downloads count permitted file requests. CSV reports include user and resource summaries. The application stores no raw IP addresses in analytics. Rate-limit buckets use hashed network identifiers.

## Deployment

Use a single application instance on a VM or container host with a persistent local volume. Ephemeral and multi-replica deployments require a shared database and object storage adaptation. This release uses local SQLite and private files. It has no PostgreSQL, Supabase or Vercel runtime dependency.

1. Copy the source and install the pinned requirements, or build the provided Dockerfile. Mount persistent storage before the first launch.
2. Set **PUBLIC_URL** to the canonical HTTPS origin, **HTTPS=1**, **MAIL_MODE=smtp**, **SMTP_HOST**, **SMTP_PORT**, **MAIL_FROM**, and the credentials required by the SMTP provider. The SMTP connection uses STARTTLS and validates the server certificate. Supply a strong random **SECRET_KEY** using the host secret manager or maintain the generated key on the private volume.
3. Put a TLS reverse proxy in front of Waitress. Set the proxy request body limit to at least the chosen upload size plus multipart overhead. Allow sufficient upload time. Keep the application port private. Enforce HTTPS and configure HSTS at the proxy.
4. Run the administrator creation command in the deployed environment. Schedule encrypted off-host backups. Use a transactional mail provider with a verified sender address and configure the provider’s DNS records.
5. Verify a real verification email, admin second factor, password recovery, a new file upload, a restricted download and a backup restore against the configured domain before granting public access.

Example container launch on a single host, after filling in a private .env file:

```sh
docker build -t folio .
docker volume create folio-data
docker run -d --name folio --restart unless-stopped --env-file .env -e FOLIO_DATA=/data -e BIND=0.0.0.0 -p 127.0.0.1:8040:8040 -v folio-data:/data folio
docker exec -it folio python app.py create-admin
docker exec folio python app.py seed
```

A sample deployment uses Caddy with the public hostname followed by a block containing `reverse_proxy 127.0.0.1:8040`. Configure DNS and open the host’s HTTPS port. Docker and TLS provisioning are deployment options and were not exercised in the local integration run.

### Optional external services

- **Google sign-in** uses the OAuth authorization code flow with PKCE. Configure GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, and register the exact callback **PUBLIC_URL/auth/google/callback**. Students first register, accept the terms and link Google from their profile. Subsequent sign-in uses the stored Google subject. Administrators always use the separate admin portal.
- **Administrator SMS** uses Twilio Verify when TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_VERIFY_SERVICE and ADMIN_PHONE_MAP are configured. Set ADMIN_PHONE_MAP to a JSON object mapping exact lowercase admin email addresses to verified E.164 destination numbers. A mapped administrator supplies their password and an SMS code. Other administrators use an emailed, single-use link. Twilio charges may apply.
- **Announcement emails** require SMTP. Schedule `python app.py notify` every five minutes. It sends currently active announcements to opted-in, verified, active users. The delivery table tracks each user and announcement. Temporary failures retry after 15 minutes. As with SMTP generally, a process crash immediately after acceptance can cause a repeated delivery.
- **Malware scanning** is enabled by setting SCAN_COMMAND to the full path of a compatible scanner, for example a locally installed ClamAV scanner. Keep signatures updated. PDF parsing and type validation alone do not detect malware.

## Backup and recovery

Run `python app.py backup --destination /private/backups/folio-YYYY-MM-DD` using a new destination for each snapshot. The command takes a consistent SQLite snapshot and copies its content-addressed PDF and image files and the local signing key if present. Only snapshots containing **COMPLETE** finished successfully. Protect backups as account data and credentials. Schedule this command using cron or Windows Task Scheduler and replicate snapshots to encrypted off-host storage.

To restore, stop the application, preserve the current data directory separately, and copy the completed snapshot to a new FOLIO_DATA directory. Check file ownership, restore environment secrets, and start the same or a newer compatible release. Confirm the administrator can sign in and a previously uploaded PDF opens. The signing key can be rotated to invalidate existing cookies. SQLite metadata is restored to the snapshot point. Old immutable file blobs and backups may survive resource deletion and count toward disk usage. Apply your retention policy to offline backups and storage.

## Verification

```sh
python -m unittest discover -s tests -v
```

The tests use a fresh temporary database and private storage. They cover registration and verification, password reset and session invalidation, admin second factor, role boundaries, suspension, CSRF, real multipart PDF upload, replacement, duplicate and invalid file rejection, publication, private/draft access, archive and restore, reader images and text, downloads, bookmarks, history, settings, search, announcements and backup. Provider tests simulate external responses. Production SMTP, Google and Twilio credentials must be verified in the deployment environment.

The repeatable browser test is `tests/browser.cjs`. With Playwright installed for Node and Google Chrome available, run `node tests/browser.cjs` from the project root. Set TEST_PYTHON to the Python executable containing the project requirements. The test starts an isolated local server, creates a temporary administrator, completes the email second factor, uploads a real PDF using the file picker, then reads it as a guest. It prints its temporary data directory at the end.

Desktop and mobile Chrome checks exercised the catalogue, filters, account entry pages, suggestions, resource detail and reader navigation at 1440 px and 390 px. Browser storage is used only for the theme and recent search terms. Accounts, files, permissions, publication settings, bookmarks and reading progress are stored on the server.



Student registration signs the student in immediately. SMTP is optional for registration.
