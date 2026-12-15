import React, {useEffect, useState} from 'react';
import {Badge, Button, Dialog, Field, Panel, Skeleton} from '../components/UI';
import {blocked, DataState, Feedback, Select, Textarea} from '../components/ScreenUI';
import {useAction, useData} from '../api/data';
import {request} from '../api/client';

const stages = {
  qualified: 'Qualified',
  in_conversation: 'In conversation',
  proposal: 'Proposal sent',
  won: 'Won',
  lost: 'Lost',
};
const currencies = ['INR', 'USD', 'AED', 'EUR', 'GBP', 'HKD', 'KWD', 'SAR', 'TZS'];
const fields = ['stage', 'owner', 'next_action', 'follow_up_on', 'currency', 'estimate', 'won_value', 'outcome_note'];
const isClosed = stage => stage === 'won' || stage === 'lost';
const leadFromHash = () => {
  const leadId = new URLSearchParams(location.hash.split('?')[1]).get('lead');
  return leadId && /^\d+$/.test(leadId) && Number.isSafeInteger(Number(leadId)) ? Number(leadId) : null;
};
const formatValue = (value, currency) => value && currency
  ? new Intl.NumberFormat('en-IN', {style:'currency', currency, currencyDisplay:'code'}).format(Number(value))
  : '—';

