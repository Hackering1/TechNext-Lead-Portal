"""Glue: turns raw text into scored signals, runs scans, finds contacts, creates drafts."""
import http.client
import json
import re
import threading
import time
from datetime import datetime, timezone
from itertools import islice

import agent
import config
import domain_discovery
import hiring_discovery
import linkedin_provider
import notice_reader
import official_tenders
import qualification
import rss_discovery
import sources
import store

scan_state = {"running": False, "log": [], "new": 0, "relevant": 0, "started": "", "finished": ""}
_scan_lock = threading.Lock()
_domain_lock = threading.Lock()
DELETED_STATES = {"deleted:new": "new", "deleted:drafted": "drafted"}


def _loads(v):
    try:
        return json.loads(v) if v else []
    except ValueError:
        return []


def signal_view(row, *, include_evidence=False):
    r = dict(row)
    r["roles"], r["skills"] = _loads(r.get("roles")), _loads(r.get("skills"))
    try:
        r["breakdown"] = json.loads(r.get("breakdown") or "{}")
    except ValueError:
        r["breakdown"] = {}
    r["type_label"] = agent.TYPE_LABEL.get(r.get("signal_type"), "Other")
    raw = r.pop("raw_text", None) or ""
    metadata = json.loads(r.pop("notice", None) or "{}")
    imported = r.get("source") in ("paste", "LinkedIn authorized import")
    r["notice_contact"] = metadata["contact"] if "contact" in metadata else agent.notice_contact(raw, designated_only=r.get("source") == "LinkedIn authorized import")
    r["notice_format"] = metadata.get("format", "pasted" if imported else "excerpt")
    r["notice_url"] = metadata.get("url") or r.get("url")
    r["notice_attachment_url"] = metadata.get("attachment_url") or ""
    close_at = official_tenders.parse_instant(metadata.get("closes_at"))
    r["notice_closed"] = (bool(metadata.get("closed")) or agent.deadline_passed(r.get("deadline"))
                          or bool(close_at and close_at <= datetime.now(timezone.utc)))
    r["notice_deadline_verified"] = bool(metadata.get("deadline_verified"))
    if r.get("source") and r["source"] != "paste" and raw:
        r["notice_title"] = raw.split("\n", 1)[0].strip()[:300]
    if include_evidence:
        source = r.get("source") or ""
        if source == "LinkedIn authorized provider":
            r["discovered_via"] = "Authorized LinkedIn post provider (automatic)"
        elif source == "LinkedIn authorized import":
            r["discovered_via"] = "Authorized LinkedIn post import"
        elif source == "paste":
            r["discovered_via"] = "Manual import"
        elif source in official_tenders.SOURCE_LABELS:
            r["discovered_via"] = "Official tender source"
        elif source.startswith("Google Alerts / "):
            r["discovered_via"] = source
        elif source:
            r["discovered_via"] = "Brave Search public index"
        else:
            r["discovered_via"] = "Source history unavailable"
        text = metadata.get("source_text") or raw
        if not metadata.get("source_text") and r.get("notice_title") and not imported:
            text = raw.partition("\n")[2]
        r["source_evidence"] = text.strip()[:8000]
        r["source_evidence_kind"] = (
            "original" if metadata.get("source_text")
            else "import" if imported
            else "excerpt"
        )
        if hiring_discovery.listing_url(r.get("url") or "")[0]:
            r["listing_details"] = hiring_discovery.listing_details(r.get("notice_title", ""), raw)
    return r


def _sig_for_scoring(row):
    s = dict(row)
    s["roles"], s["skills"] = _loads(s.get("roles")), _loads(s.get("skills"))
    return s


def rescore(signal_id):
    row = store.one("SELECT * FROM signals WHERE id=?", (signal_id,))
    signal = _sig_for_scoring(row)
    metadata = json.loads(row["notice"] or "{}")
    signal["evidence_level"] = "original" if metadata.get("format") in ("html", "pdf", "official") else "linked" if row["url"] else "unlinked"
    if row["analysis_mode"] == "official":
        signal["evidence_level"] = "original"
    if row["status"] == "ignored":
        signal.update(relevant=False, quality_reason=qualification.hard_rejection(
            "\n".join((row["raw_text"] or "", row["requirement"] or "")), scope_text=row["requirement"]) or "Ignored record")
    total, tier, bd = agent.score(signal)
    store.run("UPDATE signals SET score=?, tier=?, breakdown=? WHERE id=?", (total, tier, json.dumps(bd), signal_id))


def _notice_metadata(notice, analysis):
    return json.dumps({
        "format": notice["format"] if notice else "excerpt",
        "url": notice["url"] if notice else "",
        "attachment_url": notice.get("attachment_url", "") if notice else "",
        **({"source_text": notice["text"][:8000]} if notice and notice.get("text") else {}),
        "contact": analysis["notice_contact"],
        "closed": analysis.get("closed_notice", False),
        "deadline_verified": bool(notice and analysis.get("deadline")),
        "quality_version": 3,
    })


def excluded_lead(row):
    return row["signal_type"] == "hiring_signal" or sources.is_job_board(row["url"], row["source"])


