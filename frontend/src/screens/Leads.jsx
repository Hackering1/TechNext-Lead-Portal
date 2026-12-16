import React,{useState,useMemo,useEffect} from 'react';import {Panel,Button,Field,Badge,Dialog} from '../components/UI';import {Icon} from '../components/Icon';import {Tier,Select,DataState,Feedback,blocked,Confirm} from '../components/ScreenUI';import {useData,useAction,patch,post,dateText} from '../api/data';
import {leadSource} from '../api/leadSource.js';
const fields={company:'Company',domain:'Domain',contact_name:'Contact name',contact_email:'Contact email',contact_title:'Contact title'};
const isPartnerRequest = lead => ['staffing_partnership', 'vendor_empanelment'].includes(lead.signal_type);
function SourceLink({lead}){
  const {name,url}=leadSource(lead);
  return url?<a className="text-link" href={url} target="_blank" rel="noopener noreferrer">{name}</a>:<span>{name}</span>;
}

function NoticeContactSummary({lead}){
  const {name,office,email,phone}=lead.notice_contact||{};
  return name||office||email||phone?<div className="notice-contact-summary">
    {name&&<strong>{name}</strong>}
    {!name&&office&&<strong>{office}</strong>}
    {email&&<span>{email}</span>}
    {phone&&<span>{phone}</span>}
  </div>:<span className="muted">{lead.contact_email?'Outreach email available':'No contact listed'}</span>;
}

