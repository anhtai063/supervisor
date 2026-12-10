'use client';

import {useEffect, useRef, useState} from 'react';
import {useAdmin} from './(admin)/admin-shell';
import {AdminDialog, Badge} from './admin-ui';
import GitCredentials from './git-credentials';
import SetupWizard from './setup-wizard';

const projectFields = [
  ['key', 'Project key'],
  ['name', 'Project name'],
  ['git_remote', 'Git remote'],
  ['git_branch', 'Git branch'],
];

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

export default function Projects() {
  const {admin, call, run, pending, message, clearMessage} = useAdmin();
  const [projects, setProjects] = useState([]);
  const [detail, setDetail] = useState(null);
  const [issued, setIssued] = useState('');
  const [registering, setRegistering] = useState(false);
  const workflowHeading = useRef(null);
  const projectDetailId = detail?.project.id;

  useEffect(() => { run(async () => setProjects(await call('projects')), 'projects'); }, [call, run]);

  useEffect(() => {
    if (projectDetailId) workflowHeading.current?.focus();
  }, [projectDetailId]);

  async function inspect(project) {
    setIssued('');
    const base = 'projects/' + project.id;
    const [workflows, credentials] = await Promise.all([
      call(base + '/workflows'),
      admin ? call(base + '/credentials') : [],
    ]);
    setDetail({project, workflows, credentials});
  }

  return <section className="admin-section" id="projects" aria-labelledby="projects-title">
    <header className="admin-section-header">
      <div>
        <h2 id="projects-title">Projects</h2>
        <p className="admin-muted">{projects.length} {projects.length === 1 ? 'registered project' : 'registered projects'}</p>
      </div>
      {admin && <button className="admin-button primary" type="button" onClick={() => {
        clearMessage();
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
          setProjects(await call('projects'));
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
  </section>;
}