def ingest(text, url="", source="paste", keep_irrelevant=False, *, notice=None, automatic=False, count_scan=True, analysis=None):
    """Stores one signal. Returns its id, or None if it was already seen."""
    if sources.is_job_board(url, source):
        return None
    text = (text or "").strip()
    if len(text) < 15:
        return None
    key = store.make_key(url, text)
    if store.signal_exists(url, text, key):
        return None
    a = dict(analysis) if analysis else agent.analyze(notice["text"] if notice else text, notice["url"] if notice else url,
                                  require_buyer=automatic, original_notice=bool(notice))
    if analysis:
        a.update(hard_rejected=bool(qualification.hard_rejection(text, scope_text=a["requirement"])))
    sig = dict(a, evidence_level="original" if notice else "linked" if url else "unlinked")
    total, tier, bd = agent.score(sig)
    status = "new" if (a["relevant"] or keep_irrelevant) and not a["closed_notice"] and not a["hard_rejected"] else "ignored"
    metadata = _notice_metadata(notice, a) if notice or analysis else None
    # A public search excerpt may initially omit the buyer's request. Mark only
    # automatic, unprotected, ambiguous rejects; never revive legacy or manually
    # ignored records simply because another search returned them.
    if (automatic and status == "ignored" and sources.is_linkedin_post(url)
            and source not in ("LinkedIn authorized import", "LinkedIn authorized provider", "paste")
            and not a["supplier_page"] and not a["closed_notice"]
            and (not a["hard_rejected"] or a.get("quality_reason", "").startswith("Individual recruitment,"))):
        info = json.loads(metadata or _notice_metadata(None, a))
        info["retry_incomplete_excerpt"] = True
        metadata = json.dumps(info)
    sid = store.run(
        """INSERT INTO signals(key,source,url,raw_text,found_at,status,signal_type,company,domain,requirement,
           roles,skills,location,contact_name,contact_title,contact_email,deadline,urgency,confidence,
           score,tier,breakdown,analysis_mode,notice) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO NOTHING""",
        (key, source, url, text[:8000], store.now(), status, a["signal_type"], a["company"], a["domain"],
         a["requirement"], json.dumps(a["roles"]), json.dumps(a["skills"]), a["location"], a["contact_name"],
         a["contact_title"], a["contact_email"], a["deadline"], a["urgency"], a["confidence"], total, tier,
         json.dumps(bd), a["analysis_mode"], metadata))
    if sid and automatic and count_scan and (a["hard_rejected"] or not a["relevant"]):
        scan_state["unqualified_filtered"] = scan_state.get("unqualified_filtered", 0) + 1
    if sid and automatic and count_scan and a["supplier_page"]:
        scan_state["vendor_pages_filtered"] = scan_state.get("vendor_pages_filtered", 0) + 1
    elif sid and automatic and count_scan and a["closed_notice"]:
        scan_state["closed_notices_filtered"] = scan_state.get("closed_notices_filtered", 0) + 1
    return sid or None


def _refresh_incomplete_post(url, text, source):
    """Requalify only an automatically rejected incomplete public excerpt.

    Never merge distinct posts or text fragments from an old excerpt. Replaces
    only the same canonical post with new, independently qualifying evidence.
    User-modified records, deleted records, drafts and CRM history are locked.
    """
    key = store.make_key(url, "")
    row = store.one("""SELECT * FROM signals s WHERE key=? AND status='ignored'
                      AND NOT EXISTS (SELECT 1 FROM drafts WHERE signal_id=s.id)
                      AND NOT EXISTS (SELECT 1 FROM sales_opportunities WHERE signal_id=s.id)""", (key,))
    if not row:
        return False
    previous = json.loads(row["notice"] or "{}")
    if not previous.get("retry_incomplete_excerpt"):
        return False
    old = row["raw_text"] or ""
    if text == old or (len(text) <= len(old) and not (
            qualification.is_vendor_network(text) and not qualification.is_vendor_network(old))):
        return False
    # Avoid repeated model calls for snippets that still lack buyer evidence.
    decision, _ = qualification.evaluate(text, "project_work")
    if not decision:
        return False
    a = agent.analyze(text, url, require_buyer=True)
    if not a["relevant"] or a["hard_rejected"] or a["supplier_page"] or a["closed_notice"]:
        return False
    total, tier, bd = agent.score(dict(a, evidence_level="linked"))
    with store.transaction() as c:
        current = c.execute("SELECT status, notice, raw_text FROM signals WHERE id=?", (row["id"],)).fetchone()
        if (not current or current["status"] != "ignored" or current["notice"] != row["notice"]
                or current["raw_text"] != row["raw_text"]
                or c.execute("SELECT 1 FROM drafts WHERE signal_id=?", (row["id"],)).fetchone()
                or c.execute("SELECT 1 FROM sales_opportunities WHERE signal_id=?", (row["id"],)).fetchone()):
            return False
        c.execute("""UPDATE signals SET source=?, url=?, raw_text=?, status='new', signal_type=?, company=?,
                   domain=?, requirement=?, roles=?, skills=?, location=?, contact_name=?, contact_title=?,
                   contact_email=?, deadline=?, urgency=?, confidence=?, score=?, tier=?, breakdown=?,
                   analysis_mode=?, notice=? WHERE id=?""",
                  (source, url, text[:8000], a["signal_type"], a["company"], a["domain"], a["requirement"],
                   json.dumps(a["roles"]), json.dumps(a["skills"]), a["location"], a["contact_name"],
                   a["contact_title"], a["contact_email"], a["deadline"], a["urgency"], a["confidence"],
                   total, tier, json.dumps(bd), a["analysis_mode"], _notice_metadata(None, a), row["id"]))
        store.audit(c, "discovery", "public_post_requalified", detail=f"Lead #{row['id']}: stronger indexed buyer evidence")
    return True


