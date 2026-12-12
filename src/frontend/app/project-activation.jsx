'use client';

import {useCallback, useEffect, useState} from 'react';

const input = 'admin-input block';

function ReviewLimit({budget}) {
  return <label>Daily review limit (leave blank for unlimited)
    <input key={budget} className={input} type="number" name="budget" min="1" max="100" defaultValue={budget ?? ''} />
  </label>;
}

function readReviewLimit(form) {
  const value = form.get('budget');
  return value === '' ? null : Number(value);
}

function Credential({role, credentials, selected}) {
  return <label>{role === 'agent' ? 'Agent credential' : 'Reviewer credential'}
    <select className={input} name="credential_id" required defaultValue={selected || ''}>
      <option value="" disabled>Select an active credential</option>
      {credentials.filter(credential => credential.role === role && !credential.revoked)
        .map(credential => <option key={credential.id} value={credential.id}>{credential.id}</option>)}
    </select>
  </label>;
}

export default function ProjectActivation({base, steps, jobs, call, refresh, busy, credentials, workflows}) {
  const [config, setConfig] = useState(null);
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const reload = useCallback(async () => setConfig(await call(base + '/activation')), [base, call]);

  useEffect(() => { reload().catch(failure => setError(failure.message)); }, [reload]);

  async function run(action) {
    setError('');
    setSaving(true);
    try {
      if (action) setConfig(await call(base + '/activation', action));
      else await reload();
      await refresh();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setSaving(false);
    }
  }

  const cloned = jobs.find(job => job.step === 2 && job.state === 'passed')?.evidence?.commit;
  const disabled = busy || saving;
  return <section aria-label="Project activation" className="space-y-3">
    <h3 className="font-semibold">Project activation</h3>
    {error && <p role="alert">{error}</p>}
    {config && !config.activated && <form className="admin-form" onSubmit={event => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      run({action: 'agent', ...Object.fromEntries(form), timeout: Number(form.get('timeout')),
        replace: form.get('replace') === 'on'});
    }}>
      <h4>Agent and manifest</h4>
      <label>Workflow
        <select className={input} name="workflow_id" required defaultValue={config.workflow_id || workflows[0]?.id}>
          {workflows.map(workflow => <option key={workflow.id} value={workflow.id}>{workflow.id}</option>)}
        </select>
      </label>
      <Credential role="agent" credentials={credentials} selected={config.agent?.credential_id} />
      <label>Verification commit<input className={input} name="commit" required defaultValue={config.agent?.commit || cloned} /></label>
      <label>Task manifest<textarea className={input} rows={5} name="manifest" required defaultValue={config.agent?.manifest} /></label>
      <label>Build command<input className={input} name="build_cmd" defaultValue={config.agent?.build_cmd} /></label>
      <label>Test command<input className={input} name="test_cmd" required defaultValue={config.agent?.test_cmd} /></label>
      <label>Timeout in seconds<input className={input} name="timeout" type="number" min="1" max="120" required
        defaultValue={config.agent?.timeout || 30} /></label>
      {config.agent && <label className="block"><input type="checkbox" name="replace" required /> Replace approved agent configuration</label>}
      <button className="admin-button" disabled={disabled}>Approve manifest and save agent</button>
    </form>}
    {config?.agent_config && <label className="block">Agent MCP configuration
      <textarea className={input} readOnly rows={4} value={config.agent_config} />
    </label>}
    {config && !config.activated && steps[5]?.state === 'passed' && <form className="admin-form" onSubmit={event => {
      event.preventDefault();
      const form = new FormData(event.currentTarget);
      run({action: 'reviewer', credential_id: form.get('credential_id'), model: form.get('model'),
        budget: readReviewLimit(form)});
    }}>
      <h4>Workflow reviewer</h4>
      <Credential role="reviewer" credentials={credentials} selected={config.reviewer?.credential_id} />
      <label>Reviewer model<select className={input} name="model" defaultValue={config.reviewer?.model}>
        {config.models.map(model => <option key={model} value={model}>{model}</option>)}
      </select></label>
      <ReviewLimit budget={config.reviewer ? config.reviewer.budget : 4} />
      <button className="admin-button" disabled={disabled}>Save reviewer</button>
    </form>}
    {config?.reviewer_binding && <label className="block">Reviewer Worker binding
      <textarea className={input} readOnly rows={8} value={JSON.stringify(config.reviewer_binding, null, 2)} />
    </label>}
    {config?.reviewer && !config.activated && <>
      <p>Call <code>prove_project_activation</code> using the selected agent credential and workflow <code>{config.workflow_id}</code>.</p>
      {config.proof && <p>Reviewer check: {config.proof.action || 'Awaiting reviewer'}</p>}
      <button className="admin-button" disabled={disabled} onClick={() => run()}>Refresh activation evidence</button>{' '}
      <button className="admin-button" disabled={disabled || !['continue', 'technical_review'].includes(config.proof?.action)}
        onClick={() => run({action: 'activate'})}>Activate project</button>
    </>}
    {config?.activated && <>
      <p>Project activated</p>
      <form className="admin-form" onSubmit={event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        run({action: 'reviewer', credential_id: config.reviewer.credential_id, model: config.reviewer.model,
          budget: readReviewLimit(form)});
      }}>
        <ReviewLimit budget={config.reviewer.budget} />
        <button className="admin-button" disabled={disabled}>Save review limit</button>
      </form>
    </>}
  </section>;
}
