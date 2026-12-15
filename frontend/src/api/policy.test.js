import {test} from 'node:test';import assert from 'node:assert/strict';import {can,sendReason,scanStatus} from './policy.js';
test('operator cannot approve or send',()=>{assert.equal(can('operator','approve'),false);assert.equal(can('operator','send'),false);assert.equal(can('operator','draft'),true);});
test('suppression removal follows actual backend',()=>{assert.equal(can('approver','addSuppression'),true);assert.equal(can('approver','removeSuppression'),false);assert.equal(can('admin','removeSuppression'),true);});
test('send is fail closed and preserves server reason',()=>{assert.equal(sendReason('admin',{can_send_now:false,why_not:'daily cap reached'}),'daily cap reached');assert.notEqual(sendReason('admin',{can_send_now:true},'offline'),'');assert.equal(sendReason('approver',{can_send_now:true}),'');});

test('discovery status distinguishes idle, running, successful and failed scans', () => {
  assert.equal(scanStatus({}).label, 'Idle');
  assert.equal(scanStatus({running: true, errors: 1}).label, 'Running');
  assert.equal(scanStatus({finished: 'now', outcome: 'completed', errors: 0}).label, 'Completed');
  assert.equal(scanStatus({finished: 'now', outcome: 'partial', errors: 1}).label, 'Completed with errors');
  assert.equal(scanStatus({finished: 'now', outcome: 'failed', errors: 2}).label, 'Failed');
  assert.equal(scanStatus({finished: 'now', errors: 1}).label, 'Completed with errors');
});
