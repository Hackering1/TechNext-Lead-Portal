"""Transaction-safe, fail-closed sending. A crash/ambiguous response never auto-retries."""
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse
from zoneinfo import ZoneInfo
import requests
import agent, config, store, security

EMAIL_OK = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
FREE = {'gmail.com','outlook.com','hotmail.com','yahoo.com','live.com','rediffmail.com','icloud.com'}


def tz(): return ZoneInfo('Asia/Kolkata')
def mode(): return int(config.flag('DRY_RUN', True))
def cap(): return max(0, min(30, config.num('DAILY_CAP',30)))
def cooldown_days(): return max(30, config.num('COOLDOWN_DAYS',30))
LIVE_WINDOW = '09:30-18:00'


def _test_window():
    """Validate a same-day HH:MM-HH:MM test window; fail closed if invalid."""
    value = config.get('SEND_WINDOW', LIVE_WINDOW).strip()
    if not re.fullmatch(r'(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9]', value):
        return None
    start, end = value.split('-')
    return (start, end) if start < end else None


def window():
    """Report the effective server window, not an inactive configuration value."""
    if mode() and config.flag('TEST_OVERRIDE'):
        bounds = _test_window()
        return '-'.join(bounds) if bounds else 'Invalid test window'
    return LIVE_WINDOW


def domain(value):
    value = (value or '').strip().lower()
    try: return (urlparse(value if '://' in value else '//'+value).hostname or '').removeprefix('www.').rstrip('.')
    except ValueError: return ''


def identity(d):
    company = re.sub(r'[^a-z0-9]+',' ',(d.get('company') or '').lower()).strip()
    company = re.sub(r'\b(private limited|pvt ltd|limited|ltd|inc|llc|corporation|corp|gmbh)\b','',company).strip()
    company = re.sub(r'\s+',' ',company)
    dom = domain(d.get('domain'))
    if not dom or dom in FREE:
        dom = domain((d.get('to_email') or '').split('@')[-1])
    return company, '' if dom in FREE else dom


def joined(c, did):
    r = c.execute("""SELECT d.*, s.company, s.domain, s.signal_type, s.deadline, o.stage AS sales_stage
                     FROM drafts d LEFT JOIN signals s ON s.id=d.signal_id
                     LEFT JOIN sales_opportunities o ON o.signal_id=d.signal_id
                     WHERE d.id=?""", (did,)).fetchone()
    return dict(r) if r else None


def is_suppressed(email, c=None):
    email = (email or '').lower(); dom = email.split('@')[-1]
    if c is None:
        with store.conn() as c: return is_suppressed(email,c)
    return bool(c.execute('SELECT 1 FROM suppression WHERE value IN (?,?)',(email,dom)).fetchone())


def _sent_today(c, m):
    start = datetime.now(tz()).replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc).isoformat()
    return c.execute("SELECT COUNT(*) FROM drafts WHERE (dry_run=? AND status='sent' AND sent_at>=?) OR (approval_mode=? AND status IN ('sending','uncertain') AND claimed_at>=?)",(m,start,m,start)).fetchone()[0]


def sent_today():
    with store.conn() as c: return _sent_today(c,mode())


def _cooldown(c,d,m):
    ck, dk = identity(d)
    email = (d.get('to_email') or '').lower(); ed = domain(email.split('@')[-1])
    since = (datetime.now(timezone.utc)-timedelta(days=cooldown_days())).isoformat()
    matches = c.execute("""SELECT d.*,s.company,s.domain FROM drafts d LEFT JOIN signals s ON s.id=d.signal_id
        WHERE d.id!=? AND ((d.status IN ('approved','sending','uncertain') AND d.approval_mode=?) OR
        (d.status='sent' AND d.dry_run=? AND d.sent_at>=?))""",(d['id'],m,m,since))
    for r in matches:
        other = dict(r); oc, od = identity(other)
        oc = other.get('company_key') or oc; od = other.get('domain_key') or od
        oe = (other.get('to_email') or '').lower(); oed = domain(oe.split('@')[-1])
        if email == oe or (ck and ck==oc) or (dk and dk in (od,oed)) or (ed and ed not in FREE and ed in (od,oed)):
            return True
    return False