def ingest_paste(text, url=""):
    """Accepts several posts separated by a line of three dashes."""
    if sources.is_job_board(url):
        return []
    parts = [part for part in re.split(r"(?m)^[ \t]*---[ \t]*\r?$", text) if part.strip()]
    ids = []
    for part in parts:
        source_url = url if len(parts) == 1 else ""
        if store.signal_exists(source_url, part.strip(), store.make_key(source_url, part.strip())):
            continue
        notice = notice_reader.NoticeReader().read(source_url) if source_url and public_notice_reading_enabled() and not sources.is_linkedin(source_url) else None
        tender_id = re.search(r"\btender\s+id\s*[:#-]?\s*(\d{5,})\b", part, re.I)
        if notice and tender_id and not re.search(rf"\b{tender_id[1]}\b", notice["text"]):
            # A public search page can load without the selected tender.
            notice = None
        sid = ingest(part, source_url, "paste", True, notice=notice)
        if sid:
            ids.append(sid)
    return ids


def ingest_linkedin_posts(items):
    """Import authorized/user-supplied exact post text and original permalinks."""
    imported, duplicates, qualified = [], 0, 0
    for item in items:
        sid = ingest(item["text"], item["url"], "LinkedIn authorized import", automatic=True, count_scan=False)
        if sid is None:
            duplicates += 1
            continue
        imported.append(sid)
        if store.one("SELECT status FROM signals WHERE id=?", (sid,))["status"] == "new":
            qualified += 1
    return {"ids": imported, "duplicates": duplicates, "qualified": qualified,
            "filtered": len(imported) - qualified}


def _save_official_notice(source, item):
    url = item["url"]
    url_key = store.make_key(url, "")
    key = store.make_key("", item["identity"]) if item.get("identity") else url_key
    contact = item["contact"]
    notice = item["notice"]
    analysis = agent.rules_extract("Tender notice: " + item["title"] + "\n" + item["requirement"])
    if analysis["signal_type"] not in ("project_work", "vendor_empanelment"):
        analysis["signal_type"] = "project_work"
    analysis.update(company=item["company"], domain=item["domain"], requirement=item["requirement"],
                    deadline=item["deadline"], location=item.get("location") or analysis.get("location",""), contact_name=contact.get("name", ""),
                    contact_title=contact.get("title", ""), contact_email=contact.get("email", ""),
                    confidence=0.9)
    metadata = json.loads(_notice_metadata(notice, {
        "notice_contact": contact, "deadline": item["deadline"],
    }))
    if item.get("closes_at"):
        metadata["closes_at"] = item["closes_at"].astimezone(timezone.utc).isoformat()
    saved_metadata = json.dumps(metadata)
    with store.transaction() as c:
        old = c.execute("SELECT * FROM signals WHERE key IN (?,?) OR url=? ORDER BY id LIMIT 1",
                        (key, url_key, url)).fetchone()
        if old:
            if old["status"] not in ("new", "drafted"):
                return "unchanged"
            if (old["notice"] == saved_metadata and old["deadline"] == item["deadline"]
                    and (old["domain"] or "") == (old["domain"] or item["domain"])):
                return "unchanged"
            c.execute("""UPDATE signals SET notice=?, deadline=?, domain=COALESCE(NULLIF(domain,''),?),
                         contact_name=COALESCE(NULLIF(contact_name,''),?),
                         contact_title=COALESCE(NULLIF(contact_title,''),?),
                         contact_email=COALESCE(NULLIF(contact_email,''),?) WHERE id=?""",
                      (saved_metadata, item["deadline"], item["domain"], analysis["contact_name"],
                       analysis["contact_title"], analysis["contact_email"], old["id"]))
            store.audit(c, "discovery", "official_notice_refreshed", detail=f"Lead #{old['id']}: {source}")
            return "updated"
        total, tier, breakdown = agent.score(analysis)
        result = c.execute("""INSERT INTO signals(key,source,url,raw_text,found_at,status,signal_type,company,
                           domain,requirement,roles,skills,location,contact_name,contact_title,contact_email,
                           deadline,urgency,confidence,score,tier,breakdown,analysis_mode,notice)
                           VALUES(?,?,?,?,?,'new',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO NOTHING""",
                           (key, source, url, item["title"], store.now(), analysis["signal_type"],
                            item["company"], item["domain"], item["requirement"], json.dumps(analysis["roles"]),
                            json.dumps(analysis["skills"]), analysis["location"], analysis["contact_name"],
                            analysis["contact_title"], analysis["contact_email"], item["deadline"], analysis["urgency"],
                            analysis["confidence"], total, tier, json.dumps(breakdown), "official", saved_metadata))
        return "saved" if result.lastrowid else "unchanged"


def _log(msg):
    scan_state["log"].append(msg)
    scan_state["log"] = scan_state["log"][-40:]


def public_notice_reading_enabled():
    return config.flag("READ_PUBLIC_NOTICES", config.flag("RENDER") and config.flag("RENDER_STAGING", True))


def _read_scan_notice(reader, url):
    notice = reader.read(url)
    if notice:
        scan_state["notices_read"] += 1
        if notice["format"] == "pdf":
            scan_state["pdf_notices_read"] += 1
    else:
        scan_state["notices_unavailable"] += 1
    return notice


