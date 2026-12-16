import React from 'react';
import {Panel,Button,Badge,Skeleton} from '../components/UI';
import {DataState,Feedback,blocked,Tier} from '../components/ScreenUI';
import {Icon} from '../components/Icon';
import {useData,useAction,post,dateText} from '../api/data';
import {scanStatus} from '../api/policy';

const providers=[['ai','OpenAI','spark'],['apollo','Apollo','target'],['graph','Microsoft Graph','mail'],['search','Brave Search','globe']];

function Metric({label,value,note,icon,href,tone='indigo'}){
  return <article className="panel metric"><div className="metric-top"><span className="metric-label">{label}</span><span className={'metric-icon tone-'+tone}><Icon name={icon} size={20}/></span></div><strong>{value}</strong><div className="metric-bottom"><small>{note}</small>{href&&<a className="metric-link" href={href} aria-label={'Open '+label}><Icon name="arrow" size={17}/></a>}</div></article>;
}

export default function Dashboard({portal}){
  const leads=useData('/api/signals?status=open'),drafts=useData('/api/drafts?status=pending'),history=useData('/api/drafts?status=history'),action=useAction(portal),s=portal.status;
  const rows=leads.data||[],pending=(drafts.data||[]).filter(d=>d.status==='pending').length;
  const uncertain=(history.data||[]).filter(d=>['uncertain','sending'].includes(d.status)).length;
  const priority=[...rows].sort((a,b)=>(b.score||0)-(a.score||0)).slice(0,5);
  const scan=s?.scan, latest=scanStatus(scan);
  return <div className="screen-stack enterprise-dashboard">
    <Feedback action={action}/>
    <div className="overview-strip"><div className="overview-copy"><span className="overview-icon"><Icon name="activity" size={23}/></span><div><strong>Opportunity workspace</strong><p>Prioritize staffing opportunities and review outreach before sending.</p></div></div><a href="#approval" className="button secondary"><Icon name="approval" size={17}/> Review queue</a></div>
    <div className="metric-grid">
      <Metric label="Open leads" value={leads.data?rows.length:'—'} note="Up to 300 loaded signals" icon="leads" href="#leads"/>
      <Metric label="Tier A leads" value={leads.data?rows.filter(r=>r.tier==='A').length:'—'} note="Highest priority tier" icon="target" href="#leads" tone="green"/>
      <Metric label="Pending approvals" value={drafts.data?pending:'—'} note="Awaiting human review" icon="approval" href="#approval" tone="amber"/>
      <Metric label="Daily send capacity" value={s?s.sent_today+' / '+s.daily_cap:'—'} note="Includes reserved sends in current mode" icon="mail" tone="slate"/>
    </div>
    {[leads,drafts,history].map((r,i)=>r.error?<p key={i} role="alert" className="message error-text">{r.error} <Button onClick={r.refresh}>Retry</Button></p>:null)}
    <div className="dashboard-columns">
      <Panel title="Lead quality" description="Distribution of loaded open leads"><DataState resource={leads}>{['A','B','C','D'].map(t=>{const n=rows.filter(r=>r.tier===t).length;return <div className="quality-row" key={t}><span className="quality-label"><Tier value={t}/></span><progress className={'quality-'+t} aria-label={'Tier '+t+' leads'} value={n} max={rows.length||1}/><strong>{n}</strong></div>})}</DataState></Panel>
      <Panel title="Integration health" description="Configuration and last recorded diagnostic" action={<a href="#settings" className="text-link">Manage <Icon name="arrow" size={14}/></a>}>{s?<div className="provider-list">{providers.map(([k,label,icon])=>{const check=s.integration_checks?.[k];return <div className="provider-row" key={k}><span className="provider-icon"><Icon name={icon} size={18}/></span><div className="provider-name"><strong>{label}</strong><small>{s[k]&&check?.checked_at?'Checked '+dateText(check.checked_at):s[k]?'Credentials configured':'Setup required'}</small></div><Badge tone={!s[k]?'amber':check?.ok?'green':check?'red':'neutral'}>{!s[k]?'Pending':check?.ok?'Probe passed':check?'Probe failed':'Not verified'}</Badge></div>})}</div>:<Skeleton/>}</Panel>
    </div>
    <Panel title="Priority opportunities" description="Highest scores among the loaded leads" action={<a href="#leads" className="button secondary">All leads <Icon name="arrow" size={16}/></a>}><DataState resource={leads} empty="No open opportunities"><div className="table-scroll priority-table"><table><thead><tr><th scope="col">Company / requirement</th><th scope="col">Score</th><th scope="col">Location</th><th scope="col">Contact</th></tr></thead><tbody>{priority.map(r=><tr key={r.id}><td><strong>{r.company||'Unknown company'}</strong><small className="truncate-line">{r.requirement}</small></td><td><Tier value={r.tier} score={r.score}/></td><td>{r.location||'—'}</td><td><Badge tone={r.contact_email?'green':'neutral'}>{r.contact_email?'Available':'Needed'}</Badge></td></tr>)}</tbody></table></div></DataState></Panel>
    <div className="dashboard-columns">
      <Panel title="Sending safeguards" description="Server-controlled · India Standard Time">{s?<><div className="context-list"><div><span>Mode</span><Badge tone={s.dry_run?'amber':'red'}>{s.dry_run?'Test':s.internal_mail_pilot?'Internal live pilot':'Live'}</Badge></div><div><span>Sending window</span><strong>{s.window} IST · Weekdays in live mode</strong></div><div><span>Company cooldown</span><strong>{s.cooldown_days} days</strong></div><div><span>Send availability</span><strong>{s.can_send_now?'Available':s.why_not}</strong></div></div><progress aria-label="Daily send capacity" value={s.sent_today} max={s.daily_cap||1}/></>:<Skeleton/>}</Panel>
      <Panel title="Discovery scan" description="Brave Search and configured Google Alerts feeds" action={<Button variant="primary" reason={blocked(portal,action)||(!s?.search&&!s?.rss?.configured?'Configure Brave Search or Google Alerts.':scan?.running?'Scan already running.':'')} onClick={()=>action.run(async()=>{const r=await post('/api/scan');return r.started?'Scan started.':'Scan already running.';})}><Icon name="search" size={16}/> Run discovery scan</Button>}>{scan?<><div className="button-row"><Badge tone={latest.tone}>{latest.label}</Badge><span>{scan.new} new · {scan.relevant} relevant · {scan.domains_saved||0} websites saved</span></div>{scan.running&&<progress aria-label="Scan in progress"/>}<p className="muted">Started: {dateText(scan.started)} · Finished: {dateText(scan.finished)}</p><div className="log" aria-live="polite">{(scan.log||[]).slice(-8).map((line,i)=><p key={i}>{line}</p>)}</div></>:<Skeleton/>}</Panel>
    </div>
    <Panel title="Operational alerts" description="Items that need attention">{uncertain>0&&<p className="message">{uncertain} sends require review. <a className="text-link" href="#approval">Open history</a></p>}{s&&providers.filter(([k])=>!s[k]).map(([k,label])=><p className="message" key={k}>{label} is not configured.</p>)}{s?.live_blocker&&<p className="message error-text">{s.live_blocker}</p>}{s&&!uncertain&&providers.every(([k])=>s[k])&&!s.live_blocker&&history.data&&<p className="muted">No configuration or history alerts in the available data.</p>}<a className="text-link" href="#settings">Open settings</a></Panel>
  </div>;
}
