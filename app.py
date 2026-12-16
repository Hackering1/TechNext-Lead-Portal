#!/usr/bin/env python3
"""TechNext lead portal. Run:  python3 app.py   then open http://127.0.0.1:8000"""
import secrets
import csv
import json
import io
import time
from datetime import timedelta, datetime
from collections import defaultdict
from threading import Lock
from functools import wraps
from urllib.parse import urlsplit

from flask import Flask, jsonify, request, send_from_directory, session, Response

import config
import mailer
import pipeline
import rss_discovery
import sales
import store
import security
import diagnostics
import replies

# Fail closed before opening or mutating storage in a hosted environment.
if __name__ == '__main__' or config.flag('PRODUCTION') or config.flag('RENDER'):
    security.startup_check(config.get('HOST', '127.0.0.1'))

app = Flask(__name__, static_folder="static", static_url_path="/static")
store.init()
configured_secret = config.get("SECRET_KEY")
if configured_secret:
    # Deployment secrets belong in the environment, not in the database.
    app.secret_key = configured_secret
else:
    # Local development compatibility only; production requires SECRET_KEY.
    with store.transaction() as c:
        row = c.execute("SELECT v FROM kv WHERE k=?", ("secret",)).fetchone()
        app.secret_key = row["v"] if row else secrets.token_hex(32)
        if not row:
            c.execute("INSERT INTO kv(k,v) VALUES(?,?)", ("secret", app.secret_key))

SIGNAL_EDITABLE = {"company", "domain", "contact_name", "contact_title", "contact_email", "status"}
DRAFT_EDITABLE = {"to_email", "to_name", "subject", "body"}


app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict',
                  SESSION_COOKIE_SECURE=config.flag('HTTPS_ONLY'), PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                  MAX_CONTENT_LENGTH=1024*1024)
_attempts = defaultdict(list)
_attempt_lock = Lock()


def actor():
    return session.get('user', 'local-test')


def role():
    if not security.auth_required(): return 'admin'
    user = session.get('user')
    users = security.accounts()
    return users.get(user, {}).get('role') if (users or config.flag('PRODUCTION')) else session.get('role')


def auth(fn):
    @wraps(fn)
    def inner(*a, **kw):
        if not role(): return jsonify(error='login required'), 401
        return fn(*a, **kw)
    return inner


def require(*roles):
    def dec(fn):
        @wraps(fn)
        @auth
        def inner(*a, **kw):
            if role() not in roles: return bad('Insufficient permission',403)
            return fn(*a, **kw)
        return inner
    return dec


@app.before_request
def csrf_guard():
    # Non-simple header cannot be sent cross-origin without a successful CORS preflight.
    if request.path.startswith('/api/') and request.method not in ('GET','HEAD','OPTIONS'):
        if security.auth_required() and request.headers.get('X-Portal-Request') != '1':
            return bad('Missing request protection header',403)
        if request.headers.get('Sec-Fetch-Site') == 'cross-site':
            return bad('Cross-site request blocked',403)


@app.after_request
def headers(response):
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Cache-Control']='no-store'
    return response


def bad(msg, code=400): return jsonify(error=msg), code


@app.get('/')
def index(): return send_from_directory('static','index.html')


@app.get('/healthz')
def healthz():
    """Process liveness only. Never expose configuration, data or provider status."""
    return jsonify(status='ok')


@app.post('/api/login')
def login():
    data=request.get_json(silent=True) or {}
    username=str(data.get('username','')).strip(); pw=str(data.get('password',''))
    key=request.remote_addr or 'unknown'; now=time.monotonic()
    with _attempt_lock:
        _attempts[key]=[t for t in _attempts[key] if now-t<300]
        if len(_attempts[key])>=10: return bad('Too many attempts. Try again in five minutes.',429)
        _attempts[key].append(now)
    user_role=security.login(username,pw) if len(pw)<=512 else None
    if not user_role: return bad('Invalid username or password',401)
    session.clear(); session.update(user=username or 'legacy-local',role=user_role); session.permanent=True
    with store.transaction() as c: store.audit(c,actor(),'login')
    return jsonify(ok=True)


@app.post('/api/logout')
def logout():
    session.clear(); return jsonify(ok=True)


@app.get('/api/me')
def me(): return jsonify(auth_required=security.auth_required(),logged_in=bool(role()),user=actor(),role=role(),named_accounts=bool(security.accounts()))