def _filter_existing_unqualified():
    """Move clear false positives out of the open queue without deleting records."""
    rows = store.rows("""
        SELECT id, source, url, raw_text, requirement, status, deadline, signal_type FROM signals AS s
        WHERE status='new' AND NOT EXISTS (SELECT 1 FROM drafts WHERE signal_id=s.id)
        AND NOT EXISTS (SELECT 1 FROM sales_opportunities WHERE signal_id=s.id)
        ORDER BY id
    """)
    for row in rows:
        reason = qualification.hard_rejection("\n".join((row["raw_text"] or "", row["requirement"] or "")),
                                              scope_text=row["requirement"])
        # The old parser missed phrases such as "applications open through".
        # Check the raw source too; do not overwrite a confirmed amended closing date.
        if not row["deadline"]:
            extracted = agent.notice_deadline(row["raw_text"] or "")
            if agent.deadline_passed(extracted):
                reason = "Application or submission deadline passed"
        excluded = excluded_lead(row)
        if excluded:
            reason = "Job-board vacancy or unverified hiring signal excluded"
        if not reason:
            # High-rated manually imported leads without a source are not verified.
            # Keep them in the queue but remove the misleading Tier A.
            if row["source"] == "paste" and not row["url"]:
                rescore(row["id"])
            continue
        with store.transaction() as c:
            current = c.execute("SELECT * FROM signals WHERE id=?", (row["id"],)).fetchone()
            if (not current or current["status"] != "new"
                    or any(current[k] != row[k] for k in ("requirement", "raw_text", "deadline"))
                    or c.execute("SELECT 1 FROM drafts WHERE signal_id=?", (row["id"],)).fetchone()
                    or c.execute("SELECT 1 FROM sales_opportunities WHERE signal_id=?", (row["id"],)).fetchone()):
                continue
            c.execute("UPDATE signals SET status='ignored', score=CASE WHEN score>29 THEN 29 ELSE score END, tier='D' WHERE id=?", (row["id"],))
            store.audit(c, "discovery", "unqualified_filtered", detail=f"Lead #{row['id']}: {reason}")
        scan_state["unqualified_filtered"] = scan_state.get("unqualified_filtered", 0) + 1
        if excluded:
            scan_state["job_board_filtered"] = scan_state.get("job_board_filtered", 0) + 1
        _log(f"Lead #{row['id']}: filtered — {reason}.")


def _review_existing_notices(reader):
    after = int(store.kv_get("discovery_notice_cursor", "0"))
    candidates = store.rows("""
        SELECT id, source, signal_type, url, raw_text, requirement, roles, skills, deadline, notice FROM signals AS s
        WHERE s.status='new' AND COALESCE(s.notice, '') NOT LIKE ?
          AND (s.source <> 'paste' OR (s.notice IS NOT NULL AND COALESCE(s.deadline, '')=''))
          AND s.url <> ''
          AND NOT EXISTS (SELECT 1 FROM drafts WHERE signal_id=s.id)
        ORDER BY CASE WHEN s.id > ? THEN 0 ELSE 1 END,
                 CASE WHEN s.source='paste' THEN 0 ELSE 1 END, s.id LIMIT 6
    """, ('%"quality_version": 3%', after))
    for row in candidates:
        sid = row["id"]
        store.kv_set("discovery_notice_cursor", str(sid))
        if sources.is_linkedin(row["url"]) or excluded_lead(row):
            continue
        notice = _read_scan_notice(reader, row["url"])
        supplier_excerpt = not notice and agent.is_supplier_catalog(
            "\n".join((row["raw_text"] or "", row["requirement"] or ""))
        )
        if not notice and not supplier_excerpt:
            _log(f"Lead #{sid}: original notice unavailable ({reader.last_failure}).")
            continue
        analysis = (agent.analyze(notice["text"], notice["url"], require_buyer=True, original_notice=True) if notice
                    else {"supplier_page": True, "notice_contact": {}})
        metadata = _notice_metadata(notice, analysis)
        updated = False
        filtered = False
        with store.transaction() as c:
            current = c.execute("SELECT * FROM signals WHERE id=?", (sid,)).fetchone()
            if (not current or current["status"] != "new"
                    or any(current[key] != row[key] for key in ("url", "requirement", "roles", "skills", "deadline", "notice"))
                    or c.execute("SELECT 1 FROM drafts WHERE signal_id=?", (sid,)).fetchone()):
                continue
            if analysis["supplier_page"] or analysis.get("closed_notice"):
                filtered = "vendor_pages_filtered" if analysis["supplier_page"] else "closed_notices_filtered"
                c.execute("UPDATE signals SET status='ignored', notice=?, deadline=? WHERE id=?",
                          (metadata, analysis.get("deadline") or row["deadline"], sid))
                store.audit(c, "discovery", filtered, detail=f"Lead #{sid}")
            elif analysis["relevant"] or (analysis["deadline"] and current["source"] == "paste"):
                c.execute("""
                    UPDATE signals SET notice=?, requirement=?, roles=?, skills=?, deadline=?,
                    contact_name=COALESCE(NULLIF(contact_name, ''), ?),
                    contact_title=COALESCE(NULLIF(contact_title, ''), ?),
                    contact_email=COALESCE(NULLIF(contact_email, ''), ?)
                    WHERE id=?
                """, (metadata, analysis["requirement"] or row["requirement"],
                      json.dumps(analysis["roles"]) if analysis["roles"] else row["roles"],
                      json.dumps(analysis["skills"]) if analysis["skills"] else row["skills"],
                      analysis["deadline"] or row["deadline"], analysis["contact_name"],
                      analysis["contact_title"], analysis["contact_email"], sid))
                updated = True
        if filtered:
            scan_state[filtered] += 1
            evidence = "original notice" if notice else "saved search evidence"
            reason = "a supplier services page" if filtered == "vendor_pages_filtered" else "a closed notice"
            _log(f"Lead #{sid}: filtered {reason} using {evidence}.")
        if updated:
            rescore(sid)
            _log(f"Lead #{sid}: read original notice ({notice['format'].upper()}).")


