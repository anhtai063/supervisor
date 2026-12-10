'use client';

import {useState} from 'react';
import {Badge} from './admin-ui';

const PAGE_SIZE = 10;
const filters = {
  Important: action => action !== 'git_credential_use',
  Login: action => action === 'logout' || action.startsWith('login'),
  Accounts: action => action.startsWith('account_'),
  'Git credential': action => action.startsWith('git_credential_'),
  All: () => true,
};

const utc = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit',
  hourCycle: 'h23', timeZone: 'UTC',
});

function badgeTone(action) {
  if (action === 'account_create' || action === 'register') return 'success';
  if (action.startsWith('portal_')) return 'info';
  if (action === 'git_credential_store') return 'warning';
  return 'neutral';
}

function Target({id}) {
  if (!id) return '—';
  return <span title={id}>{id.length > 13 ? id.slice(0, 8) + '…' + id.slice(-4) : id}</span>;
}

export default function AuditLog({events, busy, onRefresh}) {
  const [filter, setFilter] = useState('Important');
  const [requestedPage, setPage] = useState(1);
  const visible = events.filter(event => filters[filter](event.action));
  const lastPage = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const page = Math.min(requestedPage, lastPage);
  const offset = (page - 1) * PAGE_SIZE;
  const rows = visible.slice(offset, offset + PAGE_SIZE);
  const hidden = events.length - visible.length;

  return <section className="admin-section" id="audit" aria-labelledby="audit-title">
    <header className="admin-section-header">
      <div>
        <h2 id="audit-title">Audit log</h2>
        <p className="admin-muted">Most recent activity first (UTC).</p>
      </div>
      <button className="admin-button" type="button" onClick={onRefresh} disabled={busy}>
        {busy ? 'Refreshing…' : 'Refresh'}
      </button>
    </header>
    <div className="admin-inline mb-3" role="group" aria-label="Audit filters">
      {Object.keys(filters).map(label => <button type="button" key={label} className="admin-chip"
        aria-pressed={filter === label} onClick={() => {
          setFilter(label);
          setPage(1);
        }}>{label}</button>)}
    </div>
    <div className="admin-card">
      <div className="admin-table-scroll" role="region" aria-label="Audit events table" tabIndex={0}>
        <table className="admin-table">
          <thead><tr>
            <th scope="col">Time</th>
            <th scope="col">Event</th>
            <th scope="col">User</th>
            <th scope="col">Target</th>
          </tr></thead>
          <tbody>
            {!rows.length && <tr><td colSpan={4} className="admin-muted">No matching events.</td></tr>}
            {rows.map((event, index) => <tr key={event.at + '-' + (offset + index)}>
              <td className="admin-mono whitespace-nowrap">
                <time dateTime={event.at} title={event.at}>{utc.format(new Date(event.at.replace(' ', 'T')))}</time>
              </td>
              <td><Badge tone={badgeTone(event.action)}>{event.action}</Badge></td>
              <td>{event.actor && event.actor_role ? event.actor + ' (' + event.actor_role + ')' : event.actor || event.actor_role || '—'}</td>
              <td className="admin-mono"><Target id={event.project_id} /></td>
            </tr>)}
          </tbody>
        </table>
      </div>
      <footer className="admin-table-footer">
        <p className="admin-muted" aria-live="polite">
          {visible.length ? 'Showing ' + (offset + 1) + '–' + (offset + rows.length) + ' of ' + visible.length : 'Showing 0 of 0'}
          {filter === 'Important' && ' · ' + hidden + (hidden === 1 ? ' event hidden' : ' events hidden')}
        </p>
        <div className="admin-inline">
          <button className="admin-button compact" type="button" disabled={page === 1}
            onClick={() => setPage(page - 1)}>Prev</button>
          <button className="admin-button compact" type="button" disabled={page === lastPage}
            onClick={() => setPage(page + 1)}>Next</button>
        </div>
      </footer>
    </div>
  </section>;
}