def is_permitted_external_draft(d):
    return security.render_external_mail_permit() == (d['id'], (d.get('to_email') or '').casefold())


def _pilot_recipient_allowed(d):
    return d['to_email'].casefold() in security.live_test_recipients() or is_permitted_external_draft(d)


def _validate(c,d,m):
    if d.get("sales_stage") in ("won", "lost"): return "This sales opportunity is closed."
    if agent.deadline_passed(d.get("deadline")): return "This opportunity’s deadline has passed."
    if not EMAIL_OK.fullmatch(d.get('to_email') or ''): return 'Add a valid recipient email first.'
    if not (d.get('subject') or '').strip() or len((d.get('body') or '').strip()) < 40: return 'Subject and body are required.'
    if not m and (security.render_staging() or not config.flag('EXTERNAL_OUTREACH_ENABLED')):
        if not _pilot_recipient_allowed(d):
            return 'This draft and recipient are outside the live email pilot.'
    if not m and ('unsubscribe' not in d['body'].lower() or not config.get('SENDER_NAME') in d['body'] or config.get('COMPANY_ADDRESS') not in d['body']):
        return 'Live email must include unsubscribe instructions, sender and company address.'
    if is_suppressed(d['to_email'],c): return 'This address or domain is on the do-not-contact list.'
    if not m and not any(identity(d)): return 'Verify the company name or business domain before approval.'
    if _cooldown(c,d,m): return f'This company was already queued or contacted in the last {cooldown_days()} days.'
    return ''


def check_can_approve(d):
    with store.conn() as c: return _validate(c,joined(c,d['id']) or d,mode())


def approve(did,actor):
    with store.transaction() as c:
        d = joined(c,did)
        m = mode()
        if not d:
            return 'This draft is not waiting for approval.',409
        live_reapproval = not m and d['status']=='approved' and d['approval_mode']==1 and is_permitted_external_draft(d)
        if d['status']!='pending' and not live_reapproval:
            return 'This draft is not waiting for approval.',409
        err = security.live_blocker() or _validate(c,d,m)
        if err: return err,400
        ck,dk=identity(d)
        c.execute("UPDATE drafts SET status='approved',approved_at=?,approved_by=?,approval_mode=?,company_key=?,domain_key=? WHERE id=?",(store.now(),actor,m,ck,dk,did))
        store.audit(c,actor,'approve',did,'test' if m else 'live')
    return '',200


def reject(did,actor):
    with store.transaction() as c:
        r=c.execute("UPDATE drafts SET status='rejected' WHERE id=? AND status IN ('pending','approved')",(did,))
        if r.rowcount: store.audit(c,actor,'reject',did)
        return bool(r.rowcount)


def in_window():
    n=datetime.now(tz())
    # Test-only overrides are used by offline regression tests; live cannot loosen policy.
    if mode() and config.flag('TEST_OVERRIDE'):
        bounds = _test_window()
        if bounds is None: return False
        a,b = bounds
        return (n.weekday()<5 or config.flag('SEND_WEEKENDS')) and a<=n.strftime('%H:%M')<=b
    a,b = LIVE_WINDOW.split('-')
    return n.weekday()<5 and a<=n.strftime('%H:%M')<b


def _can_send(c,m):
    if not in_window(): return False,'outside the sending window'
    if security.live_blocker(): return False,security.live_blocker()
    if _sent_today(c,m)>=cap(): return False,'daily cap reached'
    if c.execute("SELECT 1 FROM drafts WHERE status='sending'").fetchone(): return False,'send in progress or interrupted; review required'
    last=c.execute("SELECT MAX(COALESCE(sent_at,claimed_at)) FROM drafts WHERE (status='sent' AND dry_run=?) OR (status='uncertain' AND approval_mode=?)",(m,m)).fetchone()[0]
    gap=max(60,config.num('SEND_GAP_SECONDS',60)) if not (m and config.flag('TEST_OVERRIDE')) else config.num('SEND_GAP_SECONDS',60)
    if last and (datetime.now(timezone.utc)-datetime.fromisoformat(last)).total_seconds()<gap: return False,'waiting between sends'
    return True,''


