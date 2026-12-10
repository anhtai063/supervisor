'use client';

import {useState} from 'react';
import {AccountsPanel, PasswordForm, SignInForm} from './accounts';
import GitCredentials from './git-credentials';
import SetupWizard from './setup-wizard';
import ReleaseBranches from './release-branches';

const field = 'block w-full rounded border bg-white p-2';

async function call(path, data) {
  const response = await fetch('/api/admin/' + path, {
    method: data === undefined ? 'GET' : 'POST',
    headers: data === undefined ? {} : {'Content-Type': 'application/json'},
    body: data === undefined ? undefined : JSON.stringify(data),
    cache: 'no-store',
  });
  if (response.ok) return response.json();
  if (response.status === 429) {
    throw Error('Too many sign-in attempts. Retry in ' + (response.headers.get('Retry-After') || 'a few') + ' seconds.');
  }
  if (response.status === 401) throw Error(path === 'login' ? 'Sign-in failed.' : 'Session expired. Sign in again.');
  const failure = await response.json().catch(() => null);
  throw Error(failure?.error || 'Request failed: ' + response.status);
}

export default function Page() {
  const [session, setSession] = useState(null);
  const [projects, setProjects] = useState([]);
  const [audit, setAudit] = useState([]);
  const [detail, setDetail] = useState(null);
  const [issued, setIssued] = useState('');
  const [message, setMessage] = useState('');
  const admin = session?.role === 'admin';

  async function run(action) {
    try {
      const note = await action();
      setMessage(typeof note === 'string' ? note : '');
    } catch (error) {
      setMessage(error.message);
    }
  }

  async function refresh() {
    const identity = await call('session');
    const [updatedProjects, updatedAudit] = await Promise.all([call('projects'), call('audit')]);
    setProjects(updatedProjects);
    setAudit(updatedAudit);
    setSession(identity);
  }

  async function signIn(credentials) {
    await call('login', credentials);
    await refresh();
  }

  function clearSession() {
    setSession(null);
    setProjects([]);
    setAudit([]);
    setDetail(null);
    setIssued('');
  }

  async function inspect(project) {
    setIssued('');
    const base = 'projects/' + project.id;
    const [workflows, credentials] = await Promise.all([
      call(base + '/workflows'),
      admin ? call(base + '/credentials') : [],
    ]);
    setDetail({project, workflows, credentials});
  }

  return <main className="mx-auto max-w-5xl space-y-6 p-8">
    <h1 className="text-2xl font-semibold">Supervisor Administration</h1>
    <p role="status">{message}</p>
    {!session ? <div className="space-y-2">
      <SignInForm
        onSecret={secret => run(() => signIn({secret}))}
        onAccount={(username, password) => run(() => signIn({username, password}))}
      />
      <button type="button" onClick={() => run(refresh)}>Resume session</button>
    </div> : <>
      <p>Signed in as {session.username || 'shared secret'} ({session.role})</p>
      <button onClick={() => run(async () => { await call('logout', {}); clearSession(); })}>Sign out</button>
      {session.username && <PasswordForm call={call} run={run} onChanged={() => {
        clearSession();
        return 'Password changed. Sign in again.';
      }} />}

      {admin && <>
        <AccountsPanel call={call} run={run} username={session.username} />
        <section>
          <h2 className="text-xl">Register project</h2>
          <form className="grid gap-2" onSubmit={event => {
            event.preventDefault();
            const form = event.currentTarget;
            const data = Object.fromEntries(new FormData(form));
            run(async () => { await call('projects', data); form.reset(); await refresh(); });
          }}>
            {[['key', 'Project key'], ['name', 'Project name'], ['git_remote', 'Git remote'], ['git_branch', 'Git branch']].map(([name, label]) =>
              <label key={name}>{label}<input className={field} name={name} required defaultValue={name === 'git_branch' ? 'main' : ''} /></label>
            )}
            <button className="rounded bg-slate-900 p-2 text-white">Register</button>
          </form>
        </section>
      </>}

      <section className="space-y-2">
        <h2 className="text-xl">Projects</h2>
        {projects.map(project => <article className="rounded bg-white p-4" key={project.id}>
          <h3 className="font-semibold">{project.name}</h3>
          <p>{project.key} · {project.git_branch}</p>
          <p>{project.git_remote}</p>
          <button onClick={() => run(() => inspect(project))}>View workflows</button>
        </article>)}
      </section>

      {detail && <section className="space-y-2" aria-label={detail.project.name + ' workflows and credentials'}>
        <h2 className="text-xl">{detail.project.name} workflows</h2>
        {detail.workflows.map(workflow =>
          <p key={workflow.id}>{workflow.id} · {workflow.stop_active ? 'Stopped' : 'STOP inactive'} {admin &&
            <button onClick={() => run(async () => {
              await call('projects/' + detail.project.id + '/workflows/' + workflow.id + '/stop', {active: !workflow.stop_active});
              await inspect(detail.project);
            })}>{workflow.stop_active ? 'Clear STOP' : 'STOP'}</button>}
          </p>
        )}
        <ReleaseBranches key={detail.project.id} project={detail.project} admin={admin} call={call} />
        <SetupWizard key={detail.project.id} project={detail.project} admin={admin} call={call}
          credentials={detail.credentials} workflows={detail.workflows} />
        {admin && <>
          <GitCredentials key={detail.project.id} call={call} run={run} project={detail.project} />
          <section aria-label="Project credentials">
            <h3>Project credentials</h3>
            {['agent', 'reviewer'].map(role => <button className="border p-2" key={role} onClick={() => run(async () => {
              const result = await call('projects/' + detail.project.id + '/credentials', {action: 'issue', role});
              await inspect(detail.project);
              setIssued(result.token);
            })}>Issue {role}</button>)}
            {issued && <p>Copy once: <code>{issued}</code> <button onClick={() => setIssued('')}>Hide</button></p>}
            {detail.credentials.map(credential =>
              <p key={credential.id}>{credential.role} · {credential.id} · {credential.revoked ? 'Revoked' : 'Active'} {!credential.revoked &&
                <button onClick={() => run(async () => {
                  await call('projects/' + detail.project.id + '/credentials', {action: 'revoke', id: credential.id});
                  await inspect(detail.project);
                })}>Revoke</button>}
              </p>
            )}
          </section>
        </>}
      </section>}

      <section aria-label="Audit" className="space-y-2">
        <h2 className="text-xl">Audit</h2>
        <button onClick={() => run(async () => { setAudit(await call('audit')); })}>Refresh audit</button>
        {audit.map((event, index) => <p key={index}>
          {event.at} · {event.action}{event.actor_role && ' · ' + (event.actor ? event.actor + ' (' + event.actor_role + ')' : event.actor_role)}{event.project_id && ' · ' + event.project_id}
        </p>)}
      </section>
    </>}
  </main>;
}
