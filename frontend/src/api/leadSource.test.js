import {test} from 'node:test';
import assert from 'node:assert/strict';
import {leadSource} from './leadSource.js';

test('source names identify the publisher even when a feed or search found the lead', () => {
  assert.deepEqual(leadSource({url:'https://in.linkedin.com/posts/a', source:'Google Alerts / Staffing'}),
    {name:'LinkedIn', url:'https://in.linkedin.com/posts/a'});
  assert.equal(leadSource({url:'https://www.nielit.gov.in/notice', source:'Staffing Search'}).name, 'nielit.gov.in');
  assert.equal(leadSource({url:'https://linkedin.com.example.org/notice'}).name, 'linkedin.com.example.org');
  assert.equal(leadSource({url:'https://www.naukri.com/job-listings-example'}).name, 'Naukri');
  assert.equal(leadSource({url:'https://in.indeed.com/viewjob?jk=abcdef1234567890'}).name, 'Indeed');
  assert.equal(leadSource({url:'https://www.foundit.in/job/example'}).name, 'foundit');
  assert.deepEqual(leadSource({source:'paste'}), {name:'Manual import', url:null});
  assert.deepEqual(leadSource({url:'javascript:alert(1)'}), {name:'Unknown source', url:null});
});
