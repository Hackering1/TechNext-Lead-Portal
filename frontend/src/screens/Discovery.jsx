import React from 'react';
import {Panel,Button,Badge,Skeleton} from '../components/UI';
import {Icon} from '../components/Icon';
import {Feedback,blocked} from '../components/ScreenUI';
import {useAction,post,dateText} from '../api/data';
import {scanStatus} from '../api/policy';
export default function Discovery({portal}){
  const a=useAction(portal),s=portal.status,scan=s?.scan,rss=s?.rss,linkedin=s?.linkedin_provider;
  const latest = scanStatus(scan);
  return <div className="screen-stack"><Feedback action={a}/><Panel title="Discovery sources" description="Search public business opportunities. No email is sent during discovery." action={<Button variant="primary" reason={blocked(portal,a)||(!s?.search&&!rss?.configured&&!s?.official_sources?.length&&!linkedin?.configured?'Configure a source first.':scan?.running?'Scan already running.':'')} onClick={()=>a.run(async()=>{const r=await post('/api/scan');return r.started?'Discovery started.':'Scan already running.';})}><Icon name="search" size={17}/> Run discovery</Button>}>
  {!s?<Skeleton/>:<>
    <div className="context-list">
      <div><span>Official tender sources</span><Badge tone={s.official_sources?.length?'green':'neutral'}>{s.official_sources?.join(' · ')||'Disabled'}</Badge></div>
      <div><span>Brave Search</span><Badge tone={s.search?'green':'amber'}>{s.search?'Configured':'Not configured'}</Badge></div>
      <div><span>LinkedIn public posts</span><Badge tone={s.search?'green':'neutral'}>{s.search?'Public index only':'Disabled'}</Badge></div>
      <div><span>Authorized LinkedIn post feed (automatic)</span><Badge tone={linkedin?.state==='verified'?'green':'amber'}>{({verified:'Last sync succeeded',unverified:'Configured — not yet verified',error:'Last sync failed',invalid:'Invalid configuration'})[linkedin?.state]||'Awaiting authorized provider'}</Badge></div>
      <div><span>Job boards and vacancy listings</span><Badge tone="neutral">Excluded</Badge></div>
      <div><span>Portal scheduler</span><Badge tone={s.scan_every_hours?'green':'neutral'}>{s.scan_every_hours?'Every '+s.scan_every_hours+' hour(s)':s.staging?'Staging · manual trigger':'Disabled'}</Badge></div>
      <div><span>Google Alerts RSS</span><Badge tone={rss?.enabled?(rss.configured?'green':'amber'):'neutral'}>{rss?.enabled?(rss.configured+'/'+rss.total+' feeds configured'):'Disabled'}</Badge></div>
      <div><span>Automatic website matching</span><Badge tone={s.domain_auto?'green':'neutral'}>{s.domain_auto?'Enabled':'Disabled'}</Badge></div>
    </div>
    <p className="muted">Direct buyer requests and invitations to recurring vendor networks qualify. Vendor network invitations are partnership prospects, not confirmed project orders. Job-board vacancies and supplier advertisements are excluded.</p>
    {rss&&(!rss.enabled||rss.configured<rss.total)&&<p className="muted">In Render, enable <code>GOOGLE_ALERTS_ENABLED</code> and add the private Google Alerts RSS URLs for the topics you want to scan.</p>}
    <p className="muted">Public search does not cover your signed-in LinkedIn feed. Automatic post syncing requires a provider authorized to supply that content; LinkedIn sign-in alone cannot grant this access. Official public procurement feeds are independent of LinkedIn.</p>
    {s.domain_auto&&<p className="muted">Each run also checks eligible open leads with missing websites, including leads saved before the run.</p>}
    {s.search&&rss?.enabled&&rss.configured>0&&<p className="muted">When Google publishes no entries, Brave Search checks up to three empty alert topics per run.</p>}
    <div className="discovery-sources">{(rss?.sources||[]).map(feed=>
      <div className="discovery-source" key={feed.label}>
        <Icon name="globe" size={18}/>
        <div className="discovery-source-label">
          <strong>{feed.label}</strong>
          {!feed.configured&&feed.setting&&<small className="muted">{feed.setting}</small>}
        </div>
        <Badge tone={feed.invalid?'amber':feed.configured?'green':'neutral'}>{feed.invalid?'Invalid URL':feed.configured?'URL saved':'Missing URL'}</Badge>
      </div>
    )}</div>
  </>}</Panel>
  <Panel title="Latest scan" description="Completed scan results are saved across restarts.">{scan?<><div className="context-list"><div><span>Status</span><Badge tone={latest.tone}>{latest.label}</Badge></div>{[['Official tenders saved',scan.official_notices_saved],['Official tenders refreshed',scan.official_notices_updated],['New results',scan.new],['Qualified leads',scan.relevant],['Job-board records excluded',scan.job_board_filtered],['Authorized LinkedIn posts received',scan.linkedin_provider_received],['Provider-qualified leads',scan.linkedin_provider_qualified],['Public LinkedIn post matches',scan.linkedin_public_posts ?? 'Not measured'],['Public LinkedIn duplicates',scan.linkedin_public_duplicates ?? 'Not measured'],['Public LinkedIn new leads',scan.linkedin_public_qualified ?? 'Not measured'],['Public LinkedIn requalified',scan.linkedin_public_refreshed ?? 'Not measured'],['Public LinkedIn rejected',scan.linkedin_public_filtered ?? 'Not measured'],['Public LinkedIn non-post results skipped',scan.linkedin_nonpost_filtered ?? 'Not measured'],['New vendor network prospects',scan.linkedin_network_prospects ?? 'Not measured'],['Business queries run',scan.business_queries_run],['Unqualified records filtered',scan.unqualified_filtered],['Original notices read',scan.notices_read],['PDF notices read',scan.pdf_notices_read],['Original notices unavailable',scan.notices_unavailable],['Vendor pages filtered',scan.vendor_pages_filtered],['Closed and expired notices filtered',scan.closed_notices_filtered],['Empty Google Alerts feeds',scan.rss_empty_feeds],['Brave fallback searches',scan.rss_fallback_searches],['Website lookups',scan.domain_lookups],['Websites saved',scan.domains_saved],['Websites needing review',scan.domains_review],['Websites unmatched',scan.domains_unmatched],['Source / scan errors',scan.errors]].map(([label,value])=><div key={label}><span>{label}</span><strong>{value||0}</strong></div>)}</div>{scan.running&&<progress aria-label="Discovery in progress"/>}<p className="muted">Started: {dateText(scan.started)} · Finished: {dateText(scan.finished)}</p><div className="log" aria-live="polite">{(scan.log||[]).map((line,i)=><p key={i}>{line}</p>)}</div></>:<Skeleton/>}</Panel><Panel title="Next actions" description="Verify original notices and contact details before outreach."><a href="#leads" className="button secondary">Review leads <Icon name="arrow" size={16}/></a></Panel></div>;
}
