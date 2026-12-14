'use client';

import {useEffect, useRef, useState} from 'react';
import {useAdmin} from '../session/admin-context';
import {AdminDialog, Badge, PageHeader} from '../shared/admin-ui';
import {formValues} from '../shared/form-values';
import DesktopConnector from './desktop-connector';
import ChangeReview from './change-review';
import GitCredentials from './git-credentials';
import SetupWizard from './onboarding/setup-wizard';
import ReleaseBranches from './release-branches';

const projectFields = [
  ['key', 'Project key'],
  ['name', 'Tên dự án'],
  ['git_remote', 'Git remote'],
  ['git_branch', 'Nhánh xác minh'],
];

function ProjectCard({project, busy, onInspect}) {
  const {admin, call} = useAdmin();
  const [connecting, setConnecting] = useState(false);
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
      {local && <Badge tone="warning">Repository cục bộ</Badge>}
    </div>
    <p className="admin-mono admin-ellipsis" title={project.git_remote}>{remote}</p>
    <div className="admin-project-footer admin-inline">
      <button className="admin-button compact" type="button" disabled={busy} onClick={onInspect}>
        {busy ? 'Đang tải workflows…' : 'Xem workflows'}
      </button>
      {admin && <button className="admin-button compact" type="button"
        onClick={() => setConnecting(true)}>Kết nối Codex Desktop</button>}
    </div>
    {admin && connecting && <DesktopConnector project={project} call={call} onClose={() => setConnecting(false)} />}
  </article>;
}

