"""Glue: turns raw text into scored signals, runs scans, finds contacts, creates drafts."""
import json
import threading
import time

import agent
import config
import domain_discovery
import sources
import store

scan_state = {"running": False, "log": [], "new": 0, "relevant": 0, "started": "", "finished": ""}
_scan_lock = threading.Lock()


def _loads(v):
    try:
        return json.loads(v) if v else []
    except ValueError:
        return []


def signal_view(row):
    r = dict(row)
    r["roles"], r["skills"] = _loads(r.get("roles")), _loads(r.get("skills"))
    try:
        r["breakdown"] = json.loads(r.get("breakdown") or "{}")
    except ValueError:
        r["breakdown"] = {}
    r["type_label"] = agent.TYPE_LABEL.get(r.get("signal_type"), "Other")
    r.pop("raw_text", None)
    return r


def _sig_for_scoring(row):
    s = dict(row)
    s["roles"], s["skills"] = _loads(s.get("roles")), _loads(s.get("skills"))
    return s


def rescore(signal_id):
    row = store.one("SELECT * FROM signals WHERE id=?", (signal_id,))
    total, tier, bd = agent.score(_sig_for_scoring(row))
    store.run("UPDATE signals SET score=?, tier=?, breakdown=? WHERE id=?", (total, tier, json.dumps(bd), signal_id))


def ingest(text, url="", source="paste", keep_irrelevant=False):
    """Stores one signal. Returns its id, or None if it was already seen."""
    text = (text or "").strip()
    if len(text) < 15:
        return None
    key = store.make_key(url, text)
    if store.one("SELECT id FROM signals WHERE key=?", (key,)):
        return None
    a = agent.analyze(text, url)
    sig = dict(a)
    total, tier, bd = agent.score(sig)
    status = "new" if (a["relevant"] or keep_irrelevant) else "ignored"
    sid = store.run(
        """INSERT INTO signals(key,source,url,raw_text,found_at,status,signal_type,company,domain,requirement,
           roles,skills,location,contact_name,contact_title,contact_email,deadline,urgency,confidence,
           score,tier,breakdown,analysis_mode) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(key) DO NOTHING""",
        (key, source, url, text[:8000], store.now(), status, a["signal_type"], a["company"], a["domain"],
         a["requirement"], json.dumps(a["roles"]), json.dumps(a["skills"]), a["location"], a["contact_name"],
         a["contact_title"], a["contact_email"], a["deadline"], a["urgency"], a["confidence"], total, tier,
         json.dumps(bd), a["analysis_mode"]))
    return sid or None


def ingest_paste(text, url=""):
    """Accepts several posts separated by a line of three dashes."""
    parts = [p for p in text.split("\n---\n") if p.strip()]
    ids = []
    for part in parts:
        sid = ingest(part, url if len(parts) == 1 else "", "paste", True)
        if sid:
            ids.append(sid)
    return ids


def _log(msg):
    scan_state["log"].append(msg)
    scan_state["log"] = scan_state["log"][-40:]


def scan(max_new=60):
    """Runs every query in queries.json through the search API and analyses unseen results."""
    if not _scan_lock.acquire(blocking=False):
        return
    scan_state.update(running=True, log=[], new=0, relevant=0, started=store.now(), finished="")
    try:
        done = 0
        for q in config.queries():
            if done >= max_new:
                break
            try:
                results = sources.web_search(q["q"], q.get("freshness", "pw"))
            except Exception as e:
                _log(f"{q['label']}: search failed ({str(e)[:120]})")
                continue
            fresh = 0
            for res in results:
                if done >= max_new:
                    break
                key = store.make_key(res["url"], "")
                if store.one("SELECT id FROM signals WHERE key=?", (key,)):
                    continue
                text = f"{res['title']}\n{res['snippet']}"
                if config.flag("FETCH_PAGES", False) and not sources.is_linkedin(res["url"]):
                    page = sources.fetch_page(res["url"])
                    if page:
                        text += "\n" + page
                sid = ingest(text, res["url"], q["label"])
                if sid:
                    done += 1
                    fresh += 1
                    scan_state["new"] += 1
                    row = store.one("SELECT status FROM signals WHERE id=?", (sid,))
                    if row["status"] == "new":
                        scan_state["relevant"] += 1
            _log(f"{q['label']}: {len(results)} results, {fresh} new")
    finally:
        scan_state.update(running=False, finished=store.now())
        _scan_lock.release()


def scan_in_background():
    if scan_state["running"]:
        return False
    threading.Thread(target=scan, daemon=True).start()
    return True


def start_scheduler():
    hours = config.num("SCAN_EVERY_HOURS", 0)
    if hours <= 0:
        return

    def loop():
        while True:
            time.sleep(hours * 3600)
            scan()
    threading.Thread(target=loop, daemon=True).start()


def find_contact(signal_id):
    row = store.one("SELECT * FROM signals WHERE id=?", (signal_id,))
    if not row:
        raise ValueError("Signal not found")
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
        raise ValueError("Apollo found no contacts for the configured titles at this domain. Check the official notice for its designated business contact.")
    p = people[0]
    got = sources.apollo_enrich(person_id=p["id"], first_name=p["first_name"], domain=row["domain"])
    if not got.get("email"):
        raise ValueError(f"Apollo found {p['first_name']} ({p['title']}) but has no email for them.")
    name = f"{got['first_name'] or p['first_name']} {got['last_name'] or p['last_name']}".strip()
    store.run("UPDATE signals SET contact_name=?, contact_title=?, contact_email=? WHERE id=?",
              (name, got["title"] or p["title"], got["email"].lower(), signal_id))
    rescore(signal_id)
    return name


def make_draft(signal_id):
    row = store.one("SELECT * FROM signals WHERE id=?", (signal_id,))
    if not row:
        raise ValueError("Signal not found")
    sig = _sig_for_scoring(row)
    subject, body, notes = agent.draft(sig)
    with store.transaction() as c:
        existing = c.execute("SELECT id FROM drafts WHERE signal_id=? AND status='pending'",(signal_id,)).fetchone()
        if existing:
            c.execute("UPDATE drafts SET to_email=?, to_name=?, subject=?, body=?, notes=?, created_at=? WHERE id=?",
                      (row['contact_email'],row['contact_name'],subject,body,notes,store.now(),existing['id']))
            return existing['id']
        return c.execute("INSERT INTO drafts(signal_id,to_email,to_name,subject,body,notes,created_at) VALUES(?,?,?,?,?,?,?)",
                         (signal_id,row['contact_email'],row['contact_name'],subject,body,notes,store.now())).lastrowid
