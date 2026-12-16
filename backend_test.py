"""Offline regression tests. No Flask, external requests, or credentials required."""
import os, tempfile, unittest, threading
from unittest.mock import patch, Mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime, timezone

TMP=tempfile.TemporaryDirectory()
os.environ.update(DATABASE_ENGINE="sqlite", DB_PATH=str(Path(TMP.name)/'test.db'),DRY_RUN='1',TEST_OVERRIDE='1',SEND_WINDOW='00:00-23:59',SEND_WEEKENDS='1',SEND_GAP_SECONDS='0',SENDER_NAME='Test Sender',ACCOUNTS_FILE=str(Path(TMP.name)/'accounts.json'),PORTAL_PASSWORD='',PRODUCTION='0',AUTO_SEND='0',REPLY_SYNC_ENABLED='0')
for key in ('BRAVE_API_KEY','APOLLO_API_KEY','OPENAI_API_KEY','MS_CLIENT_SECRET'): os.environ[key]=''
os.environ['GOOGLE_ALERTS_ENABLED']='0'
import store, mailer, security, pipeline, sources, diagnostics, replies

class Checks(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.transaction() as c:
            for t in ('sales_opportunities','drafts','signals','suppression','audit','processed_replies','kv'): c.execute('DELETE FROM '+t)
    def draft(self,company='Acme Ltd',domain='acme.test',email='a@acme.test'):
        s=store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",(company,domain))
        return store.run('INSERT INTO drafts(signal_id,to_email,subject,body,created_at) VALUES(?,?,?,?,?)',(s,email,'Test','A legitimate test message with unsubscribe instructions.',store.now()))
    def test_concurrent_company_approval(self):
        a=self.draft(); b=self.draft('ACME Limited','acme-other.test','b@acme-other.test')
        with ThreadPoolExecutor(2) as pool: results=list(pool.map(lambda d:mailer.approve(d,'tester')[1],[a,b]))
        self.assertEqual(sorted(results),[200,400]); self.assertEqual(len(store.rows("SELECT * FROM audit WHERE action='approve'")),1)
    def test_dry_run_never_contacts_graph(self):
        a=self.draft(); self.assertEqual(mailer.approve(a,'alice')[1],200)
        with patch('mailer._graph_send') as send: self.assertEqual(mailer.send_next(),'sent'); send.assert_not_called()
        d=store.one('SELECT * FROM drafts WHERE id=?',(a,)); self.assertEqual((d['status'],d['dry_run'],d['approved_by']),('sent',1,'alice'))
        self.assertEqual(mailer.approve(self.draft(),'alice')[1],400)
    def test_mode_separation(self):
        a=self.draft(); mailer.approve(a,'alice')
        with patch.dict(os.environ,{'DRY_RUN':'0'}),patch('security.live_blocker',return_value=''),patch('mailer.in_window',return_value=True),patch('mailer._graph_send') as send:
            self.assertEqual(mailer.send_next(),'nothing approved for current mode');send.assert_not_called()
    def test_manual_live_send_targets_the_selected_approved_draft(self):
        from app import app
        client = app.test_client()
        first = self.draft()
        selected = self.draft('Another Buyer', 'another.test', 'procurement@another.test')
        pending = self.draft('Third Buyer', 'third.test', 'procurement@third.test')
        with (patch.dict(os.environ, {'DRY_RUN': '0', 'EXTERNAL_OUTREACH_ENABLED': '1', 'COMPANY_ADDRESS': '100 Test Road'}),
              patch('security.live_blocker', return_value=''), patch('mailer.in_window', return_value=True),
              patch('mailer._graph_send') as transport):
            body = 'Contact Test Sender at 100 Test Road. Reply unsubscribe to opt out.'
            for draft_id in (first, selected, pending):
                store.run('UPDATE drafts SET body=? WHERE id=?', (body, draft_id))
            for draft_id in (first, selected):
                self.assertEqual(client.post(f'/api/drafts/{draft_id}/approve').status_code, 200)
            self.assertIn('mode changed', client.post('/api/send_now').get_json()['result'].lower())
            self.assertEqual(client.post(f'/api/drafts/{selected}/send').status_code, 400)
            self.assertIn('mode changed', client.post(f'/api/drafts/{selected}/send', json={'dry_run': True}).get_json()['result'].lower())
            self.assertIn('no longer approved', client.post(f'/api/drafts/{pending}/send', json={'dry_run': False}).get_json()['result'])
            transport.assert_not_called()
            response = client.post(f'/api/drafts/{selected}/send', json={'dry_run': False})
            self.assertEqual(response.get_json()['result'], 'sent')
            transport.assert_called_once_with('procurement@another.test', 'Test', body)
            self.assertEqual(store.one('SELECT status FROM drafts WHERE id=?', (first,))['status'], 'approved')

    def test_suppression_after_approval(self):
        a=self.draft(); mailer.approve(a,'alice');store.run('INSERT INTO suppression VALUES(?,?,?)',('acme.test','stop',store.now()))
        self.assertEqual(mailer.send_next(),'failed')
    def test_ambiguous_send_no_retry(self):
        a=self.draft();mailer.approve(a,'alice')
        with patch('mailer.deliver',side_effect=TimeoutError): self.assertEqual(mailer.send_next(),'uncertain')
        self.assertEqual(mailer.approve(self.draft(),'alice')[1],400)
        self.assertEqual(mailer.send_next(),'nothing approved for current mode')
    def test_two_workers(self):
        a=self.draft();mailer.approve(a,'alice')
        with ThreadPoolExecutor(2) as pool: result=list(pool.map(lambda _:mailer.send_next(),range(2)))
        self.assertEqual(result.count('sent'),1)
    def test_cap_and_live_gate(self):
        with patch.dict(os.environ,{'DAILY_CAP':'500','DRY_RUN':'0','LIVE_SEND_ENABLED':'0'}):
            self.assertEqual(mailer.cap(),30); self.assertTrue(security.live_blocker())
    def test_effective_test_window_and_simulated_send(self):
        # Tuesday at 18:25 IST, outside the normal business window.
        with patch('mailer.datetime', wraps=datetime) as clock:
            clock.now.side_effect = lambda tz=None: datetime(2026,12,15,12,55,tzinfo=timezone.utc).astimezone(tz)
            with patch.dict(os.environ, {'DRY_RUN':'1','TEST_OVERRIDE':'1','SEND_WINDOW':'00:00-23:59'}):
                self.assertEqual(mailer.window(), '00:00-23:59')
                self.assertTrue(mailer.in_window())
                a=self.draft(); self.assertEqual(mailer.approve(a,'alice')[1],200)
                with patch('mailer._graph_send') as send:
                    self.assertEqual(mailer.send_next(),'sent'); send.assert_not_called()
            with patch.dict(os.environ, {'DRY_RUN':'1','TEST_OVERRIDE':'0','SEND_WINDOW':'00:00-23:59'}):
                self.assertEqual(mailer.window(),'09:30-18:00'); self.assertFalse(mailer.in_window())
            with patch.dict(os.environ, {'DRY_RUN':'0','TEST_OVERRIDE':'1','SEND_WINDOW':'00:00-23:59','SEND_WEEKENDS':'1'}):
                self.assertEqual(mailer.window(),'09:30-18:00'); self.assertFalse(mailer.in_window())
    def test_invalid_test_window_fails_closed(self):
        for value in ('bad','25:00-26:00','18:00-09:30','09:30-09:30','00:00-23:60',''):
            with self.subTest(value=value), patch.dict(os.environ, {'DRY_RUN':'1','TEST_OVERRIDE':'1','SEND_WINDOW':value}):
                self.assertEqual(mailer.window(),'Invalid test window')
                self.assertFalse(mailer.in_window())
                self.assertEqual(mailer.can_send_now(),(False,'outside the sending window'))
    def test_live_window_weekday_boundaries(self):
        with patch.dict(os.environ, {'DRY_RUN':'0','TEST_OVERRIDE':'1','SEND_WINDOW':'00:00-23:59','SEND_WEEKENDS':'1'}), patch('mailer.datetime', wraps=datetime) as clock:
            for day,hour,minute,expected in ((15,9,29,False),(15,9,30,True),(15,17,59,True),(15,18,0,False),(19,12,0,False)):
                clock.now.return_value = datetime(2026,12,day,hour,minute,tzinfo=mailer.tz())
                self.assertEqual(mailer.in_window(),expected)
    def test_sales_pipeline_tracks_followup_and_contract_values_by_currency(self):
        from app import app
        client = app.test_client()
        first = store.run("INSERT INTO signals(company, status) VALUES(?, 'new')", ("Example first buyer",))
        second = store.run("INSERT INTO signals(company, status) VALUES(?, 'new')", ("Example second buyer",))
        first_url = f"/api/opportunities/{first}"
        self.assertEqual(client.get(first_url).get_json()["version"], 0)
        first_payload = {
            "version": 0, "stage": "proposal", "owner": "local-test", "next_action": "Confirm scope",
            "follow_up_on": "2024-01-01", "currency": "INR", "estimate": "125000.50"
        }
        response = client.put(first_url, json=first_payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["estimate"], "125000.50")
        self.assertEqual(client.put(first_url, json=first_payload).status_code, 409)
        second_payload = {"version": 0, "stage": "qualified", "currency": "KWD", "estimate": "450.125"}
        self.assertEqual(client.put(f"/api/opportunities/{second}", json=second_payload).status_code, 200)
        active = client.get("/api/opportunities").get_json()["summary"]
        self.assertEqual((active["active"], active["followups_due"], active["unassigned"]), (2, 1, 1))
        self.assertEqual(active["values"], [
            {"currency": "INR", "pipeline": "125000.50", "won": "0.00"},
            {"currency": "KWD", "pipeline": "450.125", "won": "0.000"},
        ])
        first_payload.update(version=1, stage="won", won_value="115000.75", outcome_note="Contract signed")
        self.assertEqual(client.put(first_url, json=first_payload).status_code, 200)
        first_payload.update(version=2)
        self.assertEqual(client.put(first_url, json=first_payload).get_json()["version"], 2)
        summary = client.get("/api/opportunities").get_json()["summary"]
        self.assertEqual((summary["active"], summary["won"], summary["followups_due"]), (1, 1, 0))
        self.assertEqual(summary["values"][0], {"currency": "INR", "pipeline": "0.00", "won": "115000.75"})
        self.assertEqual([row["id"] for row in client.get("/api/signals?status=open").get_json()], [second])
        csv = client.get("/api/export/leads.csv").get_data(as_text=True)
        self.assertIn("won_contract_value", csv)
        self.assertIn("115000.75", csv)
        self.assertEqual(len(store.rows("SELECT id FROM audit WHERE action='sales_update'")), 3)

    def test_sales_closed_opportunity_blocks_pending_outreach(self):
        from app import app
        client = app.test_client()
        draft_id = self.draft(email="buyer@example.org")
        lead_id = store.one("SELECT signal_id FROM drafts WHERE id=?", (draft_id,))["signal_id"]
        url = f"/api/opportunities/{lead_id}"
        self.assertEqual(client.put(url, json={"version": 0, "stage": "invented"}).status_code, 400)
        self.assertEqual(client.put(url, json={"version": 0, "stage": "qualified", "owner": "unknown"}).status_code, 400)
        self.assertEqual(client.put(url, json={"version": 0, "stage": "qualified", "estimate": "100"}).status_code, 400)
        self.assertEqual(client.put(url, json={"version": 0, "stage": "qualified", "follow_up_on": "2026-02-30"}).status_code, 400)
        self.assertEqual(client.post(f"/api/drafts/{draft_id}/approve").status_code, 200)
        self.assertEqual(client.put(url, json={"version": 0, "stage": "lost"}).status_code, 200)
        self.assertEqual(client.post(f"/api/signals/{lead_id}/draft").status_code, 409)
        with patch("mailer.deliver") as transport:
            self.assertEqual(client.post("/api/send_now").get_json()["result"], "failed")
            transport.assert_not_called()

    def test_render_rejects_sqlite_and_unsafe_staging(self):
        safe = {'RENDER':'true','RENDER_STAGING':'1','PRODUCTION':'1','DATABASE_ENGINE':'postgresql','DATABASE_URL':'postgresql://example.invalid/db','DRY_RUN':'1','AUTO_SEND':'0','LIVE_SEND_ENABLED':'0','EXTERNAL_OUTREACH_ENABLED':'0','REPLY_SYNC_ENABLED':'0','SCAN_EVERY_HOURS':'0','FETCH_PAGES':'0','HTTPS_ONLY':'1','SECRET_KEY':'x'*64}
        with patch('security.accounts', return_value={'tester':{'role':'admin'}}):
            with patch.dict(os.environ,safe):
                security.startup_check('0.0.0.0')
                for key,value in [('DATABASE_ENGINE','sqlite'),('DATABASE_URL',''),('PRODUCTION','0'),('DRY_RUN','0'),('LIVE_SEND_ENABLED','1'),('AUTO_SEND','1'),('EXTERNAL_OUTREACH_ENABLED','1'),('REPLY_SYNC_ENABLED','1'),('SCAN_EVERY_HOURS','1'),('FETCH_PAGES','1'),('HTTPS_ONLY','0'),('SECRET_KEY','')]:
                    with self.subTest(key=key), patch.dict(os.environ,{key:value}):
                        with self.assertRaises(RuntimeError): security.startup_check('0.0.0.0')
    def test_render_internal_pilot_sends_only_to_the_approved_sender_inbox(self):
        env = {
            'RENDER': '1', 'RENDER_STAGING': '1', 'RENDER_INTERNAL_MAIL_PILOT': '1',
            'PRODUCTION': '1', 'DATABASE_ENGINE': 'postgresql', 'DATABASE_URL': 'postgresql://example.invalid/db',
            'DRY_RUN': '0', 'AUTO_SEND': '0', 'LIVE_SEND_ENABLED': '1', 'EXTERNAL_OUTREACH_ENABLED': '0',
            'REPLY_SYNC_ENABLED': '0', 'SCAN_EVERY_HOURS': '0', 'FETCH_PAGES': '0', 'HTTPS_ONLY': '1',
            'SECRET_KEY': 'x'*64, 'PROFILE_CONFIRMED': '1', 'SENDER_NAME': 'QA Operator',
            'COMPANY_ADDRESS': '100 Example Road', 'MS_TENANT_ID': 'tenant', 'MS_CLIENT_ID': 'client',
            'MS_CLIENT_SECRET': 'secret', 'MS_SENDER': 'pilot@company.test',
            'LIVE_TEST_RECIPIENTS': 'pilot@company.test', 'SEND_VIA': 'graph',
        }
        internal = self.draft('Company', 'company.test', 'pilot@company.test')
        external = self.draft('Buyer', 'buyer.test', 'procurement@buyer.test')
        body = 'QA Operator, 100 Example Road. Reply unsubscribe to opt out.'
        for draft_id in (internal, external):
            store.run('UPDATE drafts SET body=? WHERE id=?', (body, draft_id))
        with (patch.dict(os.environ, env), patch('store.engine', return_value='sqlite'),
              patch('security.accounts', return_value={'reviewer': {'role': 'approver'}}),
              patch('mailer.in_window', return_value=True), patch('mailer._graph_send') as transport):
            security.startup_check('0.0.0.0')
            for settings in ({'LIVE_TEST_RECIPIENTS': 'pilot@company.test,procurement@buyer.test'},
                             {'EXTERNAL_OUTREACH_ENABLED': '1'}, {'AUTO_SEND': '1'}):
                with patch.dict(os.environ, settings), self.assertRaises(RuntimeError):
                    security.startup_check('0.0.0.0')
            self.assertEqual(mailer.approve(external, 'reviewer')[1], 400)
            self.assertIn('no longer approved', mailer.send_next(internal, expected_dry_run=False))
            transport.assert_not_called()
            self.assertEqual(mailer.approve(internal, 'reviewer')[1], 200)
            self.assertEqual(mailer.send_next(internal, expected_dry_run=False, actor='reviewer'), 'sent')
            transport.assert_called_once_with('pilot@company.test', 'Test', body)

    def test_render_external_pilot_requires_exact_draft_recipient_and_fresh_live_approval(self):
        selected = self.draft('Buyer', 'buyer.test', 'procurement@buyer.test')
        other = self.draft('Other Buyer', 'other.test', 'procurement@buyer.test')
        body = 'QA Operator, 100 Example Road. Reply unsubscribe to opt out.'
        for draft_id in (selected, other):
            store.run('UPDATE drafts SET body=? WHERE id=?', (body, draft_id))
        self.assertEqual(mailer.approve(selected, 'reviewer')[1], 200)
        env = {
            'RENDER': '1', 'RENDER_STAGING': '1', 'RENDER_INTERNAL_MAIL_PILOT': '1',
            'DRY_RUN': '0', 'EXTERNAL_OUTREACH_ENABLED': '0',
            'LIVE_TEST_RECIPIENTS': 'pilot@company.test',
            'RENDER_PILOT_EXTERNAL_DRAFT': f'{selected}:procurement@buyer.test',
            'COMPANY_ADDRESS': '100 Example Road', 'SENDER_NAME': 'QA Operator',
        }
        with (patch.dict(os.environ, env), patch('security.live_blocker', return_value=''),
              patch('mailer.in_window', return_value=True), patch('mailer._graph_send') as transport):
            self.assertIn('no longer approved', mailer.send_next(selected, expected_dry_run=False))
            self.assertEqual(mailer.approve(other, 'reviewer')[1], 400)
            store.run("UPDATE drafts SET to_email='other@buyer.test' WHERE id=?", (selected,))
            self.assertEqual(mailer.approve(selected, 'reviewer')[1], 409)
            transport.assert_not_called()
            store.run("UPDATE drafts SET to_email='procurement@buyer.test' WHERE id=?", (selected,))
            self.assertEqual(mailer.approve(selected, 'reviewer')[1], 200)
            self.assertEqual(mailer.send_next(selected, expected_dry_run=False, actor='reviewer'), 'sent')
            transport.assert_called_once_with('procurement@buyer.test', 'Test', body)
            self.assertEqual(mailer.approve(selected, 'reviewer')[1], 409)

    def test_render_requires_named_accounts(self):
        with patch.dict(os.environ,{'RENDER':'1','RENDER_STAGING':'1','PRODUCTION':'1','DATABASE_ENGINE':'postgresql','DATABASE_URL':'postgresql://example.invalid/db','DRY_RUN':'1','AUTO_SEND':'0','LIVE_SEND_ENABLED':'0','EXTERNAL_OUTREACH_ENABLED':'0','REPLY_SYNC_ENABLED':'0','SCAN_EVERY_HOURS':'0','FETCH_PAGES':'0','HTTPS_ONLY':'1','SECRET_KEY':'x'*64}), patch('security.accounts',return_value={}):
            with self.assertRaisesRegex(RuntimeError,'named accounts'):
                security.startup_check('0.0.0.0')
    def test_health_endpoint_and_env_secret(self):
        # Backend tests use their isolated SQLite file. No cloud connection.
        with patch.dict(os.environ,{'RENDER':'0','PRODUCTION':'0','SECRET_KEY':'x'*64}):
            import app as portal_app
            self.assertEqual(portal_app.app.secret_key,'x'*64)
            self.assertIsNone(store.one("SELECT v FROM kv WHERE k='secret'"))
            with patch('store.conn',side_effect=AssertionError('health must not query database')):
                response=portal_app.app.test_client().get('/healthz')
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.get_json(),{'status':'ok'})
    def test_password_hash(self):
        h=security.hash_password('long secure test pass');self.assertTrue(security.verify('long secure test pass',h));self.assertFalse(security.verify('wrong',h))
    def test_public_page_blocks(self):
        with patch('sources.requests.get') as get:
            for u in ('https://linkedin.com:443/foo','https://linkedin.com./foo','https://lnkd.in/abc','http://127.0.0.1','http://169.254.169.254','file:///etc/passwd'):
                self.assertEqual(sources.fetch_page(u),'')
            get.assert_not_called()
        with patch('sources.public_url',return_value=True),patch('sources._allowed',return_value=True),patch('sources.requests.get',return_value=Mock(status_code=302,headers={'Location':'https://linkedin.com'})) as get:
            self.assertEqual(sources.fetch_page('https://example.com'),'');self.assertFalse(get.call_args.kwargs['allow_redirects'])
    def test_pipeline(self):
        text='Urgent requirement: Senior Data Engineer (Azure, Databricks, Python, SQL) for our Dubai client. C2C or contract. Immediate joiners preferred. Share profiles at talent@brightpath-staffing.test'
        ids=pipeline.ingest_paste(text);self.assertEqual(len(ids),1);self.assertEqual(pipeline.ingest_paste(text),[])
        d=pipeline.make_draft(ids[0]);self.assertIn('unsubscribe',store.one('SELECT body FROM drafts WHERE id=?',(d,))['body'])
    def test_diagnostics_mock(self):
        with patch('sources.web_search',return_value=[]),patch('sources.apollo_find_people',return_value=[]),patch('agent.llm_json',return_value={'ok':True}),patch('mailer.graph_token',return_value='test'):
            for name in diagnostics.NAMES: self.assertTrue(diagnostics.check(name)['ok'])
        self.assertIn('NOT verified',diagnostics.status()['graph']['detail'])

    def test_import_distinguishes_tender_ids_and_preserves_legacy_deduplication(self):
        from app import app as flask_app
        client = flask_app.test_client()
        base = "https://tenders.example.test/view"
        old_url = base + "?notice=100&utm_source=search"
        store.run("INSERT INTO signals(key,url) VALUES(?,?)", (store._legacy_signal_key(old_url, ""), old_url))
        def submit(url):
            return client.post("/api/signals/paste", json={"text": "Open tender for data engineering support.", "url": url})
        self.assertEqual(submit(base + "?notice=100&gclid=test").status_code, 400)
        self.assertEqual(submit(base + "?notice=200").status_code, 200)
        self.assertEqual(submit(base + "?utm_campaign=alerts&notice=200").status_code, 400)
        self.assertEqual(len(store.rows("SELECT id FROM signals")), 2)

    def test_import_validation_and_windows_line_endings(self):
        from app import app as flask_app
        client = flask_app.test_client()
        self.assertEqual(client.post("/api/signals/paste", json={"text": 123}).status_code, 400)
        self.assertEqual(client.post("/api/signals/paste", json={
            "text": "A data engineering opportunity", "url": "missing-a-protocol"
        }).status_code, 400)
        response = client.post("/api/signals/paste", json={
            "text": "A data engineering opportunity in Bengaluru\r\n---\r\nA data analytics opportunity in Delhi"
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.get_json()["ids"]), 2)
        signal_id = response.get_json()["ids"][0]
        for fields in ({"contact_email": None}, {"contact_email": "invalid"}, {"status": "vanished"}):
            self.assertEqual(client.patch(f"/api/signals/{signal_id}", json=fields).status_code, 400)
        self.assertEqual(client.get("/api/signals").status_code, 200)

    def test_queue_prevents_regenerating_an_approved_draft(self):
        from app import app as flask_app
        draft_id = self.draft()
        signal_id = store.one("SELECT signal_id FROM drafts WHERE id=?", (draft_id,))["signal_id"]
        self.assertEqual(mailer.approve(draft_id, "tester")[1], 200)
        client = flask_app.test_client()
        with patch("agent.draft") as generate:
            response = client.post(f"/api/signals/{signal_id}/draft")
            self.assertEqual(response.status_code, 409)
            generate.assert_not_called()
        self.assertEqual(len(store.rows("SELECT id FROM drafts")), 1)
        self.assertEqual(client.post(f"/api/drafts/{draft_id}/reject").status_code, 200)
        self.assertEqual(client.post(f"/api/signals/{signal_id}/draft").status_code, 200)

    def test_named_sign_in_operator_permissions_and_sign_out(self):
        from app import app as flask_app
        client = flask_app.test_client()
        password = "fictional QA password for the temporary test"
        accounts = {"qa": {"role": "operator", "password_hash": security.hash_password(password)}}
        headers = {"X-Portal-Request": "1"}
        with patch("security.accounts", return_value=accounts):
            self.assertFalse(client.get("/api/me").get_json()["logged_in"])
            self.assertEqual(client.get("/api/signals").status_code, 401)
            self.assertEqual(client.post("/api/login", headers=headers, json={
                "username": "qa", "password": "incorrect"
            }).status_code, 401)
            self.assertEqual(client.post("/api/login", headers=headers, json={
                "username": "qa", "password": password
            }).status_code, 200)
            self.assertEqual(client.get("/api/me").get_json()["role"], "operator")
            self.assertEqual(client.get("/api/signals").status_code, 200)
            self.assertEqual(client.get("/api/audit").status_code, 403)
            self.assertEqual(client.post("/api/send_now", headers=headers).status_code, 403)
            self.assertEqual(client.post("/api/logout", headers=headers).status_code, 200)
            self.assertFalse(client.get("/api/me").get_json()["logged_in"])

    def test_leads_export_includes_the_saved_source_and_preserves_plain_text(self):
        import csv
        import io
        from app import app as flask_app
        store.run("INSERT INTO signals(company,requirement,url) VALUES(?,?,?)", (
            "QA Company, Ltd", "Two roles\nData Engineering and Power BI", "https://example.test/notice?id=2"
        ))
        response = flask_app.test_client().get("/api/export/leads.csv")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "text/csv")
        records = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["company"], "QA Company, Ltd")
        self.assertEqual(records[0]["requirement"], "Two roles\nData Engineering and Power BI")
        self.assertEqual(records[0]["url"], "https://example.test/notice?id=2")
    def test_reply_sync_off_and_match(self):
        with patch('replies.requests.get') as get: self.assertEqual(replies.poll()['checked'],0);get.assert_not_called()
        self.assertTrue(replies.STOP.fullmatch('Please unsubscribe me.'));self.assertFalse(replies.STOP.fullmatch('How can I unsubscribe?'))
    def test_legacy_migration(self):
        a=self.draft();store.run("UPDATE drafts SET status='approved' WHERE id=?",(a,));store.init();self.assertEqual(store.one('SELECT status FROM drafts WHERE id=?',(a,))['status'],'pending')