# ---------------------------------------------------------------- settings / status
@app.get("/api/status")
@auth
def status():
    prof = config.profile()
    ok, why = mailer.can_send_now()
    pilot_permit = security.render_external_mail_permit()
    return jsonify(
        dry_run=config.flag("DRY_RUN", True),
        internal_mail_pilot=security.render_internal_pilot() and not config.flag("DRY_RUN", True),
        external_pilot_draft_id=pilot_permit[0] if pilot_permit else None,
        daily_cap=mailer.cap(), sent_today=mailer.sent_today(),
        window=mailer.window(), can_send_now=ok, why_not=why,
        ai=bool(config.get("OPENAI_API_KEY")), search=bool(config.get("BRAVE_API_KEY")),
        apollo=bool(config.get("APOLLO_API_KEY")),
        graph=all(config.get(k) for k in ("MS_TENANT_ID", "MS_CLIENT_ID", "MS_CLIENT_SECRET", "MS_SENDER")),
        sender_set=config.get("SENDER_NAME").strip().lower() not in ("", "your name", "[your name]"),
        staffing_placeholder="EDIT ME" in prof["staffing"],
        cooldown_days=mailer.cooldown_days(),
        role=role(), user=actor(), live_blocker=security.live_blocker(),
        integration_checks=diagnostics.status(),
        scan=pipeline.discovery_status(), rss=rss_discovery.status(),
        linkedin_provider=pipeline.linkedin_provider.status(),
        scan_every_hours=max(0, config.num("SCAN_EVERY_HOURS", 0)),
        staging=security.render_staging(),
        domain_auto=bool(pipeline.domain_lookup_budget()),
        official_sources=list(pipeline.official_tenders.SOURCE_LABELS) if pipeline.official_tenders.enabled() else [],
    )


# ---------------------------------------------------------------- signals
@app.get("/api/signals")
@auth
def list_signals():
    tier, st, q = request.args.get("tier", ""), request.args.get("status", "open"), request.args.get("q", "").lower()
    sql, args = "SELECT * FROM signals WHERE 1=1", []
    if st == "open":
        sql += """ AND status IN ('new','drafted') AND (COALESCE(deadline, '')='' OR deadline>=?)
        AND NOT EXISTS (
            SELECT 1 FROM sales_opportunities o WHERE o.signal_id=signals.id AND o.stage IN ('won','lost')
        )"""
        args.append(pipeline.agent.opportunity_today())
    elif st == "deleted":
        sql += " AND status IN ('deleted:new','deleted:drafted')"
    elif st == "all":
        sql += " AND status NOT LIKE 'deleted:%'"
    else:
        sql += " AND status=?"
        args.append(st)
    if tier:
        sql += " AND tier=?"
        args.append(tier)
    sql += " ORDER BY score DESC, id DESC LIMIT 300"
    rows = store.rows(sql, args)
    # Preserve the protected QA draft/history, without counting it as a business lead.
    if st == "open":
        rows = [r for r in rows if not pipeline.qualification.TEST_ONLY.search(
            " ".join((r["requirement"] or "", r["raw_text"] or "")))]
    out = [pipeline.signal_view(r) for r in rows]
    if st == "open":
        out = [lead for lead in out if not lead["notice_closed"] and not pipeline.excluded_lead(lead)]
    if q:
        out = [s for s in out if q in " ".join(str(s.get(k, "")) for k in ("company", "requirement", "location", "contact_name", "type_label")).lower()]
    drafts = {d["signal_id"]: d["id"] for d in store.rows("SELECT id, signal_id FROM drafts WHERE status IN ('pending','approved')")}
    for s in out:
        s["draft_id"] = drafts.get(s["id"])
    return jsonify(out)


@app.get("/api/signals/<int:sid>")
@auth
def signal_detail(sid):
    row = store.one("SELECT * FROM signals WHERE id=?", (sid,))
    return jsonify(pipeline.signal_view(row, include_evidence=True)) if row else bad("Lead not found.", 404)


@app.post("/api/signals/<int:sid>/trash")
@app.post("/api/signals/<int:sid>/restore")
@require("operator", "approver", "admin")
def change_lead_visibility(sid):
    restoring = request.path.endswith("/restore")
    with store.transaction() as c:
        row = c.execute("SELECT status FROM signals WHERE id=?", (sid,)).fetchone()
        if not row:
            return bad("Lead not found.", 404)
        status = row["status"]
        if restoring:
            if status not in pipeline.DELETED_STATES:
                return jsonify(ok=True)
            updated = pipeline.DELETED_STATES[status]
        else:
            if status in pipeline.DELETED_STATES:
                return jsonify(ok=True)
            if status not in pipeline.DELETED_STATES.values():
                return bad("Only open leads can be deleted here.", 409)
            if c.execute("""SELECT 1 FROM drafts WHERE signal_id=?
                          AND status IN ('pending','approved','sending','uncertain')""", (sid,)).fetchone():
                return bad("Resolve this lead’s active outreach in Approval center before deleting it.", 409)
            updated = "deleted:" + status
        c.execute("UPDATE signals SET status=? WHERE id=?", (updated, sid))
        store.audit(c, actor(), "lead_restored" if restoring else "lead_deleted", detail=f"Lead #{sid}")
    return jsonify(ok=True)


