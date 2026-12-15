export const PERMISSIONS={discover:['operator','approver','admin'],edit:['operator','approver','admin'],draft:['operator','approver','admin'],approve:['approver','admin'],reject:['approver','admin'],send:['approver','admin'],addSuppression:['approver','admin'],removeSuppression:['admin'],diagnostics:['admin'],reconcile:['admin'],audit:['admin'],checkReplies:['admin'],export:['operator','approver','admin']};
export function can(role,action){return PERMISSIONS[action]?.includes(role)??false;}
export function permissionReason(role,action){if(can(role,action))return '';return PERMISSIONS[action]?.length===1?'Admin permission required.':'Approver or admin permission required.';}
export function sendReason(role,status,connection='ready'){if(!can(role,'send'))return permissionReason(role,'send');if(connection!=='ready'||!status)return 'Current sending status is unavailable. Refresh when connected.';if(!status.can_send_now)return status.why_not||'Sending is currently blocked by the server.';return '';}

export function scanStatus(scan) {
  if (scan?.running) return {label: 'Running', tone: 'teal'};
  if (!scan?.finished) return {label: 'Idle', tone: 'neutral'};
  if (scan.outcome === 'failed') return {label: 'Failed', tone: 'red'};
  if (scan.outcome === 'partial' || scan.errors) return {label: 'Completed with errors', tone: 'amber'};
  return {label: 'Completed', tone: 'neutral'};
}
