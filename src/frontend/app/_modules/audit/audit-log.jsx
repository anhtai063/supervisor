'use client';

import {useState} from 'react';
import {Badge, PageHeader} from '../shared/admin-ui';

const PAGE_SIZE = 10;
const filters = {
  'Quan trọng': action => action !== 'git_credential_use',
  'Đăng nhập': action => action === 'logout' || action.startsWith('login'),
  'Tài khoản': action => action.startsWith('account_'),
  'Git credential': action => action.startsWith('git_credential_'),
  'Tất cả': () => true,
};

const utc = new Intl.DateTimeFormat('vi-VN', {
  day: 'numeric', month: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit',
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
  const [filter, setFilter] = useState('Quan trọng');
  const [requestedPage, setPage] = useState(1);
  const visible = events.filter(event => filters[filter](event.action));
  const lastPage = Math.max(1, Math.ceil(visible.length / PAGE_SIZE));
  const page = Math.min(requestedPage, lastPage);
  const offset = (page - 1) * PAGE_SIZE;
  const rows = visible.slice(offset, offset + PAGE_SIZE);
  const hidden = events.length - visible.length;

  return <section className="admin-section" id="audit" aria-labelledby="audit-title">
    <PageHeader id="audit-title" title="Nhật ký hoạt động" description="Sự kiện mới nhất hiển thị trước (UTC)."
      action={<button className="admin-button" type="button" onClick={onRefresh} disabled={busy}>
        {busy ? 'Đang tải…' : 'Làm mới'}
      </button>} />
    <div className="admin-inline mb-3" role="group" aria-label="Bộ lọc nhật ký">
      {Object.keys(filters).map(label => <button type="button" key={label} className="admin-chip"
        aria-pressed={filter === label} onClick={() => {
          setFilter(label);
          setPage(1);
        }}>{label}</button>)}
    </div>
    <div className="admin-card">
      <div className="admin-table-scroll" role="region" aria-label="Bảng nhật ký hoạt động" tabIndex={0}>
        <table className="admin-table">
          <thead><tr>
            <th scope="col">Thời gian</th>
            <th scope="col">Sự kiện</th>
            <th scope="col">Người dùng</th>
            <th scope="col">Đối tượng</th>
          </tr></thead>
          <tbody>
            {!rows.length && <tr><td colSpan={4} className="admin-muted">Không có sự kiện phù hợp.</td></tr>}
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
          {visible.length ? 'Hiển thị ' + (offset + 1) + '–' + (offset + rows.length) + ' / ' + visible.length : 'Hiển thị 0 / 0'}
          {filter === 'Quan trọng' && ' · Đã ẩn ' + hidden + ' sự kiện'}
        </p>
        <div className="admin-inline">
          <button className="admin-button compact" type="button" disabled={page === 1}
            onClick={() => setPage(page - 1)}>Trước</button>
          <button className="admin-button compact" type="button" disabled={page === lastPage}
            onClick={() => setPage(page + 1)}>Sau</button>
        </div>
      </footer>
    </div>
  </section>;
}