@app.get("/api/opportunities")
@auth
def list_opportunities():
    return jsonify(**sales.list_opportunities(), owners=sales.owners(actor()))


@app.get("/api/opportunities/<int:lead_id>")
@auth
def get_opportunity(lead_id):
    record = sales.get_opportunity(lead_id)
    return jsonify(record) if record else bad("Lead not found.", 404)


@app.put("/api/opportunities/<int:lead_id>")
@auth
def save_opportunity(lead_id):
    try:
        sales.save(lead_id, request.get_json(silent=True), actor())
    except LookupError as error:
        return bad(str(error), 404)
    except sales.Conflict as error:
        return bad(str(error), 409)
    except ValueError as error:
        return bad(str(error))
    return jsonify(sales.get_opportunity(lead_id))


@app.post("/api/signals/paste")
@auth
def paste():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not isinstance(body.get("url", ""), str):
        return bad("Provide the post text and an optional source URL.")
    url = body.get("url", "").strip()
    if url:
        try:
            parsed = urlsplit(url)
            if (len(url) > 2048 or any(ch.isspace() for ch in url) or parsed.scheme not in ("http", "https")
                    or not parsed.hostname or parsed.username is not None or parsed.password is not None
                    or parsed.port == 0):
                raise ValueError
        except ValueError:
            return bad("Enter a valid HTTP or HTTPS source URL.")
    if pipeline.sources.is_job_board(url):
        return bad("Job-board vacancies are excluded. Provide an actual buyer or vendor request instead.")
    ids = pipeline.ingest_paste(body["text"], url)
    if not ids:
        return bad("Nothing new to add. The text was empty, too short, or already in the portal.")
    return jsonify(ids=ids)


@app.post("/api/signals/linkedin")
@require("admin", "operator")
def import_linkedin():
    """Accept post text supplied by an authorized operator/provider. Never read LinkedIn."""
    body = request.get_json(silent=True)
    items = body.get("items") if isinstance(body, dict) else None
    if not isinstance(items, list) or not 1 <= len(items) <= 30:
        return bad("Provide 1–30 authorized LinkedIn posts as items.")
    for item in items:
        if (not isinstance(item, dict) or not isinstance(item.get("url"), str)
                or len(item["url"]) > 2048 or not pipeline.sources.is_linkedin_post(item["url"])
                or not isinstance(item.get("text"), str) or not 15 <= len(item["text"].strip()) <= 8000):
            return bad("Each post needs a valid LinkedIn post permalink and 15–8000 characters of source text.")
    return jsonify(pipeline.ingest_linkedin_posts(items))


@app.post("/api/scan")
@auth
def start_scan():
    if not config.get("BRAVE_API_KEY") and not rss_discovery.configured() and not pipeline.official_tenders.enabled() and not pipeline.linkedin_provider.configured():
        return bad("Enable an authorized post provider, official tender source, Brave Search or Google Alerts first.")
    return jsonify(started=pipeline.scan_in_background())


@app.patch("/api/signals/<int:sid>")
@auth
def patch_signal(sid):
    body = request.get_json(silent=True)
    data = {k: v for k, v in body.items() if k in SIGNAL_EDITABLE} if isinstance(body, dict) else {}
    if not data or any(not isinstance(value, str) for value in data.values()):
        return bad("Provide valid lead fields to update.")
    data = {key: value.strip() for key, value in data.items()}
    if "status" in data and data["status"] not in ("new", "drafted", "ignored"):
        return bad("Choose a valid lead status.")
    if "contact_email" in data:
        data["contact_email"] = data["contact_email"].lower()
        if data["contact_email"] and not mailer.EMAIL_OK.fullmatch(data["contact_email"]):
            return bad("Enter a valid contact email or leave it blank.")
    with store.transaction() as c:
        lead = c.execute('SELECT status, notice FROM signals WHERE id=?',(sid,)).fetchone()
        if not lead or lead["status"] in pipeline.DELETED_STATES:
            return bad('Signal not found',404)
        if {'company','domain'} & data.keys() and c.execute("SELECT 1 FROM drafts WHERE signal_id=? AND status IN ('approved','sending','uncertain')",(sid,)).fetchone():
            return bad('Cancel queued approval before changing company identity.',409)
        if lead["notice"]:
            info = json.loads(lead["notice"])
            if info.pop("retry_incomplete_excerpt", None):
                c.execute("UPDATE signals SET notice=? WHERE id=?", (json.dumps(info), sid))
        c.execute(f"UPDATE signals SET {', '.join(k + '=?' for k in data)} WHERE id=?",(*data.values(),sid))
    pipeline.rescore(sid)
    return jsonify(ok=True)


