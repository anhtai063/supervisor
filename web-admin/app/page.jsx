'use client';

import {useEffect, useRef, useState} from 'react';
import {AccountsPanel, PasswordForm, SignInForm} from './accounts';
import {AdminDialog, Badge, Brand, Feedback} from './admin-ui';
import AuditLog from './audit-log';
import GitCredentials from './git-credentials';
import SetupWizard from './setup-wizard';

const projectFields = [
  ['key', 'Project key'],
  ['name', 'Project name'],
  ['git_remote', 'Git remote'],
  ['git_branch', 'Git branch'],
];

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

function ProjectCard({project, busy, onInspect}) {
  const local = project.git_remote.startsWith('/');
  const remote = local ? '…/' + project.git_remote.split('/').filter(Boolean).slice(-2).join('/')
    : project.git_remote.replace(/^https?:\/\//, '');
  return <article className="admin-card admin-project">
    <div>
      <h3>{project.name}</h3>
      <p className="admin-mono admin-ellipsis" title={project.key}>{project.key}</p>
    </div>
    <div className="admin-inline">
      <Badge tone="info">{project.git_branch}</Badge>
      {local && <Badge tone="warning">Local repository</Badge>}
    </div>
    <p className="admin-mono admin-ellipsis" title={project.git_remote}>{remote}</p>
    <div className="admin-project-footer">
      <button className="admin-button compact" type="button" disabled={busy} onClick={onInspect}>
        {busy ? 'Loading workflows…' : 'View workflows'}
      </button>
    </div>
  </article>;
}

export default function Page() {
  const [session, setSession] = useState(null);
  const [projects, setProjects] = useState([]);
  const [audit, setAudit] = useState([]);
  const [detail, setDetail] = useState(null);
  const [issued, setIssued] = useState('');
  const [message, setMessage] = useState(null);
  const [pending, setPending] = useState({});
  const [selectedSection, setSelectedSection] = useState('');
  const [registering, setRegistering] = useState(false);
  const workflowHeading = useRef(null);
  const projectDetailId = detail?.project.id;
  const admin = session?.role === 'admin';
  const username = session?.username || 'shared secret';
  const sections = [
    ...(admin ? [['accounts', 'Accounts']] : []),
    ['projects', 'Projects'],
    ['audit', 'Audit log'],
    ...(session?.username ? [['security', 'Security']] : []),
  ];
  const activeSection = sections.some(([id]) => id === selectedSection) ? selectedSection : sections[0][0];

  useEffect(() => {
    const update = () => setSelectedSection(window.location.hash.slice(1));
    update();
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);

  useEffect(() => {
    if (projectDetailId) workflowHeading.current?.focus();
  }, [projectDetailId]);

  async function run(action, scope = 'management') {
    setPending(current => ({...current, [scope]: true}));
    setMessage(null);
    try {
      const note = await action();
      if (typeof note === 'string') setMessage({text: note, scope});
    } catch (error) {
      setMessage({text: error.message, error: true, scope});
    } finally {
      setPending(current => ({...current, [scope]: false}));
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
    setRegistering(false);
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

  if (!session) return <main className="admin-login">
    <Feedback message={message} />
    <div className="admin-card admin-login-card">
      <Brand />
      <div>
        <h1>Administration</h1>
        <p className="admin-muted">Sign in to manage your Supervisor workspace.</p>
      </div>
      <SignInForm busy={pending.signIn || pending.resume}
        signingIn={pending.signIn}
        onSecret={secret => run(() => signIn({secret}), 'signIn')}
        onAccount={(loginName, password) => run(() => signIn({username: loginName, password}), 'signIn')}
      />
      <button className="admin-button" type="button" disabled={pending.signIn || pending.resume}
        onClick={() => run(refresh, 'resume')}>{pending.resume ? 'Resuming…' : 'Resume session'}</button>
    </div>
  </main>;

  return <div className="admin-shell">
    <aside className="admin-sidebar">
      <Brand />
      <nav className="admin-nav" aria-label="Administration">
        {sections.map(([id, label]) => <a href={'#' + id} key={id}
          aria-current={activeSection === id ? 'location' : undefined}>{label}</a>)}
      </nav>
    </aside>
    <main className="admin-main">
      <Feedback message={message} />
      <header className="admin-page-header">
        <div>
          <h1>Administration</h1>
          <p className="admin-muted">Manage accounts, projects, and activity.</p>
        </div>
        <div className="admin-user">
          <span className="admin-avatar" aria-hidden="true">{username.charAt(0).toUpperCase()}</span>
          <div>
            <div className="admin-user-name">{username}</div>
            <Badge tone={admin ? 'info' : 'neutral'}>{session.role}</Badge>
          </div>
          <button className="admin-button" type="button" disabled={pending.signOut}
            onClick={() => run(async () => {
              await call('logout', {});
              clearSession();
              return 'Signed out.';
            }, 'signOut')}>{pending.signOut ? 'Signing out…' : 'Sign out'}</button>
        </div>
      </header>

      {admin && <AccountsPanel call={call} run={run} username={session.username}
        pending={pending} message={message} clearMessage={() => setMessage(null)} />}

      <section className="admin-section" id="projects" aria-labelledby="projects-title">
        <header className="admin-section-header">
          <div>
            <h2 id="projects-title">Projects</h2>
            <p className="admin-muted">{projects.length} {projects.length === 1 ? 'registered project' : 'registered projects'}</p>
          </div>
          {admin && <button className="admin-button primary" type="button" onClick={() => {
            setMessage(null);
            setRegistering(true);
          }}>+ Register project</button>}
        </header>

        {admin && registering && <AdminDialog title="Register project" busy={pending.register}
          message={message?.scope === 'register' ? message : null} onClose={() => setRegistering(false)}>
          <form className="admin-form" onSubmit={event => {
            event.preventDefault();
            const data = Object.fromEntries(new FormData(event.currentTarget));
            run(async () => {
              await call('projects', data);
              setRegistering(false);
              await refresh();
              return 'Project registered.';
            }, 'register');
          }}>
            {projectFields.map(([name, label]) => <div key={name}>
              <label htmlFor={'register-' + name}>{label}</label>
              <input className="admin-input" id={'register-' + name} name={name} required
                defaultValue={name === 'git_branch' ? 'main' : undefined} />
            </div>)}
            <div className="admin-dialog-footer">
              <button className="admin-button" type="button" disabled={pending.register}
                onClick={() => setRegistering(false)}>Cancel</button>
              <button className="admin-button primary" type="submit" disabled={pending.register}>
                {pending.register ? 'Registering…' : 'Register project'}
              </button>
            </div>
          </form>
        </AdminDialog>}

        {projects.length === 0 && <p className="admin-card admin-padded admin-muted">No projects registered yet.</p>}
        <div className="admin-project-grid">
          {projects.map(project => <ProjectCard key={project.id} project={project}
            busy={pending['workflows-' + project.id]}
            onInspect={() => run(() => inspect(project), 'workflows-' + project.id)} />)}
        </div>

        {detail && <section className="admin-card admin-padded admin-section space-y-3"
          aria-labelledby="workflow-detail-title">
          <h3 className="font-semibold" id="workflow-detail-title" tabIndex={-1} ref={workflowHeading}>
            {detail.project.name} workflows
          </h3>
          {detail.workflows.map(workflow => <div className="admin-inline" key={workflow.id}>
            <span className="admin-mono break-all">{workflow.id}</span>
            <Badge tone={workflow.stop_active ? 'warning' : 'neutral'}>
              {workflow.stop_active ? 'Stopped' : 'STOP inactive'}
            </Badge>
            {admin && <button className="admin-button compact" type="button" disabled={pending['stop-' + workflow.id]}
              onClick={() => run(async () => {
                await call('projects/' + detail.project.id + '/workflows/' + workflow.id + '/stop', {active: !workflow.stop_active});
                await inspect(detail.project);
                return workflow.stop_active ? 'STOP cleared.' : 'Workflow stopped.';
              }, 'stop-' + workflow.id)}>
              {pending['stop-' + workflow.id] ? 'Updating…' : workflow.stop_active ? 'Clear STOP' : 'STOP'}
            </button>}
          </div>)}
          <SetupWizard key={detail.project.id} project={detail.project} admin={admin} call={call}
            credentials={detail.credentials} workflows={detail.workflows} />
          {admin && <>
            <GitCredentials key={detail.project.id} call={call} run={run} project={detail.project} />
            <section className="space-y-2" aria-label="Project credentials">
              <h4 className="font-semibold">Project credentials</h4>
              <div className="admin-inline">
                {['agent', 'reviewer'].map(role => <button className="admin-button compact" type="button" key={role}
                  disabled={pending['issue-' + role]} onClick={() => run(async () => {
                    const result = await call('projects/' + detail.project.id + '/credentials', {action: 'issue', role});
                    await inspect(detail.project);
                    setIssued(result.token);
                    return 'Credential issued.';
                  }, 'issue-' + role)}>{pending['issue-' + role] ? 'Issuing…' : 'Issue ' + role}</button>)}
              </div>
              {issued && <p>Copy once: <code className="break-all">{issued}</code>{' '}
                <button className="admin-button compact" type="button" onClick={() => setIssued('')}>Hide</button>
              </p>}
              {detail.credentials.map(credential => <div className="admin-inline" key={credential.id}>
                <span>{credential.role}</span>
                <span className="admin-mono break-all">{credential.id}</span>
                <Badge tone={credential.revoked ? 'neutral' : 'success'}>{credential.revoked ? 'Revoked' : 'Active'}</Badge>
                {!credential.revoked && <button className="admin-button danger compact" type="button"
                  disabled={pending['revoke-' + credential.id]} onClick={() => run(async () => {
                    await call('projects/' + detail.project.id + '/credentials', {action: 'revoke', id: credential.id});
                    await inspect(detail.project);
                    return 'Credential revoked.';
                  }, 'revoke-' + credential.id)}>{pending['revoke-' + credential.id] ? 'Revoking…' : 'Revoke'}</button>}
              </div>)}
            </section>
          </>}
        </section>}
      </section>

      <AuditLog events={audit} busy={pending.audit} onRefresh={() => run(async () => {
        setAudit(await call('audit'));
        return 'Audit log refreshed.';
      }, 'audit')} />

      {session.username && <PasswordForm call={call} run={run} busy={pending.password} onChanged={() => {
        clearSession();
        return 'Password changed. Sign in again.';
      }} />}
    </main>
  </div>;
}
