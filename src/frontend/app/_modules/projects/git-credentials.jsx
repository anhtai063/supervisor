'use client';
import {useEffect, useState} from 'react';
import {formValues} from '../shared/form-values';

const field = 'admin-input';
const primary = 'admin-button primary';

// Git credential vault for one project (admin only). A token is typed here once and sent in a POST body;
// the server never returns it, so this screen only ever shows metadata.
export default function GitCredentials({call, run, project}) {
  const [items, setItems] = useState([]);
  const [rotating, setRotating] = useState('');
  const base = 'projects/' + project.id + '/git-credentials';
  let host = '';
  try { host = new URL(project.git_remote).hostname; } catch { host = ''; }
  const active = items.some(c => !c.revoked);

  // call/run are recreated on every render of the parent, so load once per project and after each action.
  const load = () => run(async () => setItems(await call(base)));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, [project.id]);

  const act = body => run(async () => { await call(base, body); setRotating(''); await load(); });

  return (
    <section className="space-y-2">
      <h3 className="font-semibold">Git credential cho {host || project.name}</h3>
      <p><small>Token được mã hóa trên máy chủ. Bạn có thể thay token hoặc thu hồi thông tin xác thực.</small></p>
      {!active && (
        <form
          className="admin-form max-w-sm"
          onSubmit={e => {
            e.preventDefault();
            const f = e.currentTarget;
            const data = formValues(f);
            f.reset();
            act({action: 'store', username: data.username, token: data.token});
          }}
        >
          <label>Tên người dùng Git
            <input className={field} name="username" required autoComplete="off" placeholder="x-access-token" />
          </label>
          <label>Token truy cập
            <input className={field} name="token" type="password" required autoComplete="off" />
          </label>
          <button className={primary}>Lưu Git credential</button>
        </form>
      )}
      {items.map(c => (
        <div key={c.id} className="admin-card admin-padded space-y-2">
          <p>
            {c.host} · {c.username} · v{c.version} · {c.revoked ? 'Đã thu hồi' : 'Đang hoạt động'}
            {c.rotated_at && !c.revoked ? ' · rotated ' + c.rotated_at : ''}
          </p>
          {!c.revoked && (
            <div className="flex flex-wrap gap-2">
              <button className="admin-button compact" onClick={() => setRotating(rotating === c.id ? '' : c.id)}>Thay token</button>
              <button
                className="admin-button compact"
                onClick={() => { if (window.confirm('Revoke this credential? Private clone and fetch will stop working.')) act({action: 'revoke', id: c.id}); }}
              >Thu hồi</button>
            </div>
          )}
          {rotating === c.id && !c.revoked && (
            <form
              className="admin-form max-w-sm"
              onSubmit={e => {
                e.preventDefault();
                const f = e.currentTarget;
                const data = formValues(f);
                f.reset();
                act({action: 'rotate', id: c.id, token: data.token, ...(data.username ? {username: data.username} : {})});
              }}
            >
              <input className={field} name="username" aria-label="Tên người dùng Git mới" autoComplete="off" placeholder={'New username (optional, now ' + c.username + ')'} />
              <input className={field} name="token" type="password" required autoComplete="off" aria-label="Token truy cập mới" />
              <button className={primary}>Lưu token mới</button>
            </form>
          )}
        </div>
      ))}
    </section>
  );
}
