'use client';
import {useEffect, useState} from 'react';

const field = 'border rounded p-2 bg-white';
const primary = 'bg-slate-900 text-white p-2 rounded';

// Password rules mirror src/accounts.py (12-256 characters); the server stays the authority.
const MIN_PASSWORD = 12;

export function SignInForm({onSecret, onAccount}) {
  const [useSecret, setUseSecret] = useState(false);
  return (
    <form
      className="grid gap-2 max-w-sm"
      onSubmit={e => {
        e.preventDefault();
        const f = e.currentTarget;
        const data = Object.fromEntries(new FormData(f));
        f.reset();
        if (useSecret) onSecret(data.secret);
        else onAccount(data.username, data.password);
      }}
    >
      {useSecret ? (
        <input className={field} name="secret" type="password" required autoComplete="off" placeholder="Administrator secret" />
      ) : (
        <>
          <input className={field} name="username" required autoComplete="username" placeholder="Username" />
          <input className={field} name="password" type="password" required autoComplete="current-password" placeholder="Password" />
        </>
      )}
      <button className={primary}>Sign in</button>
      <button type="button" className="text-sm underline text-left" onClick={() => setUseSecret(v => !v)}>
        {useSecret ? 'Sign in with an account' : 'Use the shared administrator secret (first-time setup)'}
      </button>
    </form>
  );
}

export function PasswordForm({call, run, onChanged}) {
  return (
    <section className="space-y-2">
      <h2 className="text-xl">Change password</h2>
      <form
        className="grid gap-2 max-w-sm"
        onSubmit={e => {
          e.preventDefault();
          const f = e.currentTarget;
          const data = Object.fromEntries(new FormData(f));
          if (data.new !== data.confirm) {
            run(async () => { throw Error('The new passwords do not match.'); });
            return;
          }
          run(async () => {
            await call('password', {current: data.current, new: data.new});
            f.reset();
            return onChanged();
          });
        }}
      >
        <input className={field} name="current" type="password" required autoComplete="current-password" placeholder="Current password" />
        <input className={field} name="new" type="password" required minLength={MIN_PASSWORD} autoComplete="new-password" placeholder={'New password (' + MIN_PASSWORD + '+ characters)'} />
        <input className={field} name="confirm" type="password" required minLength={MIN_PASSWORD} autoComplete="new-password" placeholder="Repeat new password" />
        <button className={primary}>Change password</button>
        <small>You will be signed out and must sign in again.</small>
      </form>
    </section>
  );
}

export function AccountsPanel({call, run, username}) {
  const [accounts, setAccounts] = useState([]);
  const [resetting, setResetting] = useState('');
  const bootstrap = !username; // shared-secret session: may only create the first administrator

  // call/run are recreated on every render of the parent, so load once on mount and after each action.
  const load = () => run(async () => setAccounts(await call('accounts')));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { load(); }, []);

  const act = (id, body) => run(async () => { await call('accounts/' + id + '/manage', body); await load(); });

  return (
    <section className="space-y-3">
      <h2 className="text-xl">Accounts</h2>
      {bootstrap && accounts.length > 0 && (
        <p>Accounts exist. Sign out and sign in with an administrator account to manage them.</p>
      )}
      {(!bootstrap || accounts.length === 0) && (
        <form
          className="grid gap-2 max-w-sm"
          onSubmit={e => {
            e.preventDefault();
            const f = e.currentTarget;
            const data = Object.fromEntries(new FormData(f));
            run(async () => {
              await call('accounts', {username: data.username, password: data.password, role: bootstrap ? 'admin' : data.role});
              f.reset();
              await load();
            });
          }}
        >
          <h3>{bootstrap ? 'Create the first administrator' : 'Create account'}</h3>
          <input className={field} name="username" required autoComplete="off" placeholder="Username (3-64: a-z 0-9 . _ -)" />
          <input className={field} name="password" type="password" required minLength={MIN_PASSWORD} autoComplete="new-password" placeholder={'Password (' + MIN_PASSWORD + '+ characters)'} />
          {!bootstrap && (
            <select className={field} name="role" defaultValue="viewer">
              <option value="viewer">viewer</option>
              <option value="admin">admin</option>
            </select>
          )}
          <button className={primary}>Create</button>
        </form>
      )}
      {!bootstrap && accounts.map(a => (
        <article className="bg-white rounded p-4 space-y-2" key={a.id}>
          <p>
            <strong>{a.username}</strong> · {a.role} · {a.disabled ? 'Disabled' : 'Active'}
            {a.username === username && ' · you'}
          </p>
          <div className="flex flex-wrap gap-2">
            <button className="border p-1 rounded" onClick={() => act(a.id, {action: a.disabled ? 'enable' : 'disable'})}>
              {a.disabled ? 'Enable' : 'Disable'}
            </button>
            <button className="border p-1 rounded" onClick={() => act(a.id, {action: 'role', role: a.role === 'admin' ? 'viewer' : 'admin'})}>
              Make {a.role === 'admin' ? 'viewer' : 'admin'}
            </button>
            <button className="border p-1 rounded" onClick={() => setResetting(resetting === a.id ? '' : a.id)}>Reset password</button>
          </div>
          {resetting === a.id && (
            <form
              className="flex gap-2"
              onSubmit={e => {
                e.preventDefault();
                const f = e.currentTarget;
                const password = new FormData(f).get('password');
                f.reset();
                run(async () => {
                  await call('accounts/' + a.id + '/manage', {action: 'reset_password', password});
                  setResetting('');
                  await load();
                });
              }}
            >
              <input className={field} name="password" type="password" required minLength={MIN_PASSWORD} autoComplete="new-password" placeholder="New password" />
              <button className={primary}>Set</button>
            </form>
          )}
        </article>
      ))}
    </section>
  );
}
