"""Named accounts and conservative production settings. No secrets in the source."""
import hashlib
import hmac
import json
import re
import secrets
from pathlib import Path
import config

ROLES = {'operator', 'approver', 'admin'}


def hash_password(password):
    salt = secrets.token_hex(16)
    return 'pbkdf2_sha256$600000$' + salt + '$' + hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 600000).hex()


def verify(password, encoded):
    try:
        scheme, rounds, salt, value = encoded.split('$')
        if scheme != 'pbkdf2_sha256' or int(rounds) != 600000:
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), int(rounds)).hex()
        return hmac.compare_digest(actual, value)
    except (ValueError, AttributeError):
        return False


def accounts():
    path = Path(config.get('ACCOUNTS_FILE', str(config.BASE / 'accounts.json')))
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or any(not isinstance(v, dict) or v.get('role') not in ROLES or not str(v.get('password_hash','')).startswith('pbkdf2_sha256$600000$') for v in data.values()):
        raise RuntimeError('Invalid accounts file')
    return data


def auth_required():
    return bool(accounts() or config.get('PORTAL_PASSWORD') or config.flag('PRODUCTION'))


def login(username, password):
    users = accounts()
    if users:
        u = users.get(username, {})
        # Unknown users still perform a password hash.
        valid = verify(password, u.get('password_hash', 'pbkdf2_sha256$600000$dummy$' + '0'*64))
        return u.get('role') if valid else None
    pw = config.get('PORTAL_PASSWORD')
    if not config.flag('PRODUCTION') and pw and pw != 'change-me' and hmac.compare_digest(password, pw):
        return 'admin'
    return None


def render_staging():
    return config.flag('RENDER') and config.flag('RENDER_STAGING', True)


def render_internal_pilot():
    return render_staging() and config.flag('RENDER_INTERNAL_MAIL_PILOT')


def live_test_recipients():
    return {value.strip().casefold() for value in config.get('LIVE_TEST_RECIPIENTS').split(',') if value.strip()}


def render_external_mail_permit():
    if not render_internal_pilot():
        return None
    value = config.get('RENDER_PILOT_EXTERNAL_DRAFT').strip()
    match = re.fullmatch(r'([1-9][0-9]{0,17}):([^@\s,:]+@[^@\s,:]+\.[^@\s,:]+)', value)
    return (int(match[1]), match[2].casefold()) if match else None


def live_blocker():
    if config.flag('DRY_RUN', True):
        return ''
    if render_staging():
        if not render_internal_pilot() or config.flag('AUTO_SEND') or config.flag('EXTERNAL_OUTREACH_ENABLED'):
            return 'Render staging live mail requires the internal pilot with manual sending only.'
        if live_test_recipients() != {config.get('MS_SENDER').strip().casefold()}:
            return 'The Render pilot can send only to the configured Microsoft 365 sender inbox.'
        if config.get('RENDER_PILOT_EXTERNAL_DRAFT').strip() and render_external_mail_permit() is None:
            return 'The Render pilot exception requires one draft ID and its exact recipient.'
    if not config.flag('LIVE_SEND_ENABLED') or not config.flag('PRODUCTION'):
        return 'Live sending requires PRODUCTION=1 and LIVE_SEND_ENABLED=1.'
    if not accounts() or not any(v['role'] in ('admin','approver') for v in accounts().values()):
        return 'Configure named approver accounts.'
    if len(config.get('SECRET_KEY')) < 32:
        return 'Configure a strong SECRET_KEY.'
    if not config.flag('HTTPS_ONLY'):
        return 'HTTPS_ONLY must be enabled.'
    if not config.flag('PROFILE_CONFIRMED') or 'EDIT ME' in config.profile()['staffing'] or not config.profile()['staffing'].strip():
        return 'Confirm company profile and replace staffing placeholder.'
    if config.get('SENDER_NAME').strip().lower() in ('','your name','[your name]','test sender') or not config.get('COMPANY_ADDRESS').strip():
        return 'Configure actual sender and company address.'
    if not config.flag('EXTERNAL_OUTREACH_ENABLED') and not live_test_recipients():
        return 'Set an internal LIVE_TEST_RECIPIENTS allowlist first.'
    if config.get('SEND_VIA','graph') != 'graph':
        return 'Live sending supports Microsoft Graph only.'
    if not all(config.get(k) for k in ('MS_TENANT_ID','MS_CLIENT_ID','MS_CLIENT_SECRET','MS_SENDER')) or '@yourcompany.com' in config.get('MS_SENDER'):
        return 'Configure Microsoft Graph mailbox credentials.'
    return ''


def startup_check(host):
    if config.flag('RENDER'):
        if not config.flag('PRODUCTION') or config.get('DATABASE_ENGINE', 'sqlite').strip().lower() != 'postgresql' or not config.get('DATABASE_URL').strip():
            raise RuntimeError('Render requires PRODUCTION=1 and an explicit PostgreSQL DATABASE_URL.')
        if render_staging():
            if (config.flag('AUTO_SEND') or config.flag('EXTERNAL_OUTREACH_ENABLED')
                    or config.flag('REPLY_SYNC_ENABLED') or config.num('SCAN_EVERY_HOURS', 0) != 0
                    or config.flag('FETCH_PAGES')):
                raise RuntimeError('Render staging requires disabled automation, external outreach and page fetching.')
            if not render_internal_pilot() and (not config.flag('DRY_RUN', True) or config.flag('LIVE_SEND_ENABLED')):
                raise RuntimeError('Render staging requires dry run unless the internal mail pilot is configured.')
    if config.flag('PRODUCTION'):
        if not accounts() or len(config.get('SECRET_KEY')) < 32 or not config.flag('HTTPS_ONLY'):
            raise RuntimeError('Production requires named accounts, SECRET_KEY (32+ chars) and HTTPS_ONLY=1.')
    elif host not in ('127.0.0.1','::1','localhost'):
        raise RuntimeError('Non-local access requires PRODUCTION=1 and HTTPS reverse proxy.')
    if not config.flag('DRY_RUN', True) and live_blocker():
        raise RuntimeError(live_blocker())