function LeadDetail({lead,portal,onClose,onRefresh,deleted}){
  const [form,setForm]=useState(()=>Object.fromEntries(Object.keys(fields).map(k=>[k,lead[k]||''])));
  const [dirty,setDirty]=useState(false), [confirm,setConfirm]=useState(null);
  const a=useAction(portal), reason=blocked(portal,a), source=leadSource(lead);
  const details=useData(`/api/signals/${lead.id}`);
  const evidence=details.data?.source_evidence;
  const evidenceLabel={original:'Saved text from the original source',import:'Imported text',excerpt:'What the public search returned'}[details.data?.source_evidence_kind];
  const original=leadSource({url:lead.notice_url||source.url, source:lead.source});
  const attachment=leadSource({url:lead.notice_attachment_url, source:lead.source});
  const contact=lead.notice_contact||{};
  const isHiringSource=['LinkedIn','Naukri','Indeed','foundit'].includes(source.name);
  const contactOrigin=lead.notice_format==='pasted'?'imported text':lead.notice_format==='excerpt'?'search excerpt':'original notice';
  const roles=lead.roles||[], skills=lead.skills||[];
  useEffect(()=>{
    if(!dirty)setForm(Object.fromEntries(Object.keys(fields).map(k=>[k,lead[k]||''])));
  },[lead,dirty]);

  async function save(){
    const changes=Object.fromEntries(Object.entries(form).filter(([k,v])=>v!==(lead[k]||'')));
    if(Object.keys(changes).length)await patch(`/api/signals/${lead.id}`,changes);
    await onRefresh();
    setDirty(false);
  }

  async function changeVisibility(action){
    if(await a.run(async()=>{
      await post(`/api/signals/${lead.id}/${action}`);
      await onRefresh();
    })) onClose();
  }

  return <Dialog className="lead-drawer" open title={`Lead #${lead.id} · ${lead.company||'Unknown company'}`} onClose={onClose} actions={<>
    <Button onClick={onClose}>Close</Button>
    {deleted?<Button variant="primary" reason={reason} onClick={()=>changeVisibility('restore')}>Restore lead</Button>:<>
      <Button reason={reason} onClick={()=>setConfirm({
        title:'Delete this lead?',
        text:'The lead will move to Deleted leads, where you can restore it. Leads with active outreach must be resolved in Approval center first.',
        label:'Delete lead', run:()=>changeVisibility('trash'),
      })}>Delete lead</Button>
      <Button variant="primary" reason={reason||(!dirty?'No unsaved changes.':'')} onClick={()=>a.run(async()=>{await save();return 'Lead saved.';})}>Save changes</Button>
    </>}
  </>}>
    <Feedback action={a}/>
    <div className="button-row"><Tier value={lead.tier} score={lead.score}/><Badge>{lead.type_label}</Badge><span>{lead.location||'Location unknown'}</span></div>
    <section>
      <h3>Opportunity details</h3>
      {lead.notice_title&&lead.notice_title!==lead.requirement&&<p><strong>{lead.notice_title}</strong></p>}
      <p>{lead.requirement||'No requirement summary available.'}</p>
      {roles.length>0&&<p><strong>Roles</strong> · {roles.join(', ')}</p>}
      {skills.length>0&&<p><strong>Skills</strong> · {skills.join(', ')}</p>}
      {details.data?.listing_details?.experience&&<p><strong>Experience</strong> · {details.data.listing_details.experience}</p>}
      {details.data?.listing_details?.work_mode&&<p><strong>Work arrangement</strong> · {details.data.listing_details.work_mode}</p>}
      {details.data?.listing_details?.employment_type&&<p><strong>Employment type</strong> · {details.data.listing_details.employment_type}</p>}
      {lead.deadline&&<p><strong>Deadline</strong> · {lead.deadline}{!lead.notice_deadline_verified&&' · Check original notice'}</p>}
      {original.url?<a className="text-link" href={original.url} target="_blank" rel="noopener noreferrer">Open original {isHiringSource?'post or listing':lead.notice_format==='pdf'?'PDF':'notice'} on {original.name} ↗</a>:<p className="muted">{source.name}</p>}
      {lead.notice_format&&<p className="muted">{({pdf:'Read from the original PDF',html:'Read from the original page',text:'Read from the original notice',feed:'Published by the official tender service',excerpt:'Based on the search excerpt',pasted:'Based on the imported text',provider:'Received automatically from an authorized post provider'})[lead.notice_format]}</p>}
      {attachment.url&&<a className="text-link" href={attachment.url} target="_blank" rel="noopener noreferrer">Open official amendment ↗</a>}
    </section>
    <section className="domain-workspace">
      <h3>Source and captured details</h3>
      <dl className="notice-contact">
        <div><dt>Publisher</dt><dd>{source.name}</dd></div>
        <div><dt>Found through</dt><dd>{details.data?.discovered_via||'—'}</dd></div>
        <div><dt>Added</dt><dd>{dateText(lead.found_at)}</dd></div>
      </dl>
      {details.data?.discovered_via==='Brave Search public index'&&
        <p className="muted">This came from Brave Search’s public index. No publisher account was used.</p>}
      <DataState resource={details}>
        {evidence?<div><h4>{evidenceLabel}</h4><p className="lead-source-evidence">{evidence}</p></div>:
          <p className="muted">This record only has the summary above. Open the original source for more details.</p>}
      </DataState>
    </section>
    <section className="domain-workspace">
      <h3>Contact listed in the {contactOrigin}</h3>
      {Object.keys(contact).length>0?<dl className="notice-contact">
        {Object.entries({name:'Name',...(contact.office?{office:'Office'}:{}),title:'Position',email:'Email',phone:'Phone'}).map(([key,label])=>
          <div key={key}><dt>{label}</dt><dd>{contact[key]||'Not listed'}</dd></div>)}
      </dl>:<p className="muted">The saved notice text has no labeled contact details. Check the original notice for a contact or submission instructions.</p>}
    </section>
    <section className="domain-workspace">
      <div className="toolbar"><h3><Icon name="globe" size={18}/> Company website</h3><Badge tone={lead.domain?'green':'amber'}>{lead.domain?'Saved':'Unmatched'}</Badge></div>
      {lead.domain?<strong className="mono">{lead.domain}</strong>:<p className="muted">{portal.status?.domain_auto?'Discovery checks eligible leads automatically and saves a website when it finds one clear match.':'Automatic matching requires Brave Search and a positive lookup limit.'}</p>}
    </section>
    <h3>Score breakdown</h3>
    {Object.entries({type:30,skills:25,contact:15,timing:10,region:10,confidence:10}).map(([k,max])=><div className="bar-row" key={k}><span className="capitalize">{k}</span><progress value={lead.breakdown?.[k]||0} max={max}/><span className="mono">{lead.breakdown?.[k]??'—'} / {max}</span></div>)}
    <p className="muted">{lead.breakdown?._note}</p>
    {!deleted&&<><h3>Outreach contact and lead record</h3>
    <div className="form-grid">{Object.entries(fields).map(([k,label])=><Field key={k} label={label} type={k==='contact_email'?'email':'text'} value={form[k]} onChange={e=>{setForm(f=>({...f,[k]:e.target.value}));setDirty(true);}}/>)}</div>
    <div className="button-row">
      <a className="button secondary" href={`#pipeline?lead=${lead.id}`}>Track in sales pipeline</a>
      <Button reason={reason||(dirty?'Save changes first.':!lead.domain?'Waiting for a company website.':!portal.status?.apollo?'Apollo is not configured.':'')} onClick={()=>a.run(async()=>{const r=await post(`/api/signals/${lead.id}/find_contact`);await onRefresh();return r.name?`Contact lookup: ${r.name}. Contact fields refreshed.`:'No contact found.';})}><Icon name="search" size={16}/> Find company contact</Button>
      <Button reason={reason||(lead.signal_type==='hiring_signal'?'Verify external vendor intent first.':dirty?'Save changes first.':'')} onClick={()=>setConfirm({title:'Generate outreach draft?',text:'This may replace an existing pending draft and consume AI quota. No email will be approved or sent.',run:async()=>{if(await a.run(async()=>{const r=await post(`/api/signals/${lead.id}/draft`);await onRefresh();return `Draft #${r.draft_id} ready for review.`;}))setConfirm(null);}})}><Icon name="spark" size={16}/> Write pitch</Button>
      <Button reason={reason} onClick={async()=>{if(await a.run(async()=>{await patch(`/api/signals/${lead.id}`,{status:'ignored'});await onRefresh();}))onClose();}}>Ignore</Button>
    </div></>}
    <Confirm spec={confirm} onClose={()=>setConfirm(null)} busy={a.busy} error={a.error}/>
  </Dialog>;
}
export default function Leads({portal}){const [deleted,setDeleted]=useState(false);const r=useData('/api/signals?status='+(deleted?'deleted':'open')),a=useAction(portal);const [q,setQ]=useState(''),[tier,setTier]=useState(''),[type,setType]=useState(''),[loc,setLoc]=useState(''),[contact,setContact]=useState(''),[deadline,setDeadline]=useState(''),[verified,setVerified]=useState(false),[sort,setSort]=useState('partner'),[view,setView]=useState('table'),[selected,setSelected]=useState([]),[open,setOpen]=useState(null),[confirm,setConfirm]=useState(null);const all=(r.data||[]).filter(lead=>Boolean(lead.status?.startsWith("deleted:"))===deleted);const rows=useMemo(()=>all.filter(s=>(!tier||s.tier===tier)&&(!type||s.signal_type===type)&&(!loc||s.location===loc)&&(!contact||Boolean(s.notice_contact?.email||s.contact_email)===(contact==='yes'))&&(!verified||s.notice_deadline_verified)&&(!deadline||(deadline==='none'?!s.deadline:!!s.deadline&&s.deadline<=deadline))&&(!q||[s.company,s.requirement,s.location,s.contact_name,s.notice_contact?.name,s.notice_contact?.email,s.type_label,leadSource(s).name].join(' ').toLowerCase().includes(q.toLowerCase()))).sort((a,b)=>sort==='deadline'?(a.deadline||'9999').localeCompare(b.deadline||'9999'):(sort==='partner'?Number(isPartnerRequest(b))-Number(isPartnerRequest(a)):0)||b.score-a.score),[all,q,tier,type,loc,contact,deadline,verified,sort]);const visible=selected.filter(id=>rows.some(s=>s.id===id)),lead=all.find(s=>s.id===open);const toggle=id=>setSelected(v=>v.includes(id)?v.filter(x=>x!==id):[...v,id]);async function bulk(kind){const ids=[...visible];const ok=await a.run(async()=>{let done=0,failed=[];for(const id of ids){try{if(kind==='ignore')await patch(`/api/signals/${id}`,{status:'ignored'});else if(kind==='draft')await post(`/api/signals/${id}/draft`);else await post(`/api/signals/${id}/${kind}`);done++;}catch(e){failed.push(`#${id}: ${e.message}`);if(e.status===401)break;}}await r.refresh();setSelected(failed.length?ids.filter(id=>failed.some(s=>s.startsWith(`#${id}:`))):[]);return `${done} completed.${failed.length?' Failed: '+failed.join('; '):''}`;});if(ok)setConfirm(null);}
return <div className="screen-stack"><Panel title={deleted?'Deleted leads':'Opportunity pipeline'} description={deleted?'Select leads to restore them.':'Use the notice filter to find opportunities with a verified deadline.'} action={<div className="button-row"><Button onClick={()=>{setDeleted(!deleted);setSelected([]);setOpen(null);setQ('');setTier('');setType('');setLoc('');setContact('');setDeadline('');setVerified(false);}}>{deleted?'Back to open leads':'Deleted leads'}</Button>{!deleted&&<a className="button primary" href="#add"><Icon name="add" size={17}/> Add leads</a>}</div>}><div className="filter-summary"><div><Icon name="filter" size={17}/><strong>Filter opportunities</strong></div><Button onClick={()=>{setQ('');setTier('');setType('');setLoc('');setContact('');setDeadline('');setVerified(false);setSort('partner');setSelected([]);}}>Clear filters</Button></div><div className="filters"><Field label="Search" placeholder="Company, role, source or location" value={q} onChange={e=>setQ(e.target.value)}/><Select label="Tier" value={tier} onChange={e=>setTier(e.target.value)}><option value="">All tiers</option>{['A','B','C','D'].map(x=><option key={x}>{x}</option>)}</Select><Select label="Signal type" value={type} onChange={e=>setType(e.target.value)}><option value="">All types</option>{[...new Map(all.map(s=>[s.signal_type,s.type_label]))].map(([v,l])=><option key={v} value={v}>{l}</option>)}</Select><Select label="Location" value={loc} onChange={e=>setLoc(e.target.value)}><option value="">All locations</option>{[...new Set(all.map(s=>s.location).filter(Boolean))].sort().map(v=><option key={v}>{v}</option>)}</Select><Select label="Has contact email" value={contact} onChange={e=>setContact(e.target.value)}><option value="">Any</option><option value="yes">Yes</option><option value="no">No</option></Select><Field label="Deadline on or before" type="date" value={deadline==='none'?'':deadline} onChange={e=>setDeadline(e.target.value)}/><label className="check"><input type="checkbox" checked={deadline==='none'} onChange={e=>setDeadline(e.target.checked?'none':'')}/> No deadline</label><label className="check"><input type="checkbox" checked={verified} onChange={e=>setVerified(e.target.checked)}/> Deadline verified in notice</label><Select label="Sort by" value={sort} onChange={e=>setSort(e.target.value)}><option value="partner">Partner requests first</option><option value="score">Highest score</option><option value="deadline">Earliest deadline</option></Select></div><div className="toolbar"><span className="muted">{rows.length} results · {visible.length} selected</span><div className="button-row"><Button aria-pressed={view==='table'} onClick={()=>setView('table')}>Table</Button><Button aria-pressed={view==='list'} onClick={()=>setView('list')}>List</Button>{deleted?<Button reason={blocked(portal,a)||(!visible.length?'Select leads first.':'')} onClick={()=>bulk('restore')}>Restore selected</Button>:<><Button reason={blocked(portal,a)||(!visible.length?'Select leads first.':'')} onClick={()=>setConfirm({title:'Delete selected leads?',text:'Deleted leads can be restored. Any leads with active outreach will stay open until it is resolved in Approval center.',label:'Delete selected',run:()=>bulk('trash')})}>Delete selected</Button><Button reason={blocked(portal,a)||(!visible.length?'Select leads first.':'')} onClick={()=>setConfirm({title:'Ignore selected leads?',text:`${visible.length} leads will be removed from the open list. Existing drafts are not cancelled.`,run:()=>bulk('ignore')})}>Bulk ignore</Button><Button reason={blocked(portal,a)||(!visible.length?'Select leads first.':'')} onClick={()=>setConfirm({title:'Draft selected leads?',text:`Generate drafts for ${visible.length} leads. Existing pending drafts may be replaced, and AI requests may consume quota. No approval or send is triggered.`,run:()=>bulk('draft')})}>Bulk draft</Button></>}</div></div><Feedback action={a}/><DataState resource={r}>{!rows.length?<p className="message">{deleted?'No deleted leads match your filters.':'No leads match your filters.'}</p>:<><label className="check"><input type="checkbox" checked={rows.every(s=>selected.includes(s.id))} onChange={e=>setSelected(v=>e.target.checked?[...new Set([...v,...rows.map(s=>s.id)])]:v.filter(id=>!rows.some(s=>s.id===id)))}/> Select all visible</label>{view==='table'?<div className="table-scroll"><table><thead><tr><th scope="col">Select</th><th scope="col">Score</th><th scope="col">Company / requirement</th><th scope="col">Source</th><th scope="col">Signal</th><th scope="col">Location</th><th scope="col">Contact</th><th scope="col">Deadline</th></tr></thead><tbody>{rows.map(s=><tr key={s.id}><td><input type="checkbox" aria-label={`Select lead ${s.id}`} checked={selected.includes(s.id)} onChange={()=>toggle(s.id)}/></td><td><Tier value={s.tier} score={s.score}/></td><td><button className="link-button" onClick={()=>setOpen(s.id)}>{s.company||'Unknown company'}</button><small className="truncate-line">{s.requirement}</small><small className="muted">{s.domain||"Website unmatched"}</small></td><td><SourceLink lead={s}/></td><td>{s.type_label}</td><td>{s.location||'—'}</td><td><NoticeContactSummary lead={s}/></td><td className="mono">{s.deadline||'—'}{s.notice_deadline_verified&&<small className="muted">From notice</small>}</td></tr>)}</tbody></table></div>:<div className="lead-cards">{rows.map(s=><article className="lead-card" key={s.id}><div className="toolbar"><Tier value={s.tier} score={s.score}/><input type="checkbox" aria-label={`Select lead ${s.id}`} checked={selected.includes(s.id)} onChange={()=>toggle(s.id)}/></div><button className="link-button" onClick={()=>setOpen(s.id)}>{s.company||'Unknown company'}</button><p>{s.requirement}</p><SourceLink lead={s}/><small>{s.type_label} · {s.location||'Unknown'} · {s.deadline||'No deadline'}</small><NoticeContactSummary lead={s}/></article>)}</div>}</>}</DataState></Panel>{lead&&<LeadDetail key={lead.id} lead={lead} portal={portal} deleted={deleted} onClose={()=>setOpen(null)} onRefresh={r.refresh}/>}<Confirm spec={confirm} onClose={()=>setConfirm(null)} busy={a.busy} error={a.error}/></div>}
