"""Run locally: python manage_users.py alice approver"""
import argparse, getpass, json, os, re
from pathlib import Path
import config, security
p = argparse.ArgumentParser()
p.add_argument('username'); p.add_argument('role', choices=sorted(security.ROLES))
a = p.parse_args()
if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,64}', a.username):
    p.error('Invalid username')
pw = getpass.getpass('Password (at least 14 characters): ')
if len(pw) < 14 or pw != getpass.getpass('Confirm: '):
    p.error('Password too short or does not match')
path = Path(config.get('ACCOUNTS_FILE', str(config.BASE/'accounts.json')))
data = security.accounts(); data[a.username] = {'role': a.role, 'password_hash': security.hash_password(pw)}
tmp = path.with_suffix('.tmp')
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, 'w') as f: json.dump(data, f, indent=2)
os.replace(tmp, path)
print('Account saved. Keep accounts.json private.')
