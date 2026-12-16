# TechNext Lead Portal - hardened MVP

Find and rank staffing requirements, vendor empanelments, staffing partnerships and project/tenders. Import pasted posts, use public search results, find contacts through Apollo, review pitches and queue approved Microsoft Graph email. No LinkedIn login or scraping. No live emails or API calls were made in preparing this release.

## Windows local setup

From this directory in PowerShell:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe backend_test.py
.\.venv\Scripts\python.exe selftest.py
.\.venv\Scripts\python.exe app.py
```

Open http://127.0.0.1:8000. The default configuration is local-only, DRY_RUN=1, AUTO_SEND=0, no scheduled scans, and reply reading disabled. Add a pasted post under Add, generate a draft, approve, then click Send next approved now to simulate delivery (during the permitted sending window). Tests use isolated temporary databases and simulated timing. Keep the original database backup when upgrading; the schema updates on startup without deleting existing rows. Old unbound approvals return to pending for re-review.

## Named users

Create accounts locally, with a unique password of at least 14 characters:

```powershell
.\.venv\Scripts\python.exe manage_users.py admin admin
.\.venv\Scripts\python.exe manage_users.py reviewer approver
.\.venv\Scripts\python.exe manage_users.py researcher operator
```

Admin can check integrations, reconcile interrupted sends, inspect audit events and remove suppressions. Approvers can approve/reject/send and add suppressions. Operators can discover, edit and draft leads but not approve/send. Account passwords are PBKDF2 hashes in private accounts.json. The file is not included in the release. Legacy shared passwords are supported only for local testing, and change-me is rejected. Never publish .env, accounts.json, portal.db or logs with personal data.

## Integrations

Fill in .env locally, not in chat. Use Setup > Integration diagnostics > Test connection for each service. Checks may use quota. They are explicit, never automatic. They verify search response, Apollo people search (not email enrichment), OpenAI JSON response, and Microsoft OAuth token (not Mail.Send permission or delivery). Diagnostics are timestamped and not a guarantee of ongoing availability. Configure a model actually available on your OpenAI account; the existing example model was not live verified. API responses/plans may differ. To verify enrichment, explicitly select Find contact on a suitable lead; that can consume Apollo credits.

- Brave Search: BRAVE_API_KEY
- Apollo: APOLLO_API_KEY
- OpenAI: OPENAI_API_KEY and OPENAI_MODEL (default gpt-6-luna). Both extraction and drafting use this provider. No extra SDK is needed. API usage can incur charges even in DRY_RUN; for no AI cost leave OPENAI_API_KEY empty. Existing rules and templates remain available.
- Microsoft Graph: MS_TENANT_ID, MS_CLIENT_ID, MS_CLIENT_SECRET, MS_SENDER

The original profile.json facts are retained as supplied, not independently verified. Replace the staffing placeholder with approved, accurate offerings, review all facts and set PROFILE_CONFIRMED=1 only after confirmation. Set the actual sender and company address. No guessed offerings were added.

## Production pilot (do not expose a local development server)

1. Back up portal.db, create named accounts and a random SECRET_KEY (e.g. `python -c "import secrets; print(secrets.token_hex(32))"`).
2. Configure PRODUCTION=1, HTTPS_ONLY=1, SECRET_KEY, HOST=127.0.0.1. Run app.py using the included Waitress path. Terminate HTTPS at your own nginx reverse proxy, bind to loopback and keep the internal port private. Example nginx site is included. Configure appropriate host validation, firewall, backups, rate limits and monitoring with your IT admin. This sample is not deployed or verified on your server.
3. Register and scope the Microsoft Graph app to the specific sender mailbox. Use only necessary permissions; verify Mail.Send and mailbox scope in Entra/Exchange. If enabling reply sync, separately approve Mail.Read for only that mailbox. Verify SPF/DKIM/DMARC and your company's outreach/privacy policies.
4. Keep AUTO_SEND=0 and EXTERNAL_OUTREACH_ENABLED=0. Fill LIVE_TEST_RECIPIENTS with only your own approved internal test address. Set DRY_RUN=0 and LIVE_SEND_ENABLED=1 only after previous checks and profile approval. Restart. Create a NEW draft to the internal address and explicitly approve it in live mode. Old test approvals cannot send live; reject them and create fresh drafts. Click Send next approved now during business hours; confirm Graph acceptance, Sent Items and actual receipt.
5. Only after authorized review of live results, consider enabling EXTERNAL_OUTREACH_ENABLED=1. AUTO_SEND=1 is optional and still requires per-draft approval. Keep outreach relevant and compliant with local law and service terms. No automated LinkedIn access.

## Guardrails and limitations

- Maximum 30 sends/day, weekdays 09:30-18:00 IST (18:00 excluded), at least 60 seconds between real sends, minimum 30-day cooldown. Configuration cannot loosen live safety limits. Test and live history are counted separately. Explicitly approved drafts are bound to current mode; no automatic promotion.
- SQLite transactions serialize queue approval and claim across processes sharing the database. A draft in sending/uncertain never auto-retries. Admin must reconcile it with Sent Items/message trace. Graph 202 means accepted, not actual delivery. No guarantee of exactly-once external delivery is possible. Suppression is rechecked immediately before transport, but an opt-out arriving after transmission cannot recall an email.
- Company cooldown matches normalized name, recorded website domain and business recipient domain. Aliases, subsidiaries and differently spelled names may require manual identity verification; this is not a global company registry.
- Public page fetching defaults off. Direct LinkedIn and lnkd.in requests, redirects, and resolved non-public addresses are blocked when fetching is enabled. DNS checks alone do not defeat all DNS-rebinding/proxy threats: enforce network egress restrictions before enabling public page fetching in production.
- Reply sync is optional and disabled by default. It checks the latest 50 inbox messages every five minutes if enabled, or via Setup. Only clear opt-out phrases from known live recipients are automatically suppressed; manual review of ambiguous, older and forwarded replies remains required. No bodies are stored. Do not use it on a shared personal mailbox without approval.
- CSV export supports manual CRM import; no external CRM vendor or credentials were specified. No direct CRM synchronization. SQLite remains the default; optional PostgreSQL support and an empty-target migration tool are provided. Use a single application deployment until live database and concurrency testing succeeds, and maintain regular backups. Audit events are useful operational records, not tamper-proof compliance storage.
- No live services, production HTTPS, or real email delivery have been verified in the build environment. Full Flask integration and browser UI tests are required locally. A database-backed system is not an automatic guarantee of compliance.

## Optional Neon PostgreSQL (pre-production)

See INSTALL.txt for backup, migration, and verification instructions. The database adapter requires TLS and does not silently fall back to SQLite. The PostgreSQL path needs real database testing before production. Keep the browser and application configuration in dry-run mode throughout migration. Never commit connection strings, account files, database files, backups, or credentials. The current application expects persistent named accounts in a private file; configure that securely on the host before deployment.

## Render staging

See RENDER_DEPLOYMENT.md and render.yaml for the optional staging configuration. Render startup requires production authentication and PostgreSQL; staging defaults fail closed if live sends or automation are enabled. The public /healthz endpoint reports process liveness only. No hosting is created by these files alone.

### LinkedIn discovery coverage and qualification

The portal **does not read a signed-in LinkedIn feed**, and does not log in to,
crawl, scrape or bypass LinkedIn. The LinkedIn discovery topics search public,
provider-indexed post permalinks only. They are deliberately short intent-led
queries (C2C, staffing partners, vendor onboarding, recruitment agencies, RPO,
resource augmentation and implementation partners), rotated ahead of generic
alerts. Four high-value public-index queries cover staffing/vendor invitations,
recruitment partner onboarding, recurring C2C networks and distribution lists.
They use a portion of the existing query budget; other topics rotate.
Business searches explicitly target India or the worldwide index, rather than
implicitly using the search API’s US default. Domain-wide queries can return
profile or company page results; only an actual post permalink is admitted. Explicit
vendor invitations for recurring business are partnership prospects, not confirmed
project orders. Public-index matches, duplicates, rejected items, non-post search
results and newly qualified posts are shown separately from authorized feed results.
A newly rejected, incomplete public excerpt can be requalified if a later index
result supplies stronger buyer evidence for the same post; human-reviewed,
explicitly excluded, expired, deleted and CRM/draft records are not reopened. Search results are necessarily incomplete; zero results does not mean
zero opportunities exist in LinkedIn. Public search coverage and approved feed
access are distinct.

- `BUSINESS_QUERIES_PER_SCAN` (default 12, 1–16): how many rotating targeted
  queries to run per discovery scan, subject to bounded record and API budgets.
  The scan log includes new and qualified records separately.
- `SCAN_EVERY_HOURS`: set to a positive value on an always-running deployment
  to schedule discovery automatically. Verify search quotas before enabling.
  A sleeping free Render instance cannot guarantee continuous scheduling; staging remains manual-trigger only.
- World Bank procurement notices are retrieved through its public search API (CC BY 4.0; source attributed and linked). The engine verifies the published status, future deadline, named implementing organization, suitable service scope and non-individual procurement method. UK Find a Tender checks recent notices and a rotating historical window. Confirm tender-specific bidder eligibility before applying.
- Automatic qualification requires an actual external staffing/vendor or buyer
  procurement signal and a TechNext service match. Direct candidate hiring,
  explicit no-vendor posts, closed applications, supplier marketing, internal QA
  records and unrelated connectivity/equipment notices are not qualified leads.
  Naukri, foundit, Indeed, LinkedIn Jobs and other job-board/ATS listings are
  excluded before fetching or scoring, even if an incidental public search
  returns them. LinkedIn posts with a genuine vendor request remain eligible.
  Old hiring signals are removed from the open lead view and new drafting is
  blocked; historical protected drafts and CRM records are not deleted.
  Existing clearly irrelevant, untracked and undrafted records are ignored on
  the next scan, not deleted. Active CRM and draft records are preserved.
- The `POST /api/signals/linkedin` endpoint accepts an authorized operator's
  batch of 1–30 source texts, each with its original LinkedIn post permalink.
  It requires normal portal session authentication and the
  `X-Portal-Request: 1` header. It validates all entries first, deduplicates
  permalink variants and returns `ids`, `qualified`, `filtered` and
  `duplicates`. It does not fetch LinkedIn. Use it for manual capture or a
  provider that is expressly authorized to supply this content, never for an
  unofficial crawler or a session-cookie extractor.

Example request body (synthetic data; not a live LinkedIn post):

```json
{"items":[{"url":"https://www.linkedin.com/posts/example_activity-1234567890123456789-example","text":"Company: Example Buyer. Seeking a staffing partner for Data Engineering roles."}]}
```

### Automatic authorized post provider (optional)

The discovery engine can poll an admin-configured HTTPS JSON endpoint on each
scan. This is a generic provider contract, **not** an official LinkedIn feed API.
Only enable it after verifying that the provider is expressly authorized to
supply the relevant third-party LinkedIn post content, including storage and
processing for lead qualification. Ordinary sign-in, posting permissions or
an OAuth token do not establish such access.

Set the following values in the deployment's secret environment settings:
- `LINKEDIN_POST_FEED_AUTHORIZED=1` (confirm authorization only after verification)
- `LINKEDIN_POST_FEED_URL` (public HTTPS provider endpoint; no query string or redirect)
- `LINKEDIN_POST_FEED_TOKEN` (provider bearer token; never commit it)

The provider returns HTTP 200 JSON using the same `items` schema as above,
with up to 30 posts, each original permalink and exact source text, and at
most 512 KiB per response. An empty items list is valid. The provider is
responsible for exposing recent, rotating batches without losing posts across
polls; scans deduplicate stable LinkedIn identities. Provider results are
automatically qualified with the same buyer-intent rules, with provenance and
separate scan counts. The Discovery page reports unconfigured, first-sync
pending, successful latest sync or failure. Until an authorized endpoint is
configured, the provider is disabled and public-index discovery is incomplete.
For continuous operation use the existing scheduled scanner on an always-on VPS;
Render staging scheduling remains disabled.
Discovery never sends outreach. Human review stays required.