@app.post("/api/signals/<int:sid>/discover_domain")
@require("operator","approver","admin")
def discover_domain(sid):
    try:
        return jsonify(pipeline.discover_domain(sid,actor()))
    except LookupError:
        return bad("Signal not found",404)
    except ValueError as e:
        return bad(str(e)[:200])
    except Exception:
        return bad("Website lookup unavailable.",502)


@app.post("/api/signals/<int:sid>/find_contact")
@auth
def find_contact(sid):
    if not config.get("APOLLO_API_KEY"):
        return bad("Add APOLLO_API_KEY to .env to look up contacts.")
    try:
        return jsonify(name=pipeline.find_contact(sid))
    except Exception as e:
        return bad(str(e)[:300])


@app.post("/api/signals/<int:sid>/draft")
@auth
def draft_signal(sid):
    try:
        did = pipeline.make_draft(sid)
    except pipeline.DraftConflict as e:
        return bad(str(e), 409)
    except ValueError as e:
        return bad(str(e), 404)
    store.run("UPDATE signals SET status='drafted' WHERE id=? AND status='new'", (sid,))
    return jsonify(draft_id=did)


# ---------------------------------------------------------------- drafts
@app.get("/api/drafts")
@auth
def list_drafts():
    st = request.args.get("status", "pending")
    sql = ("SELECT d.*, s.company, s.signal_type, s.tier, s.score FROM drafts d LEFT JOIN signals s ON s.id=d.signal_id ")
    if st == "history":
        rows = store.rows(sql + "WHERE d.status IN ('sent','failed','rejected','uncertain','sending') ORDER BY d.id DESC LIMIT 100")
    else:
        rows = store.rows(sql + "WHERE d.status IN ('pending','approved') ORDER BY d.status, s.score DESC")
    return jsonify(rows)


@app.patch("/api/drafts/<int:did>")
@auth
def patch_draft(did):
    data = {k: str(v) for k,v in (request.get_json(silent=True) or {}).items() if k in DRAFT_EDITABLE}
    if 'to_email' in data: data['to_email']=data['to_email'].strip().lower()
    with store.transaction() as c:
        d=c.execute('SELECT status FROM drafts WHERE id=?',(did,)).fetchone()
        if not d or d['status']!='pending': return bad('Only pending drafts can be edited.',409)
        if data:
            c.execute(f"UPDATE drafts SET {', '.join(k+'=?' for k in data)} WHERE id=?",(*data.values(),did))
            store.audit(c,actor(),'edit',did)
    return jsonify(ok=True)


@app.post('/api/drafts/<int:did>/approve')
@require('admin','approver')
def approve(did):
    err,code=mailer.approve(did,actor())
    if err: return bad(err,code)
    return jsonify(ok=True,note='Approved for current mode. Sending remains subject to guardrails.')


@app.post('/api/drafts/<int:did>/reject')
@require('admin','approver')
def reject(did):
    if not mailer.reject(did,actor()): return bad('Draft cannot be rejected now.',409)
    return jsonify(ok=True)


@app.post('/api/send_now')
@require('admin','approver')
def send_now():
    return jsonify(result=mailer.send_next(expected_dry_run=True, actor=actor()))


@app.post('/api/drafts/<int:did>/send')
@require('admin','approver')
def send_draft(did):
    data=request.get_json(silent=True)
    if not isinstance(data, dict) or type(data.get('dry_run')) is not bool:
        return bad('Confirm the sending mode before sending this draft.')
    return jsonify(result=mailer.send_next(did, expected_dry_run=data['dry_run'], actor=actor()))


