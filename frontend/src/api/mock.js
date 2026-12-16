// In-memory demonstration. All requests are handled locally; never contacts any provider.
const now=()=>new Date().toISOString();
const sample=(id,company,domain,requirement,tier,score,signal_type,type_label,location,contact_email,deadline='')=>({id,company,domain,requirement,tier,score,signal_type,type_label,location,contact_email,contact_name:contact_email?'Talent team':'',contact_title:contact_email?'Talent acquisition':'',deadline,status:'new',source:'paste',url:'',found_at:now(),skills:['Java','SQL'],roles:['Software engineer'],breakdown:{type:30,skills:20,contact:contact_email?15:0,timing:7,region:10,confidence:score-30-20-(contact_email?15:0)-7-10},analysis_mode:'mock'});
let signals=[sample(1042,'Meridian Digital','meridian.example','Contract staffing partner for Java and cloud engineers.', 'A',90,'staffing_requirement','Staffing requirement','Bengaluru','talent@meridian.example','2027-01-15'),sample(1043,'Northstar Systems','northstar.example','Vendor empanelment for application modernization and testing.','A',74,'vendor_empanelment','Vendor empanelment','Hyderabad',''),sample(1044,'Cobalt Analytics','cobalt.example','Seeking data engineering delivery partners for a new project.','A',72,'staffing_partnership','Staffing partnership','Pune',''),sample(1045,'Elmbridge Services','elmbridge.example','Request for information: IT consulting support.','C',48,'project_work','Project / tender','Chennai',''),sample(1046,'Silverline Labs','silverline.example','General technology recruitment announcement.','D',29,'other','Other','Remote','')];
// Keep the breakdown valid even for lower-scoring fictional records.
for(const s of signals){let n=s.score;for(const [k,max] of Object.entries({type:30,skills:25,contact:s.contact_email?15:0,timing:10,region:10,confidence:10})){s.breakdown[k]=Math.min(n,max);n-=s.breakdown[k];}}
let drafts=[{id:201,signal_id:1042,to_email:'talent@meridian.example',to_name:'Talent team',subject:'Java staffing support for Meridian Digital',body:'Hello Talent team,\n\nTechNext would welcome a conversation about your Java and cloud staffing requirements. Could we discuss the role requirements and timeline?\n\nBest regards,\nTechNext\nReply unsubscribe to opt out.',notes:'Mock template draft. Review claims and recipient before approving.',status:'pending',created_at:now(),dry_run:0},{id:202,signal_id:1043,to_email:'vendors@northstar.example',subject:'Staffing vendor introduction',body:'Sample message for reconciliation training only.',status:'uncertain',claimed_at:now(),approval_mode:1,created_at:now(),error:'Simulated transport timeout',dry_run:1}];signals[0].status='drafted';let suppression=[{value:'optout.example',reason:'Example opt-out',added_at:now()}],audit=[{id:1,actor:'demo.admin',action:'login',detail:'Mock session',created_at:now()}];let role='admin',loggedIn=true,dryRun=true,scenario='normal',scanStarted=0,sent=0,lastSend=0,checks={ai:null,search:null,apollo:null,graph:null},nextSignal=1047,nextDraft=203,attempts=[];
export const demoStatus={daily_cap:30,window:'09:30-18:00',ai:true,search:true,apollo:true,graph:true,sender_set:true,staffing_placeholder:false,cooldown_days:30,live_blocker:''};
export function configureMock(next={}){if(next.role)role=next.role;if(typeof next.dryRun==='boolean')dryRun=next.dryRun;if(next.scenario)scenario=next.scenario;if(next.scan)scanStarted=Date.now();}
const auditAdd=(action,draft_id=null,detail='')=>audit.unshift({id:audit.length+1,actor:'demo.'+role,action,draft_id,detail,created_at:now()});
const joined=d=>({...d,...Object.fromEntries(['company','signal_type','tier','score'].map(k=>[k,signals.find(s=>s.id===d.signal_id)?.[k]]))});
const emailOK=v=>/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v||'');
const suppressed=email=>suppression.some(s=>s.value===email||s.value===email?.split('@')[1]);
const sendBlock=()=>!dryRun?'Simulated live mode: actual sending is disabled.':sent>=30?'daily cap reached':Date.now()-lastSend<60000?'waiting between sends':'';
const salesDeals = new Map();
const mockOwners = ['demo.admin', 'demo.approver', 'demo.operator'];
const mockDate = () => new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
function mockDeal(lead) {
  return {
    lead_id:lead.id, company:lead.company, requirement:lead.requirement, source_url:lead.url,
    lead_status:lead.status, stage:'qualified', version:0, ...salesDeals.get(lead.id),
  };
}
function mockPipeline() {
  const items=signals.filter(lead=>salesDeals.has(lead.id)).map(mockDeal);
  const today=mockDate(), summary={active:0,followups_due:0,unassigned:0,won:0,lost:0};
  const values=new Map();
  for (const deal of items) {
    const closed=deal.stage==='won'||deal.stage==='lost';
    if (closed) summary[deal.stage]++;
    else {
      summary.active++;
      if (deal.follow_up_on&&deal.follow_up_on<=today) summary.followups_due++;
      if (!deal.owner) summary.unassigned++;
    }
    const amount=deal.stage==='won'?deal.won_value:closed?'':deal.estimate;
    if (deal.currency&&amount) {
      const total=values.get(deal.currency)||{currency:deal.currency,pipeline:0,won:0};
      total[deal.stage==='won'?'won':'pipeline']+=Number(amount);
      values.set(deal.currency,total);
    }
  }
  return {items,owners:mockOwners,today,summary:{...summary,values:[...values.values()]}};
}
export async function mockRequest(path,options={}){await new Promise((resolve,reject)=>{if(options.signal?.aborted){reject(new DOMException('Aborted','AbortError'));return;}const timer=setTimeout(()=>{options.signal?.removeEventListener('abort',abort);resolve();},120);function abort(){clearTimeout(timer);reject(new DOMException('Aborted','AbortError'));}options.signal?.addEventListener('abort',abort,{once:true});});const url=new URL(path,'http://mock.invalid'),p=url.pathname,m=options.method||'GET',b=JSON.parse(options.body||'{}');const reply=(body,status=200)=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}}),err=(error,status=400)=>reply({error},status),ok=()=>reply({ok:true}),approver=role==='admin'||role==='approver';
if(p==='/api/me')return reply({auth_required:true,logged_in:loggedIn,user:loggedIn?'demo.'+role:'local-test',role:loggedIn?role:null,named_accounts:true});
if(p==='/api/login'&&m==='POST'){attempts=attempts.filter(t=>Date.now()-t<300000);if(attempts.length>=10)return err('Too many attempts. Try again in five minutes.',429);attempts.push(Date.now());if(!b.password)return err('Invalid username or password',401);loggedIn=true;auditAdd('login');return ok();}
if(p==='/api/logout'&&m==='POST'){loggedIn=false;return ok();}if(!loggedIn)return err('login required',401);if(scenario==='offline')throw new TypeError('Simulated network failure');if(scenario==='error')return err('Simulated service failure',503);
if(p==='/api/status'){const elapsed=scanStarted?Math.floor((Date.now()-scanStarted)/1000):0;return reply({...demoStatus,rss:{enabled:false,configured:0,total:10,sources:[]},domain_auto:true,dry_run:dryRun,role,user:'demo.'+role,sent_today:sent,can_send_now:!sendBlock(),why_not:sendBlock(),integration_checks:checks,scan:{running:!!scanStarted&&elapsed<15,new:scanStarted?Math.min(4,Math.floor(elapsed/3)):0,relevant:scanStarted?Math.min(3,Math.floor(elapsed/4)):0,log:scanStarted?['Searching staffing opportunities',elapsed>=15?'Scan complete (simulation).':'Analyzing mock search results']:[],started:scanStarted?new Date(scanStarted).toISOString():'',finished:scanStarted&&elapsed>=15?new Date(scanStarted+15000).toISOString():''}});}
if(p==='/api/opportunities'&&m==='GET')return reply(mockPipeline());
const salesMatch=p.match(/^\/api\/opportunities\/(\d+)$/);
if(salesMatch){
  const lead=signals.find(item=>item.id===Number(salesMatch[1]));
  if(!lead)return err('Lead not found.',404);
  const current=mockDeal(lead);
  if(m==='GET')return reply(current);
  if(m==='PUT'){
    if(b.version!==current.version)return err('Someone else updated this opportunity. Reopen it before saving.',409);
    if(!['qualified','in_conversation','proposal','won','lost'].includes(b.stage))return err('Choose a valid sales stage.');
    salesDeals.set(lead.id,{...b,version:current.version+1});
    auditAdd('sales_update',null,'Lead #'+lead.id+' stage '+b.stage);
    return reply(mockDeal(lead));
  }
}
if(p==='/api/signals'&&m==='GET'){
  const st=url.searchParams.get('status')||'open',tier=url.searchParams.get('tier'),q=url.searchParams.get('q')?.toLowerCase();
  function visible(lead){
    if(st==='deleted')return lead.status.startsWith('deleted:');
    if(st==='all')return !lead.status.startsWith('deleted:');
    return st==='open'?['new','drafted'].includes(lead.status):lead.status===st;
  }
  return reply(signals.filter(s=>visible(s)&&(!tier||s.tier===tier)&&(!q||JSON.stringify(s).toLowerCase().includes(q)))
    .map(s=>({...s,draft_id:drafts.find(d=>d.signal_id===s.id&&['pending','approved'].includes(d.status))?.id||null})));
}
const detailMatch=p.match(/^\/api\/signals\/(\d+)(?:\/(trash|restore))?$/);
if(detailMatch&&(m==='GET'||detailMatch[2]&&m==='POST')){
  const lead=signals.find(s=>s.id===Number(detailMatch[1]));
  if(!lead)return err('Lead not found.',404);
  if(m==='GET'&&!detailMatch[2]){
    return reply({...lead,discovered_via:'Mock data',source_evidence:lead.requirement,source_evidence_kind:'excerpt'});
  }
  if(detailMatch[2]==='restore'){
    if(lead.status.startsWith('deleted:'))lead.status=lead.status.slice('deleted:'.length);
    return ok();
  }
  if(detailMatch[2]==='trash'){
    if(lead.status.startsWith('deleted:'))return ok();
    if(!['new','drafted'].includes(lead.status))return err('Only open leads can be deleted here.',409);
    if(drafts.some(d=>d.signal_id===lead.id&&['pending','approved','sending','uncertain'].includes(d.status))){
      return err('Resolve active outreach in Approval center before deleting this lead.',409);
    }
    lead.status='deleted:'+lead.status;
    return ok();
  }
}
if(p==='/api/signals/paste'&&m==='POST'){let ids=[];for(const text of String(b.text||'').split('\n---\n')){const t=text.trim();if(t.length<15||signals.some(s=>s.requirement===t||b.url&&s.url===b.url))continue;const s=sample(nextSignal++,'Unverified company','',t,'C',45,'staffing_requirement','Staffing requirement','Unknown','');s.url=b.url||'';s.breakdown={type:25,skills:0,contact:0,timing:5,region:5,confidence:10};signals.push(s);ids.push(s.id);}return ids.length?reply({ids}):err('Nothing new to add. The text was empty, too short, or already in the portal.');}
if(p==='/api/signals/linkedin'&&m==='POST'){
  if(!['operator','admin'].includes(role))return err('Insufficient permission',403);
  const items=b.items;
  const activity=u=>{try{const x=new URL(u);if(x.protocol!=='https:'||!/(^|\.)linkedin\.com$/.test(x.hostname))return '';return x.pathname.match(/(?:activity-|urn:li:activity:)(\d+)/)?.[1]||'';}catch{return '';}};
  if(!Array.isArray(items)||!items.length||items.length>30||items.some(i=>!activity(i?.url)||typeof i.text!=='string'||i.text.trim().length<15||i.text.length>8000))return err('Each post needs a valid LinkedIn post permalink and 15–8000 characters of source text.');
  let ids=[],duplicates=0,qualified=0;
  for(const item of items){if(signals.some(s=>activity(s.url)===activity(item.url))){duplicates++;continue;}
    const fit=/staffing partner|vendor onboarding|vendor empanelment|C2C|staff augmentation|request for proposals/i.test(item.text)&&!/no C2C|no vendors|direct candidates only/i.test(item.text);
    const s=sample(nextSignal++,'Unverified company','',item.text,fit?'B':'D',fit?60:10,fit?'staffing_requirement':'other',fit?'Staffing requirement':'Other','Unknown','');
    s.url=item.url;s.source='LinkedIn authorized import';if(fit)qualified++;else s.status='ignored';signals.push(s);ids.push(s.id);
  }return reply({ids,duplicates,qualified,filtered:ids.length-qualified});
}
if(p==='/api/scan'&&m==='POST'){if(scanStarted&&Date.now()-scanStarted<15000)return reply({started:false});scanStarted=Date.now();return reply({started:true});}
let match=p.match(/^\/api\/signals\/(\d+)(?:\/(find_contact|discover_domain|draft))?$/);if(match){const s=signals.find(x=>x.id===Number(match[1]));if(!s)return err('Signal not found',404);if(m==='PATCH'&&!match[2]){for(const k of ['company','domain','contact_name','contact_title','contact_email','status'])if(k in b)s[k]=b[k];return ok();}if(m==='POST'&&match[2]==='discover_domain'){if(s.domain)return reply({status:'existing',domain:s.domain,candidates:[]});return reply({status:'review',domain:'',candidates:[{domain:'candidate.example',url:'https://candidate.example/',title:'Fictional organization',snippet:'Mock website suggestion only',confidence:'review'}]});}if(m==='POST'&&match[2]==='find_contact'){s.contact_email=`talent@${s.domain||'unverified.example'}`;s.contact_name='Talent team';s.contact_title='Talent acquisition';return reply({name:s.contact_name});}if(m==='POST'&&match[2]==='draft'){let d=drafts.find(x=>x.signal_id===s.id&&['pending','approved'].includes(x.status));if(!d){d={id:nextDraft++,signal_id:s.id,to_email:s.contact_email,to_name:s.contact_name,subject:`Staffing support for ${s.company}`,body:`Hello,\n\nWe would welcome a conversation about your staffing needs. Could we discuss requirements and timelines?\n\nTechNext\nReply unsubscribe to opt out.`,notes:'Mock template — verify all details.',status:'pending',created_at:now(),dry_run:0};drafts.push(d);}s.status='drafted';return reply({draft_id:d.id});}}
if(p==='/api/drafts'&&m==='GET')return reply(drafts.filter(d=>url.searchParams.get('status')==='history'?!['pending','approved'].includes(d.status):['pending','approved'].includes(d.status)).map(joined));
match=p.match(/^\/api\/drafts\/(\d+)(?:\/(approve|reject|resolve))?$/);if(match){const d=drafts.find(x=>x.id===Number(match[1]));if(!d)return err('Draft not found',404);if(m==='PATCH'&&!match[2]){if(d.status!=='pending')return err('Only pending drafts can be edited.',409);for(const k of ['to_email','to_name','subject','body'])if(k in b)d[k]=b[k];auditAdd('edit',d.id);return ok();}if(m==='POST'){if(!approver)return err('Insufficient permission',403);if(match[2]==='approve'){if(d.status!=='pending')return err('Only pending drafts can be approved.',409);if(!emailOK(d.to_email)||!d.subject?.trim()||d.body?.trim().length<40)return err('Valid recipient, subject and body required.');if(suppressed(d.to_email))return err('Recipient suppressed.');if(drafts.some(x=>x.id!==d.id&&x.signal_id===d.signal_id&&['approved','sent','uncertain'].includes(x.status)))return err('Company cooldown active.');d.status='approved';d.approval_mode=Number(dryRun);d.approved_at=now();d.approved_by='demo.'+role;auditAdd('approve',d.id);return ok();}if(match[2]==='reject'){if(!['pending','approved'].includes(d.status))return err('Draft cannot be rejected now.',409);d.status='rejected';auditAdd('reject',d.id);return ok();}if(match[2]==='resolve'){if(role!=='admin')return err('Insufficient permission',403);if(!['sent','failed'].includes(b.outcome)||String(b.note||'').trim().length<10)return err('Provide verified outcome and a reconciliation note.');if(!['sending','uncertain'].includes(d.status))return err('No interrupted send to resolve.',409);d.status=b.outcome;d.dry_run=d.approval_mode;d.error=b.note;d.sent_at=b.outcome==='sent'?now():null;auditAdd('resolve_'+b.outcome,d.id,b.note);return ok();}}}
const targetedSend=p.match(/^\/api\/drafts\/(\d+)\/send$/);
if((p==='/api/send_now'||targetedSend)&&m==='POST'){if(!approver)return err('Insufficient permission',403);if(targetedSend&&b.dry_run!==dryRun)return reply({result:'Sending mode changed. Review the draft again.'});if(sendBlock())return reply({result:sendBlock()});const d=drafts.find(x=>x.status==='approved'&&x.approval_mode===1&&(!targetedSend||x.id===Number(targetedSend[1])));if(!d)return reply({result:'nothing approved for current mode'});if(suppressed(d.to_email)){d.status='failed';d.error='Recipient suppressed';return reply({result:'failed'});}d.status='sent';d.dry_run=1;d.sent_at=now();sent++;lastSend=Date.now();auditAdd('test_sent',d.id);return reply({result:'sent'});}
match=p.match(/^\/api\/integrations\/(ai|search|apollo|graph)\/check$/);if(match&&m==='POST'){if(role!=='admin')return err('Insufficient permission',403);checks[match[1]]={ok:true,detail:'Simulated probe only — no provider verified.',checked_at:now()};return reply(checks[match[1]]);}
if(p==='/api/replies/check'&&m==='POST')return role==='admin'?reply({checked:0,suppressed:0,note:'Mock inbox; no real mailbox contacted.'}):err('Insufficient permission',403);
if(p==='/api/audit')return role==='admin'?reply(audit):err('Insufficient permission',403);
if(p==='/api/suppression'){if(m==='GET')return reply(suppression);if(m==='POST'){if(!approver)return err('Insufficient permission',403);const value=String(b.value||'').trim().toLowerCase();if(!emailOK(value)&&!/^[a-z0-9.-]+\.[a-z]{2,}$/.test(value))return err('Enter an email address or a domain.');suppression=[{value,reason:b.reason||'manual',added_at:now()},...suppression.filter(x=>x.value!==value)];auditAdd('suppress',null,value);return ok();}}
if(p.startsWith('/api/suppression/')&&m==='DELETE'){if(role!=='admin')return err('Insufficient permission',403);const value=decodeURIComponent(p.slice('/api/suppression/'.length));suppression=suppression.filter(x=>x.value!==value);auditAdd('unsuppress',null,value);return ok();}
if(p==='/api/export/leads.csv'){const keys=['id','company','domain','requirement','signal_type','contact_name','contact_title','contact_email','score','tier','url','status'];const escape=v=>'"'+String(v??'').replace(/^[\s]*[=+@-]/,m=>"'"+m).replaceAll('"','""')+'"';return new Response([keys.join(','),...signals.map(s=>keys.map(k=>escape(s[k])).join(','))].join('\r\n'),{headers:{'Content-Type':'text/csv'}});}
return err('Unknown mock endpoint',404);
}