# Website discovery never contacts Apollo or writes an unverified domain.
class DomainDiscoveryChecks(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.transaction() as c:
            for table in ('sales_opportunities','drafts','signals','suppression','audit','processed_replies','kv'):
                c.execute('DELETE FROM '+table)

    def test_website_suggestion(self):
        import domain_discovery
        results=[{'url':'https://www.ccmb.res.in/','title':'CSIR CCMB','snippet':''},
                 {'url':'https://linkedin.com/company/ccmb','title':'CSIR CCMB','snippet':''},
                 {'url':'https://127.0.0.1/','title':'CSIR CCMB','snippet':''}]
        with patch('sources.web_search',return_value=results) as search:
            self.assertEqual(domain_discovery.suggest('CSIR CCMB'),['ccmb.res.in'])
            self.assertIsNone(search.call_args.kwargs['freshness'])

    def test_no_unverified_domain_write(self):
        sid=store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",('CSIR CCMB',''))
        with patch.dict(os.environ,{'BRAVE_API_KEY':'mock'}), patch('domain_discovery.suggest',return_value=['ccmb.res.in']), patch('sources.apollo_find_people') as people:
            with self.assertRaisesRegex(ValueError,'Possible domains'):
                pipeline.find_contact(sid)
            people.assert_not_called()
        self.assertEqual(store.one('SELECT domain FROM signals WHERE id=?',(sid,))['domain'],'')
        self.assertEqual(store.rows('SELECT * FROM drafts'),[])

    def test_no_match_or_provider_error(self):
        sid=store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",('Unknown company',''))
        with patch.dict(os.environ,{'BRAVE_API_KEY':'mock'}), patch('sources.web_search') as search:
            with self.assertRaisesRegex(ValueError,'No reliable website'):
                pipeline.find_contact(sid)
            search.assert_not_called()
        with patch.dict(os.environ,{'BRAVE_API_KEY':'mock'}), patch('domain_discovery.suggest',side_effect=RuntimeError('private detail')):
            with self.assertRaisesRegex(ValueError,'Company website search failed'):
                pipeline.find_contact(sid)


class HybridDiscoveryChecks(unittest.TestCase):
    def test_lead_details_show_capture_method_and_delete_can_be_restored(self):
        from app import app

        client = app.test_client()
        url = "https://www.naukri.com/job-listings-customer-support-example-services-123"
        saved = "Customer Support with 1 to 4 years of experience\nEmployment type: Full-time\nWork mode: Hybrid"
        sid = store.run("""INSERT INTO signals(company, status, source, url, raw_text)
                           VALUES ('Example Services', 'drafted', 'Naukri', ?, ?)""", (url, saved))
        listing = client.get(f"/api/signals/{sid}").get_json()
        self.assertEqual(listing["discovered_via"], "Brave Search public index")
        self.assertEqual(listing["source_evidence"], "Employment type: Full-time\nWork mode: Hybrid")
        self.assertEqual(listing["listing_details"], {
            "experience": "1 to 4 years", "employment_type": "Full-time", "work_mode": "Hybrid",
        })
        self.assertFalse(client.get("/api/signals?status=open").get_json())
        self.assertNotIn("source_evidence", client.get("/api/signals?status=all").get_json()[0])
        draft = store.run("INSERT INTO drafts(signal_id, status) VALUES (?, 'approved')", (sid,))
        self.assertEqual(client.post(f"/api/signals/{sid}/trash").status_code, 409)
        store.run("UPDATE drafts SET status='rejected' WHERE id=?", (draft,))
        for _ in range(2):
            self.assertEqual(client.post(f"/api/signals/{sid}/trash").status_code, 200)
        self.assertFalse(client.get("/api/signals?status=open").get_json())
        self.assertFalse(client.get("/api/signals?status=all").get_json())
        self.assertEqual(client.get("/api/signals?status=deleted").get_json()[0]["id"], sid)
        self.assertEqual(client.post(f"/api/signals/{sid}/draft").status_code, 404)
        self.assertEqual(client.post(f"/api/signals/{sid}/restore").status_code, 200)
        self.assertFalse(client.get("/api/signals?status=open").get_json())
        self.assertEqual(client.get("/api/signals?status=all").get_json()[0]["status"], "drafted")

    def test_legacy_listing_parser_does_not_allow_new_job_board_ingest(self):
        from hiring_discovery import qualify

        partner = qualify({
            "title": "Looking for staffing partners | Arun Sharma",
            "snippet": "Company: Example Telecom\nLooking for staffing partners for our fibre teams. "
                       "Contact: Arun Sharma\nEmail: vendors@example.com\nPhone: +91 98765 43210\n"
                       "Comments: Email: sales@supplier.example",
            "url": "https://www.linkedin.com/posts/example_fibre-activity-1234?utm_source=share",
        })
        board, url, excerpt, analysis = partner
        self.assertEqual((board, url), ("LinkedIn", "https://www.linkedin.com/posts/example_fibre-activity-1234"))
        self.assertEqual(analysis["signal_type"], "staffing_partnership")
        self.assertIn("fibre teams", analysis["requirement"])
        self.assertEqual(analysis["notice_contact"], {
            "name": "Arun Sharma", "email": "vendors@example.com", "phone": "+91 98765 43210",
        })
        lead = pipeline.signal_view(store.one("SELECT * FROM signals WHERE id=?", (
            pipeline.ingest(excerpt, url, board, automatic=True, analysis=analysis),
        )))
        self.assertEqual(lead["notice_url"], url)
        self.assertEqual(lead["notice_format"], "excerpt")
        self.assertEqual(lead["notice_contact"], analysis["notice_contact"])
        for source, url in (
            ("Naukri", "https://www.naukri.com/job-listings-warehouse-supervisor-example-1234"),
            ("Indeed", "https://in.indeed.com/viewjob?jk=abcdef1234567890&from=search"),
            ("foundit", "https://www.foundit.in/job/warehouse-supervisor-example-1234"),
            ("LinkedIn", "https://www.linkedin.com/jobs/view/1234"),
        ):
            with self.subTest(source=source):
                job = {"title": "Warehouse Supervisor", "url": url,
                       "snippet": "Company: Example Logistics\nManage warehouse operations."}
                board, original, _, analysis = qualify(job)
                self.assertEqual(board, source)
                self.assertEqual(analysis["company"], "Example Logistics")
                self.assertEqual(analysis["signal_type"], "staffing_requirement")
                self.assertEqual(analysis["notice_contact"], {})
                with patch("agent.analyze") as analyze:
                    self.assertIsNone(pipeline.ingest("Hiring signal: " + job["snippet"], original, board, automatic=True, analysis=analysis))
                    analyze.assert_not_called()
                self.assertIsNone(store.one("SELECT id FROM signals WHERE url=?", (original,)))
                self.assertNotIn("from=search", original)
                self.assertIsNone(qualify({**job, "snippet": job["snippet"] + " This job has expired."}))
        self.assertIsNone(qualify({"title": "IT staffing", "url": "https://www.linkedin.com/company/supplier",
                                   "snippet": "Our staffing services. Schedule a free consultation."}))
        timestamped = {
            "url": "https://www.foundit.in/job/customer-support-executive-example-1234",
            "title": "Customer Support Executive with 1 - 3 Years",
            "snippet": "BPO job description. 54 PM Example Services LLP is hiring for its Mumbai contact centre.",
        }
        self.assertEqual(qualify(timestamped)[3]["company"], "Example Services LLP")
        self.assertEqual(qualify(timestamped)[3]["requirement"], "Customer Support Executive")
        located = {
            "url": "https://www.naukri.com/job-listings-qa-executive-example-tech-solutions-pune-1-to-4-years-1234",
            "title": "QA Executive - Pune - Example Tech Solutions - 1 to 4 years of experience",
            "snippet": "Software quality assurance opening. Our growing company is hiring.",
        }
        self.assertEqual(qualify(located)[3]["company"], "Example Tech Solutions")
        self.assertEqual(qualify({
            "url": "https://www.naukri.com/job-listings-team-lead-international-voice-example-bpo-pune-7-to-12-years-1234",
            "title": "Team Lead - International Voice - Pune - Example BPO - 7 to 12 years of experience",
            "snippet": "Contact centre operations.",
        })[3]["company"], "Example BPO")

    def setUp(self):
        store.init()
        with store.transaction() as c:
            for table in ('drafts','signals','suppression','audit','processed_replies','kv'):
                c.execute('DELETE FROM '+table)

    def test_parent_domain_is_not_a_unit(self):
        import domain_discovery
        results=[{'url':'https://csir.res.in/','title':'CSIR CCMB','snippet':''},
                 {'url':'https://www.ccmb.res.in/','title':'CSIR CCMB','snippet':''}]
        with patch('sources.web_search',return_value=results):
            candidates=domain_discovery.lookup('CSIR CCMB')
        self.assertEqual([c['domain'] for c in candidates],['ccmb.res.in'])
        self.assertEqual(domain_discovery.unique_high(candidates),'ccmb.res.in')

    def test_high_match_save_and_draft_protection(self):
        candidate={'domain':'ccmb.res.in','confidence':'high'}
        with patch.dict(os.environ,{'BRAVE_API_KEY':'mock'}),patch('domain_discovery.lookup',return_value=[candidate]),patch('sources.apollo_find_people') as people:
            sid=store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",('CSIR CCMB',''))
            self.assertEqual(pipeline.discover_domain(sid)['status'],'saved')
            self.assertEqual(store.one('SELECT domain FROM signals WHERE id=?',(sid,))['domain'],'ccmb.res.in')
            sid2=store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",('CSIR CCMB',''))
            store.run('INSERT INTO drafts(signal_id) VALUES(?)',(sid2,))
            self.assertEqual(pipeline.discover_domain(sid2)['status'],'review')
            self.assertEqual(store.one('SELECT domain FROM signals WHERE id=?',(sid2,))['domain'],'')
            people.assert_not_called()

    def test_ambiguous_matches_not_saved(self):
        with patch.dict(os.environ,{'BRAVE_API_KEY':'mock'}),patch('domain_discovery.lookup',return_value=[{'domain':'acme.com','confidence':'high'},{'domain':'acme.in','confidence':'review'}]):
            sid=store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",('Acme',''))
            self.assertEqual(pipeline.discover_domain(sid)['status'],'review')
            self.assertEqual(store.one('SELECT domain FROM signals WHERE id=?',(sid,))['domain'],'')

    def test_matching_a_website_keeps_the_published_project_contact(self):
        contact = {'name': 'Procurement team', 'email': 'rfp@buyer.org', 'phone': '+1 202 555 0104'}
        import json
        sid = store.run(
            "INSERT INTO signals(company, status, contact_name, contact_email, notice) VALUES(?, 'new', ?, ?, ?)",
            ("Buyer Analytics", contact['name'], contact['email'], json.dumps({'format': 'html', 'contact': contact})),
        )
        with (patch.dict(os.environ, {'BRAVE_API_KEY': 'mock'}),
              patch('domain_discovery.lookup', return_value=[{'domain': 'buyer.org', 'confidence': 'high'}]),
              patch('sources.apollo_find_people') as people, patch.dict(pipeline.scan_state)):
            pipeline._begin_scan()
            pipeline._match_open_lead_websites(1)
            self.assertEqual(pipeline.find_contact(sid), contact['name'])
            people.assert_not_called()
        lead = pipeline.signal_view(store.one('SELECT * FROM signals WHERE id=?', (sid,)))
        self.assertEqual(lead['domain'], 'buyer.org')
        self.assertEqual(lead['contact_email'], contact['email'])
        self.assertEqual(lead['notice_contact'], contact)
        from app import app
        exported = app.test_client().get('/api/export/leads.csv').get_data(as_text=True)
        self.assertIn('notice_contact_phone', exported)
        self.assertIn(contact['phone'], exported)

    def test_website_evidence_can_span_snippet_and_homepage_title(self):
        import domain_discovery
        results = [
            {'url': 'https://exampletech.com/home', 'title': 'ExampleTech',
             'snippet': 'Welcome to ExampleTech Systems, the official technology company website.'},
            {'url': 'https://exampletechsystems.com/home', 'title': 'ExampleTech',
             'snippet': 'Welcome to ExampleTech Systems, the official technology company website.'},
            {'url': 'https://exampletechsystems.com/about', 'title': 'ExampleTech Systems', 'snippet': ''},
        ]
        with patch('sources.web_search', return_value=results):
            candidates = domain_discovery.lookup('ExampleTech Systems')
        self.assertEqual(domain_discovery.unique_high(candidates), 'exampletechsystems.com')
        self.assertEqual(domain_discovery.unique_high([
            {'domain': 'exampletechsystems.com', 'confidence': 'high'},
            {'domain': 'support.exampletechsystems.com', 'confidence': 'review'},
        ]), 'exampletechsystems.com')

    def test_official_directory_matches_only_the_named_organization(self):
        cases = [('CSIR CCMB', 'ccmb.res.in'),
                 ('Housing And Urban Planning Department Uttar Pradesh', 'awas.upsdc.gov.in')]
        with patch.dict(os.environ, {'BRAVE_API_KEY': 'mock'}), patch('sources.web_search') as brave:
            for company, domain in cases:
                with self.subTest(company=company):
                    sid = store.run("INSERT INTO signals(company,status) VALUES(?,'new')", (company,))
                    result = pipeline.discover_domain(sid, 'discovery')
                    self.assertEqual(result['status'], 'saved')
                    self.assertEqual(result['domain'], domain)
                    self.assertIn('https://', result['candidates'][0]['evidence_url'])
                    self.assertEqual(store.one('SELECT domain FROM signals WHERE id=?', (sid,))['domain'], domain)
            brave.assert_not_called()
        self.assertIsNone(pipeline.domain_discovery.directory_match('CSIR'))

    def test_rss_parse_and_validation(self):
        import rss_discovery as rss
        data=b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>IT staffing vendor needed</title><link href="https://www.google.com/url?url=https%3A%2F%2Fcompany.com%2Fnotice"/><content>Data engineering &amp; analytics</content></entry></feed>'
        result=rss.parse(data)
        self.assertEqual(result[0]['url'],'https://company.com/notice')
        self.assertTrue(rss.valid_feed('https://www.google.com/alerts/feeds/123/456'))
        self.assertFalse(rss.valid_feed('https://www.google.com.evil.com/alerts/feeds/123/456'))
        self.assertEqual(rss.parse(b'<feed xmlns="http://www.w3.org/2005/Atom"/>'),[])
        with self.assertRaises(ValueError):
            rss.parse(b'<!DOCTYPE x [<!ENTITY a "bad">]><x/>')
        with patch('rss_discovery.requests.get') as get:
            with self.assertRaises(ValueError): rss.fetch('http://localhost/feed')
            get.assert_not_called()

    def test_rss_uses_first_usable_alternate_link(self):
        import rss_discovery as rss
        data = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
            <title>IT staffing vendor needed</title>
            <link rel="self" href="https://www.google.com/alerts/entry"/>
            <link rel="alternate" href=""/>
            <link rel="alternate" href="https://company.com/notice"/>
            <link rel="alternate" href="https://company.com/other"/>
        </entry></feed>"""
        self.assertEqual([result['url'] for result in rss.parse(data)], ['https://company.com/notice'])

    def test_rss_reports_empty_feeds_separately_from_unusable_entries(self):
        import rss_discovery as rss
        stats = {}
        feed = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Unusable entry with no link</title></entry></feed>'
        self.assertEqual(rss.parse(feed, stats=stats), [])
        self.assertEqual(stats['entries'], 1)
        self.assertEqual(rss.parse(b'<feed xmlns="http://www.w3.org/2005/Atom"/>', stats=stats), [])
        self.assertEqual(stats['entries'], 0)

    def test_empty_alert_topics_rotate_through_bounded_brave_fallback(self):
        import rss_discovery as rss
        feeds = [(label, 'unused') for label, _ in rss.FEEDS[:5]]
        record = {'url': 'https://notices.example.test/data-tender', 'title': 'Data engineering staffing partnership',
                  'snippet': 'Looking for a staffing partner for data engineering.'}
        with patch.dict(os.environ, {'BRAVE_API_KEY': 'mock', 'DOMAIN_AUTO_DISCOVERY': '0'}), patch(
            'rss_discovery.configured', return_value=feeds
        ), patch('rss_discovery.fetch', return_value=[]), patch('config.queries', return_value=[]), patch(
            'sources.web_search', return_value=[record]
        ) as search:
            pipeline.scan()
            self.assertEqual(pipeline.scan_state['rss_empty_feeds'], 5)
            self.assertEqual(pipeline.scan_state['rss_fallback_searches'], 3)
            self.assertIn('Google published 0 entries', ' '.join(pipeline.scan_state['log']))
            self.assertEqual(pipeline.scan_state['new'], 1)
            self.assertEqual(store.one('SELECT source FROM signals')['source'], 'Brave fallback / ' + feeds[0][0])
            pipeline.scan()
            expected = [feeds[i][0] for i in [0, 1, 2, 3, 4, 0]]
            self.assertEqual([call.args[0] for call in search.call_args_list],
                             [rss.FALLBACK_QUERIES[label] for label in expected])
            self.assertEqual(pipeline.scan_state['new'], 0)

    def test_scan_outcome_distinguishes_provider_failures_from_empty_results(self):
        feed_error = RuntimeError('provider unavailable')
        with patch.dict(os.environ, {'BRAVE_API_KEY': ''}), patch(
            'rss_discovery.configured', return_value=[('Staffing', 'one'), ('Vendors', 'two')]
        ), patch('rss_discovery.fetch') as fetch:
            for responses, outcome, errors in (
                ([feed_error, feed_error], 'failed', 2),
                ([feed_error, []], 'partial', 1),
                ([[], []], 'completed', 0),
            ):
                with self.subTest(outcome=outcome):
                    fetch.side_effect = responses
                    pipeline.scan()
                    self.assertEqual(pipeline.scan_state['outcome'], outcome)
                    self.assertEqual(pipeline.scan_state['errors'], errors)
                    self.assertEqual(pipeline.scan_state['new'], 0)
                    self.assertFalse(pipeline.scan_state['running'])
                    self.assertTrue(pipeline.scan_state['finished'])

    def test_automatic_website_matching_requires_brave_and_positive_budget(self):
        with patch.dict(os.environ, {'DOMAIN_AUTO_DISCOVERY': '1', 'BRAVE_API_KEY': ''}):
            self.assertEqual(pipeline.domain_lookup_budget(), 0)
        with patch.dict(os.environ, {'DOMAIN_AUTO_DISCOVERY': '1', 'BRAVE_API_KEY': 'mock',
                                     'DOMAIN_LOOKUPS_PER_SCAN': '0'}):
            self.assertEqual(pipeline.domain_lookup_budget(), 0)
        with patch.dict(os.environ, {'DOMAIN_AUTO_DISCOVERY': '1', 'BRAVE_API_KEY': 'mock',
                                     'DOMAIN_LOOKUPS_PER_SCAN': '99'}):
            self.assertEqual(pipeline.domain_lookup_budget(), 10)

    def test_discovery_matches_older_websites_even_with_no_new_results(self):
        first = store.run("INSERT INTO signals(company,status) VALUES(?,'new')", ('No match Ltd',))
        second = store.run("INSERT INTO signals(company,status) VALUES(?,'new')", ('Second Research Institute',))
        fixed = store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",
                          ('Existing Ltd', 'existing.com'))
        candidate = {'domain': 'ccmb.res.in', 'confidence': 'high'}
        with patch.dict(os.environ, {'BRAVE_API_KEY': 'mock', 'DOMAIN_AUTO_DISCOVERY': '1',
                                     'DOMAIN_LOOKUPS_PER_SCAN': '1'}), patch(
            'config.queries', return_value=[{'q': 'staffing', 'label': 'Staffing'}]
        ), patch('sources.web_search', return_value=[]), patch(
            'domain_discovery.lookup', side_effect=[[], [candidate]]
        ) as lookup:
            pipeline.scan()
            self.assertEqual(pipeline.scan_state['domain_lookups'], 1)
            self.assertEqual(pipeline.scan_state['domains_saved'], 0)
            pipeline.scan()
            self.assertEqual(pipeline.scan_state['new'], 0)
            self.assertEqual(pipeline.scan_state['domains_saved'], 1)
            self.assertEqual([args[0][0] for args in lookup.call_args_list], ['No match Ltd', 'Second Research Institute'])
        self.assertFalse(store.one('SELECT domain FROM signals WHERE id=?', (first,))['domain'])
        self.assertEqual(store.one('SELECT domain FROM signals WHERE id=?', (second,))['domain'], 'ccmb.res.in')
        self.assertEqual(store.one('SELECT domain FROM signals WHERE id=?', (fixed,))['domain'], 'existing.com')

    def test_notice_contact_uses_saved_notice_and_keeps_outreach_contact_separate(self):
        text = (
            "Tender 987654321 for Data Engineering.\n"
            "Tender contact: Priya Patel; Designation: Procurement Officer\n"
            "Email: bids@agency.test; Phone: +91 40 1234 5678\n"
            "Contact: Alex Smith; Email: other@agency.test"
        )
        view = pipeline.signal_view({'source': 'Staffing', 'raw_text': text, 'contact_email': 'company@agency.test'})
        self.assertEqual(view['notice_contact'], {'name': 'Priya Patel', 'title': 'Procurement Officer',
                                                  'email': 'bids@agency.test', 'phone': '+91 40 1234 5678'})
        self.assertEqual(view['contact_email'], 'company@agency.test')
        self.assertEqual(view['notice_title'], 'Tender 987654321 for Data Engineering.')
        self.assertNotIn('raw_text', view)
        self.assertEqual(pipeline.signal_view({'raw_text': 'Tender 987654321 closes 2026-12-20'})['notice_contact'], {})

    def test_full_notice_reads_requirement_and_contact_beyond_the_search_excerpt(self):
        from agent import analyze
        title = "Tender notice for a data engineering migration and Power BI project."
        project = "\nScope of work: migrate the district data warehouse and build Power BI dashboards.\n"
        contact = "\nProject contact: Priya Patel; Designation: Procurement Officer\nEmail: bids@agency.test; Phone: +91 40 1234 5678"
        document = title + ("\nTerms and conditions for bidders." * 400) + project + contact
        response = {"relevant": True, "signal_type": "project_work", "company": "District Authority",
                    "requirement": "Migrate the district data warehouse and build Power BI dashboards.",
                    "buyer_evidence": title, "contact_name": "Priya Patel", "contact_title": "Procurement Officer",
                    "contact_email": "bids@agency.test", "contact_phone": "+91 40 1234 5678",
                    "contact_evidence": contact.strip()}
        with patch("agent.llm_json", return_value=response) as model:
            result = analyze(document, require_buyer=True)
        self.assertIn("migrate the district data warehouse", model.call_args.args[1])
        self.assertIn("bids@agency.test", model.call_args.args[1])
        self.assertTrue(result["relevant"])
        self.assertIn("Power BI", result["requirement"])
        self.assertEqual(result["notice_contact"], {"name": "Priya Patel", "title": "Procurement Officer",
                                                   "email": "bids@agency.test", "phone": "+91 40 1234 5678"})

    def test_supplier_page_is_filtered_even_when_the_model_calls_it_relevant(self):
        doc = "IT Staffing Service Offerings. Trigent offers ready-to-deploy data engineering staffing resources."
        with patch("agent.llm_json", return_value={"relevant": True, "signal_type": "staffing_requirement"}):
            result = pipeline.agent.analyze(doc, require_buyer=True)
        self.assertTrue(result["supplier_page"])
        self.assertFalse(result["relevant"])
        self.assertEqual(result["notice_contact"], {})

    def test_notice_deadline_uses_revised_closing_date_and_rejects_historical_awards(self):
        from agent import analyze, notice_deadline
        notice = (
            "Tender for the provision of public cloud services\n"
            "Closing Date/Time: 12:00 noon on 12 January 2027\n"
            "Revised closing date: January 20, 2027 at 12:00 PM\n"
            "Bid opening date: January 21, 2027"
        )
        self.assertEqual(notice_deadline(notice), "2027-01-20")
        self.assertEqual(notice_deadline("Closing date: December 4 2026"), "2026-12-04")
        self.assertEqual(notice_deadline("EOI response period close: 5:00 pm AEST Friday 18 December 2026"), "2026-12-18")
        self.assertEqual(notice_deadline("Last Date Of Submission: 01/01/2027 15:00"), "2027-01-01")
        self.assertEqual(notice_deadline(
            "Submission of Tender and Closing Date: Enclose the completed tender in an envelope and place it in "
            "the tender box at the designated address before 12.00 noon on 8 January 2027."
        ), "2027-01-08")
        with patch("agent.opportunity_today", return_value="2027-01-21"):
            result = analyze(notice, require_buyer=True, original_notice=True)
            self.assertTrue(result["closed_notice"])
            self.assertFalse(result["relevant"])
        award = analyze("Contract Award Notice\nTender reference: RF-55\nPublic cloud services.", require_buyer=True)
        self.assertTrue(award["closed_notice"])
        self.assertFalse(award["relevant"])
        vendor = analyze(
            "Our services. We provide data engineering staffing. Customers are looking for data engineers. Book a demo.",
            require_buyer=True,
        )
        self.assertTrue(vendor["supplier_page"])
        self.assertFalse(vendor["relevant"])

    def test_shipped_discovery_queries_load_with_a_buyer_notice_search(self):
        queries = pipeline.config.queries()
        search = next(query for query in queries if query.get("priority") == "official")
        self.assertIn('"closing date"', search["q"])
        self.assertIn("site:digitalpolicy.gov.hk", search["q"])

    def test_official_listing_saves_open_buyer_and_contact_without_search_or_ai(self):
        from datetime import datetime, timedelta, timezone
        import official_tenders
        now = datetime.now(timezone.utc)
        closes = now + timedelta(days=10)
        active = {
            "id": "084321-2026", "ocid": "ocds-example-345",
            "buyer": {"id": "buyer", "name": "Regional Transport Authority"},
            "tender": {"status": "active", "title": "Enterprise data warehouse and analytics platform",
                       "description": "Build and support a governed data warehouse.",
                       "tenderPeriod": {"endDate": closes.isoformat()}},
            "parties": [
                {"id": "supplier", "contactPoint": {"email": "wrong@suppliers.org"}},
                {"id": "buyer", "details": {"url": "https://transport.gov.uk/"},
                 "contactPoint": {"name": "Priya Patel", "email": "tenders@transport.gov.uk",
                                  "telephone": "+44 20 7946 0920"}},
            ],
        }
        ended = {**active, "id": "084322-2026", "ocid": "ocds-example-346",
                 "tender": {**active["tender"], "tenderPeriod": {"endDate": (now-timedelta(days=1)).isoformat()}}}
        no_bids_yet = {**active, "id": "084323-2026", "ocid": "ocds-example-347",
                       "tender": {**active["tender"], "tenderPeriod": {
                           "startDate": (now+timedelta(days=1)).isoformat(), "endDate": closes.isoformat()}}}
        with (patch.dict(os.environ, {"OFFICIAL_TENDER_DISCOVERY": "1", "READ_PUBLIC_NOTICES": "0",
                                      "BRAVE_API_KEY": "", "GOOGLE_ALERTS_ENABLED": "0"}),
              patch("official_tenders.SOURCE_LABELS", (official_tenders.UK_LABEL,)),
              patch("official_tenders._read_json", return_value={"releases": [active, ended, no_bids_yet]}),
              patch("agent.llm_json") as model, patch("sources.web_search") as search):
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["outcome"], "completed")
            self.assertEqual(pipeline.scan_state["official_notices_saved"], 1)
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["official_notices_saved"], 0)
            self.assertEqual(pipeline.scan_state["official_notices_updated"], 0)
            model.assert_not_called()
            search.assert_not_called()
        row, = store.rows("SELECT * FROM signals")
        lead = pipeline.signal_view(row)
        self.assertEqual(lead["company"], "Regional Transport Authority")
        self.assertEqual(lead["domain"], "transport.gov.uk")
        self.assertEqual(lead["deadline"], closes.date().isoformat())
        self.assertTrue(lead["notice_deadline_verified"])
        self.assertEqual(lead["notice_contact"], {"name": "Priya Patel", "email": "tenders@transport.gov.uk",
                                                 "phone": "+44 20 7946 0920"})

    def test_world_bank_automatic_discovery_requires_published_firm_notice_and_future_deadline(self):
        import json
        import official_tenders
        now = datetime.now(timezone.utc)
        from datetime import timedelta
        future = (now+timedelta(days=12)).date().isoformat()
        active = {
            "id":"OP00492001","notice_status":"Published", "notice_type":"Request for Expression of Interest",
            "notice_lang_name":"English","bid_description":"Development of a digital platform for a public service",
            "project_ctry_name":"India","contact_organization":"Example Public Procurement Unit",
            "contact_email":"procurement@example.test","contact_name":"Procurement Office",
            "contact_phone_no":"+91 80000 00000","procurement_method_code":"QCBS",
            "procurement_method_name":"Quality And Cost-Based Selection",
            "submission_date":future+"T00:00:00Z",
            "notice_text":"<p>Qualified consulting firms are invited to submit proposals for the development of a digital platform.</p>",
        }
        invalid = [
            {**active,"id":"OP00492002","notice_status":"Cancelled"},
            {**active,"id":"OP00492003","submission_date":now.date().isoformat()},
            {**active,"id":"OP00492004","procurement_method_code":"INDV"},
            {**active,"id":"OP00492005","notice_type":"Contract Award"},
            {**active,"id":"OP00492006","bid_description":"Supply of office furniture"},
            {**active,"id":"OP00492007","notice_text":"The individual consultant is required for this assignment.",
             "procurement_method_name":"Individual Consultant Selection"},
            {**active,"id":"OP00492008","contact_organization":""},
            {**active,"id":"OP00492009","notice_text":"Applicants sought for the assignment."},
        ]
        body = json.dumps({"procnotices":[active,*invalid]}).encode()
        with (patch.dict(os.environ, {"OFFICIAL_TENDER_DISCOVERY":"1","READ_PUBLIC_NOTICES":"0",
                                      "BRAVE_API_KEY":"","GOOGLE_ALERTS_ENABLED":"0"}),
              patch("official_tenders.SOURCE_LABELS",(official_tenders.WB_LABEL,)),
              patch("notice_reader.NoticeReader.public_response",side_effect=lambda url,limit:(url,{},body)) as read,
              patch("agent.llm_json") as model, patch("sources.web_search") as search):
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["official_notices_saved"],1)
            self.assertEqual(pipeline.scan_state["relevant"],1)
            self.assertEqual(pipeline.scan_state["outcome"],"completed")
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["official_notices_saved"],0)
            self.assertEqual(pipeline.scan_state["relevant"],0)
            self.assertTrue(all("search.worldbank.org/api/v2/procnotices?" in c.args[0] for c in read.call_args_list))
            model.assert_not_called()
            search.assert_not_called()
        row, = store.rows("SELECT * FROM signals")
        lead=pipeline.signal_view(row,include_evidence=True)
        self.assertEqual(lead["company"],active["contact_organization"])
        self.assertEqual(lead["location"],"India")
        self.assertEqual(lead["deadline"],future)
        self.assertEqual(lead["notice_contact"]["email"],active["contact_email"])
        self.assertEqual(lead["discovered_via"],"Official tender source")
        self.assertTrue(lead["notice_deadline_verified"])

    def test_completed_scan_status_survives_restart_and_hourly_due_check(self):
        from datetime import timedelta
        with patch.dict(os.environ,{"BRAVE_API_KEY":"","GOOGLE_ALERTS_ENABLED":"0","OFFICIAL_TENDER_DISCOVERY":"0"}):
            pipeline.scan()
        saved=dict(pipeline.scan_state)
        with patch.object(pipeline,"scan_state",{"running":False,"finished":""}):
            status=pipeline.discovery_status()
            self.assertEqual(status["finished"],saved["finished"])
            end=datetime.fromisoformat(status["finished"])
            self.assertFalse(pipeline.scheduler_due(1,last=status,now=end+timedelta(minutes=59)))
            self.assertTrue(pipeline.scheduler_due(1,last=status,now=end+timedelta(hours=1)))
            self.assertFalse(pipeline.scheduler_due(0,last=status,now=end+timedelta(hours=2)))

    def test_uk_fetches_recent_and_rotating_backfill_windows(self):
        import official_tenders
        from urllib.parse import parse_qs, urlsplit
        now=datetime(2026,12,16,tzinfo=timezone.utc)
        with patch("official_tenders._read_json",return_value={"releases":[]}) as read:
            self.assertEqual(list(official_tenders._uk_releases(None,now)),[])
            self.assertEqual(list(official_tenders._uk_releases(None,now)),[])
        params=[parse_qs(urlsplit(c.args[1]).query) for c in read.call_args_list]
        self.assertEqual(params[0]["updatedFrom"],["2026-12-14T00:00:00"])
        self.assertEqual(params[1]["updatedFrom"],["2026-12-12T00:00:00"])
        self.assertEqual(params[2],params[0])
        self.assertEqual(params[3]["updatedFrom"],["2026-12-10T00:00:00"])

    def test_hong_kong_open_tender_index_reconnects_split_publisher_records(self):
        import official_tenders
        good = "https://www.digitalpolicy.gov.hk/en/our_work/digital_infrastructure/business_window/tender_eoi_rfp/tender_cloud.html"
        bad = "https://supplier.example.org/vendor-services.html"
        title = "Tender for public cloud services"
        payload = {"eoi-rfi-rfp": [{"topic": title}, {"resource": good, "date": "27-11-2026"},
                                  {"topic": title, "resource": bad}]}
        with patch("official_tenders._read_json", return_value=payload):
            self.assertEqual(list(official_tenders._hk_links(None)), [(title, good)])

    def test_official_tender_sectors_match_technext_services(self):
        import official_tenders
        for title in ("Managed IT services for the buyer", "Contact centre operations",
                      "Staff augmentation for application development", "Recruitment process outsourcing"):
            self.assertIsNotNone(official_tenders.PROJECT_TERMS.search(title), title)
        self.assertIsNone(official_tenders.PROJECT_TERMS.search("Supply of office furniture"))
        self.assertIsNone(official_tenders.PROJECT_TERMS.search("Provision of Digital Data Line Services"))
        self.assertIsNone(official_tenders.PROJECT_TERMS.search("Endpoint detection and response"))

    def test_hong_kong_uses_official_html_when_the_json_index_is_unavailable(self):
        import notice_reader
        import official_tenders

        index = official_tenders.DPO_LIST
        title = "Tender for public cloud services"
        html = (f'<table><tr><td><a href="tender_cloud.html">{title}</a></td></tr></table>'
                f'<a href="https://supplier.example/tender_cloud.html">{title}</a>').encode()
        reader = notice_reader.NoticeReader()
        with patch.object(reader, "public_response", side_effect=[
            ValueError("Unavailable"), (index, {"content-type": "text/html"}, html),
        ]):
            self.assertEqual(list(official_tenders._hk_links(reader)), [(title, index + "tender_cloud.html")])

    def test_rajasthan_reads_the_procurement_table_inside_the_web_form(self):
        from datetime import datetime, timezone
        import notice_reader
        import official_tenders

        index = official_tenders.RAJASTHAN_LIST
        url = index + "TenderDetails.aspx?id=1234"
        listing = ('<a href="TenderDetails.aspx?id=1234">RFP for Implementation of Rajasthan Unified Urban '
                   'Portal<span>22/12/2026 15:00</span></a>').encode()
        html = b"""<form><input type="hidden" name="__VIEWSTATE">
          <main><table><tr><td>Tender Number</td><td>F.415/RISL/1234</td><td></td><td></td></tr>
          <tr><td>Last Date Of Submission</td><td>22/12/2026 15:00</td><td>Opening Of Tender</td><td>22/12/2026 16:00</td></tr>
          <tr><td colspan="4">For Further Information Contact</td></tr>
          <tr><td>Name:</td><td>Priya Patel, System Analyst</td><td></td><td></td></tr>
          <tr><td>Email:</td><td>bids@rajasthan.gov.in</td><td></td><td></td></tr>
          <tr><td>Contact No:</td><td>+91 141 123 4567</td><td></td><td></td></tr></table>
          <footer>Email: website@rajasthan.gov.in</footer></main></form>"""
        reader = notice_reader.NoticeReader()
        headers = {"content-type": "text/html"}
        with patch.object(reader, "public_response", side_effect=[(index, headers, listing), (url, headers, html)]):
            lead, = official_tenders.read_source(
                official_tenders.RAJASTHAN_LABEL, reader, datetime(2026, 12, 16, tzinfo=timezone.utc))
        self.assertEqual(lead["domain"], "risl.rajasthan.gov.in")
        self.assertEqual(lead["deadline"], "2026-12-22")
        self.assertEqual(lead["contact"], {
            "name": "Priya Patel", "email": "bids@rajasthan.gov.in", "phone": "+91 141 123 4567",
        })

    def test_pasted_tender_id_cannot_be_replaced_by_a_generic_search_page(self):
        url = "https://buyer.example.org/tender-search"
        summary = ("Company: Buyer Analytics\nTender ID: 751605\nRequest for proposals: cloud data engineering.\n"
                   "Tender contact: Priya Patel\nEmail: tenders@buyer.example.org\nPhone: +91 98765 43210")
        generic = {"url": url, "text": "Public tender search. Email: website@buyer.example.org", "format": "html"}
        with (patch("pipeline.public_notice_reading_enabled", return_value=True),
              patch("notice_reader.NoticeReader.read", return_value=generic)):
            lead_id, = pipeline.ingest_paste(summary, url)
        lead = pipeline.signal_view(store.one("SELECT * FROM signals WHERE id=?", (lead_id,)))
        self.assertEqual(lead["notice_format"], "pasted")
        self.assertEqual(lead["notice_contact"]["email"], "tenders@buyer.example.org")

    def test_original_notice_import_exposes_contact_and_hides_expired_leads(self):
        from app import app
        client = app.test_client()
        closed = store.run(
            "INSERT INTO signals(company, status, deadline) VALUES('Old Buyer', 'new', '2026-12-04')"
        )
        url = "https://buyer.example.org/tenders/348"
        html = b"""<main><h1>Tender for the provision of cloud data engineering services</h1>
          <table><tr><td>Closing Date/Time</td><td>12:00 noon on 12 January 2027</td></tr>
          <tr><td>Procurement contact</td><td>Priya Patel<br>Tel No: (852) 2961 8190<br>Email: bids@buyer.example.org</td></tr></table>
          <footer>Email: website@buyer.example.org</footer></main>"""
        import notice_reader
        text, _, _ = notice_reader._html_text(html, url)
        fetched = {"url": url, "text": text, "format": "html"}
        with (patch("agent.opportunity_today", return_value="2026-12-16"),
              patch("pipeline.public_notice_reading_enabled", return_value=True),
              patch("notice_reader.NoticeReader.read", return_value=fetched)):
            response = client.post("/api/signals/paste", json={"url": url, "text": "Cloud project. Email: sales@elsewhere.test"})
            self.assertEqual(response.status_code, 200)
            lead_id = response.get_json()["ids"][0]
            rows = client.get("/api/signals?status=open").get_json()
            self.assertNotIn(closed, [row["id"] for row in rows])
            lead = next(row for row in rows if row["id"] == lead_id)
            self.assertTrue(lead["notice_deadline_verified"])
            self.assertEqual(lead["deadline"], "2027-01-12")
            self.assertEqual(lead["notice_contact"], {
                "name": "Priya Patel", "email": "bids@buyer.example.org", "phone": "(852) 2961 8190",
            })
            self.assertEqual(client.post(f"/api/signals/{closed}/draft").status_code, 409)

    def test_scan_rechecks_existing_supplier_and_reads_new_original_pdf(self):
        vendor_url = "https://supplier.example.org/it-staffing-services/"
        pdf_url = "https://agency.example.org/bids/data-migration.pdf"
        vendor_id = store.run("INSERT INTO signals(status,source,url,requirement) VALUES(?,?,?,?)",
                              ("new", "Brave fallback", vendor_url, "Ready-to-deploy staffing services"))
        supplier = {"text": "IT Staffing Service Offerings. We provide data engineering staffing.",
                    "url": vendor_url, "format": "html"}
        buyer = {"text": "Company: District Authority\nRequest for proposals: data engineering and Power BI migration.\n"
                         "Project contact: Priya Patel; Designation: Procurement Officer\n"
                         "Email: bids@agency.test; Phone: +91 40 1234 5678",
                 "url": pdf_url, "format": "pdf"}
        results = [{"url": pdf_url, "title": "Open notice 123", "snippet": "Details in PDF."}]
        with patch.dict(os.environ, {"BRAVE_API_KEY": "mock", "READ_PUBLIC_NOTICES": "1",
                                     "DOMAIN_AUTO_DISCOVERY": "0"}), patch(
            "config.queries", return_value=[{"q": "data engineering", "label": "Brave"}]
        ), patch("sources.web_search", return_value=results), patch(
            "notice_reader.NoticeReader.read", side_effect=[supplier, buyer]
        ):
            pipeline.scan()
        self.assertEqual(pipeline.scan_state["vendor_pages_filtered"], 1)
        self.assertEqual(pipeline.scan_state["pdf_notices_read"], 1)
        self.assertEqual(store.one("SELECT status FROM signals WHERE id=?", (vendor_id,))["status"], "ignored")
        view = pipeline.signal_view(store.one("SELECT * FROM signals WHERE url=?", (pdf_url,)))
        self.assertEqual(view["status"], "new")
        self.assertEqual(view["notice_format"], "pdf")
        self.assertEqual(view["notice_url"], pdf_url)
        self.assertEqual(view["notice_contact"]["email"], "bids@agency.test")
        self.assertEqual(view["notice_contact"]["phone"], "+91 40 1234 5678")

    def test_notice_reader_selects_the_linked_pdf_from_the_same_publisher(self):
        import notice_reader
        url = "https://agency.example.org/notices/42"
        pdf_url = "https://agency.example.org/files/procurement-notice.pdf"
        page = b'<main><h1>Tender</h1><a href="/files/procurement-notice.pdf">Tender notice PDF</a></main>'
        replies = [(404, {}, b""), (200, {"content-type": "text/html"}, page),
                   (200, {"content-type": "application/pdf"}, b"%PDF-1.7")]
        with patch("notice_reader._request", side_effect=replies) as request, patch(
            "notice_reader._pdf_text", return_value="Request for proposals: data engineering migration."
        ):
            notice = notice_reader.NoticeReader().read(url)
        self.assertEqual(notice["url"], pdf_url)
        self.assertEqual(notice["format"], "pdf")
        self.assertEqual([call.args[0] for call in request.call_args_list],
                         ["https://agency.example.org/robots.txt", url, pdf_url])

    def test_existing_supplier_is_filtered_when_publisher_blocks_staging(self):
        url = "https://supplier.example.org/it-staffing-services/"
        sid = store.run("INSERT INTO signals(status,source,url,raw_text,requirement) VALUES(?,?,?,?,?)",
                        ("new", "Brave fallback / Staffing partnerships", url, "IT Staffing Services",
                         "Trigent offers ready-to-deploy data engineering staffing resources."))
        with patch.dict(os.environ, {"READ_PUBLIC_NOTICES": "1", "BRAVE_API_KEY": ""}), patch(
            "notice_reader.NoticeReader.read", return_value=None
        ):
            pipeline.scan()
        self.assertEqual(store.one("SELECT status FROM signals WHERE id=?", (sid,))["status"], "ignored")
        self.assertEqual(pipeline.scan_state["vendor_pages_filtered"], 1)
        self.assertIn("using saved search evidence", " ".join(pipeline.scan_state["log"]))

    def test_alert_status_explains_missing_and_invalid_urls_without_exposing_them(self):
        import rss_discovery
        with patch.dict(os.environ, {'GOOGLE_ALERTS_ENABLED': '0', 'RSS_VENDOR_EMPANELMENT': '',
                                     'RSS_STAFFING_PARTNERSHIPS': 'https://invalid.test/feed',
                                     'RSS_VENDOR_ONBOARDING': 'https://www.google.com/alerts/feeds/123/456'}):
            status = rss_discovery.status()
        self.assertFalse(status['enabled'])
        self.assertEqual(status['configured'], 0)
        blank, invalid, saved = status['sources'][:3]
        self.assertFalse(blank['configured'] or blank['invalid'])
        self.assertTrue(invalid['invalid'])
        self.assertTrue(saved['configured'])
        self.assertNotIn('/123/456', str(status))

    def test_rss_only_scan_deduplicates_and_does_not_fetch_pages(self):
        result={'url':'https://company.com/notice','title':'IT staffing vendor requirement','snippet':'Data engineering procurement'}
        with patch.dict(os.environ,{'BRAVE_API_KEY':'','OPENAI_API_KEY':''}),patch('rss_discovery.configured',return_value=[('Vendor','unused')]),patch('rss_discovery.fetch',return_value=[result,result]),patch('sources.web_search') as search,patch('sources.fetch_page') as fetch,patch('sources.apollo_find_people') as people:
            pipeline.scan()
            self.assertEqual(pipeline.scan_state['new'],1)
            self.assertFalse(pipeline.scan_state['running'])
            search.assert_not_called()
            fetch.assert_not_called()
            people.assert_not_called()
        self.assertEqual(len(store.rows('SELECT * FROM signals')),1)

    def test_contact_different_domain_is_not_saved(self):
        sid=store.run("INSERT INTO signals(company,domain,status) VALUES(?,?,'new')",('Acme','acme.com'))
        with patch('sources.apollo_find_people',return_value=[{'id':'p1','first_name':'A','last_name':'B','title':'Procurement manager'}]),patch('sources.apollo_enrich',return_value={'email':'a@other.com','first_name':'A','last_name':'B','title':'Procurement manager'}):
            with self.assertRaisesRegex(ValueError,'different email domain'):
                pipeline.find_contact(sid)
        self.assertFalse(store.one('SELECT contact_email FROM signals WHERE id=?',(sid,))['contact_email'])


class LinkedInLeadQualityChecks(unittest.TestCase):
    def setUp(self):
        store.init()
        with store.transaction() as c:
            for t in ('sales_opportunities','drafts','signals','audit','kv'):
                c.execute('DELETE FROM '+t)

    def test_explicit_buyer_signals_relevant_without_model(self):
        fixtures = [
            "Company: Example Tech\nUrgent C2C requirement: Java developer, Bengaluru. Send profiles to vendor@example.test.",
            "Company: Example Tech\nWe are looking for staffing partners for ongoing IT requirements in India.",
            "Company: Example Tech\nVendor onboarding for recruitment vendors and IT staffing is open.",
            "Company: Example Tech\nRequest for proposals for software development and application maintenance.",
            "Company: Example Tech\nLooking for implementation partner for Power BI dashboards.",
            "Looking for an ERP partner: an agriculture business needs a unified AI-enabled ERP with analytics. Send product overview and timeline.",
            "Calling all IT service providers and staffing organizations. We are expanding our vendor collaboration network; send company profile. Experience in resource augmentation and project-based delivery."
        ]
        with patch("agent.llm_json", return_value=None):
            for raw in fixtures:
                with self.subTest(raw=raw):
                    result = pipeline.agent.analyze(raw, require_buyer=True)
                    self.assertTrue(result["relevant"], result)

    def test_recurring_vendor_network_and_seller_distinction(self):
        # Synthetic paraphrases of observed buyer/seller patterns, not live leads.
        invitations = [
            "Example Ltd is expanding its vendor network and inviting IT staffing companies to collaborate on current and upcoming client requirements.",
            "Now onboarding recruitment partners. We are expanding our recruitment partner network for live requirements in IT recruitment, C2C and C2H.",
            "I am updating my vendor network for daily C2C requirements from direct clients. Interested vendors are welcome to join my distribution list.",
        ]
        rejected = [
            "Looking to Build Strong IT Staffing & Vendor Partnerships? We have a strong pool of experienced IT professionals. Our talent expertise includes software development. Why collaborate with us? Vendor empanelment, staffing partners and C2C.",
            "We're hiring an AI engineer for a six month contract. Interested candidates can send resumes.",
            "Expanding our vendor network for daily C2C requirements. No agencies. Direct candidates only.",
            "We provide staffing services for clients. C2C and IT staffing hashtags.",
        ]
        model={"relevant":False,"signal_type":"other","skills":[],"requirement":""}
        with patch("agent.llm_json", return_value=model):
            for raw in invitations:
                with self.subTest(raw=raw):
                    result=pipeline.agent.analyze(raw,require_buyer=True)
                    self.assertTrue(result["relevant"],result)
                    self.assertEqual(result["signal_type"],"staffing_partnership")
            for raw in rejected:
                with self.subTest(raw=raw):
                    result=pipeline.agent.analyze(raw,require_buyer=True)
                    self.assertFalse(result["relevant"],result)
        with patch("agent.llm_json", return_value=None):
            for raw in invitations:
                self.assertTrue(pipeline.agent.analyze(raw,require_buyer=True)["relevant"])
            for raw in rejected:
                self.assertFalse(pipeline.agent.analyze(raw,require_buyer=True)["relevant"])

    def test_public_post_diagnostics_and_stronger_excerpt(self):
        import json
        url="https://www.linkedin.com/posts/example_staffing-activity-1234567890123456789"
        manual="https://www.linkedin.com/posts/example_staffing-activity-1234567890123456788"
        post={"url":url,"title":"Example updates","snippet":"Technology professionals and hiring opportunities."}
        edited={**post,"url":manual}
        strong={**post,"snippet":"Example is updating its vendor network for daily C2C requirements from direct clients. Interested vendors can join the distribution list."}
        query=[{"q":"vendor network","label":"LinkedIn example","priority":"business"}]
        with patch.dict(os.environ,{"BRAVE_API_KEY":"mock","DOMAIN_AUTO_DISCOVERY":"0","READ_PUBLIC_NOTICES":"0"}), \
             patch("config.queries",return_value=query),patch("agent.llm_json",return_value=None), \
             patch("sources.web_search",return_value=[post,edited,{"url":"https://linkedin.com/in/example","title":"Profile","snippet":"Vendor network"}]) as search:
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["linkedin_public_posts"],2)
            self.assertEqual(pipeline.scan_state["linkedin_public_filtered"],2)
            self.assertEqual(pipeline.scan_state["linkedin_nonpost_filtered"],1)
            row=store.one("SELECT * FROM signals WHERE url=?",(manual,))
            self.assertTrue(json.loads(row["notice"])["retry_incomplete_excerpt"])
            from app import app
            self.assertEqual(app.test_client().patch(f"/api/signals/{row['id']}",json={"status":"ignored"}).status_code,200)
            search.return_value=[strong,{**strong,"url":manual}]
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["linkedin_public_duplicates"],2)
            self.assertEqual(pipeline.scan_state["linkedin_public_refreshed"],1)
            self.assertEqual(pipeline.scan_state["linkedin_network_prospects"],1)
            self.assertEqual(pipeline.scan_state["relevant"],1)
            self.assertEqual(store.one("SELECT status FROM signals WHERE url=?",(url,))["status"],"new")
            self.assertEqual(store.one("SELECT status FROM signals WHERE url=?",(manual,))["status"],"ignored")
            self.assertEqual(len(store.rows("SELECT * FROM signals")),2)
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["relevant"],0)

    def test_brave_public_business_search_targets_india_and_worldwide(self):
        with patch.dict(os.environ,{"BRAVE_API_KEY":"mock"}),patch("sources.requests.get") as request:
            request.return_value.json.return_value={"web":{"results":[]}}
            for country in ("IN","ALL"):
                sources.web_search("vendor network", "pm", extra_snippets=True, country=country)
                self.assertEqual(request.call_args.kwargs["params"]["country"],country)
                self.assertEqual(request.call_args.kwargs["params"]["freshness"],"pm")
        queries=[{"q":"vendor network","label":"LinkedIn buyer","priority":"business","country":"IN"},
                 {"q":"partner request","label":"Worldwide buyer","priority":"business","country":"ALL"}]
        with patch.dict(os.environ,{"BRAVE_API_KEY":"mock","BUSINESS_QUERIES_PER_SCAN":"2","DOMAIN_AUTO_DISCOVERY":"0"}), \
             patch("config.queries",return_value=queries),patch("sources.web_search",return_value=[]) as search:
            pipeline.scan()
            self.assertEqual([call.kwargs["country"] for call in search.call_args_list],["IN","ALL"])

    def test_core_vendor_queries_and_rotating_topics_share_budget(self):
        queries=[{"q":str(i),"label":"LinkedIn Core "+str(i),"core":True,"priority":"business"} for i in range(3)]
        queries += [{"q":str(i),"label":"Business "+str(i),"priority":"business"} for i in range(3,7)]
        with patch.dict(os.environ,{"BRAVE_API_KEY":"mock","BUSINESS_QUERIES_PER_SCAN":"4","DOMAIN_AUTO_DISCOVERY":"0"}), \
             patch("config.queries",return_value=queries),patch("sources.web_search",return_value=[]) as search:
            pipeline.scan(); pipeline.scan(); pipeline.scan()
            calls=[c.args[0] for c in search.call_args_list]
            self.assertEqual(len(calls),12)
            self.assertEqual(set(calls),set(q["q"] for q in queries))
            self.assertTrue(all(int(calls[i])<3 for i in (0,1,4,5,8,9)))

    def test_false_positive_vendor_and_expired_jobs_filtered_even_with_ai(self):
        fixtures = [
            "SBI is hiring Data Scientists. Applications open through 10 December 2026.",
            "CSIR CCMB invites applications to empanel candidates as project staff in Hyderabad.",
            "Urgent hiring Data Engineer. No C2C or agencies. Direct applicants only.",
            "Tender for digital data line services, not data, analytics, BI, cloud, ML or IT resourcing.",
            "Internal QA record for testing portal approval.",
        ]
        model={"relevant":True,"signal_type":"vendor_empanelment","skills":["data engineering","power bi"],
               "company":"Mock","requirement":"","confidence":1}
        with patch("agent.llm_json", return_value=model), patch("agent.opportunity_today", return_value="2026-12-16"):
            for raw in fixtures:
                with self.subTest(raw=raw):
                    result = pipeline.agent.analyze(raw, require_buyer=True)
                    self.assertFalse(result["relevant"], result)
                    self.assertLessEqual(pipeline.agent.score(result)[0],29)
            self.assertEqual(pipeline.agent.notice_deadline(fixtures[0]), "2026-12-10")

    def test_explicit_c2c_not_rejected_by_short_model_summary(self):
        raw = "Company: Example Tech\nUrgent hiring for Data Engineer. C2C accepted. Share profiles."
        model={"relevant":True,"signal_type":"staffing_requirement","skills":["data engineer"],
               "company":"Example Tech","requirement":"Hiring Data Engineer","confidence":.9}
        with patch("agent.llm_json",return_value=model):
            self.assertTrue(pipeline.agent.analyze(raw, require_buyer=True)["relevant"])

    def test_linkedin_authorized_batch_validation_dedup_and_no_fetch(self):
        from app import app
        c = app.test_client()
        text = "Company: Example Tech\nUrgent C2C requirement: Java developer. Share profiles."
        a = {"url":"https://www.linkedin.com/posts/example_activity-1234567890123456789-abcd?utm_source=share","text":text}
        b = {"url":"https://linkedin.com/feed/update/urn:li:activity:1234567890123456789/","text":text}
        bad = {"url":"https://www.linkedin.com/in/example","text":text}
        with patch("notice_reader.NoticeReader.read") as read, patch("sources.fetch_page") as fetch, patch("agent.llm_json",return_value=None):
            self.assertEqual(c.post("/api/signals/linkedin",json={"items":[a,bad]}).status_code,400)
            self.assertEqual(len(store.rows("SELECT id FROM signals")),0)
            response=c.post("/api/signals/linkedin",json={"items":[a,b]})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.get_json()["qualified"],1)
            self.assertEqual(response.get_json()["duplicates"],1)
            self.assertEqual(len(store.rows("SELECT id FROM signals")),1)
            read.assert_not_called()
            fetch.assert_not_called()

    def test_linkedin_shared_post_permalink_and_dedup(self):
        from app import app
        c = app.test_client()
        raw = "Looking for an ERP partner: business seeks an AI-enabled ERP with analytics. Send product overview."
        urls = ["https://www.linkedin.com/posts/example_erp-share-1234567890123456789-abcd/?utm_source=share",
                "https://www.linkedin.com/feed/update/urn:li:share:1234567890123456789/"]
        with patch("agent.llm_json", return_value=None), patch("sources.fetch_page") as fetch:
            response = c.post("/api/signals/linkedin", json={"items":[{"url":url,"text":raw} for url in urls]})
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.get_json()["qualified"],1)
            self.assertEqual(response.get_json()["duplicates"],1)
            fetch.assert_not_called()
        self.assertTrue(sources.is_linkedin_post("https://www.linkedin.com/posts/example_erp-ugcPost-1234567890123456789-abcd/"))
        self.assertFalse(sources.is_linkedin_post("https://www.linkedin.com/in/example-share-1234567890123456789"))
        self.assertNotEqual(store.make_key(urls[0],""), store.make_key("https://www.linkedin.com/feed/update/urn:li:activity:1234567890123456789/",""))

    def test_import_provenance_and_vendor_submission_contact(self):
        from app import app
        raw = ("Company: Example Vendor Buyer\nLooking for staffing partners for IT staffing. "
               "Please share your company profile and technology capabilities at vendors@example.test")
        with patch("agent.llm_json", return_value=None):
            response = app.test_client().post("/api/signals/linkedin", json={"items":[
                {"url":"https://www.linkedin.com/posts/example_partners-share-1234567890123456789-abcd", "text":raw}]})
        result = response.get_json()
        self.assertEqual(result["qualified"], 1)
        row = store.one("SELECT * FROM signals WHERE id=?", (result["ids"][0],))
        view = pipeline.signal_view(row, include_evidence=True)
        self.assertEqual(view["discovered_via"], "Authorized LinkedIn post import")
        self.assertEqual(view["notice_format"], "pasted")
        self.assertEqual(view["source_evidence_kind"], "import")
        self.assertEqual(view["source_evidence"], raw)
        self.assertEqual(view["notice_contact"]["email"], "vendors@example.test")
        self.assertEqual(row["contact_email"], "vendors@example.test")
        self.assertEqual(pipeline.agent.notice_contact("Unrelated information support@example.test", designated_only=True), {})

    def test_legacy_direct_job_board_record_is_ignored(self):
        sid=store.run("INSERT INTO signals(source,url,signal_type,status,score,tier,requirement,raw_text) VALUES(?,?,?,?,?,?,?,?)",
                      ("Naukri","https://www.naukri.com/job-listings-software-engineer-example-1234",
                       "staffing_requirement","new",80,"A","Software Engineer","Hiring a software engineer."))
        pipeline._filter_existing_unqualified()
        row=store.one("SELECT * FROM signals WHERE id=?",(sid,))
        self.assertEqual(row["status"], "ignored")
        self.assertEqual(row["tier"], "D")
        self.assertLessEqual(row["score"], 29)

    def test_exclude_internal_qa_from_open_view_without_removing_protected_draft(self):
        from app import app
        sid=store.run("INSERT INTO signals(status,requirement,source) VALUES('drafted',?, 'paste')",
                      ("Internal QA record for testing portal approval",))
        did=store.run("INSERT INTO drafts(signal_id,status) VALUES(?, 'pending')",(sid,))
        client=app.test_client()
        self.assertFalse(client.get("/api/signals?status=open").get_json())
        self.assertEqual(client.get("/api/signals?status=all").get_json()[0]["id"],sid)
        self.assertEqual(store.one("SELECT status FROM drafts WHERE id=?",(did,))["status"],"pending")

    def test_job_boards_excluded_from_public_search_before_fetch_or_ai(self):
        results = [{"url": url, "title": "Staffing partner", "snippet": "Company: Example Buyer. Seeking IT staffing partners."}
                   for url in ("https://naukri.com/roles", "https://www.foundit.in/job/123",
                               "https://in.indeed.com/viewjob?jk=1", "https://www.linkedin.com/jobs/view/1",
                               "https://jobs.lever.co/example/1", "https://www.shine.com/job/1")]
        queries = [{"q": "staffing partner", "label": "Business", "priority": "business"}]
        with patch.dict(os.environ, {"BRAVE_API_KEY": "mock", "DOMAIN_AUTO_DISCOVERY":"0","READ_PUBLIC_NOTICES":"1"}), \
             patch("config.queries", return_value=queries), patch("sources.web_search",return_value=results) as search, \
             patch("notice_reader.NoticeReader.read") as reader, patch("agent.analyze") as model:
            pipeline.scan()
            search.assert_called_once()
            reader.assert_not_called()
            model.assert_not_called()
            self.assertEqual(pipeline.scan_state["job_board_filtered"], len(results))
            self.assertEqual(pipeline.scan_state["new"], 0)
        self.assertFalse(store.rows("SELECT * FROM signals"))

    def test_authorized_provider_auto_ingests_and_deduplicates(self):
        import linkedin_provider
        items = [{"url":"https://www.linkedin.com/posts/example_partners-activity-1234567890123456789-abcd",
                  "text":"Company: Example Buyer. Looking for staffing partners for ongoing IT requirements in India."},
                 {"url":"https://www.linkedin.com/posts/example_jobs-activity-1234567890123456788-abcd",
                  "text":"Hiring a software engineer for full-time employment. Apply with your resume."}]
        with patch.dict(os.environ, {"BRAVE_API_KEY":"", "LINKEDIN_POST_FEED_AUTHORIZED":"1",
                                     "LINKEDIN_POST_FEED_URL":"https://provider.example.test/posts",
                                     "LINKEDIN_POST_FEED_TOKEN":"test-token", "DOMAIN_AUTO_DISCOVERY":"0"}), \
             patch("linkedin_provider.fetch", return_value=items), patch("agent.llm_json",return_value=None):
            self.assertEqual(linkedin_provider.status()["state"], "unverified")
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["linkedin_provider_received"], 2)
            self.assertEqual(pipeline.scan_state["linkedin_provider_qualified"], 1)
            self.assertEqual(linkedin_provider.status()["state"], "verified")
            row=store.one("SELECT * FROM signals WHERE status='new'")
            detail=pipeline.signal_view(row,include_evidence=True)
            self.assertEqual(detail["discovered_via"],"Authorized LinkedIn post provider (automatic)")
            self.assertEqual(detail["source_evidence"],items[0]["text"])
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["new"], 0)
            with patch("linkedin_provider.fetch", side_effect=RuntimeError("private provider detail")):
                pipeline.scan()
                self.assertEqual(linkedin_provider.status()["state"],"error")
                self.assertNotIn("private provider detail",str(pipeline.scan_state))
        self.assertEqual(len(store.rows("SELECT * FROM signals")), 2)

    def test_provider_rejects_bad_endpoint_or_invalid_response(self):
        import linkedin_provider
        import json
        settings={"LINKEDIN_POST_FEED_AUTHORIZED":"1","LINKEDIN_POST_FEED_URL":"https://provider.example.test/posts",
                  "LINKEDIN_POST_FEED_TOKEN":"test-token"}
        with patch.dict(os.environ, settings), patch("linkedin_provider.sources.public_url", return_value=True), \
             patch("linkedin_provider.requests.get") as get:
            response=get.return_value.__enter__.return_value
            response.status_code=200
            response.iter_content.return_value=[json.dumps({"items":[]}).encode()]
            self.assertEqual(linkedin_provider.fetch(),[])
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertEqual(get.call_args.kwargs["headers"]["Authorization"],"Bearer test-token")
            response.iter_content.return_value=[json.dumps({"items":[{"url":"https://www.linkedin.com/jobs/view/1","text":"Vacancy with a job description."}]}).encode()]
            with self.assertRaises(ValueError): linkedin_provider.fetch()
            response.status_code=302
            with self.assertRaises(ValueError): linkedin_provider.fetch()
            for url in ("https://www.linkedin.com/feed/", "http://provider.example.test/posts","https://provider.example.test/posts?key=secret"):
                with patch.dict(os.environ,{"LINKEDIN_POST_FEED_URL":url}):
                    self.assertFalse(linkedin_provider.configured())
            with patch.dict(os.environ,{"LINKEDIN_POST_FEED_AUTHORIZED":"0"}):
                self.assertFalse(linkedin_provider.configured())

    def test_business_query_rotation_searches_before_generic_alerts(self):
        queries=[{"q":"specific vendor phrase "+str(i),"label":"Business "+str(i),"priority":"business","freshness":"pm"} for i in range(4)]
        with patch.dict(os.environ,{"BRAVE_API_KEY":"mock", "BUSINESS_QUERIES_PER_SCAN":"2","DOMAIN_AUTO_DISCOVERY":"0"}), \
             patch("config.queries",return_value=queries), patch("sources.web_search",return_value=[]) as search:
            pipeline.scan()
            self.assertEqual(pipeline.scan_state["business_queries_run"],2)
            pipeline.scan()
            self.assertEqual([call.args[0] for call in search.call_args_list if not call.kwargs.get("extra_snippets")],[q["q"] for q in queries])

    def test_legacy_bad_records_filtered_but_active_pipeline_and_drafts_preserved(self):
        wrong="CSIR invites applications to empanel candidates as project staff."
        first=store.run("INSERT INTO signals(status, requirement, score) VALUES('new',?,77)",(wrong,))
        active=store.run("INSERT INTO signals(status, requirement, score) VALUES('new',?,77)",(wrong,))
        store.run("INSERT INTO drafts(signal_id,status) VALUES(?, 'pending')",(active,))
        with patch.dict(os.environ,{"BRAVE_API_KEY":"","READ_PUBLIC_NOTICES":"0","DOMAIN_AUTO_DISCOVERY":"0"}):
            pipeline.scan()
        self.assertEqual(store.one("SELECT status FROM signals WHERE id=?",(first,))["status"],"ignored")
        self.assertEqual(store.one("SELECT status FROM signals WHERE id=?",(active,))["status"],"new")

if __name__=='__main__': unittest.main(verbosity=2)
