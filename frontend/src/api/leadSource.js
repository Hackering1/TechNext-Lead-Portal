const publisherNames = {
  'naukri.com': 'Naukri',
  'indeed.com': 'Indeed',
  'in.indeed.com': 'Indeed',
  'foundit.in': 'foundit',
};

export function leadSource(lead) {
  if (lead.url) {
    try {
      const url = new URL(lead.url);
      if (['http:', 'https:'].includes(url.protocol) && !url.username && !url.password) {
        const hostname = url.hostname.toLowerCase().replace(/\.$/, '').replace(/^www\./, '');
        const isLinkedIn = hostname === 'linkedin.com' || hostname.endsWith('.linkedin.com') || hostname === 'lnkd.in';
        return {name: isLinkedIn ? 'LinkedIn' : (publisherNames[hostname] || hostname), url: url.href};
      }
    } catch {
      // Older records can lack a usable publisher URL.
    }
  }
  const source = lead.source?.trim();
  return {name: source === 'paste' ? 'Manual import' : source || 'Unknown source', url: null};
}