function DealForm({record, owners, portal, onDone, onClose}) {
  const [form, setForm] = useState(() => Object.fromEntries(fields.map(key => [key, record[key] ?? ''])));
  const action = useAction(portal);
  const set = key => e => setForm(current => ({...current, [key]:e.target.value}));
  const eligibleOwners = [...new Set([...owners, ...(record.owner ? [record.owner] : [])])];
  const closed = isClosed(form.stage);

  async function save(e) {
    e.preventDefault();
    if (blocked(portal,action)) return;
    if (await action.run(async () => {
      await request(`/api/opportunities/${record.lead_id}`, {
        method: 'PUT',
        body: {...form, version:record.version},
      });
    })) await onDone();
  }

  return <Dialog open title={record.version ? 'Edit sales opportunity' : 'Track sales opportunity'} onClose={()=>{if(!action.busy)onClose();}}>
    <strong>{record.company||'Unknown company'}</strong>
    <p className="muted">{record.requirement}</p>
    <form onSubmit={save}>
      <div className="form-grid">
        <Select label="Sales stage" value={form.stage} onChange={set('stage')}>
          {Object.entries(stages).map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </Select>
        <Select label="Owner" value={form.owner} onChange={set('owner')}>
          <option value="">Unassigned</option>
          {eligibleOwners.map(owner=><option key={owner}>{owner}</option>)}
        </Select>
        {!closed&&<>
          <Field label="Next action" value={form.next_action} maxLength={300} onChange={set('next_action')}/>
          <Field label="Follow-up date" type="date" value={form.follow_up_on} onChange={set('follow_up_on')}/>
        </>}
        <Select label="Currency" value={form.currency} onChange={set('currency')}>
          <option value="">Choose currency</option>
          {currencies.map(currency=><option key={currency}>{currency}</option>)}
        </Select>
        <Field label="Estimated deal value" inputMode="decimal" value={form.estimate} onChange={set('estimate')}/>
        {form.stage==='won'&&<Field label="Signed contract value" inputMode="decimal" value={form.won_value} onChange={set('won_value')}/>}
      </div>
      {closed&&<Textarea label="Outcome notes" rows={3} value={form.outcome_note} maxLength={500} onChange={set('outcome_note')}/>}
      <Feedback action={action}/>
      <div className="button-row sales-form-actions">
        <Button onClick={onClose} disabled={action.busy}>Cancel</Button>
        <Button variant="primary" type="submit" reason={blocked(portal,action)}>Save opportunity</Button>
      </div>
    </form>
  </Dialog>;
}

export default function SalesPipeline({portal}) {
  const list = useData('/api/opportunities');
  const [leadId, setLeadId] = useState(leadFromHash);
  const [filter, setFilter] = useState('active');
  const [owner, setOwner] = useState('');
  const [dueOnly, setDueOnly] = useState(false);
  const details = useData(leadId ? `/api/opportunities/${leadId}` : '/api/opportunities', !!leadId);
  const result = list.data;
  const today = result?.today || '';
  const due = deal => !isClosed(deal.stage) && deal.follow_up_on && deal.follow_up_on <= today;
  const rows = (result?.items || []).filter(deal =>
    (filter==='all'||(filter==='active'?!isClosed(deal.stage):deal.stage===filter)) &&
    (!owner||deal.owner===owner) && (!dueOnly||due(deal))
  ).sort((a,b)=>Number(isClosed(a.stage))-Number(isClosed(b.stage))||
    (a.follow_up_on||'9999').localeCompare(b.follow_up_on||'9999'));
  const record = details.data?.lead_id===leadId ? details.data : null;

  useEffect(()=>{
    const update = () => setLeadId(leadFromHash());
    window.addEventListener('hashchange',update);
    return ()=>window.removeEventListener('hashchange',update);
  },[]);

  function close() {
    setLeadId(null);
    if (leadFromHash()) history.replaceState(null, '', '#pipeline');
  }

  return <div className="screen-stack">
    <Panel title="Sales summary" description="Won values reflect recorded contracts." action={<a className="button secondary" href="#leads">Find leads</a>}>
      <DataState resource={list}>
        <div className="sales-metrics">
          {Object.entries({active:'Active deals',followups_due:'Follow-ups due',won:'Won deals',lost:'Lost deals'}).map(([key,label])=>
            <div key={key}><strong>{result?.summary[key]??0}</strong><span>{label}</span></div>)}
        </div>
        {(result?.summary.values||[]).length>0&&<div className="table-scroll sales-values">
          <table><thead><tr><th scope="col">Currency</th><th scope="col">Active pipeline estimate</th><th scope="col">Won contract value</th></tr></thead>
            <tbody>{result.summary.values.map(row=><tr key={row.currency}><th scope="row">{row.currency}</th><td>{formatValue(row.pipeline,row.currency)}</td><td>{formatValue(row.won,row.currency)}</td></tr>)}</tbody>
          </table>
        </div>}
      </DataState>
    </Panel>
    <Panel title="Tracked opportunities">
      <div className="form-grid">
        <Select label="Stage filter" value={filter} onChange={e=>setFilter(e.target.value)}>
          <option value="active">Active stages</option><option value="all">All stages</option>
          {Object.entries(stages).map(([key,label])=><option key={key} value={key}>{label}</option>)}
        </Select>
        <Select label="Owner filter" value={owner} onChange={e=>setOwner(e.target.value)}>
          <option value="">All owners</option>
          {[...new Set([...(result?.owners || []), ...(result?.items || []).map(deal=>deal.owner).filter(Boolean)])].sort().map(name=><option key={name}>{name}</option>)}
        </Select>
        <label className="check"><input type="checkbox" checked={dueOnly} onChange={e=>setDueOnly(e.target.checked)}/> Follow-ups due</label>
      </div>
      <DataState resource={list}>
        {!rows.length?<p className="muted">{result?.items.length?'No opportunities match these filters.':'Open a lead and choose Track in sales pipeline to get started.'}</p>:<div className="table-scroll">
          <table><thead><tr>{['Company / opportunity','Stage','Owner','Next action','Follow-up','Value'].map(label=><th scope="col" key={label}>{label}</th>)}</tr></thead>
            <tbody>{rows.map(deal=><tr key={deal.lead_id}>
              <td><button className="link-button" onClick={()=>setLeadId(deal.lead_id)}>{deal.company||'Unknown company'}</button><small className="truncate-line">{deal.requirement}</small></td>
              <td><Badge tone={deal.stage==='won'?'green':deal.stage==='lost'?'neutral':'teal'}>{stages[deal.stage]}</Badge></td>
              <td>{deal.owner||'Unassigned'}</td>
              <td>{!isClosed(deal.stage)&&deal.next_action||'—'}</td>
              <td>{!isClosed(deal.stage)&&deal.follow_up_on?<>{deal.follow_up_on}{due(deal)&&<div><Badge tone="amber">Due</Badge></div>}</>:'—'}</td>
              <td>{formatValue(deal.stage==='won'?deal.won_value:deal.estimate,deal.currency)}</td>
            </tr>)}</tbody>
          </table>
        </div>}
      </DataState>
    </Panel>
    {leadId&&(record
      ?<DealForm key={leadId} record={record} owners={result?.owners||[]} portal={portal} onClose={close}
        onDone={async()=>{await list.refresh();close();}}/>
      :<Dialog open title="Sales opportunity" onClose={close}>
        {details.error?<p className="error-text" role="alert">{details.error}</p>:<Skeleton/>}
        <Button onClick={close}>Close</Button>
      </Dialog>)}
  </div>;
}
