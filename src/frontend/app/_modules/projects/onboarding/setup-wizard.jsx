'use client';

import {useCallback, useEffect, useState} from 'react';
import EnvironmentProfile from './environment-profile';
import ProjectActivation from './project-activation';

const status = {
  pending: 'Ready', locked: 'Locked', queued: 'Queued', running: 'Running',
  failed: 'Failed', passed: 'Passed',
};

function JobEvidence({evidence}) {
  if (!evidence) return null;
  if (evidence.error) return <span> · {evidence.error.replaceAll('_', ' ')}</span>;
  if (evidence.commit) return <span> · Commit <code>{evidence.commit}</code>
    {evidence.manifest_digest && <> · Manifest revision {evidence.manifest_revision} verified</>}</span>;
  if (evidence.tools) return <ul className="ml-4">
    {evidence.tools.map(tool => <li key={tool.name}>{tool.name} {tool.version} · {
      {host: 'Reused host tool', cache: 'Reused cached tool', installed: 'Installed'}[tool.source]
    }</li>)}
    {evidence.services.map(service => <li key={service.id}>{service.id} · {service.kind} protocol verified</li>)}
  </ul>;
  const detected = [['python', 'Python'], ['node', 'Node.js'], ['dotnet', '.NET'], ['agents', 'AGENTS.md']]
    .filter(([key]) => evidence[key]).map(([, name]) => name);
  return <span> · Detected files: {detected.length ? detected.join(', ') : 'none'}. Commands unverified.</span>;
}

export default function SetupWizard({project, admin, call, credentials, workflows, managedActivation}) {
  const base = 'projects/' + project.id;
  const [steps, setSteps] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [profileSaved, setProfileSaved] = useState(false);
  // A worker can finish between the steps and history responses.
  const active = steps.some(step => step.state === 'running') ||
    jobs.some(job => job.state === 'queued' || job.state === 'running');

  const refresh = useCallback(async () => {
    const [nextSteps, nextJobs] = await Promise.all([call(base + '/setup'), call(base + '/jobs')]);
    setSteps(nextSteps);
    setJobs(nextJobs);
  }, [base, call]);

  useEffect(() => {
    refresh().catch(failure => setError(failure.message));
  }, [refresh]);

  useEffect(() => {
    if (!active || busy) return;
    const timer = setInterval(() => refresh().catch(failure => setError(failure.message)), 2000);
    return () => clearInterval(timer);
  }, [active, busy, refresh]);

  async function run(action) {
    setBusy(true);
    setError('');
    try {
      if (action) await action();
      await refresh();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return <section aria-label="Thiết lập dự án" className="space-y-2">
    <h3 className="font-semibold">Thiết lập dự án</h3>
    {error && <p role="alert">{error}</p>}
    <ol className="list-decimal space-y-1 pl-5">
      {steps.map(step => <li key={step.step}>
        {step.name} · {status[step.state]}
        {admin && [2, 3, 4, 6].includes(step.step) && !(managedActivation && step.step === 6) &&
          ['pending', 'failed'].includes(step.state) &&
          <button className="admin-button compact ml-2" disabled={busy || active || (step.step === 4 && !profileSaved)}
            onClick={() => run(() => call(base + '/jobs', {step: step.step}))}>
            {step.state === 'failed' ? 'Retry ' : 'Run '}{step.name}
          </button>}
        {admin && [2, 3, 4].includes(step.step) && step.state === 'passed' &&
          <button className="admin-button compact ml-2" disabled={busy} onClick={() => {
            if (window.confirm('Invalidate this step and all later steps?')) {
              run(() => call(base + '/invalidate', {step: step.step}));
            }
          }}>Invalidate {step.name}</button>}
        {step.step === 4 && step.state !== 'locked' &&
          <EnvironmentProfile base={base} admin={admin} busy={busy || active} call={call} run={run} onSaved={setProfileSaved} />}
      </li>)}
    </ol>
    {admin && (managedActivation || (steps.length >= 4 && steps.slice(0, 4).every(step => step.state === 'passed'))) &&
      <ProjectActivation base={base} steps={steps} jobs={jobs} call={call} refresh={refresh}
        busy={busy || active} credentials={credentials} workflows={workflows} />}
    <button className="admin-button" disabled={busy} onClick={() => run()}>Làm mới tiến độ thiết lập</button>
    <h4 className="font-medium">Lịch sử tác vụ</h4>
    <ul className="space-y-1">
      {jobs.map(job => <li key={job.id}>
        <time dateTime={job.created_at}>{new Date(job.created_at).toLocaleString()}</time>
        {' · Step ' + job.step + ' · Revision ' + job.revision + ' · ' + status[job.state]}
        {job.cancel_requested && job.state === 'running' && ' · Cancelling'}
        {job.finished_at && <> · Finished <time dateTime={job.finished_at}>{new Date(job.finished_at).toLocaleString()}</time></>}
        <JobEvidence evidence={job.evidence} />
        {admin && !job.cancel_requested && ['queued', 'running'].includes(job.state) &&
          <button className="admin-button compact ml-2" disabled={busy} onClick={() =>
            run(() => call(base + '/jobs/' + job.id + '/cancel', {}))
          }>Cancel job</button>}
      </li>)}
    </ul>
  </section>;
}