def domain_lookup_budget():
    if not config.flag("DOMAIN_AUTO_DISCOVERY", True) or not config.get("BRAVE_API_KEY"):
        return 0
    return min(10, max(0, config.num("DOMAIN_LOOKUPS_PER_SCAN", 5)))


def _match_open_lead_websites(budget):
    if not budget:
        return
    after_id = int(store.kv_get("discovery_domain_cursor", "0"))
    candidates = store.rows("""
        SELECT id, source, url, signal_type FROM signals AS s WHERE status='new'
          AND TRIM(COALESCE(company, '')) <> ''
          AND TRIM(COALESCE(domain, '')) = ''
          AND (COALESCE(deadline, '')='' OR deadline>=?)
          AND NOT EXISTS (SELECT 1 FROM drafts WHERE signal_id=s.id)
        ORDER BY CASE WHEN id > ? THEN 0 ELSE 1 END, id LIMIT ?
    """, (agent.opportunity_today(), after_id, budget))
    for row in candidates:
        if excluded_lead(row):
            continue
        sid = row["id"]
        scan_state["domain_lookups"] += 1
        try:
            result = discover_domain(sid, "discovery")
            if result["status"] == "saved":
                scan_state["domains_saved"] += 1
                _log(f"Lead #{sid}: saved website {result['domain']}.")
            elif result["status"] == "review":
                scan_state["domains_review"] += 1
                _log(f"Lead #{sid}: website candidates need review.")
            elif result["status"] == "none":
                scan_state["domains_unmatched"] += 1
                _log(f"Lead #{sid}: no reliable website candidate.")
        except (ValueError, LookupError):
            scan_state["errors"] += 1
            _log(f"Website lookup unavailable for lead #{sid}.")
        store.kv_set("discovery_domain_cursor", str(sid))


def discover_domain(signal_id, actor="operator"):
    """Save a unique high match for an unchanged, open lead without drafts."""
    row = store.one("SELECT * FROM signals WHERE id=?", (signal_id,))
    if not row or row["status"] in DELETED_STATES:
        raise LookupError("Signal not found")
    if (row["domain"] or "").strip():
        return {"status":"existing","domain":row["domain"],"candidates":[]}
    if not config.get("BRAVE_API_KEY"):
        raise ValueError("Configure Brave Search first.")
    if not _domain_lock.acquire(blocking=False):
        raise ValueError("Another website lookup is running. Retry after it finishes.")
    try:
        try:
            verified = domain_discovery.directory_match(row["company"])
            candidates = [verified] if verified else domain_discovery.lookup(row["company"])
        except Exception:
            raise ValueError("Website search failed. Check Brave Search quota and diagnostics.") from None
    finally:
        _domain_lock.release()
    domain = domain_discovery.unique_high(candidates)
    if domain:
        with store.transaction() as c:
            # No identity overwrite and no alteration of contacts or existing drafts.
            current = c.execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()
            if (current and current["company"] == row["company"] and current["status"] == "new"
                    and not (current["domain"] or "").strip()
                    and not agent.deadline_passed(current["deadline"])
                    and not c.execute("SELECT 1 FROM drafts WHERE signal_id=?", (signal_id,)).fetchone()):
                c.execute("UPDATE signals SET domain=? WHERE id=?", (domain,signal_id))
                evidence = f"official directory {verified['evidence_url']}" if verified else "high-confidence search match"
                store.audit(c, actor, "domain_high_match", detail=f"Lead #{signal_id}: {domain}; {evidence}")
                return {"status":"saved","domain":domain,"candidates":candidates}
    return {"status":"review" if candidates else "none","domain":"","candidates":candidates}


