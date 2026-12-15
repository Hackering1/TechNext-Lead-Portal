"""Offline end-to-end check. Needs no API keys and never sends email.  python3 selftest.py"""
import os
import tempfile

tmp = tempfile.mkdtemp()
os.environ.update(DATABASE_ENGINE="sqlite", DB_PATH=os.path.join(tmp, "t.db"), DRY_RUN="1", TEST_OVERRIDE="1", SEND_WINDOW="00:00-23:59", SEND_WEEKENDS="1",
                  SEND_GAP_SECONDS="0", SENDER_NAME="Test Sender", PORTAL_PASSWORD="", COOLDOWN_DAYS="30",
                  ACCOUNTS_FILE=os.path.join(tmp,"accounts.json"), PRODUCTION="0", HTTPS_ONLY="0",
                  AUTO_SEND="0", REPLY_SYNC_ENABLED="0", DAILY_CAP="30")
for k in ("OPENAI_API_KEY", "BRAVE_API_KEY", "APOLLO_API_KEY"):
    os.environ[k] = ""

import app as portal  # noqa: E402
import sources  # noqa: E402

c = portal.app.test_client()
POSTS = """Urgent requirement: Senior Data Engineer (Azure, Databricks, Python, SQL) for our Dubai client. C2C or contract. Immediate joiners preferred.
Share profiles at talent@brightpath-staffing.test
Regards,
Ravi Kumar
---
Company: Example Metro Authority
Request for Empanelment of IT service vendors for data analytics and business intelligence (Power BI, ETL).
Last date for submission: 30 Dec 2026. Contact: procurement@metro-authority.test
---
Happy birthday to my amazing team! Great weekend at the beach.
---
Looking for a staffing partner in Bengaluru for data warehouse and Qlik projects. Preferred vendor panel open.
Contact: priya@orbitsoft.test
---
Urgent requirement: Senior Data Engineer (Azure, Databricks, Python, SQL) for our Dubai client. C2C or contract. Immediate joiners preferred.
Share profiles at talent@brightpath-staffing.test
Regards,
Ravi Kumar"""

r = c.post("/api/signals/paste", json={"text": POSTS})
assert r.status_code == 200, r.get_json()
ids = r.get_json()["ids"]
print("added", len(ids), "of 5 pasted (duplicate should be skipped)")
assert len(ids) == 4

sigs = c.get("/api/signals?status=open").get_json()
print("\nRanked leads:")
for s in sigs:
    print(f"  {s['tier']} {s['score']:>3}  {s['type_label']:<20} {s['company'] or '-':<22} {s['contact_email'] or '-'}  {s['deadline'] or ''}")
assert sigs == sorted(sigs, key=lambda s: -s["score"])
assert any(s["signal_type"] == "vendor_empanelment" and s["deadline"] == "2026-12-30" for s in sigs)
assert any(s["contact_email"] == "talent@brightpath-staffing.test" for s in sigs)

top = next(s for s in sigs if s["contact_email"] == "talent@brightpath-staffing.test")
d = c.post(f"/api/signals/{top['id']}/draft").get_json()["draft_id"]
draft = c.get("/api/drafts?status=pending").get_json()[0]
print("\nDraft subject:", draft["subject"])
print(draft["body"])
print("notes:", draft["notes"])
assert "unsubscribe" in draft["body"] and "Test Sender" in draft["body"]

# guardrails
sup = c.post("/api/suppression", json={"value": "brightpath-staffing.test"})
assert c.post(f"/api/drafts/{d}/approve").status_code == 400, "suppressed domain must block approval"
c.delete("/api/suppression/brightpath-staffing.test")
assert c.post(f"/api/drafts/{d}/approve").status_code == 200
print("\nsend result:", c.post("/api/send_now").get_json()["result"])
hist = c.get("/api/drafts?status=history").get_json()
assert hist and hist[0]["status"] == "sent" and hist[0]["dry_run"] == 1

# cooldown: a second draft to the same company must not be approvable
d2 = c.post(f"/api/signals/{top['id']}/draft").get_json()["draft_id"]
r2 = c.post(f"/api/drafts/{d2}/approve")
print("second approval to same company:", r2.status_code, r2.get_json().get("error"))
assert r2.status_code == 400

# LinkedIn pages are never fetched
assert sources.fetch_page("https://www.linkedin.com/posts/someone_activity-123") == ""
st = c.get("/api/status").get_json()
print("\nstatus: sent_today", st["sent_today"], "dry_run", st["dry_run"])
print("\nALL CHECKS PASSED")
