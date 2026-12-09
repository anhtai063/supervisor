'use client';
import {useEffect, useState} from 'react';

const field = 'border rounded p-2 bg-white';
const primary = 'bg-slate-900 text-white p-2 rounded';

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
      <h3>Git credential for {host || 'this project'}</h3>
      <p><small>The token is encrypted on the server and cannot be viewed again. Replace it by rotating, or revoke it.</small></p>
      {!active && (
        <form
          className="grid gap-2 max-w-sm"
          onSubmit={e => {
            e.preventDefault();
            const f = e.currentTarget;
            const data = Object.fromEntries(new FormData(f));
            f.reset();
            act({action: 'store', username: data.username, token: data.token});
          }}
        >
          <input className={field} name="username" required autoComplete="off" placeholder="Git username (e.g. x-access-token)" />
          <input className={field} name="token" type="password" required autoComplete="off" placeholder="Access token" />
          <button className={primary}>Store credential</button>
        </form>
      )}
      {items.map(c => (
        <div key={c.id} className="bg-white rounded p-3 space-y-2">
          <p>
            {c.host} · {c.username} · v{c.version} · {c.revoked ? 'Revoked' : 'Active'}
            {c.rotated_at && !c.revoked ? ' · rotated ' + c.rotated_at : ''}
          </p>
          {!c.revoked && (
            <div className="flex flex-wrap gap-2">
              <button className="border p-1 rounded" onClick={() => setRotating(rotating === c.id ? '' : c.id)}>Rotate</button>
              <button
                className="border p-1 rounded"
                onClick={() => { if (window.confirm('Revoke this credential? Private clone and fetch will stop working.')) act({action: 'revoke', id: c.id}); }}
              >Revoke</button>
            </div>
          )}
          {rotating === c.id && !c.revoked && (
            <form
              className="grid gap-2 max-w-sm"
              onSubmit={e => {
                e.preventDefault();
                const f = e.currentTarget;
                const data = Object.fromEntries(new FormData(f));
                f.reset();
                act({action: 'rotate', id: c.id, token: data.token, ...(data.username ? {username: data.username} : {})});
              }}
            >
              <input className={field} name="username" autoComplete="off" placeholder={'New username (optional, now ' + c.username + ')'} />
              <input className={field} name="token" type="password" required autoComplete="off" placeholder="New access token" />
              <button className={primary}>Replace token</button>
            </form>
          )}
        </div>
      ))}
    </section>
  );
}
