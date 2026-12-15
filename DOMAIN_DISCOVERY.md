# Hybrid discovery / company websites

Run discovery from the dashboard or new Lead Discovery page. Google Alerts feeds
are read only from the configured Google Atom URLs; the scanner never fetches
their linked pages. Brave can run alongside RSS, or RSS can run without Brave.
Configure GOOGLE_ALERTS_ENABLED=1 and the ten RSS_* URLs privately. Feed URLs
must never be committed. RSS_MAX_ITEMS_PER_FEED is capped at 20. Both sources
share the existing 60-new-result limit. Website lookups are capped at 5 per
scan by default (hard cap 10); DOMAIN_AUTO_DISCOVERY=0 disables them.
RSS_SCAN_INTERVAL_HOURS does not activate scheduling; staging keeps
SCAN_EVERY_HOURS=0. A separate reliable scheduled worker is still required.

A unique high match can be saved automatically for a new unchanged lead with
no domain, contact or draft. High means title and distinctive hostname match
with HTTPS homepage evidence; it is not ownership verification. Parent
acronyms cannot replace a named short-acronym unit. Ambiguous matches require
review. Open Lead Intelligence -> Discover website or Find missing domains
(up to five visible leads per click). Existing domains and drafts are never
auto-overwritten. Review source validity, website and designated business
contact before outreach. Apollo tries one additional procurement-title search
if the first returns nobody, with at most one paid enrichment per click.
Different email domains require manual review.

The Lead Discovery page shows configured sources and the latest in-process
scan summary, not persistent history or continuous background scheduling.
No mail, permissions, database schema, secret files or staging checks changed.

## Local verification before publishing main
python -m unittest -v backend_test openai_test postgres_adapter_test
cd frontend
npm ci
npm test
npm run build:install
cd ..
git status --short

Commit only the generated static index and new build assets after testing.
Keep DRY_RUN=1 and all outbound/scheduler safeguards unchanged.
