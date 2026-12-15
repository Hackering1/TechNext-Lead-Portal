"""Optional Graph inbox check. Suppress only explicit opt-outs from known live recipients."""
import re, threading, time
from urllib.parse import quote
import requests
import config, mailer, store

STOP=re.compile(r'^(?:please\s+)?(?:unsubscribe(?: me)?|remove me(?: from (?:your|the) (?:mailing )?list)?|stop(?: emailing me| contacting me)?|do not contact me|do not email me)[.!\s]*$',re.I)


def poll():
    if not config.flag('REPLY_SYNC_ENABLED') or config.flag('DRY_RUN',True):
        return {'checked':0,'suppressed':0,'note':'Reply sync disabled or dry run.'}
    sender=quote(config.get('MS_SENDER'),safe=''); base=f'https://graph.microsoft.com/v1.0/users/{sender}'
    headers={'Authorization':f'Bearer {mailer.graph_token()}','Prefer':'outlook.body-content-type="text"'}
    r=requests.get(base+'/mailFolders/inbox/messages',headers=headers,params={'$top':50,'$orderby':'receivedDateTime desc','$select':'id,from,subject,receivedDateTime'},timeout=25,allow_redirects=False)
    r.raise_for_status(); count=0; checked=0
    for msg in r.json().get('value',[]):
        mid=msg.get('id'); email=((msg.get('from') or {}).get('emailAddress') or {}).get('address','').lower()
        if not mid or not email or store.one('SELECT 1 FROM processed_replies WHERE id=?',(mid,)): continue
        known=store.one("SELECT 1 FROM drafts WHERE lower(to_email)=? AND status='sent' AND dry_run=0 AND sent_at<=?",(email,msg.get('receivedDateTime','')))
        if not known: continue
        detail=requests.get(base+'/messages/'+quote(mid,safe=''),headers=headers,params={'$select':'uniqueBody'},timeout=25,allow_redirects=False)
        detail.raise_for_status(); body=(detail.json().get('uniqueBody') or {}).get('content',''); checked+=1
        first=next((line.strip() for line in body.splitlines() if line.strip()),'')
        subject=re.sub(r'^(?:re:\s*)+','',msg.get('subject',''),flags=re.I).strip()
        with store.transaction() as c:
            if c.execute('SELECT 1 FROM processed_replies WHERE id=?',(mid,)).fetchone(): continue
            if STOP.fullmatch(first) or STOP.fullmatch(subject):
                c.execute('INSERT INTO suppression(value,reason,added_at) VALUES(?,?,?) ON CONFLICT(value) DO NOTHING',(email,'explicit mailbox opt-out',store.now()))
                store.audit(c,'reply-worker','suppress',detail=email); count+=1
            c.execute('INSERT INTO processed_replies(id,processed_at) VALUES(?,?)',(mid,store.now()))
    return {'checked':checked,'suppressed':count,'note':'Latest 50 inbox messages only; manually review ambiguous replies and older mail.'}


def start_worker():
    if not config.flag('REPLY_SYNC_ENABLED'): return
    def loop():
        while True:
            try: poll()
            except Exception:
                import logging; logging.exception('Reply sync failed')
            time.sleep(300)
    threading.Thread(target=loop,daemon=True).start()