@app.post('/api/drafts/<int:did>/resolve')
@require('admin')
def resolve(did):
    # Never resend an uncertain message. Admin checks Sent Items / message trace first.
    data=request.get_json(silent=True) or {}; outcome=data.get('outcome'); note=str(data.get('note','')).strip()
    if outcome not in ('sent','failed') or len(note)<10: return bad('Provide verified outcome and a reconciliation note.')
    with store.transaction() as c:
        d=mailer.joined(c,did)
        if not d or d['status'] not in ('sending','uncertain'): return bad('No interrupted send to resolve.',409)
        if d['status']=='sending' and (time.time()-datetime.fromisoformat(d['claimed_at']).timestamp())<180:
            return bad('Transport may still be in progress.',409)
        c.execute('UPDATE drafts SET status=?,sent_at=?,dry_run=?,error=? WHERE id=?',(outcome,store.now() if outcome=='sent' else None,d['approval_mode'],note[:500],did))
        store.audit(c,actor(),'resolve_'+outcome,did,note[:500])
    return jsonify(ok=True)


@app.post('/api/integrations/<name>/check')
@require('admin')
def integration_check(name):
    try: return jsonify(diagnostics.check(name))
    except ValueError as e: return bad(str(e))


@app.post('/api/replies/check')
@require('admin')
def check_replies():
    try: return jsonify(replies.poll())
    except Exception: return bad('Mailbox read failed. Verify Graph read permissions and settings.',502)


@app.get('/api/audit')
@require('admin')
def audit_list(): return jsonify(store.rows('SELECT * FROM audit ORDER BY id DESC LIMIT 200'))


@app.get('/api/export/leads.csv')
@auth
def export_leads():
    fields=['id','company','domain','requirement','signal_type','contact_name','contact_title','contact_email','score','tier','url','status']
    notice_fields=['original_notice_url','notice_contact_name','notice_contact_office','notice_contact_title',
                   'notice_contact_email','notice_contact_phone']
    sales_fields=['sales_stage','sales_owner','next_action','follow_up_on','currency',
                  'estimated_deal_value','won_contract_value','closed_on','outcome_note']
    buf=io.StringIO(); writer=csv.DictWriter(buf,fieldnames=fields+notice_fields+sales_fields); writer.writeheader()
    for row in store.rows('SELECT '+','.join('s.'+field for field in fields)+"""
        , s.source, s.raw_text, s.notice, o.stage AS sales_stage, o.owner AS sales_owner, o.next_action, o.follow_up_on,
          o.currency, o.estimate_minor, o.won_minor, o.closed_on, o.outcome_note
        FROM signals s LEFT JOIN sales_opportunities o ON o.signal_id=s.id
        WHERE s.status NOT LIKE 'deleted:%' ORDER BY s.score DESC
    """):
        evidence = pipeline.signal_view({key: row.pop(key) for key in ('source','raw_text','notice')} | {'url': row['url']})
        row['original_notice_url'] = evidence['notice_url']
        for field in ('name','office','title','email','phone'):
            row['notice_contact_' + field] = evidence['notice_contact'].get(field, '')
        row['estimated_deal_value'] = sales.amount_text(row.pop('estimate_minor'), row['currency'])
        row['won_contract_value'] = sales.amount_text(row.pop('won_minor'), row['currency'])
        writer.writerow({k:("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@','\t','\r')) else v) for k,v in row.items()})
    return Response(buf.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=technext_leads.csv'})


# ---------------------------------------------------------------- suppression list
@app.get("/api/suppression")
@auth
def sup_list():
    return jsonify(store.rows("SELECT * FROM suppression ORDER BY added_at DESC"))


@app.post("/api/suppression")
@require("admin","approver")
def sup_add():
    data = request.get_json(silent=True) or {}
    val = (data.get("value") or "").strip().lower()
    if not (mailer.EMAIL_OK.fullmatch(val) or ("@" not in val and mailer.domain(val)==val and "." in val)):
        return bad("Enter an email address or a domain.")
    with store.transaction() as c:
        c.execute("INSERT INTO suppression(value,reason,added_at) VALUES(?,?,?) ON CONFLICT(value) DO UPDATE SET reason=excluded.reason, added_at=excluded.added_at", (val, data.get("reason", "manual"), store.now()))
        store.audit(c,actor(),"suppress",detail=val)
    return jsonify(ok=True)


@app.delete("/api/suppression/<path:val>")
@require("admin")
def sup_del(val):
    with store.transaction() as c:
        c.execute("DELETE FROM suppression WHERE value=?", (val.lower(),))
        store.audit(c,actor(),"unsuppress",detail=val.lower())
    return jsonify(ok=True)


if __name__ == '__main__':
    host=config.get('HOST','127.0.0.1')
    mailer.start_worker(); pipeline.start_scheduler(); replies.start_worker()
    if config.flag('PRODUCTION'):
        from waitress import serve
        serve(app,host=host,port=config.num('PORT',8000),threads=4)
    else:
        app.run(host=host,port=config.num('PORT',8000),threaded=True)
