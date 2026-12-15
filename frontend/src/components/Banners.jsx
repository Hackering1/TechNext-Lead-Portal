import React from 'react';import {Icon} from './Icon';import {Button} from './UI';
import {scanStatus} from '../api/policy';
export function ModeBanner({status, connection, mock}) {
  if (mock) return <div className="mode-banner mode-test" role="status">
    <Icon name="flask" size={19}/>
    <div><strong>MOCK MODE</strong><span> · No messages can be sent.</span></div>
  </div>;

  const known = !!status && connection === 'ready';
  if (known && status.dry_run) return null;

  return <div className={`mode-banner mode-${known ? 'live' : 'unknown'}`} role="status">
    <Icon name={known ? 'shield' : 'alert'} size={19}/>
    <div>
      <strong>{known ? 'LIVE MODE' : 'MODE UNVERIFIED'}</strong>
      <span>{known ? ' · Approved messages may be sent to real recipients.' : ' · Actions that send must remain blocked.'}</span>
    </div>
  </div>;
}
export function ConnectionBanner({connection,error,refresh}){if(connection==='ready'||connection==='loading')return null;return <div className="connection-banner" role="alert"><Icon name="alert"/><div><strong>{connection==='offline'?'Offline or unreachable':'Unable to refresh'}</strong><p>{error} Any displayed status may be stale.</p></div><Button onClick={refresh}>Retry</Button></div>}
export function ScanIndicator({scan,stale}){return <div className="scan-indicator"><span className={`scan-dot ${scan?.running&&!stale?'running':''}`}/><div><strong>{stale?'Scan status unverified':'Scan '+scanStatus(scan).label.toLowerCase()}</strong>{scan&&<small>{scan.new||0} new · {scan.relevant||0} relevant</small>}{scan?.running&&!stale&&<div className="scan-track" role="progressbar" aria-label="Scan running; completion percentage unavailable"><span/></div>}</div></div>}