export default function Projects() {
  const {admin, session, call, run, pending, message, clearMessage} = useAdmin();
  const [projects, setProjects] = useState([]);
  const [detail, setDetail] = useState(null);
  const [issued, setIssued] = useState('');
  const [registering, setRegistering] = useState(false);
  const [reviewing, setReviewing] = useState(null);
  const workflowHeading = useRef(null);
  const projectDetailId = detail?.project.id;

  useEffect(() => { run(async () => setProjects(await call('projects')), 'projects'); }, [call, run]);

  useEffect(() => {
    if (projectDetailId) workflowHeading.current?.focus();
  }, [projectDetailId]);

  async function inspect(project) {
    setIssued('');
    const base = 'projects/' + project.id;
    const [workflows, credentials, activation] = await Promise.all([
      call(base + '/workflows'),
      admin ? call(base + '/credentials') : [],
      admin ? call(base + '/activation').catch(() => null) : null,
    ]);
    setDetail({project, workflows, credentials, managedActivation: Boolean(activation?.automatic)});
  }

  return <section className="admin-section" id="projects" aria-labelledby="projects-title">
    <PageHeader id="projects-title" title="Dự án"
      description={pending.projects ? 'Đang tải dự án…' : projects.length + ' dự án đã đăng ký.'}
      action={admin && <button className="admin-button primary" type="button" onClick={() => {
        clearMessage();
        setRegistering(true);
      }}>+ Đăng ký dự án</button>} />

    {admin && registering && <AdminDialog title="Đăng ký dự án" busy={pending.register}
      message={message?.scope === 'register' ? message : null} onClose={() => setRegistering(false)}>
      <form className="admin-form" onSubmit={event => {
        event.preventDefault();
        const data = formValues(event.currentTarget);
        run(async () => {
          await call('projects', data);
          setRegistering(false);
          setProjects(await call('projects'));
          return 'Đã đăng ký dự án.';
        }, 'register');
      }}>
        {projectFields.map(([name, label]) => <div key={name}>
          <label htmlFor={'register-' + name}>{label}</label>
          <input className="admin-input" id={'register-' + name} name={name} required
            type={name === 'git_remote' ? 'url' : undefined}
            pattern={name === 'git_remote' ? '[Hh][Tt][Tt][Pp][Ss]://.+' : undefined}
            aria-describedby={name === 'git_remote' ? 'register-remote-note' : undefined}
            defaultValue={name === 'git_branch' ? 'main' : undefined} />
          {name === 'git_remote' && <small id="register-remote-note" className="admin-form-note">
            Dùng URL HTTPS không kèm thông tin xác thực. Ví dụ: <code>https://github.com/owner/repo.git</code>
          </small>}
        </div>)}
        <div className="admin-dialog-footer">
          <button className="admin-button" type="button" disabled={pending.register}
            onClick={() => setRegistering(false)}>Hủy</button>
          <button className="admin-button primary" type="submit" disabled={pending.register}>
            {pending.register ? 'Đang đăng ký…' : 'Đăng ký dự án'}
          </button>
        </div>
      </form>
    </AdminDialog>}

    {!pending.projects && projects.length === 0 && <p className="admin-card admin-padded admin-muted">Chưa có dự án đã đăng ký.</p>}
    <div className="admin-project-grid">
      {projects.map(project => <ProjectCard key={project.id} project={project}
        busy={pending['workflows-' + project.id]}
        onInspect={() => run(() => inspect(project), 'workflows-' + project.id)} />)}
    </div>

    {detail && <section className="admin-card admin-padded admin-section space-y-3"
      aria-labelledby="workflow-detail-title">
      <h3 className="font-semibold" id="workflow-detail-title" tabIndex={-1} ref={workflowHeading}>
        Workflows của {detail.project.name}
      </h3>
      {admin && session.change_review && reviewing && reviewing.project === detail.project.id &&
        <ChangeReview call={call} project={detail.project} workflow={reviewing.workflow}
          onClose={() => setReviewing(null)} />}
      {detail.workflows.map(workflow => <div className="admin-inline" key={workflow.id}>
        <span className="admin-mono break-all">{workflow.id}</span>
        <Badge tone={workflow.stop_active ? 'warning' : 'neutral'}>
          {workflow.stop_active ? 'Đã dừng' : 'STOP tắt'}
        </Badge>
        {admin && session.change_review && <button className="admin-button compact" type="button"
          disabled={workflow.stop_active} onClick={() => setReviewing({project: detail.project.id, workflow: workflow.id})}>
          Duyệt thay đổi
        </button>}
        {admin && <button className="admin-button compact" type="button" disabled={pending['stop-' + workflow.id]}
          onClick={() => run(async () => {
            await call('projects/' + detail.project.id + '/workflows/' + workflow.id + '/stop', {active: !workflow.stop_active});
            await inspect(detail.project);
            return workflow.stop_active ? 'Đã gỡ STOP.' : 'Đã dừng workflow.';
          }, 'stop-' + workflow.id)}>
          {pending['stop-' + workflow.id] ? 'Đang cập nhật…' : workflow.stop_active ? 'Gỡ STOP' : 'STOP'}
        </button>}
      </div>)}
      <ReleaseBranches key={detail.project.id} project={detail.project} admin={admin} call={call} />
      <SetupWizard key={detail.project.id} project={detail.project} admin={admin} call={call}
        credentials={detail.credentials} workflows={detail.workflows} managedActivation={detail.managedActivation} />
      {admin && <>
        <GitCredentials key={detail.project.id} call={call} run={run} project={detail.project} />
        <section className="space-y-2" aria-label="Thông tin xác thực dự án">
          <h4 className="font-semibold">Thông tin xác thực dự án</h4>
          {!detail.managedActivation && <div className="admin-inline">
            {['agent', 'reviewer'].map(role => <button className="admin-button compact" type="button" key={role}
              disabled={pending['issue-' + role]} onClick={() => run(async () => {
                const result = await call('projects/' + detail.project.id + '/credentials', {action: 'issue', role});
                await inspect(detail.project);
                setIssued(result.token);
                return 'Đã cấp thông tin xác thực.';
              }, 'issue-' + role)}>{pending['issue-' + role] ? 'Đang cấp…' : 'Cấp ' + role}</button>)}
          </div>}
          {issued && <p>Sao chép ngay: <code className="break-all">{issued}</code>{' '}
            <button className="admin-button compact" type="button" onClick={() => setIssued('')}>Ẩn</button>
          </p>}
          {detail.credentials.map(credential => <div className="admin-inline" key={credential.id}>
            <span>{credential.role}</span>
            <span className="admin-mono break-all">{credential.id}</span>
            <Badge tone={credential.revoked ? 'neutral' : 'success'}>{credential.revoked ? 'Đã thu hồi' : 'Đang hoạt động'}</Badge>
            {!credential.revoked && <button className="admin-button danger compact" type="button"
              disabled={pending['revoke-' + credential.id]} onClick={() => run(async () => {
                await call('projects/' + detail.project.id + '/credentials', {action: 'revoke', id: credential.id});
                await inspect(detail.project);
                return 'Đã thu hồi thông tin xác thực.';
              }, 'revoke-' + credential.id)}>{pending['revoke-' + credential.id] ? 'Đang thu hồi…' : 'Thu hồi'}</button>}
          </div>)}
        </section>
      </>}
    </section>}
  </section>;
}