def scan(max_new=60, _reserved=False):
    """Hybrid scan with bounded new items and optional website discovery."""
    if not _reserved:
        if not _scan_lock.acquire(blocking=False):
            return
        _begin_scan()
    successful_sources = 0
    outcome = "failed"
    try:
        done = 0
        max_new = max(1, min(60, max_new))
        have_brave = bool(config.get("BRAVE_API_KEY"))
        empty_topics = []
        reader = notice_reader.NoticeReader() if public_notice_reading_enabled() else None
        notice_budget = 18
        _filter_existing_unqualified()
        if reader:
            _review_existing_notices(reader)

        if linkedin_provider.configured():
            try:
                items = linkedin_provider.fetch()
                scan_state["linkedin_provider_received"] = len(items)
                for item in items:
                    if done >= max_new:
                        break
                    notice = {"format": "provider", "url": item["url"], "text": item["text"]}
                    sid = ingest(item["text"], item["url"], "LinkedIn authorized provider",
                                 notice=notice, automatic=True)
                    if sid:
                        done += 1
                        scan_state["new"] += 1
                        if store.one("SELECT status FROM signals WHERE id=?", (sid,))["status"] == "new":
                            scan_state["relevant"] += 1
                            scan_state["linkedin_provider_qualified"] += 1
                linkedin_provider.record_result(True)
                successful_sources += 1
                _log(f"Authorized LinkedIn provider: {len(items)} posts received, "
                     f"{scan_state['linkedin_provider_qualified']} new qualified opportunities.")
            except Exception:
                linkedin_provider.record_result(False)
                scan_state["errors"] += 1
                _log("Authorized LinkedIn provider unavailable or invalid; check its configuration.")
        elif config.flag("LINKEDIN_POST_FEED_AUTHORIZED"):
            scan_state["errors"] += 1
            _log("Authorized LinkedIn provider configuration is incomplete or invalid.")

        # Official sources keep their dedicated share; business signals are
        # searched before generic alert fallbacks below.
        if official_tenders.enabled():
            official_reader = reader or notice_reader.NoticeReader()
            now = datetime.now(timezone.utc)
            for label in official_tenders.SOURCE_LABELS:
                if done >= min(max_new, 12):
                    break
                counts = {"saved": 0, "updated": 0, "unchanged": 0}
                try:
                    for item in islice(official_tenders.read_source(label, official_reader, now), 30):
                        counts[_save_official_notice(label, item)] += 1
                        if done + counts["saved"] >= min(max_new, 12):
                            break
                except (ValueError, OSError, http.client.HTTPException):
                    scan_state["errors"] += 1
                    _log(f"{label}: the official listing was unavailable or invalid.")
                else:
                    successful_sources += 1
                scan_state["official_notices_saved"] += counts["saved"]
                scan_state["official_notices_updated"] += counts["updated"]
                scan_state["new"] += counts["saved"]
                scan_state["relevant"] += counts["saved"]
                done += counts["saved"]
                _log(f"{label}: {sum(counts.values())} open project notices, {counts['saved']} saved, {counts['updated']} refreshed.")

        def collect(results, label, ceiling, fetch_pages=False, published=None):
            nonlocal done, successful_sources, notice_budget
            fresh = 0
            relevant = 0
            for res in results:
                if sources.is_job_board(res.get("url", ""), label):
                    scan_state["job_board_filtered"] += 1
                    continue
                linkedin = sources.is_linkedin_post(res.get("url", ""))
                if ("LinkedIn" in label or sources.is_linkedin(res.get("url", ""))) and not linkedin:
                    scan_state["linkedin_nonpost_filtered"] += 1
                    continue
                if done >= ceiling:
                    break
                if not res.get("url"):
                    continue
                if linkedin:
                    scan_state["linkedin_public_posts"] += 1
                key = store.make_key(res["url"], "")
                duplicate = store.signal_exists(res["url"], "", key)
                if duplicate and not linkedin:
                    continue
                text = res["title"] + "\n" + res["snippet"]
                if linkedin:
                    for extra in res.get("extra_snippets", [])[:3]:
                        if isinstance(extra, str) and extra.strip() and extra not in text:
                            # Do not append separate replies or unrelated poster/comment contact data.
                            if not re.search(r"\b(?:comments?|replies)\s*[:\n]|\bview all \d+ comments\b", extra, re.I):
                                text += "\n" + extra[:1000]
                if duplicate:
                    scan_state["linkedin_public_duplicates"] += 1
                    if _refresh_incomplete_post(res["url"], text, label):
                        scan_state["linkedin_public_refreshed"] += 1
                        scan_state["relevant"] += 1
                        relevant += 1
                        done += 1
                        if qualification.is_vendor_network(text):
                            scan_state["linkedin_network_prospects"] += 1
                    continue
                notice = None
                if reader and notice_budget and not sources.is_linkedin(res["url"]):
                    notice_budget -= 1
                    notice = _read_scan_notice(reader, res["url"])
                elif not reader and fetch_pages and config.flag("FETCH_PAGES",False) and not sources.is_linkedin(res["url"]):
                    page = sources.fetch_page(res["url"])
                    if page:
                        text += "\n" + page
                sid = ingest(text, res["url"], label, notice=notice, automatic=True)
                if not sid:
                    continue
                done += 1
                fresh += 1
                scan_state["new"] += 1
                row = store.one("SELECT * FROM signals WHERE id=?",(sid,))
                if row["status"] == "new":
                    scan_state["relevant"] += 1
                    relevant += 1
                    if linkedin:
                        scan_state["linkedin_public_qualified"] += 1
                        if qualification.is_vendor_network(text):
                            scan_state["linkedin_network_prospects"] += 1
                elif linkedin:
                    scan_state["linkedin_public_filtered"] += 1
            count = f"Google published {published} entries, {len(results)} usable" if published is not None else f"{len(results)} results"
            _log(f"{label}: {count}, {fresh} new, {relevant} qualified")
            successful_sources += 1

        def search(query, label, freshness, *, count=20, fetch_pages=False, ceiling=None, country=None):
            try:
                results = sources.web_search(query, freshness, count=count, **({"extra_snippets": True} if "LinkedIn" in label else {}),
                                             **({"country": country} if country else {}))
            except Exception:
                scan_state["errors"] += 1
                _log(label + ": search failed; check provider quota")
                return
            collect(results, label, max_new if ceiling is None else ceiling, fetch_pages)

        # Reserve part of the global budget for Brave when both sources are enabled.
        rss_limit = max(1, max_new // 2) if have_brave else max_new
        queries = config.queries() if have_brave else []
        business = [q for q in queries if q.get("priority") == "business"]
        if business:
            # Keep a small quota for recurring vendor invitations each run and
            # rotate the remaining technology/project topics within the existing budget.
            limit = min(len(business), max(1, min(16, config.num("BUSINESS_QUERIES_PER_SCAN", 12))))
            core = [q for q in business if q.get("core")]
            rotating = [q for q in business if not q.get("core")]
            # Even a reduced per-run budget must rotate all topics over time.
            if limit == 1:
                rotating, core = business, []
            core_limit = min(len(core), limit // 2 if rotating else limit)
            core_start = int(store.kv_get("business_core_cursor", "0")) % max(1, len(core))
            start = int(store.kv_get("business_query_cursor", "0")) % max(1, len(rotating))
            business_ceiling = min(max_new, done + max(1, int(max_new * .6)))
            batch = [(core[(core_start+i) % len(core)], "business_core_cursor", (core_start+i) % len(core) + 1)
                     for i in range(core_limit)]
            batch += [(rotating[(start+i) % len(rotating)], "business_query_cursor", (start+i) % len(rotating) + 1)
                      for i in range(min(limit-core_limit,len(rotating)))]
            for q, cursor, next_index in batch:
                if done >= business_ceiling:
                    break
                search(q["q"], q["label"], q.get("freshness", "pm"), count=15,
                       ceiling=min(business_ceiling, done + (8 if "LinkedIn" in q["label"] else 5)),
                       country=q.get("country"))
                store.kv_set(cursor, str(next_index))
                scan_state["business_queries_run"] += 1
        tender_ceiling = min(done + 10, max_new)
        for q in queries:
            if q.get("priority") == "official" and done < tender_ceiling:
                search(q["q"], q["label"], q.get("freshness", "pm"), count=6, ceiling=min(done + 5, tender_ceiling))
        rss_limit = min(max_new, done + rss_limit)
        for label, url in rss_discovery.configured():
            if done >= rss_limit:
                break
            try:
                stats = {}
                results = rss_discovery.fetch(url, stats=stats)
            except Exception:
                scan_state["errors"] += 1
                _log("Google Alerts / "+label+": feed unavailable or invalid")
                continue
            published = stats.get("entries", len(results))
            if not published:
                scan_state["rss_empty_feeds"] += 1
                if label in rss_discovery.FALLBACK_QUERIES:
                    empty_topics.append(label)
            collect(results, "Google Alerts / " + label, rss_limit, published=published)
        if have_brave:
            if empty_topics:
                start = int(store.kv_get("discovery_rss_fallback_cursor", "0"))
                for offset in range(min(3, len(empty_topics))):
                    if done >= max_new:
                        break
                    index = (start + offset) % len(empty_topics)
                    label = empty_topics[index]
                    scan_state["rss_fallback_searches"] += 1
                    search(rss_discovery.FALLBACK_QUERIES[label], "Brave fallback / " + label, "pm", count=10)
                    store.kv_set("discovery_rss_fallback_cursor", str(index + 1))
            for q in queries:
                if done >= max_new:
                    break
                if q.get("priority") not in ("official", "business"):
                    search(q["q"], q["label"], q.get("freshness", "pw"), fetch_pages=True)
        _match_open_lead_websites(domain_lookup_budget())
        if successful_sources:
            outcome = "partial" if scan_state["errors"] else "completed"
        elif not scan_state["errors"]:
            _log("No discovery sources were run. Check the search and feed configuration.")
    except Exception:
        scan_state["errors"] += 1
        _log("Scan interrupted; see configuration and try again.")
    finally:
        scan_state.update(running=False, finished=store.now(), outcome=outcome)
        try:
            # Keep the completed result available after a sleeping instance restarts.
            store.kv_set("discovery_last_completed", json.dumps(scan_state))
        finally:
            _scan_lock.release()


def discovery_status():
    if scan_state.get("running") or scan_state.get("finished"):
        return dict(scan_state)
    try:
        saved = json.loads(store.kv_get("discovery_last_completed", "{}"))
        if isinstance(saved, dict) and saved.get("finished") and not saved.get("running"):
            return saved
    except (ValueError, TypeError):
        pass
    return dict(scan_state)


def scheduler_due(hours, last=None, now=None):
    if hours <= 0:
        return False
    state = last if last is not None else discovery_status()
    ended = official_tenders.parse_instant(state.get("finished"))
    return not ended or ((now or datetime.now(timezone.utc))-ended).total_seconds() >= hours * 3600


def _begin_scan():
    scan_state.update(running=True, log=[], new=0, relevant=0, domains_saved=0,
                      domain_lookups=0, domains_review=0, domains_unmatched=0,
                      rss_empty_feeds=0, rss_fallback_searches=0, errors=0,
                      notices_read=0, pdf_notices_read=0, notices_unavailable=0,
                      vendor_pages_filtered=0, closed_notices_filtered=0, unqualified_filtered=0, business_queries_run=0, job_board_filtered=0,
                      linkedin_provider_received=0, linkedin_provider_qualified=0,
                      linkedin_public_posts=0, linkedin_public_duplicates=0, linkedin_public_filtered=0,
                      linkedin_public_qualified=0, linkedin_nonpost_filtered=0, linkedin_network_prospects=0, linkedin_public_refreshed=0,
                      official_notices_saved=0, official_notices_updated=0,
                      started=store.now(), finished="", outcome=None)


def scan_in_background():
    # Reserve before starting the thread to avoid accepting two rapid clicks.
    if not _scan_lock.acquire(blocking=False):
        return False
    try:
        _begin_scan()
        threading.Thread(target=scan,kwargs={"_reserved":True},daemon=True).start()
    except Exception:
        _log("Discovery could not start. Try again.")
        scan_state.update(running=False, finished=store.now(), outcome="failed")
        scan_state["errors"] += 1
        _scan_lock.release()
        raise
    return True


def start_scheduler():
    hours = config.num("SCAN_EVERY_HOURS", 0)
    if hours <= 0:
        return

    def loop():
        while True:
            if scheduler_due(hours):
                scan()
            # The DB-backed completion time survives restarts. A manual scan
            # also resets the interval, and the normal scan lock prevents overlaps.
            time.sleep(min(60, hours * 3600))
    threading.Thread(target=loop, daemon=True).start()


def find_contact(signal_id):
    row = store.one("SELECT * FROM signals WHERE id=?", (signal_id,))
    if not row or row["status"] in DELETED_STATES:
        raise ValueError("Signal not found")
    notice = signal_view(row)
    published = notice["notice_contact"]
    if notice["notice_format"] in ("html", "pdf", "text") and published.get("email"):
        return row["contact_name"] or published.get("name") or published.get("office") or published["email"]
    if not (row["domain"] or "").strip():
        # Search only on demand, before any Apollo lookup. Do not silently assign
        # an unverified identity or modify a lead that may have existing drafts.
        if not config.get("BRAVE_API_KEY"):
            raise ValueError("Configure Brave Search or enter the verified company domain manually.")
        try:
            candidates = domain_discovery.suggest(row["company"])
        except Exception:
            raise ValueError("Company website search failed. Check Brave Search credentials or quota.") from None
        if not candidates:
            raise ValueError("No reliable website suggestion found. Verify the company name and official source, then enter its domain.")
        raise ValueError("Possible domains (unverified): " + ", ".join(candidates) + ". Verify the official website, enter its domain, save and retry.")
    people = sources.apollo_find_people(row["domain"], config.profile()["target_titles"], 3)
    if not people:
        # One additional role-filtered search, never a broad personal-contact harvest.
        people = sources.apollo_find_people(row["domain"], ["procurement manager","vendor manager","purchasing manager","contracts manager","talent acquisition manager"],3)
    p = next((person for person in people if person.get("id")), None)
    if not p:
        raise ValueError("Apollo found no suitable business contact. Check the original notice for its designated procurement contact.")
    got = sources.apollo_enrich(person_id=p["id"], first_name=p["first_name"], domain=row["domain"])
    if not got.get("email"):
        raise ValueError(f"Apollo found {p['first_name']} ({p['title']}) but has no email for them.")
    name = f"{got['first_name'] or p['first_name']} {got['last_name'] or p['last_name']}".strip()
    email = got["email"].strip().lower()
    if not agent.EMAIL_RE.fullmatch(email):
        raise ValueError("Apollo did not return a usable business email.")
    email_domain = email.rsplit("@",1)[1]
    company_domain = row["domain"].strip().lower()
    if not (email_domain == company_domain or email_domain.endswith("."+company_domain)):
        raise ValueError("Apollo returned a different email domain. Verify the contact manually.")
    with store.transaction() as c:
        current = c.execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()
        if not current or current["status"] in DELETED_STATES or any(
                current[k]!=row[k] for k in ("company","domain","contact_email","contact_name","contact_title")):
            raise ValueError("Lead changed during lookup. Reload and retry.")
        if c.execute("SELECT 1 FROM drafts WHERE signal_id=? AND status IN ('approved','sending','uncertain')",(signal_id,)).fetchone():
            raise ValueError("Cancel queued approval before changing contact details.")
        c.execute("UPDATE signals SET contact_name=?, contact_title=?, contact_email=? WHERE id=?",
                  (name, got["title"] or p["title"], email, signal_id))
    rescore(signal_id)
    return name


class DraftConflict(ValueError):
    pass


def make_draft(signal_id):
    row = store.one("SELECT * FROM signals WHERE id=?", (signal_id,))
    if not row or row["status"] in DELETED_STATES:
        raise ValueError("Signal not found")
    if excluded_lead(row):
        raise DraftConflict("Job-board vacancies and unverified hiring signals are excluded from outreach.")
    if row["status"] == "ignored":
        raise DraftConflict("This record is ignored and cannot be drafted.")
    if agent.deadline_passed(row["deadline"]):
        raise DraftConflict("This opportunity’s deadline has passed.")
    locked_query = "SELECT 1 FROM drafts WHERE signal_id=? AND status IN ('approved','sending','uncertain')"
    locked_message = "This lead already has an approved or interrupted draft. Resolve it before writing another."
    closed_query = "SELECT 1 FROM sales_opportunities WHERE signal_id=? AND stage IN ('won','lost')"
    if store.one(closed_query, (signal_id,)):
        raise DraftConflict("This sales opportunity is closed.")
    if store.one(locked_query, (signal_id,)):
        raise DraftConflict(locked_message)
    sig = _sig_for_scoring(row)
    subject, body, notes = agent.draft(sig)
    with store.transaction() as c:
        if c.execute(closed_query, (signal_id,)).fetchone():
            raise DraftConflict("This sales opportunity is closed.")
        if c.execute(locked_query, (signal_id,)).fetchone():
            raise DraftConflict(locked_message)
        current = c.execute("SELECT * FROM signals WHERE id=?", (signal_id,)).fetchone()
        draft_inputs = ("company", "domain", "requirement", "roles", "skills", "location",
                        "signal_type", "contact_email", "contact_name", "contact_title", "deadline")
        if not current or current["status"] in DELETED_STATES or any(current[key] != row[key] for key in draft_inputs):
            raise DraftConflict("The lead changed while the draft was being written. Refresh and try again.")
        existing = c.execute("SELECT id FROM drafts WHERE signal_id=? AND status='pending'",(signal_id,)).fetchone()
        if existing:
            c.execute("UPDATE drafts SET to_email=?, to_name=?, subject=?, body=?, notes=?, created_at=? WHERE id=?",
                      (row['contact_email'],row['contact_name'],subject,body,notes,store.now(),existing['id']))
            return existing['id']
        return c.execute("INSERT INTO drafts(signal_id,to_email,to_name,subject,body,notes,created_at) VALUES(?,?,?,?,?,?,?)",
                         (signal_id,row['contact_email'],row['contact_name'],subject,body,notes,store.now())).lastrowid