def can_send_now():
    with store.conn() as c: return _can_send(c,mode())


def graph_token():
    tenant,cid,secret=(config.get(k) for k in ('MS_TENANT_ID','MS_CLIENT_ID','MS_CLIENT_SECRET'))
    if not all((tenant,cid,secret)): raise RuntimeError('Microsoft credentials incomplete')
    r=requests.post(f'https://login.microsoftonline.com/{quote(tenant,safe="")}/oauth2/v2.0/token',data={'client_id':cid,'client_secret':secret,'grant_type':'client_credentials','scope':'https://graph.microsoft.com/.default'},timeout=25,allow_redirects=False)
    if r.status_code!=200: raise RuntimeError(f'Graph token HTTP {r.status_code}')
    return r.json()['access_token']


def _graph_send(to_email,subject,body):
    sender=quote(config.get('MS_SENDER'),safe='')
    r=requests.post(f'https://graph.microsoft.com/v1.0/users/{sender}/sendMail',headers={'Authorization':f'Bearer {graph_token()}'},timeout=30,allow_redirects=False,json={'message':{'subject':subject,'body':{'contentType':'Text','content':body},'toRecipients':[{'emailAddress':{'address':to_email}}]},'saveToSentItems':True})
    if r.status_code!=202: raise RuntimeError(f'Graph sendMail HTTP {r.status_code}')


def deliver(d):
    if d['approval_mode']==1: return 'dry run'
    if mode() or security.live_blocker(): raise RuntimeError('Live sending disabled')
    if security.render_internal_pilot() and not _pilot_recipient_allowed(d):
        raise RuntimeError('Draft and recipient are outside the live email pilot')
    _graph_send(d['to_email'],d['subject'],d['body']); return 'sent'


def send_next(draft_id=None, expected_dry_run=None, actor='worker'):
    m=mode()
    if expected_dry_run is not None and expected_dry_run != bool(m):
        return 'Sending mode changed. Review the draft again.'
    with store.transaction() as c:
        ok,why=_can_send(c,m)
        if not ok: return why
        if draft_id is None:
            r=c.execute("SELECT id FROM drafts WHERE status='approved' AND approval_mode=? ORDER BY approved_at,id LIMIT 1",(m,)).fetchone()
        else:
            r=c.execute("SELECT id FROM drafts WHERE id=? AND status='approved' AND approval_mode=?",(draft_id,m)).fetchone()
            if not r: return 'This draft is no longer approved for the current mode.'
        if not r: return 'nothing approved for current mode'
        d=joined(c,r[0]); err=_validate(c,d,m)
        if err:
            c.execute("UPDATE drafts SET status='failed',error=? WHERE id=?",(err,d['id'])); store.audit(c,'worker','blocked',d['id'],err); return 'failed'
        c.execute("UPDATE drafts SET status='sending',claimed_at=? WHERE id=?",(store.now(),d['id']))
        store.audit(c,actor,'claim',d['id'])
    try:
        # Recheck opt-out as late as possible before the external request.
        if is_suppressed(d['to_email']): raise RuntimeError('Suppressed before transport')
        how=deliver(d)
    except Exception as e:
        with store.transaction() as c:
            c.execute("UPDATE drafts SET status='uncertain',error=? WHERE id=?",(type(e).__name__+': delivery not confirmed; do not retry automatically',d['id']))
            store.audit(c,'worker','uncertain',d['id'])
        return 'uncertain'
    with store.transaction() as c:
        c.execute("UPDATE drafts SET status='sent',sent_at=?,dry_run=? WHERE id=?",(store.now(),int(how=='dry run'),d['id']))
        store.audit(c,'worker','simulated' if how=='dry run' else 'graph_accepted',d['id'])
    return 'sent'


def start_worker():
    def loop():
        while True:
            try:
                if config.flag('AUTO_SEND',False): send_next()
            except Exception:
                import logging; logging.exception('Queue worker failed')
            time.sleep(15)
    threading.Thread(target=loop,daemon=True).start()
