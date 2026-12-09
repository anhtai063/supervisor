'use client';

import {useCallback, useEffect, useState} from 'react';

const status = {
  pending: 'Ready', locked: 'Locked', queued: 'Queued', running: 'Running',
  failed: 'Failed', passed: 'Passed',
};

function JobEvidence({evidence}) {
  if (!evidence) return null;
  if (evidence.error) return <span> · {evidence.error.replaceAll('_', ' ')}</span>;
  if (evidence.commit) return <span> · Commit <code>{evidence.commit}</code></span>;
  const detected = [['python', 'Python'], ['node', 'Node.js'], ['dotnet', '.NET'], ['agents', 'AGENTS.md']]
    .filter(([key]) => evidence[key]).map(([, name]) => name);
  return <span> · Detected files: {detected.length ? detected.join(', ') : 'none'}. Commands unverified.</span>;
}

export default function SetupWizard({project, admin, call}) {
  const base = 'projects/' + project.id;
  const [steps, setSteps] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const active = jobs.some(job => job.state === 'queued' || job.state === 'running');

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

  return <section aria-label="Project setup" className="space-y-2">
    <h3 className="font-semibold">Project setup</h3>
    {error && <p role="alert">{error}</p>}
    <ol className="list-decimal space-y-1 pl-5">
      {steps.map(step => <li key={step.step}>
        {step.name} · {status[step.state]}
        {admin && [2, 3].includes(step.step) && ['pending', 'failed'].includes(step.state) &&
          <button className="ml-2" disabled={busy || active}
            onClick={() => run(() => call(base + '/jobs', {step: step.step}))}>
            {step.state === 'failed' ? 'Retry ' : 'Run '}{step.name}
          </button>}
        {admin && [2, 3].includes(step.step) && step.state === 'passed' &&
          <button className="ml-2" disabled={busy} onClick={() => {
            if (window.confirm('Invalidate this step and all later steps?')) {
              run(() => call(base + '/invalidate', {step: step.step}));
            }
          }}>Invalidate {step.name}</button>}
      </li>)}
    </ol>
    <button disabled={busy} onClick={() => run()}>Refresh setup</button>
    <h4 className="font-medium">Job history</h4>
    <ul className="space-y-1">
      {jobs.map(job => <li key={job.id}>
        <time dateTime={job.created_at}>{new Date(job.created_at).toLocaleString()}</time>
        {' · Step ' + job.step + ' · Revision ' + job.revision + ' · ' + status[job.state]}
        {job.cancel_requested && job.state === 'running' && ' · Cancelling'}
        {job.finished_at && <> · Finished <time dateTime={job.finished_at}>{new Date(job.finished_at).toLocaleString()}</time></>}
        <JobEvidence evidence={job.evidence} />
        {admin && !job.cancel_requested && ['queued', 'running'].includes(job.state) &&
          <button className="ml-2" disabled={busy} onClick={() =>
            run(() => call(base + '/jobs/' + job.id + '/cancel', {}))
          }>Cancel job</button>}
      </li>)}
    </ul>
  </section>;
}
