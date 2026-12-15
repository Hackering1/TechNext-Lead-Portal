# Hybrid discovery / company websites

Run discovery from the dashboard or new Lead Discovery page. Google Alerts feeds
are read only from the configured Google Atom URLs; the scanner never fetches
arbitrary linked pages through the legacy fetcher. Brave can run alongside RSS,
or RSS can run without Brave.
Configure GOOGLE_ALERTS_ENABLED=1 and the ten RSS_* URLs privately. Feed URLs
must never be committed. In Google Alerts, choose RSS feed as the delivery
option, then copy the feed URL to its matching Render environment variable.
The portal distinguishes missing URLs, invalid URLs and saved URLs without
showing the feed token. RSS_MAX_ITEMS_PER_FEED is capped at 20. Both sources
share the existing 60-new-result limit. Website lookups are capped at 5 per
scan by default (hard cap 10); DOMAIN_AUTO_DISCOVERY=0 disables them.
Scan logs show how many Atom entries Google published, how many could be
read, and how many were new. With Brave configured, a scan searches up to
three topics whose feeds published no entries, rotating across those topics
on later runs. These results are recorded as Brave fallback results.
RSS_SCAN_INTERVAL_HOURS does not activate scheduling; staging keeps
SCAN_EVERY_HOURS=0. A separate reliable scheduled worker is still required.

Each Discovery run uses the bounded automatic lookup budget for eligible open
leads with an organization and no saved domain, contact or draft, including
leads already in the database. A saved cursor rotates eligible leads through
the budget. The portal saves only a unique high-confidence match supported by
a matching hostname and public search evidence, or an exact organization
listed in a verified public directory. The scan logs saved, unmatched,
and ambiguous lookups. See the official directory URLs in
`domain_discovery.py` for the verified organization records.

Render staging enables the separate public notice reader by default. It reads
a bounded batch of HTTPS results and revisits draft-free open leads. It
respects robots rules, connects only to validated public addresses, blocks
LinkedIn page reads, and processes PDFs as text. It can follow one clearly
labeled, same-publisher PDF attachment. Unavailable and image-only notices
use the search excerpt. Discovery requires evidence of a buyer or hiring need
and filters confirmed supplier service pages out of the open pipeline.

Lead Intelligence shows the original publisher and links to the notice when
a source URL was saved. The opportunity drawer shows the requirement, roles,
skills, closing date and contact details explicitly listed in the stored
notice text. Apollo remains a separate, manual company-contact lookup. It
tries one additional procurement-title search when the first returns nobody,
with at most one paid enrichment per click. Different email domains require
manual review.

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
